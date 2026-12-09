import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from signal_lifecycle import (
    SignalStateStore,
    UpstashSignalStateStore,
    advance_signal,
    build_signal_record,
    make_signal_id,
)


NOW = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)


def candidate(**overrides):
    result = {
        "action": "BUY CANDIDATE",
        "asset": "NVDA",
        "timeframe": "15m",
        "data_timestamp": "2026-11-21T11:45:00+00:00",
        "entry_reference": 180.0,
        "stop": 178.2,
        "target": 183.6,
        "score": 85,
        "reasons": ["EMA20 favorable", "MACD bullish"],
    }
    result.update(overrides)
    return result


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload




def fake_upstash_eval(remote, writes=None, before_compare=None):
    """Emulate the single-key atomic EVAL compare-and-set endpoint."""
    def fake_post(url, data=None, **kwargs):
        command = json.loads(data)
        if len(command) != 6 or command[0] != "EVAL" or command[2] != 1:
            raise AssertionError("unexpected Upstash EVAL command")
        if before_compare is not None:
            before_compare()
        expected = command[4]
        current = remote.get("state")
        if expected == "__TRADING_BOT_STATE_MISSING__":
            matches = current is None
        else:
            matches = (
                current is not None
                and hashlib.sha1(current.encode("utf-8")).hexdigest() == expected
            )
        if not matches:
            return FakeResponse({"result": 0})
        remote["state"] = command[5]
        if writes is not None:
            writes.append(command[5])
        return FakeResponse({"result": 1})

    return fake_post


