import hashlib
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from pathlib import Path

from config import ASSETS

from etoro_quote_tape import (
    DEFAULT_TAPE_KEY,
    UpstashEtoroQuoteTapeStore,
    collect_forward_quote_snapshot,
    load_enabled_instruments,
    summarize_quote_capture_assets,
)
from etoro_read_only import EtoroResponse

NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)


def fixture_inputs():
    assets = {
        "AAPL": {"enabled": True, "type": "STOCK", "market_calendar": "XNYS"},
        "BTC": {"enabled": True, "type": "CRYPTO", "market_calendar": "24/7"},
        "CSPX": {"enabled": False, "type": "ETF", "market_calendar": "XLON"},
    }
    registry = {"assets": {
        "AAPL": {"instrument": {
            "confirmed": True, "etoro_instrument_id": 1001,
            "etoro_symbol": "AAPL", "type": "STOCK", "calendar": "XNYS",
        }},
        "BTC": {"instrument": {
            "confirmed": True, "etoro_instrument_id": 100000,
            "etoro_symbol": "BTC", "type": "CRYPTO", "calendar": "24/7",
        }},
        "CSPX": {"instrument": {
            "confirmed": True, "etoro_instrument_id": 3434,
            "etoro_symbol": "CSPX.L", "type": "ETF", "calendar": "XLON",
        }},
    }}
    return assets, registry