class SignalLifecycleTests(unittest.TestCase):
    def test_signal_id_is_stable_for_same_candle(self):
        first = make_signal_id("nvda", "15M", "2026-11-21T11:45:00Z")
        second = make_signal_id("NVDA", "15m", "2026-11-21T12:45:00+01:00")
        self.assertEqual(first, second)

    def test_signal_id_changes_for_new_candle(self):
        first = make_signal_id("NVDA", "15m", "2026-11-21T11:45:00Z")
        second = make_signal_id("NVDA", "15m", "2026-11-21T12:00:00Z")
        self.assertNotEqual(first, second)

    def test_build_signal_recomputes_risk_reward_from_validated_levels(self):
        signal = build_signal_record(
            candidate(risk_reward=999, entry_reference=180.0, stop=178.2, target=183.6),
            NOW,
            30,
        )
        self.assertEqual(signal["risk_reward"], 2.0)

    def test_build_signal_snapshots_the_completed_signal_candle(self):
        signal = build_signal_record(
            candidate(
                last_open=179.5,
                last_high=181.0,
                last_low=179.0,
                last_price=180.5,
                data_provider="synthetic-provider",
                price_adjustment_policy="RAW",
            ),
            NOW,
            30,
        )
        evidence = signal["signal_bar_evidence"]
        self.assertEqual(evidence["timestamp"], "2026-11-21T11:45:00+00:00")
        self.assertEqual(evidence["open"], 179.5)
        self.assertEqual(evidence["high"], 181.0)
        self.assertEqual(evidence["low"], 179.0)
        self.assertEqual(evidence["close"], 180.5)
        self.assertEqual(evidence["data_provider"], "synthetic-provider")
        self.assertEqual(evidence["price_adjustment_policy"], "RAW")

    def test_build_signal_preserves_price_adjustment_verification_provenance(self):
        signal = build_signal_record(
            candidate(
                data_provider="synthetic-provider",
                price_adjustment_policy="RAW",
                price_adjustment_verified=True,
                price_adjustment_verification_status="INDEPENDENTLY_VERIFIED",
                price_adjustment_verification_source="synthetic test evidence",
                price_adjustment_verified_at="2026-11-21T11:50:00+00:00",
            ),
            NOW,
            30,
        )
        self.assertEqual(signal["data_provider"], "synthetic-provider")
        self.assertEqual(signal["price_adjustment_policy"], "RAW")
        self.assertTrue(signal["price_adjustment_verified"])
        self.assertEqual(
            signal["price_adjustment_verification_status"],
            "INDEPENDENTLY_VERIFIED",
        )
        self.assertEqual(
            signal["price_adjustment_verification_source"],
            "synthetic test evidence",
        )
        self.assertEqual(
            signal["price_adjustment_verified_at"],
            "2026-11-21T11:50:00+00:00",
        )

    def test_build_signal_calculates_potential_and_expiry(self):
        signal = build_signal_record(candidate(), NOW, 30)
        self.assertEqual(signal["status"], "PENDING")
        self.assertEqual(signal["monitor_status"], "ACTIVE")
        self.assertEqual(
            signal["monitoring_expires_at"],
            (NOW + timedelta(minutes=30) + timedelta(hours=8)).isoformat(),
        )
        self.assertEqual(signal["minimum_risk_reward"], 2.0)
        self.assertEqual(signal["minimum_remaining_risk_fraction"], 0.5)
        self.assertEqual(signal["max_hold_bars"], 32)
        daily_signal = build_signal_record(candidate(timeframe="1d"), NOW, 30)
        self.assertEqual(daily_signal["max_hold_bars"], 60)
        self.assertEqual(signal["expires_at"], (NOW + timedelta(minutes=30)).isoformat())
        self.assertEqual(signal["potential_risk_pct"], 1.0)
        self.assertEqual(signal["potential_reward_pct"], 2.0)
        self.assertIsNone(signal["probability"])
        self.assertEqual(signal["position_status"], "UNKNOWN")

    def test_build_signal_accepts_calendar_aware_expiry(self):
        expiry = NOW + timedelta(days=4, hours=2)
        signal = build_signal_record(candidate(), NOW, expires_at=expiry)
        self.assertEqual(signal["expires_at"], expiry.isoformat())
        self.assertEqual(signal["validity_minutes"], 5880)

    def test_build_signal_rejects_invalid_validity(self):
        for validity in (0, -1, 1.5, True):
            with self.subTest(validity=validity):
                with self.assertRaises(ValueError):
                    build_signal_record(candidate(), NOW, validity)

    def test_build_signal_rejects_invalid_max_hold_bars(self):
        for value in (0, -1, 1.5, True, "many"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "max_hold_bars"):
                    build_signal_record(
                        candidate(max_hold_bars=value), NOW, 30
                    )
        with self.assertRaisesRegex(ValueError, "timeframe is unsupported"):
            build_signal_record(candidate(timeframe="5m"), NOW, 30)

    def test_build_signal_requires_exactly_one_expiry_policy(self):
        with self.assertRaises(ValueError):
            build_signal_record(candidate(), NOW)
        with self.assertRaises(ValueError):
            build_signal_record(candidate(), NOW, 30, NOW + timedelta(hours=1))

    def test_build_signal_rejects_invalid_entry_zone_policy(self):
        with self.assertRaises(ValueError):
            build_signal_record(candidate(minimum_risk_reward=0), NOW, 30)
        with self.assertRaises(ValueError):
            build_signal_record(
                candidate(minimum_remaining_risk_fraction=1.5), NOW, 30
            )

    def test_build_signal_rejects_boolean_entry_zone_policy(self):
        for field in ("minimum_risk_reward", "minimum_remaining_risk_fraction"):
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    build_signal_record(candidate(**{field: True}), NOW, 30)

    def test_entry_zone_rejects_corrupted_boolean_policy(self):
        signal = build_signal_record(candidate(), NOW, 30)
        signal["minimum_risk_reward"] = True
        with self.assertRaises(ValueError):
            advance_signal(signal, NOW + timedelta(minutes=5), latest_price=179.5)

    def test_build_signal_rejects_non_numeric_entry_zone_policy(self):
        for value in ("not-a-number", None, float("inf"), float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    build_signal_record(candidate(minimum_risk_reward=value), NOW, 30)

    def test_build_signal_rejects_non_candidate(self):
        with self.assertRaises(ValueError):
            build_signal_record(candidate(action="NO TRADE"), NOW, 30)

    def test_build_signal_rejects_incoherent_long_levels(self):
        with self.assertRaises(ValueError):
            build_signal_record(candidate(stop=181.0), NOW, 30)

    def test_expiry_transition_happens_once(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(signal, NOW + timedelta(minutes=30))
        self.assertEqual(updated["status"], "EXPIRED")
        self.assertEqual(event, "SIGNAL_EXPIRED")
        again, second_event = advance_signal(updated, NOW + timedelta(minutes=31))
        self.assertEqual(again["status"], "EXPIRED")
        self.assertIsNone(second_event)

    def test_invalidation_persists_entry_window_close_timestamp(self):
        signal = build_signal_record(candidate(), NOW, 30)
        invalidated_at = NOW + timedelta(minutes=5)
        updated, event = advance_signal(
            signal,
            invalidated_at,
            conditions_valid=False,
        )
        self.assertEqual(event, "SIGNAL_INVALIDATED")
        self.assertEqual(updated["status"], "INVALIDATED")
        self.assertEqual(
            updated["entry_window_closed_at"],
            invalidated_at.isoformat(),
        )

    def test_stop_level_invalidation_persists_entry_window_close_timestamp(self):
        signal = build_signal_record(candidate(), NOW, 30)
        stopped_at = NOW + timedelta(minutes=5)
        updated, event = advance_signal(
            signal,
            stopped_at,
            latest_price=179.0,
            latest_high=179.8,
            latest_low=178.0,
        )
        self.assertEqual(event, "SIGNAL_INVALIDATED_STOP_LEVEL")
        self.assertEqual(
            updated["entry_window_closed_at"],
            stopped_at.isoformat(),
        )

    def test_later_monitoring_events_do_not_overwrite_entry_window_close_timestamp(self):
        signal = build_signal_record(candidate(), NOW, 30)
        invalidated_at = NOW + timedelta(minutes=5)
        updated, _ = advance_signal(
            signal,
            invalidated_at,
            conditions_valid=False,
        )
        later, _ = advance_signal(
            updated,
            NOW + timedelta(minutes=10),
            latest_price=179.5,
            latest_high=180.0,
            latest_low=179.0,
        )
        self.assertEqual(
            later["entry_window_closed_at"],
            invalidated_at.isoformat(),
        )

    def test_expired_signal_continues_monitoring_until_a_price_level_is_touched(self):
        signal = build_signal_record(candidate(), NOW, 30)
        expired, event = advance_signal(signal, NOW + timedelta(minutes=30))
        self.assertEqual(event, "SIGNAL_EXPIRED")
        self.assertEqual(expired["monitor_status"], "ACTIVE")

        updated, event = advance_signal(
            expired,
            NOW + timedelta(minutes=35),
            latest_price=179.0,
            latest_high=179.8,
            latest_low=178.0,
        )
        self.assertEqual(event, "SIGNAL_INVALIDATED_STOP_LEVEL")
        self.assertEqual(updated["status"], "EXPIRED")
        self.assertEqual(updated["monitor_status"], "STOP_TOUCHED")

    def test_signal_candle_does_not_trigger_stop_or_target_before_alert(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=5),
            latest_price=180.0,
            latest_high=184.0,
            latest_low=178.0,
            latest_data_timestamp=signal["data_timestamp"],
        )
        self.assertIsNone(event)
        self.assertEqual(updated["status"], "PENDING")

    def test_later_completed_candle_can_trigger_intrabar_stop(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=20),
            latest_price=179.5,
            latest_high=179.8,
            latest_low=178.0,
            latest_data_timestamp=NOW + timedelta(minutes=15),
        )
        self.assertEqual(event, "SIGNAL_INVALIDATED_STOP_LEVEL")
        self.assertEqual(updated["monitor_status"], "STOP_TOUCHED")

    def test_replay_skips_bars_at_or_behind_persisted_cursor(self):
        signal = build_signal_record(candidate(), NOW, 30)
        signal["expires_at"] = (NOW + timedelta(hours=1)).isoformat()
        signal["last_market_data_timestamp"] = "2026-11-21T12:15:00+00:00"
        bars = [
            {
                "timestamp": "2026-11-21T12:00:00+00:00",
                "open": 180.0, "high": 181.0, "low": 177.0, "close": 179.0,
            },
            {
                "timestamp": "2026-11-21T12:30:00+00:00",
                "open": 180.0, "high": 180.5, "low": 179.5, "close": 180.0,
            },
        ]

        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=45),
            latest_price=180.0,
            latest_high=180.5,
            latest_low=179.5,
            latest_data_timestamp=bars[-1]["timestamp"],
            completed_bars=bars,
        )

        self.assertIsNone(event)
        self.assertEqual(updated["monitor_status"], "ACTIVE")
        self.assertEqual(
            updated["last_market_data_timestamp"],
            "2026-11-21T12:30:00+00:00",
        )


    def test_replays_intermediate_completed_bars_after_provider_delay(self):
        signal = build_signal_record(candidate(), NOW, 30)
        bars = [
            {
                "timestamp": "2026-11-21T12:00:00+00:00",
                "open": 180.0, "high": 181.0, "low": 179.0, "close": 180.0,
            },
            {
                "timestamp": "2026-11-21T12:15:00+00:00",
                "open": 180.0, "high": 180.5, "low": 177.5, "close": 179.0,
            },
            {
                "timestamp": "2026-11-21T12:30:00+00:00",
                "open": 179.0, "high": 180.0, "low": 179.0, "close": 179.5,
            },
        ]

        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=45),
            latest_price=179.5,
            latest_high=180.0,
            latest_low=179.0,
            latest_data_timestamp=bars[-1]["timestamp"],
            completed_bars=bars,
        )

        self.assertEqual(event, "SIGNAL_INVALIDATED_STOP_LEVEL")
        self.assertEqual(updated["status"], "INVALIDATED")
        self.assertEqual(updated["monitor_status"], "STOP_TOUCHED")
        self.assertEqual(
            updated["last_market_data_timestamp"],
            "2026-11-21T12:15:00+00:00",
        )

    def test_out_of_order_candle_cannot_invalidate_signal(self):
        signal = build_signal_record(candidate(), NOW, 30)
        newer, event = advance_signal(
            signal,
            NOW + timedelta(minutes=20),
            latest_price=179.5,
            latest_high=179.8,
            latest_low=179.2,
            latest_data_timestamp=NOW + timedelta(minutes=15),
        )
        self.assertIsNone(event)
        self.assertEqual(
            newer["last_market_data_timestamp"],
            (NOW + timedelta(minutes=15)).isoformat(),
        )

        stale, stale_event = advance_signal(
            newer,
            NOW + timedelta(minutes=25),
            latest_price=178.0,
            latest_high=179.0,
            latest_low=177.5,
            latest_data_timestamp=NOW + timedelta(minutes=10),
        )
        self.assertIsNone(stale_event)
        self.assertEqual(stale["status"], "PENDING")
        self.assertEqual(stale["monitor_status"], "ACTIVE")
        self.assertEqual(
            stale["last_market_data_timestamp"],
            (NOW + timedelta(minutes=15)).isoformat(),
        )

    def test_duplicate_candle_cannot_trigger_a_second_market_event(self):
        signal = build_signal_record(candidate(), NOW, 30)
        newer, event = advance_signal(
            signal,
            NOW + timedelta(minutes=20),
            latest_price=179.5,
            latest_high=179.8,
            latest_low=179.2,
            latest_data_timestamp=NOW + timedelta(minutes=15),
        )
        self.assertIsNone(event)

        duplicate, duplicate_event = advance_signal(
            newer,
            NOW + timedelta(minutes=21),
            latest_price=178.0,
            latest_high=179.0,
            latest_low=177.5,
            latest_data_timestamp=NOW + timedelta(minutes=15),
        )
        self.assertIsNone(duplicate_event)
        self.assertEqual(duplicate["status"], "PENDING")
        self.assertEqual(duplicate["monitor_status"], "ACTIVE")

    def test_future_candle_cannot_trigger_or_advance_signal(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=5),
            latest_price=178.0,
            latest_high=179.0,
            latest_low=177.5,
            conditions_valid=False,
            latest_data_timestamp=NOW + timedelta(minutes=10),
        )
        self.assertIsNone(event)
        self.assertEqual(updated["status"], "PENDING")
        self.assertEqual(updated["monitor_status"], "ACTIVE")
        self.assertNotIn("last_market_data_timestamp", updated)

    def test_candle_close_outside_ohlc_range_is_rejected(self):
        signal = build_signal_record(candidate(), NOW, 30)
        with self.assertRaisesRegex(ValueError, "must not exceed latest_high"):
            advance_signal(
                signal,
                NOW + timedelta(minutes=20),
                latest_price=180.5,
                latest_high=180.0,
                latest_low=179.0,
                latest_data_timestamp=NOW + timedelta(minutes=15),
            )
        self.assertNotIn("last_market_data_timestamp", signal)

        with self.assertRaisesRegex(ValueError, "must not be below latest_low"):
            advance_signal(
                signal,
                NOW + timedelta(minutes=20),
                latest_price=178.5,
                latest_high=180.0,
                latest_low=179.0,
                latest_data_timestamp=NOW + timedelta(minutes=15),
            )

    def test_incomplete_ohlc_range_is_rejected(self):
        signal = build_signal_record(candidate(), NOW, 30)
        with self.assertRaisesRegex(ValueError, "must be supplied together"):
            advance_signal(
                signal,
                NOW + timedelta(minutes=20),
                latest_price=179.5,
                latest_high=180.0,
                latest_data_timestamp=NOW + timedelta(minutes=15),
            )
        self.assertNotIn("last_market_data_timestamp", signal)

    def test_intrabar_stop_is_detected_even_when_close_is_above_stop(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=5),
            latest_price=179.5,
            latest_high=179.8,
            latest_low=178.0,
        )
        self.assertEqual(event, "SIGNAL_INVALIDATED_STOP_LEVEL")
        self.assertEqual(updated["monitor_status"], "STOP_TOUCHED")

    def test_intrabar_target_is_detected_even_when_close_is_below_target(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=5),
            latest_price=182.0,
            latest_high=184.0,
            latest_low=181.5,
        )
        self.assertEqual(event, "TARGET_LEVEL_REACHED")
        self.assertEqual(updated["monitor_status"], "TARGET_TOUCHED")

    def test_stop_wins_if_stop_and_target_are_touched_in_same_candle(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=5),
            latest_price=180.0,
            latest_high=184.0,
            latest_low=178.0,
        )
        self.assertEqual(event, "SIGNAL_INVALIDATED_STOP_LEVEL")
        self.assertEqual(updated["monitor_status"], "STOP_TOUCHED")

    def test_entry_zone_invalidates_if_remaining_risk_is_too_small(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=5),
            latest_price=179.0,
        )
        self.assertEqual(event, "SIGNAL_ENTRY_ZONE_INVALIDATED")
        self.assertEqual(updated["status"], "INVALIDATED")

    def test_entry_zone_invalidates_if_current_rr_falls_below_two(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=5),
            latest_price=180.5,
        )
        self.assertEqual(event, "SIGNAL_ENTRY_ZONE_INVALIDATED")
        self.assertEqual(updated["status"], "INVALIDATED")

    def test_entry_zone_remains_valid_inside_price_band(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal,
            NOW + timedelta(minutes=5),
            latest_price=179.5,
        )
        self.assertIsNone(event)
        self.assertEqual(updated["status"], "PENDING")

    def test_monitoring_ends_after_monitoring_expiry(self):
        signal = build_signal_record(candidate(), NOW, 30)
        end = datetime.fromisoformat(signal["monitoring_expires_at"])
        updated, event = advance_signal(signal, end)
        self.assertEqual(event, "SIGNAL_EXPIRED")
        self.assertEqual(updated["status"], "EXPIRED")
        self.assertEqual(updated["monitor_status"], "ENDED")

    def test_market_bar_after_monitoring_expiry_cannot_claim_target_touch(self):
        signal = build_signal_record(candidate(), NOW, 30)
        end = datetime.fromisoformat(signal["monitoring_expires_at"])
        signal_expiry = datetime.fromisoformat(signal["expires_at"])
        expired, event = advance_signal(signal, signal_expiry)
        self.assertEqual(event, "SIGNAL_EXPIRED")
        self.assertEqual(expired["monitor_status"], "ACTIVE")

        after_end = end + timedelta(minutes=15)
        updated, event = advance_signal(
            expired,
            after_end + timedelta(minutes=1),
            latest_price=184.0,
            latest_high=184.2,
            latest_low=183.8,
            latest_data_timestamp=after_end,
        )
        self.assertIsNone(event)
        self.assertEqual(updated["monitor_status"], "ENDED")
        self.assertEqual(updated["status"], "EXPIRED")

    def test_delayed_market_bar_before_monitoring_expiry_is_still_processed(self):
        signal = build_signal_record(candidate(), NOW, 30)
        end = datetime.fromisoformat(signal["monitoring_expires_at"])
        signal_expiry = datetime.fromisoformat(signal["expires_at"])
        expired, event = advance_signal(signal, signal_expiry)
        self.assertEqual(event, "SIGNAL_EXPIRED")
        self.assertEqual(expired["monitor_status"], "ACTIVE")

        final_valid_bar = end - timedelta(minutes=15)
        updated, event = advance_signal(
            expired,
            end + timedelta(minutes=20),
            latest_price=184.0,
            latest_high=184.2,
            latest_low=183.8,
            latest_data_timestamp=final_valid_bar,
        )
        self.assertEqual(event, "TARGET_LEVEL_REACHED")
        self.assertEqual(updated["monitor_status"], "TARGET_TOUCHED")
        self.assertEqual(updated["status"], "EXPIRED")

    def test_untimestamped_price_after_monitoring_expiry_cannot_claim_target(self):
        signal = build_signal_record(candidate(), NOW, 30)
        end = datetime.fromisoformat(signal["monitoring_expires_at"])
        signal_expiry = datetime.fromisoformat(signal["expires_at"])
        expired, event = advance_signal(signal, signal_expiry)
        self.assertEqual(event, "SIGNAL_EXPIRED")
        self.assertEqual(expired["monitor_status"], "ACTIVE")

        updated, event = advance_signal(
            expired,
            end + timedelta(minutes=20),
            latest_price=184.0,
        )
        self.assertIsNone(event)
        self.assertEqual(updated["monitor_status"], "ENDED")
        self.assertEqual(updated["status"], "EXPIRED")

    def test_stop_level_invalidates_without_claiming_position_closed(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(signal, NOW + timedelta(minutes=5), 178.0)
        self.assertEqual(updated["status"], "INVALIDATED")
        self.assertEqual(event, "SIGNAL_INVALIDATED_STOP_LEVEL")
        self.assertEqual(updated["position_status"], "UNKNOWN")

    def test_target_level_event_does_not_infer_whether_user_entered(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(signal, NOW + timedelta(minutes=5), 184.0)
        self.assertEqual(updated["status"], "TARGET_REACHED")
        self.assertEqual(event, "TARGET_LEVEL_REACHED")
        self.assertEqual(updated["position_status"], "UNKNOWN")

    def test_invalid_conditions_invalidate_pending_signal(self):
        signal = build_signal_record(candidate(), NOW, 30)
        updated, event = advance_signal(
            signal, NOW + timedelta(minutes=5), conditions_valid=False
        )
        self.assertEqual(updated["status"], "INVALIDATED")
        self.assertEqual(event, "SIGNAL_INVALIDATED")

    def test_store_is_atomic_persistent_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state" / "signals.json"
            store = SignalStateStore(path)
            signal = build_signal_record(candidate(), NOW, 30)

            self.assertTrue(store.upsert(signal))
            self.assertFalse(store.upsert(signal))

            reloaded = SignalStateStore(path).load()
            self.assertEqual(
                reloaded["signals"][signal["signal_id"]]["status"], "PENDING"
            )
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8"))["schema_version"], 1
            )

    def test_store_update_requires_existing_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SignalStateStore(Path(directory) / "signals.json")
            signal = build_signal_record(candidate(), NOW, 30)
            with self.assertRaises(KeyError):
                store.update(signal)

    def test_upstash_store_persists_and_deduplicates(self):
        remote = {}

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote.get("state")})

        fake_post = fake_upstash_eval(remote)

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post", side_effect=fake_post
        ):
            store = UpstashSignalStateStore(
                "https://example.upstash.io", "test-token"
            )
            signal = build_signal_record(candidate(), NOW, 30)
            self.assertTrue(store.upsert(signal))
            self.assertFalse(store.upsert(signal))
            loaded = store.load()
            self.assertEqual(
                loaded["signals"][signal["signal_id"]]["status"], "PENDING"
            )


    def test_upstash_prune_removes_old_terminal_but_keeps_pending(self):
        remote = {
            "state": json.dumps({
                "schema_version": 1,
                "signals": {
                    "old": {
                        "signal_id": "old",
                        "status": "EXPIRED",
                        "generated_at": "2026-01-01T00:00:00Z",
                        "last_checked_at": "2026-01-02T00:00:00Z",
                    },
                    "recent": {
                        "signal_id": "recent",
                        "status": "INVALIDATED",
                        "generated_at": "2026-11-20T00:00:00Z",
                        "last_checked_at": "2026-11-20T00:00:00Z",
                    },
                    "pending_notification": {
                        "signal_id": "pending_notification",
                        "status": "EXPIRED",
                        "generated_at": "2026-01-01T00:00:00Z",
                        "last_checked_at": "2026-01-02T00:00:00Z",
                        "pending_notification_event": "SIGNAL_EXPIRED",
                    },
                    "pending_notification_queue": {
                        "signal_id": "pending_notification_queue",
                        "status": "EXPIRED",
                        "generated_at": "2026-01-01T00:00:00Z",
                        "last_checked_at": "2026-01-02T00:00:00Z",
                        "pending_notification_event": "SIGNAL_INVALIDATED",
                        "pending_notification_events": [
                            "SIGNAL_INVALIDATED",
                            "SIGNAL_INVALIDATED_STOP_LEVEL",
                        ],
                    },
                    "pending": {
                        "signal_id": "pending",
                        "status": "PENDING",
                        "generated_at": "2026-01-01T00:00:00Z",
                    },
                    "open_trade": {
                        "signal_id": "open_trade",
                        "status": "EXPIRED",
                        "generated_at": "2026-01-01T00:00:00Z",
                        "last_checked_at": "2026-01-02T00:00:00Z",
                    },
                    "waiting_trade": {
                        "signal_id": "waiting_trade",
                        "status": "INVALIDATED",
                        "generated_at": "2026-01-01T00:00:00Z",
                        "last_checked_at": "2026-01-02T00:00:00Z",
                    },
                },
                "paper_forward": {
                    "execution_mode": "PAPER_ONLY",
                    "trades": {
                        "open_trade": {"status": "OPEN"},
                    },
                },
                "paper_forward_verified": {
                    "execution_mode": "PAPER_ONLY",
                    "trades": {
                        "waiting_trade": {"status": "WAITING"},
                    },
                },
            })
        }

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote["state"]})

        fake_post = fake_upstash_eval(remote)

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post", side_effect=fake_post
        ):
            store = UpstashSignalStateStore(
                "https://example.upstash.io", "test-token"
            )
            removed = store.prune(now=NOW, retention_days=90)
            loaded = store.load()

        self.assertEqual(removed, 1)
        self.assertNotIn("old", loaded["signals"])
        self.assertIn("recent", loaded["signals"])
        self.assertIn("pending", loaded["signals"])
        self.assertIn("pending_notification", loaded["signals"])
        self.assertIn("pending_notification_queue", loaded["signals"])
        self.assertIn("open_trade", loaded["signals"])
        self.assertIn("waiting_trade", loaded["signals"])


    def test_upstash_prune_preserves_signals_with_active_isolated_paper_trades(self):
        old = (NOW - timedelta(days=120)).isoformat()
        remote = {
            "state": json.dumps({
                "schema_version": 1,
                "signals": {
                    "active-daily": {
                        "signal_id": "active-daily",
                        "status": "EXPIRED",
                        "generated_at": old,
                        "last_checked_at": old,
                    },
                    "active-lab": {
                        "signal_id": "active-lab",
                        "status": "INVALIDATED",
                        "generated_at": old,
                        "last_checked_at": old,
                    },
                    "unreferenced": {
                        "signal_id": "unreferenced",
                        "status": "EXPIRED",
                        "generated_at": old,
                        "last_checked_at": old,
                    },
                },
                "paper_forward_1d": {
                    "execution_mode": "PAPER_ONLY",
                    "trades": {"active-daily": {"status": "OPEN"}},
                },
                "paper_forward_15m_verified": {
                    "execution_mode": "PAPER_ONLY",
                    "trades": {"active-lab": {"status": "WAITING"}},
                },
            })
        }

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote.get("state")})

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post",
            side_effect=fake_upstash_eval(remote),
        ):
            store = UpstashSignalStateStore("https://example.upstash.io", "test-token")
            removed = store.prune(now=NOW, retention_days=90)
            loaded = store.load()

        self.assertEqual(removed, 1)
        self.assertIn("active-daily", loaded["signals"])
        self.assertIn("active-lab", loaded["signals"])
        self.assertNotIn("unreferenced", loaded["signals"])

    def test_upstash_state_write_rejects_oversized_request_before_post(self):
        def fake_get(url, **kwargs):
            return FakeResponse({"result": None})

        store = UpstashSignalStateStore(
            "https://example.upstash.io",
            "test-token",
            max_request_bytes=100,
        )
        signal = build_signal_record(candidate(), NOW, 30)
        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post"
        ) as post_mock:
            with self.assertRaisesRegex(ValueError, "request byte limit"):
                store.upsert(signal)
        post_mock.assert_not_called()

    def test_upstash_state_request_limit_rejects_invalid_values(self):
        for invalid in (True, 0, -1, 10_000_001, 1.5):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "between 1 and 10 MB"):
                    UpstashSignalStateStore(
                        "https://example.upstash.io",
                        "test-token",
                        max_request_bytes=invalid,
                    )


    def test_upstash_signal_store_rejects_unsafe_connection_settings(self):
        invalid_configs = [
            {"url": "http://example.upstash.io"},
            {"url": "https://"},
            {"token": 123},
            {"key": ""},
            {"timeout": float("nan")},
            {"timeout": float("inf")},
            {"timeout": True},
        ]
        for overrides in invalid_configs:
            with self.subTest(overrides=overrides):
                kwargs = {
                    "url": "https://example.upstash.io",
                    "token": "test-token",
                }
                kwargs.update(overrides)
                with self.assertRaises(ValueError):
                    UpstashSignalStateStore(**kwargs)

    def test_upstash_store_requires_credentials(self):
        with self.assertRaises(ValueError):
            UpstashSignalStateStore("", "")



    def test_upstash_updates_both_paper_ledgers_with_one_atomic_write(self):
        remote = {
            "state": json.dumps({
                "schema_version": 1,
                "signals": {"keep": {"signal_id": "keep", "status": "PENDING"}},
            })
        }
        writes = []

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote.get("state")})

        fake_post = fake_upstash_eval(remote, writes=writes)

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post", side_effect=fake_post
        ):
            store = UpstashSignalStateStore("https://example.upstash.io", "test-token")
            diagnostic = {
                "execution_mode": "PAPER_ONLY",
                "trades": {"a": {"status": "OPEN"}},
            }
            verified = {
                "execution_mode": "PAPER_ONLY",
                "trades": {"b": {"status": "CLOSED"}},
            }
            store.update_paper_states(diagnostic, verified)

        self.assertEqual(len(writes), 1)
        loaded = json.loads(remote["state"])
        self.assertIn("keep", loaded["signals"])
        self.assertEqual(loaded["paper_forward"]["trades"]["a"]["status"], "OPEN")
        self.assertEqual(
            loaded["paper_forward_verified"]["trades"]["b"]["status"], "CLOSED"
        )



    def test_upstash_updates_daily_ledgers_without_overwriting_intraday_or_legacy(self):
        remote = {
            "state": json.dumps({
                "schema_version": 1,
                "signals": {"keep": {"signal_id": "keep"}},
                "paper_forward": {"execution_mode": "PAPER_ONLY", "trades": {"legacy": {"status": "CLOSED"}}},
                "paper_forward_verified": {"execution_mode": "PAPER_ONLY", "trades": {}},
                "paper_forward_15m": {"execution_mode": "PAPER_ONLY", "trades": {"lab": {"status": "OPEN"}}},
                "paper_forward_15m_verified": {"execution_mode": "PAPER_ONLY", "trades": {}},
            })
        }
        writes = []

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote.get("state")})

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post",
            side_effect=fake_upstash_eval(remote, writes=writes),
        ):
            store = UpstashSignalStateStore("https://example.upstash.io", "test-token")
            daily = {"execution_mode": "PAPER_ONLY", "trades": {"daily-new": {"status": "OPEN"}}}
            daily_verified = {"execution_mode": "PAPER_ONLY", "trades": {"daily-verified": {"status": "CLOSED"}}}
            store.update_paper_states(daily, daily_verified, timeframe="1d")

        loaded = json.loads(remote["state"])
        self.assertEqual(len(writes), 1)
        self.assertEqual(loaded["paper_forward_1d"], daily)
        self.assertEqual(loaded["paper_forward_1d_verified"], daily_verified)
        self.assertEqual(loaded["paper_forward_15m"]["trades"]["lab"]["status"], "OPEN")
        self.assertIn("legacy", loaded["paper_forward"]["trades"])
        self.assertIn("keep", loaded["signals"])

    def test_upstash_updates_intraday_ledgers_without_overwriting_daily(self):
        remote = {
            "state": json.dumps({
                "schema_version": 1,
                "signals": {},
                "paper_forward_1d": {"execution_mode": "PAPER_ONLY", "trades": {"daily": {"status": "OPEN"}}},
                "paper_forward_1d_verified": {"execution_mode": "PAPER_ONLY", "trades": {}},
            })
        }

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote.get("state")})

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post",
            side_effect=fake_upstash_eval(remote),
        ):
            store = UpstashSignalStateStore("https://example.upstash.io", "test-token")
            lab = {"execution_mode": "PAPER_ONLY", "trades": {"lab-new": {"status": "WAITING"}}}
            lab_verified = {"execution_mode": "PAPER_ONLY", "trades": {}}
            store.update_paper_states(lab, lab_verified, timeframe="15m")

        loaded = json.loads(remote["state"])
        self.assertEqual(loaded["paper_forward_15m"], lab)
        self.assertEqual(loaded["paper_forward_15m_verified"], lab_verified)
        self.assertEqual(loaded["paper_forward_1d"]["trades"]["daily"]["status"], "OPEN")

    def test_upstash_rejects_unsupported_paper_timeframe_before_write(self):
        remote = {
            "state": json.dumps({"schema_version": 1, "signals": {}})
        }

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote.get("state")})

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post"
        ) as post:
            store = UpstashSignalStateStore("https://example.upstash.io", "test-token")
            ledger = {"execution_mode": "PAPER_ONLY", "trades": {}}
            with self.assertRaisesRegex(ValueError, "timeframe"):
                store.update_paper_states(ledger, ledger, timeframe="5m")

        post.assert_not_called()

    def test_upstash_cas_retries_and_preserves_a_concurrent_writer(self):
        remote = {}
        race = {"injected": False}

        def inject_concurrent_update():
            if race["injected"]:
                return
            payload = {
                "schema_version": 1,
                "signals": {},
                "external_writer_marker": "preserved",
            }
            remote["state"] = json.dumps(payload, sort_keys=True)
            race["injected"] = True

        fake_post = fake_upstash_eval(
            remote, before_compare=inject_concurrent_update
        )

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote.get("state")})

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post", side_effect=fake_post
        ):
            store = UpstashSignalStateStore(
                "https://example.upstash.io", "test-token"
            )
            signal = build_signal_record(candidate(), NOW, 30)
            self.assertTrue(store.upsert(signal))
            loaded = store.load()

        self.assertTrue(race["injected"])
        self.assertEqual(loaded["external_writer_marker"], "preserved")
        self.assertIn(signal["signal_id"], loaded["signals"])



    def test_upstash_cas_fails_closed_after_bounded_conflicts(self):
        remote = {
            "state": json.dumps({"schema_version": 1, "signals": {}})
        }

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote["state"]})

        def always_conflict(url, data=None, **kwargs):
            return FakeResponse({"result": 0})

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post", side_effect=always_conflict
        ) as post_mock:
            store = UpstashSignalStateStore(
                "https://example.upstash.io", "test-token"
            )
            signal = build_signal_record(candidate(), NOW, 30)
            with self.assertRaisesRegex(RuntimeError, "changed repeatedly"):
                store.upsert(signal)

        self.assertEqual(post_mock.call_count, 5)
        self.assertNotIn(signal["signal_id"], json.loads(remote["state"])["signals"])

    def test_upstash_single_paper_ledger_cas_preserves_other_ledger(self):
        remote = {
            "state": json.dumps({
                "schema_version": 1,
                "signals": {},
                "paper_forward_verified": {
                    "execution_mode": "PAPER_ONLY",
                    "trades": {"keep": {"status": "OPEN"}},
                },
            })
        }

        def fake_get(url, **kwargs):
            return FakeResponse({"result": remote["state"]})

        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post",
            side_effect=fake_upstash_eval(remote),
        ):
            store = UpstashSignalStateStore(
                "https://example.upstash.io", "test-token"
            )
            store.update_paper_state({
                "execution_mode": "PAPER_ONLY",
                "trades": {"new": {"status": "CLOSED"}},
            })

        loaded = json.loads(remote["state"])
        self.assertEqual(
            loaded["paper_forward_verified"]["trades"]["keep"]["status"], "OPEN"
        )
        self.assertEqual(
            loaded["paper_forward"]["trades"]["new"]["status"], "CLOSED"
        )

    def test_upstash_atomic_paper_update_rejects_live_ledger(self):
        store = UpstashSignalStateStore("https://example.upstash.io", "test-token")
        with self.assertRaisesRegex(ValueError, "PAPER_ONLY"):
            store.update_paper_states(
                {"execution_mode": "LIVE"},
                {"execution_mode": "PAPER_ONLY"},
            )


if __name__ == "__main__":
    unittest.main()