def stored_snapshot():
    snapshot = {
        "mode": "FORWARD_READ_ONLY_QUOTE_TAPE",
        "captured_at": NOW.isoformat(),
        "account_data_accessed": False,
        "orders_submitted": False,
        "historical_replay": False,
    }
    canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    snapshot["snapshot_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return snapshot


class FakeRatesClient:
    def __init__(self, response):
        self.response = response
        self.requested_ids = None

    def get_rates(self, ids):
        self.requested_ids = list(ids)
        return self.response


class QuoteTapeTests(unittest.TestCase):
    def _rate(self, instrument_id, bid="99", ask="101", date=None):
        return {
            "instrumentID": instrument_id,
            "bid": bid,
            "ask": ask,
            "date": date or NOW.isoformat(),
        }

    def test_repository_enabled_universe_matches_confirmed_eToro_registry(self):
        registry_path = Path(__file__).resolve().parents[1] / "asset_economic_registry.json"
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        instruments = load_enabled_instruments(ASSETS, registry)
        enabled = {
            symbol for symbol, config in ASSETS.items()
            if config.get("enabled") is True
        }
        self.assertEqual(set(instruments), enabled)
        self.assertNotIn("CSPX", instruments)
        self.assertNotIn("CNDX", instruments)

    def test_only_enabled_assets_with_confirmed_exact_mappings_are_selected(self):
        assets, registry = fixture_inputs()
        instruments = load_enabled_instruments(assets, registry)
        self.assertEqual(set(instruments), {"AAPL", "BTC"})
        self.assertEqual({item["instrument_id"] for item in instruments.values()}, {1001, 100000})

    def test_missing_mapping_for_enabled_asset_fails_closed(self):
        assets, registry = fixture_inputs()
        del registry["assets"]["AAPL"]
        with self.assertRaisesRegex(ValueError, "AAPL"):
            load_enabled_instruments(assets, registry)

    def test_duplicate_instrument_ids_fail_closed(self):
        assets, registry = fixture_inputs()
        registry["assets"]["BTC"]["instrument"]["etoro_instrument_id"] = 1001
        with self.assertRaisesRegex(ValueError, "duplicate"):
            load_enabled_instruments(assets, registry)

    def test_type_or_calendar_mismatch_fails_closed(self):
        assets, registry = fixture_inputs()
        registry["assets"]["AAPL"]["instrument"]["type"] = "ETF"
        with self.assertRaisesRegex(ValueError, "type"):
            load_enabled_instruments(assets, registry)
        assets, registry = fixture_inputs()
        registry["assets"]["AAPL"]["instrument"]["calendar"] = "24/7"
        with self.assertRaisesRegex(ValueError, "calendars"):
            load_enabled_instruments(assets, registry)

    def test_fresh_quotes_record_bid_ask_and_spread_without_claiming_fills(self):
        assets, registry = fixture_inputs()
        client = FakeRatesClient(EtoroResponse({
            "rates": [self._rate(1001), self._rate(100000, bid="199", ask="201")],
        }, 200, {}))
        snapshot = collect_forward_quote_snapshot(client, assets=assets, registry=registry, now_utc=NOW)
        self.assertEqual(client.requested_ids, [1001, 100000])
        self.assertEqual(snapshot["mode"], "FORWARD_READ_ONLY_QUOTE_TAPE")
        self.assertFalse(snapshot["account_data_accessed"])
        self.assertFalse(snapshot["orders_submitted"])
        self.assertFalse(snapshot["historical_replay"])
        self.assertEqual(snapshot["assets"]["AAPL"]["status"], "FRESH_REALTIME")
        self.assertEqual(snapshot["assets"]["AAPL"]["bid"], "99")
        self.assertEqual(snapshot["assets"]["AAPL"]["ask"], "101")
        self.assertEqual(snapshot["assets"]["AAPL"]["spread_bps"], "200.00")
        self.assertTrue(snapshot["assets"]["AAPL"]["actionable_quote"])
        self.assertEqual(snapshot["summary"]["fresh_realtime_quotes"], 2)
        self.assertTrue(snapshot["summary"]["coverage_complete"])
        self.assertNotIn("CSPX", snapshot["assets"])

    def test_partial_http_response_keeps_valid_quotes_and_marks_missing_asset(self):
        assets, registry = fixture_inputs()
        client = FakeRatesClient(EtoroResponse({"rates": [self._rate(1001)]}, 206, {}))
        snapshot = collect_forward_quote_snapshot(client, assets=assets, registry=registry, now_utc=NOW)
        self.assertEqual(snapshot["source_http_status"], 206)
        self.assertEqual(snapshot["assets"]["AAPL"]["status"], "FRESH_REALTIME")
        self.assertEqual(snapshot["assets"]["BTC"]["status"], "MISSING_QUOTE")
        self.assertFalse(snapshot["summary"]["coverage_complete"])

    def test_last_session_quote_is_never_actionable(self):
        assets, registry = fixture_inputs()
        last_close = datetime(2026, 12, 9, 21, 0, tzinfo=timezone.utc)
        closed_now = datetime(2026, 12, 9, 23, 0, tzinfo=timezone.utc)
        client = FakeRatesClient(EtoroResponse({
            "rates": [self._rate(1001, date=last_close.isoformat())],
        }, 200, {}))
        snapshot = collect_forward_quote_snapshot(client, assets=assets, registry=registry, now_utc=closed_now)
        quote = snapshot["assets"]["AAPL"]
        self.assertEqual(quote["status"], "LAST_SESSION_NOT_EXECUTABLE")
        self.assertFalse(quote["actionable_quote"])
        self.assertIsNone(quote["bid"])
        self.assertEqual(snapshot["summary"]["last_session_quotes_not_executable"], 1)

    def test_duplicate_and_unexpected_instrument_quotes_are_rejected(self):
        assets, registry = fixture_inputs()
        duplicate = self._rate(1001)
        client = FakeRatesClient(EtoroResponse({"rates": [duplicate, duplicate]}, 200, {}))
        with self.assertRaisesRegex(Exception, "Duplicate"):
            collect_forward_quote_snapshot(client, assets=assets, registry=registry, now_utc=NOW)
        client = FakeRatesClient(EtoroResponse({"rates": [self._rate(999999)]}, 200, {}))
        with self.assertRaisesRegex(Exception, "Unexpected"):
            collect_forward_quote_snapshot(client, assets=assets, registry=registry, now_utc=NOW)

    def test_stale_crypto_quote_is_rejected_not_used(self):
        assets, registry = fixture_inputs()
        old = datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc)
        client = FakeRatesClient(EtoroResponse({"rates": [self._rate(100000, date=old.isoformat())]}, 200, {}))
        snapshot = collect_forward_quote_snapshot(client, assets=assets, registry=registry, now_utc=NOW)
        self.assertEqual(snapshot["assets"]["BTC"]["status"], "QUOTE_REJECTED")
        self.assertEqual(snapshot["assets"]["BTC"]["rejection_reason"], "STALE")
        self.assertIsNone(snapshot["assets"]["BTC"]["error"])
        self.assertFalse(snapshot["assets"]["BTC"]["actionable_quote"])

    def test_off_session_quote_with_wrong_session_has_a_safe_reason(self):
        assets, registry = fixture_inputs()
        closed = datetime(2026, 12, 9, 23, 0, tzinfo=timezone.utc)
        client = FakeRatesClient(EtoroResponse({
            "rates": [self._rate(1001, date="2026-12-08T21:00:00Z")],
        }, 200, {}))
        snapshot = collect_forward_quote_snapshot(client, assets=assets, registry=registry, now_utc=closed)
        diagnostic = summarize_quote_capture_assets(snapshot)["AAPL"]
        self.assertEqual(diagnostic["status"], "QUOTE_REJECTED")
        self.assertEqual(diagnostic["rejection_reason"], "OUTSIDE_LAST_SESSION")
        self.assertIsNone(diagnostic["spread_bps"])
        self.assertNotIn("error", diagnostic)

    def test_capture_time_is_measured_after_rates_response(self):
        assets, registry = fixture_inputs()
        quote_time = NOW + timedelta(seconds=8)
        client = FakeRatesClient(EtoroResponse({
            "rates": [self._rate(1001, date=quote_time.isoformat())],
        }, 200, {}))

        class ReceiptClock(datetime):
            @classmethod
            def now(cls, tz=None):
                instant = NOW + timedelta(seconds=9) if client.requested_ids else NOW
                return cls.fromtimestamp(instant.timestamp(), tz)

        with patch("etoro_quote_tape.datetime", ReceiptClock):
            snapshot = collect_forward_quote_snapshot(client, assets=assets, registry=registry)

        self.assertEqual(snapshot["captured_at"], (NOW + timedelta(seconds=9)).isoformat())
        self.assertEqual(snapshot["assets"]["AAPL"]["status"], "FRESH_REALTIME")
        self.assertEqual(snapshot["assets"]["AAPL"]["quote_age_seconds"], 1.0)

    def test_upstash_store_uses_a_separate_bounded_append_only_key(self):
        session = Mock()
        response = Mock()
        response.json.return_value = {"result": [1, 42]}
        session.post.return_value = response
        store = UpstashEtoroQuoteTapeStore("https://example.upstash.io", "secret", session=session)
        snapshot = stored_snapshot()
        result = store.append(snapshot)
        self.assertTrue(result["inserted"])
        self.assertEqual(result["retained_records"], 42)
        command = json.loads(session.post.call_args.kwargs["data"])
        self.assertEqual(command[0], "EVAL")
        self.assertEqual(command[3], DEFAULT_TAPE_KEY)
        self.assertNotIn("tradingbot:signals:v1", command)
        self.assertIn("ZADD", command[1])
        self.assertIn("ZREMRANGEBYRANK", command[1])

    def test_upstash_store_reads_a_timestamp_window_from_the_dedicated_tape(self):
        session = Mock()
        stored = stored_snapshot()
        response = Mock()
        response.json.return_value = {"result": [json.dumps(stored)]}
        session.post.return_value = response
        store = UpstashEtoroQuoteTapeStore(
            "https://example.upstash.io", "secret", session=session
        )
        result = store.read_window(
            datetime(2026, 12, 9, 19, 0, tzinfo=timezone.utc),
            datetime(2026, 12, 9, 21, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(result, [stored])
        command = json.loads(session.post.call_args.kwargs["data"])
        self.assertEqual(command[0], "ZRANGEBYSCORE")
        self.assertEqual(command[1], DEFAULT_TAPE_KEY)

    def test_upstash_store_refuses_non_quote_or_personal_account_data(self):
        store = UpstashEtoroQuoteTapeStore("https://example.upstash.io", "secret", session=Mock())
        with self.assertRaisesRegex(ValueError, "forward-only"):
            store.append({"mode": "PAPER_LEDGER"})
        with self.assertRaisesRegex(ValueError, "safety boundary"):
            store.append({
                "mode": "FORWARD_READ_ONLY_QUOTE_TAPE", "captured_at": NOW.isoformat(),
                "account_data_accessed": True, "orders_submitted": False,
            })


if __name__ == "__main__":
    unittest.main()
