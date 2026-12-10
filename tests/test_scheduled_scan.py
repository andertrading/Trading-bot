import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import scheduled_scan
from paper_forward import new_paper_state


class MemoryStore:
    instance = None

    def __init__(self, url, token):
        self.state = {"schema_version": 1, "signals": {}}
        MemoryStore.instance = self

    def load(self):
        return copy.deepcopy(self.state)

    def upsert(self, signal):
        signal_id = signal["signal_id"]
        if signal_id in self.state["signals"]:
            return False
        self.state["signals"][signal_id] = copy.deepcopy(signal)
        return True

    def update(self, signal):
        self.state["signals"][signal["signal_id"]] = copy.deepcopy(signal)

    def update_paper_state(self, paper_state, *, ledger_key="paper_forward"):
        self.state[ledger_key] = copy.deepcopy(paper_state)

    def update_paper_states(self, paper_state, verified_paper_state, *, timeframe=None):
        suffix = "1d" if timeframe == "1d" else "15m" if timeframe == "15m" else None
        paper_key = f"paper_forward_{suffix}" if suffix else "paper_forward"
        verified_key = f"{paper_key}_verified" if suffix else "paper_forward_verified"
        self.state[paper_key] = copy.deepcopy(paper_state)
        self.state[verified_key] = copy.deepcopy(verified_paper_state)

    def prune(self, **kwargs):
        return 0


def make_approved_daily_candidate(now):
    candidate = make_candidate(now)
    candidate.update({
        "timeframe": "1d",
        "direction": "LONG",
        "validation_status": "APPROVED",
        "tradable": True,
        "validated": True,
        "economic_eligibility": {"status": "ELIGIBLE", "blockers": []},
    })
    return candidate


def make_candidate(now):
    return {
        "action": "BUY CANDIDATE",
        "asset": "BTC",
        "timeframe": "15m",
        "validation_status": "BLOCKED",
        "entry_reference": 100.0,
        "stop": 99.0,
        "target": 102.0,
        "risk_reward": 2.0,
        "score": 85,
        "reasons": ["Trend and momentum aligned"],
        "validation_reasons": ["Execution validation pending"],
        "provisional_risk_pct": 0.0025,
        "data_timestamp": (now - timedelta(minutes=15)).isoformat(),
        "data_age_minutes": 3.0,
        "data_valid": True,
        "last_open": 99.5,
        "last_price": 100.0,
        "last_high": 100.5,
        "last_low": 99.5,
    }


class ScheduledScanTests(unittest.TestCase):
    def setUp(self):
        MemoryStore.instance = None
        self.now = datetime.now(timezone.utc)
        self.scan = {
            "timeframes": ["15m"],
            "analyses_completed": 1,
            "technical_candidates_found": 1,
            "candidates_blocked": 1,
            "validated_candidates": 0,
            "no_trade_count": 0,
            "results": [make_candidate(self.now)],
        }

    def test_empty_legacy_bar_history_still_detects_missing_intermediate_bars(self):
        cursor = self.now - timedelta(minutes=45)
        signal = {
            "signal_id": "empty-history-gap",
            "asset": "BTC",
            "timeframe": "15m",
            "data_timestamp": cursor.isoformat(),
            "generated_at": cursor.isoformat(),
        }
        paper = new_paper_state()
        current = {
            "data_valid": True,
            "data_timestamp": (cursor + timedelta(minutes=30)).isoformat(),
            "paper_bars": [],
        }

        self.assertTrue(
            scheduled_scan._paper_replay_has_history_gap(
                signal, current, (paper, copy.deepcopy(paper)), "15m"
            )
        )

        current["data_timestamp"] = (cursor + timedelta(minutes=15)).isoformat()
        self.assertFalse(
            scheduled_scan._paper_replay_has_history_gap(
                signal, current, (paper, copy.deepcopy(paper)), "15m"
            )
        )


    def test_internal_gap_in_returned_bars_holds_paper_and_lifecycle_replay(self):
        cursor = self.now - timedelta(minutes=45)
        signal = {
            "signal_id": "internal-history-gap",
            "asset": "BTC",
            "timeframe": "15m",
            "data_timestamp": cursor.isoformat(),
            "generated_at": cursor.isoformat(),
            "last_market_data_timestamp": cursor.isoformat(),
        }
        paper = new_paper_state()
        verified = new_paper_state()
        current = {
            "data_valid": True,
            "data_timestamp": (cursor + timedelta(minutes=45)).isoformat(),
            "paper_bars": [
                {
                    "timestamp": (cursor + timedelta(minutes=15)).isoformat(),
                    "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
                },
                {
                    "timestamp": (cursor + timedelta(minutes=45)).isoformat(),
                    "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
                },
            ],
        }

        self.assertTrue(
            scheduled_scan._paper_replay_has_history_gap(
                signal, current, (paper, verified), "15m"
            )
        )
        self.assertTrue(
            scheduled_scan._lifecycle_replay_has_history_gap(
                signal, current, "15m"
            )
        )

        current["paper_bars"].insert(1, {
            "timestamp": (cursor + timedelta(minutes=30)).isoformat(),
            "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
        })
        self.assertFalse(
            scheduled_scan._paper_replay_has_history_gap(
                signal, current, (paper, verified), "15m"
            )
        )
        self.assertFalse(
            scheduled_scan._lifecycle_replay_has_history_gap(
                signal, current, "15m"
            )
        )


    def test_truncated_tail_of_returned_bars_holds_replay(self):
        cursor = self.now - timedelta(minutes=60)
        signal = {
            "signal_id": "truncated-tail",
            "asset": "BTC",
            "timeframe": "15m",
            "data_timestamp": cursor.isoformat(),
            "generated_at": cursor.isoformat(),
            "last_market_data_timestamp": cursor.isoformat(),
        }
        paper = new_paper_state()
        verified = new_paper_state()
        current = {
            "data_timestamp": (cursor + timedelta(minutes=45)).isoformat(),
            "paper_bars": [
                {
                    "timestamp": (cursor + timedelta(minutes=15)).isoformat(),
                    "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
                },
                {
                    "timestamp": (cursor + timedelta(minutes=30)).isoformat(),
                    "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
                },
            ],
        }

        self.assertTrue(
            scheduled_scan._paper_replay_has_history_gap(
                signal, current, (paper, verified), "15m"
            )
        )
        self.assertTrue(
            scheduled_scan._lifecycle_replay_has_history_gap(
                signal, current, "15m"
            )
        )

        current["data_timestamp"] = (cursor + timedelta(minutes=30)).isoformat()
        self.assertFalse(
            scheduled_scan._paper_replay_has_history_gap(
                signal, current, (paper, verified), "15m"
            )
        )
        self.assertFalse(
            scheduled_scan._lifecycle_replay_has_history_gap(
                signal, current, "15m"
            )
        )


    def test_paper_bar_payload_keeps_all_available_history_for_restart_replay(self):
        index = scheduled_scan.Bot.pd.date_range(
            "2026-01-01T00:00:00Z", periods=125, freq="15min"
        )
        dataframe = scheduled_scan.Bot.pd.DataFrame(
            {
                "Open": [100.0] * len(index),
                "High": [101.0] * len(index),
                "Low": [99.0] * len(index),
                "Close": [100.5] * len(index),
            },
            index=index,
        )
        dataframe.attrs["data_provider"] = "test-provider"

        bars = scheduled_scan.Bot._build_paper_bars(dataframe)

        self.assertEqual(len(bars), 125)
        self.assertEqual(bars[0]["timestamp"], index[0].isoformat())
        self.assertEqual(bars[-1]["timestamp"], index[-1].isoformat())
        self.assertEqual(bars[0]["data_provider"], "test-provider")


    def test_intraday_scan_does_not_read_or_overwrite_daily_paper_ledger(self):
        store = MemoryStore("url", "token")
        daily_paper = new_paper_state()
        daily_verified = new_paper_state()
        store.state["paper_forward_1d"] = copy.deepcopy(daily_paper)
        store.state["paper_forward_1d_verified"] = copy.deepcopy(daily_verified)
        captured = {}

        def scan_with_ledger(**kwargs):
            captured["paper_portfolio_state"] = copy.deepcopy(
                kwargs["paper_portfolio_state"]
            )
            captured["paper_assets"] = list(kwargs["paper_assets"])
            return self.scan

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", side_effect=scan_with_ledger
        ):
            scheduled_scan.run_scheduled_scan("15m")

        self.assertEqual(captured["paper_portfolio_state"], new_paper_state())
        self.assertEqual(captured["paper_assets"], [])
        self.assertEqual(store.state["paper_forward_1d"], daily_paper)
        self.assertEqual(store.state["paper_forward_1d_verified"], daily_verified)
        self.assertIn("paper_forward_15m", store.state)
        self.assertIn("paper_forward_15m_verified", store.state)

    def test_summary_distinguishes_valid_data_from_unavailable_data(self):
        results = [
            {"asset": "TTWO", "timeframe": "1d", "action": "NO TRADE", "data_valid": False},
            {"asset": "BTC", "timeframe": "1d", "action": "NO TRADE", "data_valid": True},
            {"asset": "AAPL", "timeframe": "1d", "action": "NO TRADE", "market_closed": True},
            {"asset": "MSFT", "timeframe": "1d", "action": "NO TRADE",
             "market_closed": True, "data_valid": True},
        ]
        scan = {**self.scan, "analyses_completed": len(results), "results": results}
        with patch.object(scheduled_scan, "UpstashSignalStateStore", MemoryStore), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ):
            summary = scheduled_scan.run_scheduled_scan("1d")

        self.assertEqual(summary["analyses_completed"], 4)
        self.assertEqual(summary["data_valid_count"], 2)
        self.assertEqual(summary["data_valid_assets"], ["BTC", "MSFT"])
        self.assertEqual(summary["data_invalid_assets"], ["TTWO"])
        self.assertEqual(summary["market_closed_without_data_assets"], ["AAPL"])

    def test_daily_scan_does_not_read_or_overwrite_intraday_paper_ledger(self):
        store = MemoryStore("url", "token")
        intraday_paper = new_paper_state()
        intraday_verified = new_paper_state()
        store.state["paper_forward_15m"] = copy.deepcopy(intraday_paper)
        store.state["paper_forward_15m_verified"] = copy.deepcopy(intraday_verified)
        daily_scan = copy.deepcopy(self.scan)
        daily_scan["timeframes"] = ["1d"]
        daily_scan["results"][0]["timeframe"] = "1d"
        captured = {}

        def scan_with_ledger(**kwargs):
            captured["paper_portfolio_state"] = copy.deepcopy(
                kwargs["paper_portfolio_state"]
            )
            return daily_scan

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", side_effect=scan_with_ledger
        ):
            scheduled_scan.run_scheduled_scan("1d")

        self.assertEqual(captured["paper_portfolio_state"], new_paper_state())
        self.assertEqual(store.state["paper_forward_15m"], intraday_paper)
        self.assertEqual(store.state["paper_forward_15m_verified"], intraday_verified)
        self.assertIn("paper_forward_1d", store.state)
        self.assertIn("paper_forward_1d_verified", store.state)

    def test_legacy_shared_paper_history_blocks_automatic_timeframe_split(self):
        store = MemoryStore("url", "token")
        legacy = new_paper_state()
        legacy["trades"]["legacy-shared-trade"] = {
            "signal_id": "legacy-shared-trade",
            "asset": "BTC",
            "timeframe": "15m",
            "status": "OPEN",
        }
        store.state["paper_forward"] = copy.deepcopy(legacy)
        store.state["paper_forward_verified"] = copy.deepcopy(legacy)

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=self.scan
        ) as run_scan:
            with self.assertRaisesRegex(
                RuntimeError, "LEGACY_SHARED_PAPER_MIGRATION_REQUIRED"
            ):
                scheduled_scan.run_scheduled_scan("1d")

        run_scan.assert_not_called()
        self.assertEqual(store.state["paper_forward"], legacy)
        self.assertEqual(store.state["paper_forward_verified"], legacy)
        self.assertNotIn("paper_forward_1d", store.state)
        self.assertNotIn("paper_forward_15m", store.state)

    def test_intraday_lab_never_emits_operational_alerts_even_when_daily_alerts_enabled(self):
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", MemoryStore
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=self.scan
        ), patch.object(
            scheduled_scan, "SIGNAL_ALERTS_ENABLED", True
        ), patch.object(
            scheduled_scan, "STRATEGY_VALIDATED", True
        ), patch.object(
            scheduled_scan.Bot, "send_telegram_message"
        ) as send_message:
            result = scheduled_scan.run_scheduled_scan("15m")

        self.assertEqual(result["signals_created"], 1)
        self.assertFalse(result["alerts_enabled"])
        self.assertEqual(result["alerts_sent"], 0)
        send_message.assert_not_called()

    def test_legacy_shared_paper_nondefault_peak_equity_blocks_split(self):
        store = MemoryStore("url", "token")
        legacy = new_paper_state()
        legacy["peak_equity_usd"] = 1010.0
        store.state["paper_forward"] = copy.deepcopy(legacy)

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=self.scan
        ) as run_scan:
            with self.assertRaisesRegex(
                RuntimeError, "LEGACY_SHARED_PAPER_MIGRATION_REQUIRED"
            ):
                scheduled_scan.run_scheduled_scan("1d")

        run_scan.assert_not_called()
        self.assertEqual(store.state["paper_forward"], legacy)
        self.assertNotIn("paper_forward_1d", store.state)

    def test_new_candidate_is_persisted_without_sending_when_alerts_disabled(self):
        with patch.object(scheduled_scan, "UpstashSignalStateStore", MemoryStore), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=self.scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False), patch.object(
            scheduled_scan.Bot, "send_telegram_message"
        ) as send_message:
            result = scheduled_scan.run_scheduled_scan("15m")

        self.assertEqual(result["signals_created"], 1)
        self.assertEqual(result["alerts_sent"], 0)
        self.assertFalse(result["alerts_enabled"])
        self.assertEqual(len(MemoryStore.instance.state["signals"]), 1)
        self.assertIn("paper_forward_15m", MemoryStore.instance.state)
        self.assertNotIn("paper_forward_1d", MemoryStore.instance.state)
        signal = next(iter(MemoryStore.instance.state["signals"].values()))
        self.assertEqual(signal["status"], "PENDING")
        self.assertFalse(signal["alert_sent"])
        send_message.assert_not_called()


    def test_existing_signal_fills_on_a_later_completed_bar_and_persists_paper_ledger(self):
        store = MemoryStore("url", "token")
        old = {
            "schema_version": 1,
            "signal_id": "paper-fill-1",
            "asset": "BTC",
            "timeframe": "15m",
            "status": "PENDING",
            "monitor_status": "ACTIVE",
            "generated_at": (self.now - timedelta(minutes=30)).isoformat(),
            "data_timestamp": (self.now - timedelta(minutes=30)).isoformat(),
            "expires_at": (self.now + timedelta(hours=1)).isoformat(),
            "direction": "LONG",
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "provisional_risk_pct": 0.0025,
            "alert_sent": False,
            "position_status": "UNKNOWN",
        }
        store.upsert(old)
        current = make_candidate(self.now)
        current["action"] = "NO TRADE"
        current["data_timestamp"] = (self.now - timedelta(minutes=15)).isoformat()
        scan = {
            "timeframes": ["15m"],
            "analyses_completed": 1,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 1,
            "results": [current],
        }
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            result = scheduled_scan.run_scheduled_scan("15m")

        paper = store.state["paper_forward_15m"]
        self.assertEqual(paper["execution_mode"], "PAPER_ONLY")
        self.assertEqual(paper["trades"]["paper-fill-1"]["status"], "OPEN")
        self.assertEqual(result["paper_bars_processed"], 1)
        self.assertEqual(result["paper_forward"]["open_trades"], 1)
        self.assertFalse(result["paper_forward"]["costs_included"])
        verified = store.state["paper_forward_15m_verified"]
        self.assertEqual(verified["trades"]["paper-fill-1"]["status"], "REJECTED_COSTS_UNVERIFIED")
        self.assertEqual(result["verified_paper_bars_processed"], 1)
        self.assertFalse(result["paper_forward_verified"]["costs_included"])

    def test_paper_replay_cursor_uses_slower_ledger_after_both_advance(self):
        baseline = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
        slower = baseline + timedelta(minutes=45)
        faster = baseline + timedelta(minutes=60)
        signal = {
            "signal_id": "advanced-cursors",
            "asset": "BTC",
            "data_timestamp": baseline.isoformat(),
        }
        paper = new_paper_state()
        verified = new_paper_state()
        paper["processed_bars"]["advanced-cursors"] = slower.isoformat()
        verified["processed_bars"]["advanced-cursors"] = faster.isoformat()

        cursor = scheduled_scan._paper_replay_cursor(
            signal, (paper, verified)
        )

        self.assertEqual(cursor, slower)

    def test_paper_replay_cursor_falls_back_to_baseline_if_one_ledger_lags(self):
        baseline = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
        advanced = baseline + timedelta(minutes=45)
        signal = {
            "signal_id": "one-ledger-lags",
            "asset": "BTC",
            "data_timestamp": baseline.isoformat(),
        }
        paper = new_paper_state()
        verified = new_paper_state()
        paper["processed_bars"]["one-ledger-lags"] = advanced.isoformat()

        cursor = scheduled_scan._paper_replay_cursor(
            signal, (paper, verified)
        )

        self.assertEqual(cursor, baseline)

    def test_provider_history_gap_holds_paper_and_lifecycle_replay(self):
        store = MemoryStore("url", "token")
        cursor = self.now - timedelta(minutes=45)
        signal = {
            "schema_version": 1,
            "signal_id": "history-gap-1",
            "asset": "BTC",
            "timeframe": "15m",
            "status": "PENDING",
            "monitor_status": "ACTIVE",
            "generated_at": cursor.isoformat(),
            "data_timestamp": cursor.isoformat(),
            "last_market_data_timestamp": cursor.isoformat(),
            "expires_at": (self.now + timedelta(hours=1)).isoformat(),
            "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
            "direction": "LONG",
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "provisional_risk_pct": 0.0025,
            "alert_sent": False,
            "position_status": "UNKNOWN",
        }
        store.upsert(signal)
        paper = new_paper_state()
        verified = new_paper_state()
        paper["processed_bars"]["history-gap-1"] = cursor.isoformat()
        verified["processed_bars"]["history-gap-1"] = cursor.isoformat()
        store.state["paper_forward_15m"] = paper
        store.state["paper_forward_15m_verified"] = verified

        first_available = cursor + timedelta(minutes=30)
        latest = cursor + timedelta(minutes=45)
        bars = [
            {
                "timestamp": first_available.isoformat(),
                "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
            },
            {
                "timestamp": latest.isoformat(),
                "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
            },
        ]
        current = {
            "action": "BUY CANDIDATE",
            "asset": "BTC",
            "timeframe": "15m",
            "data_valid": True,
            "data_timestamp": latest.isoformat(),
            "last_open": 100.0,
            "last_high": 100.5,
            "last_low": 99.5,
            "last_price": 100.0,
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "score": 85,
            "reasons": ["test candidate"],
            "paper_bars": bars,
        }
        scan = {
            "timeframes": ["15m"], "analyses_completed": 1,
            "technical_candidates_found": 0, "candidates_blocked": 0,
            "validated_candidates": 0, "no_trade_count": 1,
            "results": [current],
        }

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(
            scheduled_scan, "SIGNAL_ALERTS_ENABLED", True
        ), patch.object(
            scheduled_scan, "STRATEGY_VALIDATED", True
        ), patch.object(
            scheduled_scan.Bot, "TELEGRAM_ENABLED", True
        ), patch.object(
            scheduled_scan, "_send_signal_report", return_value=True
        ) as send_report:
            result = scheduled_scan.run_scheduled_scan("15m")
            send_report.assert_not_called()

        self.assertEqual(result["paper_replay_gaps"], 1)
        self.assertEqual(result["lifecycle_replay_gaps"], 1)
        self.assertEqual(result["replay_gap_assets"], ["BTC"])
        self.assertEqual(result["signals_created"], 0)
        self.assertEqual(
            store.state["paper_forward_15m"]["processed_bars"]["history-gap-1"],
            cursor.isoformat(),
        )
        self.assertEqual(
            store.state["paper_forward_15m_verified"]["processed_bars"]["history-gap-1"],
            cursor.isoformat(),
        )
        self.assertEqual(
            store.state["signals"]["history-gap-1"]["last_market_data_timestamp"],
            cursor.isoformat(),
        )


    def test_any_asset_history_gap_holds_shared_paper_portfolio_replay(self):
        store = MemoryStore("url", "token")
        cursor = self.now - timedelta(minutes=45)
        for signal_id, asset in (("gap-btc", "BTC"), ("current-eth", "ETH")):
            store.upsert({
                "schema_version": 1,
                "signal_id": signal_id,
                "asset": asset,
                "timeframe": "15m",
                "status": "PENDING",
                "monitor_status": "ACTIVE",
                "generated_at": cursor.isoformat(),
                "data_timestamp": cursor.isoformat(),
                "last_market_data_timestamp": cursor.isoformat(),
                "expires_at": (self.now + timedelta(hours=1)).isoformat(),
                "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
                "direction": "LONG",
                "entry_reference": 100.0,
                "stop": 99.0,
                "target": 102.0,
                "provisional_risk_pct": 0.01,
                "alert_sent": False,
                "position_status": "UNKNOWN",
            })

        def make_result(asset, first_offset):
            bars = []
            for offset in (first_offset, first_offset + 15):
                timestamp = cursor + timedelta(minutes=offset)
                bars.append({
                    "timestamp": timestamp.isoformat(),
                    "open": 100.0,
                    "high": 100.5,
                    "low": 99.5,
                    "close": 100.0,
                })
            latest = bars[-1]
            return {
                "action": "BUY CANDIDATE" if asset == "ETH" else "NO TRADE",
                "asset": asset,
                "timeframe": "15m",
                "data_valid": True,
                "data_timestamp": latest["timestamp"],
                "direction": "LONG",
                "entry_reference": 100.0,
                "stop": 99.0,
                "target": 102.0,
                "last_open": 100.0,
                "last_high": 100.5,
                "last_low": 99.5,
                "last_price": 100.0,
                "paper_bars": bars,
            }

        # BTC's provider history skips the next expected candle. ETH has
        # complete history and would normally advance the shared PAPER ledger.
        scan = {
            "timeframes": ["15m"],
            "analyses_completed": 2,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 2,
            "results": [
                make_result("BTC", 30),
                make_result("ETH", 15),
            ],
        }

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            result = scheduled_scan.run_scheduled_scan("15m")

        self.assertEqual(result["paper_replay_gaps"], 1)
        self.assertEqual(result["replay_gap_assets"], ["BTC"])
        self.assertEqual(result["paper_bars_processed"], 0)
        self.assertEqual(result["verified_paper_bars_processed"], 0)
        self.assertEqual(result["signals_created"], 0)
        self.assertEqual(set(store.state["signals"]), {"gap-btc", "current-eth"})
        self.assertNotIn(
            "current-eth",
            store.state["paper_forward_15m"]["processed_bars"],
        )
        self.assertNotIn(
            "current-eth",
            store.state["paper_forward_15m_verified"]["processed_bars"],
        )
        self.assertNotIn("current-eth", store.state["paper_forward_15m"]["trades"])
        self.assertNotIn(
            "current-eth", store.state["paper_forward_15m_verified"]["trades"]
        )

    def test_invalid_active_asset_data_holds_shared_paper_portfolio_replay(self):
        store = MemoryStore("url", "token")
        cursor = self.now - timedelta(minutes=45)
        for signal_id, asset in (("invalid-btc", "BTC"), ("valid-eth", "ETH")):
            store.upsert({
                "schema_version": 1,
                "signal_id": signal_id,
                "asset": asset,
                "timeframe": "15m",
                "status": "PENDING",
                "monitor_status": "ACTIVE",
                "generated_at": cursor.isoformat(),
                "data_timestamp": cursor.isoformat(),
                "last_market_data_timestamp": cursor.isoformat(),
                "expires_at": (self.now + timedelta(hours=1)).isoformat(),
                "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
                "direction": "LONG",
                "entry_reference": 100.0,
                "stop": 99.0,
                "target": 102.0,
                "provisional_risk_pct": 0.01,
                "alert_sent": False,
                "position_status": "UNKNOWN",
            })

        valid_bars = []
        for offset in (15, 30):
            timestamp = cursor + timedelta(minutes=offset)
            valid_bars.append({
                "timestamp": timestamp.isoformat(),
                "open": 100.0,
                "high": 100.5,
                "low": 99.5,
                "close": 100.0,
            })
        invalid_btc = {
            "action": "NO TRADE",
            "asset": "BTC",
            "timeframe": "15m",
            "data_valid": False,
            "data_timestamp": (cursor + timedelta(minutes=30)).isoformat(),
            "paper_bars": [],
        }
        valid_eth = {
            "action": "NO TRADE",
            "asset": "ETH",
            "timeframe": "15m",
            "data_valid": True,
            "data_timestamp": valid_bars[-1]["timestamp"],
            "last_open": 100.0,
            "last_high": 100.5,
            "last_low": 99.5,
            "last_price": 100.0,
            "paper_bars": valid_bars,
        }
        scan = {
            "timeframes": ["15m"],
            "analyses_completed": 2,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 2,
            "results": [invalid_btc, valid_eth],
        }

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            result = scheduled_scan.run_scheduled_scan("15m")

        self.assertEqual(result["paper_replay_gaps"], 1)
        self.assertEqual(result["replay_gap_assets"], ["BTC"])
        self.assertEqual(result["paper_bars_processed"], 0)
        self.assertEqual(result["verified_paper_bars_processed"], 0)
        self.assertNotIn(
            "valid-eth",
            store.state["paper_forward_15m"]["processed_bars"],
        )
        self.assertNotIn(
            "valid-eth",
            store.state["paper_forward_15m_verified"]["processed_bars"],
        )

    def test_signal_lifecycle_captures_intermediate_stop_during_delayed_replay(self):
        store = MemoryStore("url", "token")
        signal_time = self.now - timedelta(minutes=45)
        first_bar_time = self.now - timedelta(minutes=30)
        latest_bar_time = self.now - timedelta(minutes=15)
        store.upsert({
            "schema_version": 1,
            "signal_id": "delayed-stop-1",
            "asset": "BTC",
            "timeframe": "15m",
            "status": "PENDING",
            "monitor_status": "ACTIVE",
            "generated_at": signal_time.isoformat(),
            "data_timestamp": signal_time.isoformat(),
            "expires_at": (self.now + timedelta(hours=1)).isoformat(),
            "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
            "direction": "LONG",
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "provisional_risk_pct": 0.0025,
            "alert_sent": False,
            "position_status": "UNKNOWN",
        })
        bars = [
            {
                "timestamp": first_bar_time.isoformat(),
                "open": 100.0, "high": 100.5, "low": 98.8, "close": 99.5,
            },
            {
                "timestamp": latest_bar_time.isoformat(),
                "open": 99.5, "high": 100.5, "low": 99.2, "close": 100.0,
            },
        ]
        current = {
            "action": "NO TRADE",
            "asset": "BTC",
            "timeframe": "15m",
            "data_valid": True,
            "data_timestamp": latest_bar_time.isoformat(),
            "last_open": 99.5,
            "last_high": 100.5,
            "last_low": 99.2,
            "last_price": 100.0,
            "paper_bars": copy.deepcopy(bars),
        }
        scan = {
            "timeframes": ["15m"], "analyses_completed": 1,
            "technical_candidates_found": 0, "candidates_blocked": 0,
            "validated_candidates": 0, "no_trade_count": 1,
            "results": [current],
        }

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            scheduled_scan.run_scheduled_scan("15m")

        updated = store.state["signals"]["delayed-stop-1"]
        self.assertEqual(updated["status"], "INVALIDATED")
        self.assertEqual(updated["monitor_status"], "STOP_TOUCHED")
        self.assertEqual(
            updated["last_market_data_timestamp"],
            first_bar_time.isoformat(),
        )

    def test_replays_all_intermediate_completed_bars_for_open_and_exit(self):
        store = MemoryStore("url", "token")
        signal = {
            "schema_version": 1,
            "signal_id": "paper-replay-1",
            "asset": "BTC",
            "timeframe": "15m",
            "status": "PENDING",
            "monitor_status": "ACTIVE",
            "generated_at": (self.now - timedelta(minutes=45)).isoformat(),
            "data_timestamp": (self.now - timedelta(minutes=45)).isoformat(),
            "expires_at": (self.now + timedelta(hours=1)).isoformat(),
            "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
            "direction": "LONG",
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "provisional_risk_pct": 0.0025,
            "alert_sent": False,
            "position_status": "UNKNOWN",
        }
        store.upsert(signal)
        current = {
            "action": "NO TRADE",
            "asset": "BTC",
            "timeframe": "15m",
            "data_valid": True,
            "data_timestamp": (self.now - timedelta(minutes=15)).isoformat(),
            "last_open": 100.0,
            "last_high": 102.2,
            "last_low": 100.2,
            "last_price": 102.0,
            "paper_bars": [
                {
                    "timestamp": (self.now - timedelta(minutes=30)).isoformat(),
                    "open": 99.5, "high": 100.5, "low": 99.2, "close": 100.2,
                },
                {
                    "timestamp": (self.now - timedelta(minutes=15)).isoformat(),
                    "open": 100.2, "high": 102.2, "low": 100.1, "close": 102.0,
                },
            ],
        }
        scan = {
            "timeframes": ["15m"], "analyses_completed": 1,
            "technical_candidates_found": 0, "candidates_blocked": 0,
            "validated_candidates": 0, "no_trade_count": 1,
            "results": [current],
        }
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ) as run_scan, patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            result = scheduled_scan.run_scheduled_scan("15m")

        run_scan.assert_called_once()
        self.assertEqual(run_scan.call_args.kwargs["timeframes"], ["15m"])
        self.assertTrue(run_scan.call_args.kwargs["include_paper_bars"])
        self.assertEqual(run_scan.call_args.kwargs["paper_assets"], ["BTC"])
        self.assertEqual(
            run_scan.call_args.kwargs["paper_portfolio_state"]["execution_mode"],
            "PAPER_ONLY",
        )
        trade = store.state["paper_forward_15m"]["trades"]["paper-replay-1"]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["exit_reason"], "TARGET")
        self.assertEqual(result["paper_bars_processed"], 2)
        self.assertEqual(result["verified_paper_bars_processed"], 2)
        self.assertEqual(
            store.state["paper_forward_15m_verified"]["trades"]["paper-replay-1"]["status"],
            "REJECTED_COSTS_UNVERIFIED",
        )

    def test_missing_signal_risk_is_not_replaced_with_default_paper_risk(self):
        store = MemoryStore("url", "token")
        signal = {
            "schema_version": 1,
            "signal_id": "paper-no-risk",
            "asset": "BTC",
            "timeframe": "15m",
            "status": "PENDING",
            "monitor_status": "ACTIVE",
            "generated_at": (self.now - timedelta(minutes=30)).isoformat(),
            "data_timestamp": (self.now - timedelta(minutes=30)).isoformat(),
            "expires_at": (self.now + timedelta(hours=1)).isoformat(),
            "direction": "LONG",
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "provisional_risk_pct": None,
            "alert_sent": False,
            "position_status": "UNKNOWN",
        }
        store.upsert(signal)
        current = make_candidate(self.now)
        current["action"] = "NO TRADE"
        current["paper_bars"] = [{
            "timestamp": (self.now - timedelta(minutes=15)).isoformat(),
            "open": 99.5, "high": 100.5, "low": 99.2, "close": 100.0,
        }]
        scan = {
            "timeframes": ["15m"], "analyses_completed": 1,
            "technical_candidates_found": 0, "candidates_blocked": 0,
            "validated_candidates": 0, "no_trade_count": 1,
            "results": [current],
        }
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            scheduled_scan.run_scheduled_scan("15m")

        trade = store.state["paper_forward_15m"]["trades"]["paper-no-risk"]
        self.assertEqual(trade["status"], "REJECTED_INVALID_RISK_POLICY")
        self.assertEqual(store.state["paper_forward_15m"]["open_risk_usd"], 0.0)
        self.assertEqual(
            store.state["paper_forward_15m_verified"]["trades"]["paper-no-risk"]["status"],
            "REJECTED_INVALID_RISK_POLICY",
        )

    def test_same_candle_does_not_create_duplicate_signal(self):
        store = MemoryStore("url", "token")
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=self.scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            first = scheduled_scan.run_scheduled_scan("15m")
            second = scheduled_scan.run_scheduled_scan("15m")

        self.assertEqual(first["signals_created"], 1)
        self.assertEqual(second["signals_created"], 0)
        self.assertEqual(len(store.state["signals"]), 1)

    def test_existing_signal_expires_even_when_market_data_is_stale(self):
        store = MemoryStore("url", "token")
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ):
            old = {
                "schema_version": 1,
                "signal_id": "expired-1",
                "asset": "BTC",
                "timeframe": "15m",
                "status": "PENDING",
                "generated_at": (self.now - timedelta(hours=1)).isoformat(),
                "expires_at": (self.now - timedelta(minutes=1)).isoformat(),
                "direction": "LONG",
                "stop": 99.0,
                "target": 102.0,
                "alert_sent": False,
                "position_status": "UNKNOWN",
            }
            store.upsert(old)
            stale_scan = {
                "timeframes": ["15m"],
                "analyses_completed": 1,
                "technical_candidates_found": 0,
                "candidates_blocked": 0,
                "validated_candidates": 0,
                "no_trade_count": 1,
                "results": [{
                    "action": "NO TRADE",
                    "asset": "BTC",
                    "timeframe": "15m",
                    "data_valid": False,
                }],
            }
            with patch.object(
                scheduled_scan.Bot, "run_scan", return_value=stale_scan
            ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
                result = scheduled_scan.run_scheduled_scan("15m")

        updated = store.state["signals"]["expired-1"]
        self.assertEqual(updated["status"], "EXPIRED")
        self.assertEqual(result["lifecycle_transitions"], 1)


    def test_stale_candidate_is_not_created_or_sent(self):
        stale = copy.deepcopy(self.scan)
        stale["results"] = [make_candidate(self.now - timedelta(hours=2))]
        store = MemoryStore("url", "token")
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=stale
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            result = scheduled_scan.run_scheduled_scan("15m")

        self.assertEqual(result["signals_created"], 0)
        self.assertEqual(result["stale_candidates_skipped"], 1)
        self.assertEqual(store.state["signals"], {})

    def test_expired_signal_is_still_monitored_for_stop_touch(self):
        store = MemoryStore("url", "token")
        old = {
            "schema_version": 1,
            "signal_id": "expired-monitor-1",
            "asset": "BTC",
            "timeframe": "15m",
            "status": "EXPIRED",
            "monitor_status": "ACTIVE",
            "generated_at": (self.now - timedelta(hours=1)).isoformat(),
            "data_timestamp": (self.now - timedelta(minutes=30)).isoformat(),
            "expires_at": (self.now - timedelta(minutes=30)).isoformat(),
            "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
            "direction": "LONG",
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "alert_sent": False,
            "position_status": "UNKNOWN",
        }
        store.upsert(old)
        current = {
            "action": "NO TRADE",
            "asset": "BTC",
            "timeframe": "15m",
            "data_valid": True,
            "last_price": 99.5,
            "last_high": 100.0,
            "last_low": 98.8,
            "data_timestamp": (self.now - timedelta(minutes=15)).isoformat(),
        }
        scan = {
            "timeframes": ["15m"],
            "analyses_completed": 1,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 1,
            "results": [current],
        }
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            result = scheduled_scan.run_scheduled_scan("15m")

        updated = store.state["signals"]["expired-monitor-1"]
        self.assertEqual(updated["status"], "EXPIRED")
        self.assertEqual(updated["monitor_status"], "STOP_TOUCHED")
        self.assertEqual(result["lifecycle_transitions"], 1)

    def test_alerts_remain_blocked_until_strategy_validation_passes(self):
        store = MemoryStore("url", "token")
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=self.scan
        ), patch.object(
            scheduled_scan, "SIGNAL_ALERTS_ENABLED", True
        ), patch.object(
            scheduled_scan, "STRATEGY_VALIDATED", False
        ), patch.object(
            scheduled_scan.Bot, "send_telegram_message"
        ) as send_message:
            result = scheduled_scan.run_scheduled_scan("15m")

        self.assertFalse(result["alerts_enabled"])
        send_message.assert_not_called()

    def test_blocked_candidate_never_sends_even_when_global_alert_switches_are_on(self):
        store = MemoryStore("url", "token")
        daily_scan = copy.deepcopy(self.scan)
        daily_scan["timeframes"] = ["1d"]
        daily_scan["results"][0]["timeframe"] = "1d"
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=daily_scan
        ), patch.object(
            scheduled_scan, "SIGNAL_ALERTS_ENABLED", True
        ), patch.object(
            scheduled_scan, "STRATEGY_VALIDATED", True
        ), patch.object(
            scheduled_scan.Bot, "TELEGRAM_ENABLED", True
        ), patch.object(
            scheduled_scan.Bot, "send_telegram_message", return_value=True
        ) as send_message:
            result = scheduled_scan.run_scheduled_scan("1d")

        self.assertTrue(result["alerts_enabled"])
        self.assertEqual(result["alerts_sent"], 0)
        self.assertFalse(next(iter(store.state["signals"].values()))["alert_sent"])
        send_message.assert_not_called()

    def test_only_approved_economically_eligible_daily_candidate_can_alert(self):
        store = MemoryStore("url", "token")
        admitted_scan = copy.deepcopy(self.scan)
        admitted_scan["timeframes"] = ["1d"]
        candidate = admitted_scan["results"][0]
        candidate.update({
            "timeframe": "1d",
            "direction": "LONG",
            "validation_status": "APPROVED",
            "tradable": True,
            "validated": True,
            "economic_eligibility": {"status": "ELIGIBLE", "blockers": []},
        })
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=admitted_scan
        ), patch.object(
            scheduled_scan, "SIGNAL_ALERTS_ENABLED", True
        ), patch.object(
            scheduled_scan, "STRATEGY_VALIDATED", True
        ), patch.object(
            scheduled_scan.Bot, "TELEGRAM_ENABLED", True
        ), patch.object(
            scheduled_scan.Bot, "generate_candidate_chart", return_value=None
        ), patch.object(
            scheduled_scan.Bot, "send_telegram_message", return_value=True
        ) as send_message:
            result = scheduled_scan.run_scheduled_scan("1d")

        self.assertTrue(result["alerts_enabled"])
        self.assertEqual(result["alerts_sent"], 1)
        self.assertTrue(next(iter(store.state["signals"].values()))["alert_sent"])
        self.assertIn("paper_forward_1d", store.state)
        self.assertIn("paper_forward_1d_verified", store.state)
        self.assertNotIn("paper_forward_15m", store.state)
        send_message.assert_called_once()


    def test_daily_alert_chart_and_terminal_notice_share_id_without_duplicates(self):
        for advance, status, label in (
            (timedelta(days=2, seconds=1), "EXPIRED", "SEÑAL CADUCADA"),
            (timedelta(days=1), "INVALIDATED", "SEÑAL INVALIDADA"),
        ):
            with self.subTest(status=status):
                self.check_daily_alert_and_terminal_notice(advance, status, label)

    def check_daily_alert_and_terminal_notice(self, advance, status, label):
        store = MemoryStore("url", "token")
        now = self.now
        expiry = now + timedelta(days=2)
        candidate = make_approved_daily_candidate(now)
        candle = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        candidate["data_timestamp"] = candle.isoformat()
        chart = scheduled_scan.Bot.pd.DataFrame(
            {"Close": [99.0, 100.0], "EMA20": [98.0, 99.0], "EMA50": [97.0, 98.0]},
            index=scheduled_scan.Bot.pd.date_range(end=candle, periods=2, freq="D"),
        )
        scan = {**self.scan, "timeframes": ["1d"], "results": [candidate]}
        with (
            patch.object(scheduled_scan, "UpstashSignalStateStore", return_value=store),
            patch.object(scheduled_scan.Bot, "run_scan", return_value=scan),
            patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", True),
            patch.object(scheduled_scan, "STRATEGY_VALIDATED", True),
            patch.object(scheduled_scan.Bot, "TELEGRAM_ENABLED", True),
            patch.object(scheduled_scan.Bot, "TELEGRAM_API_URL", "https://api.telegram.org/botTEST"),
            patch.object(scheduled_scan.Bot, "TELEGRAM_CHAT_ID", "123"),
            patch.object(scheduled_scan.Bot, "telegram_chart_data", {("BTC", "1d"): chart}),
            patch.object(scheduled_scan, "signal_expiry_at", return_value=expiry),
            patch.object(scheduled_scan, "datetime", wraps=datetime) as clock,
            patch.object(scheduled_scan.Bot.requests, "post") as post,
        ):
            clock.now.return_value = now
            post.return_value.json.return_value = {"ok": True, "result": {"message_id": 1}}
            first = scheduled_scan.run_scheduled_scan("1d")
            repeated = scheduled_scan.run_scheduled_scan("1d")
            signal_id = next(iter(store.state["signals"]))

            candidate["action"] = "NO TRADE"
            stale = scheduled_scan.run_scheduled_scan("1d")
            self.assertEqual(stale["lifecycle_transitions"], 0)

            candidate["data_timestamp"] = (candle + timedelta(days=1)).isoformat()
            clock.now.return_value = now + advance
            terminal = scheduled_scan.run_scheduled_scan("1d")
            repeated_terminal = scheduled_scan.run_scheduled_scan("1d")

        self.assertEqual(first["alerts_sent"], 1)
        self.assertEqual(repeated["signals_created"], 0)
        self.assertEqual(terminal["lifecycle_transitions"], 1)
        self.assertEqual(repeated_terminal["lifecycle_transitions"], 0)
        self.assertEqual(store.state["signals"][signal_id]["status"], status)
        self.assertEqual(post.call_count, 3)
        initial_text, photo, terminal_text = post.call_args_list
        self.assertTrue(initial_text.args[0].endswith("/sendMessage"))
        self.assertIn(signal_id[:12], initial_text.kwargs["json"]["text"])
        self.assertTrue(photo.args[0].endswith("/sendPhoto"))
        self.assertTrue(photo.kwargs["files"]["photo"][1].startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue(terminal_text.args[0].endswith("/sendMessage"))
        self.assertIn(label, terminal_text.kwargs["json"]["text"])
        self.assertIn(signal_id[:12], terminal_text.kwargs["json"]["text"])

    def test_initial_alert_retry_only_sends_the_original_opportunity(self):
        midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        for changed_fields, should_retry in (
            ({}, True),
            ({"data_timestamp": (midnight - timedelta(days=1)).isoformat()}, False),
            ({"entry_reference": 100.25}, False),
        ):
            with self.subTest(changed_fields=changed_fields):
                store = MemoryStore("url", "token")
                original = make_approved_daily_candidate(self.now)
                original["data_timestamp"] = (midnight - timedelta(days=2)).isoformat()
                signal = scheduled_scan.build_signal_record(
                    original, self.now, expires_at=self.now + timedelta(days=1),
                )
                store.upsert(signal)
                candidate = {**original, **changed_fields}
                scan = {**self.scan, "results": [candidate]}
                with patch.object(
                    scheduled_scan, "UpstashSignalStateStore", return_value=store,
                ), patch.object(
                    scheduled_scan.Bot, "run_scan", return_value=scan,
                ), patch.object(
                    scheduled_scan, "SIGNAL_ALERTS_ENABLED", True,
                ), patch.object(
                    scheduled_scan, "STRATEGY_VALIDATED", True,
                ), patch.object(
                    scheduled_scan.Bot, "TELEGRAM_ENABLED", True,
                ), patch.object(
                    scheduled_scan, "signal_expiry_at", return_value=self.now + timedelta(days=1),
                ), patch.object(
                    scheduled_scan, "_send_signal_report", return_value=True,
                ) as send:
                    result = scheduled_scan.run_scheduled_scan("1d")

                self.assertEqual(result["alerts_retried"], int(should_retry))
                self.assertEqual(store.state["signals"][signal["signal_id"]]["alert_sent"], should_retry)
                if should_retry:
                    send.assert_called_once()
                else:
                    self.assertTrue(all(call.args[2]["signal_id"] != signal["signal_id"]
                                        for call in send.call_args_list))
                    self.assertEqual(result["alerts_sent"], int("data_timestamp" in changed_fields))

    def test_lifecycle_notifications_include_the_same_signal_id(self):
        signal = {
            "signal_id": "abcdef1234567890",
            "asset": "BTC",
            "timeframe": "15m",
            "expires_at": "2026-11-21T12:30:00+00:00",
        }
        message = scheduled_scan._lifecycle_message(signal, "SIGNAL_EXPIRED")
        self.assertIn("ID: <code>abcdef123456</code>", message)
        self.assertIn("No abras una nueva operación", message)
        self.assertIn("no es una instrucción para cerrar", message)

    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=False)
    def test_failed_lifecycle_notification_is_persisted_for_retry(self, send):
        store = MemoryStore("url", "token")
        signal = {
            "signal_id": "retry-expiry",
            "asset": "BTC",
            "timeframe": "15m",
            "expires_at": "2026-11-21T12:30:00+00:00",
            "alert_sent": True,
            "pending_notification_event": None,
        }
        updated = scheduled_scan._notify_lifecycle_event(
            store, signal, "SIGNAL_EXPIRED", alerts_enabled=True
        )
        send.assert_called_once()
        self.assertEqual(updated["pending_notification_event"], "SIGNAL_EXPIRED")
        self.assertEqual(
            store.state["signals"]["retry-expiry"]["pending_notification_event"],
            "SIGNAL_EXPIRED",
        )

    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=True)
    def test_successful_retry_refreshes_scan_snapshot(self, send):
        store = MemoryStore("url", "token")
        signal = {
            "signal_id": "snapshot-refresh",
            "asset": "BTC",
            "timeframe": "15m",
            "expires_at": "2026-11-21T12:30:00+00:00",
            "alert_sent": True,
            "pending_notification_event": "SIGNAL_EXPIRED",
        }
        store.upsert(signal)
        state = store.load()

        refreshed = scheduled_scan._retry_pending_notifications(
            store, state, "15m", alerts_enabled=True
        )

        send.assert_called_once()
        self.assertIsNone(
            refreshed["signals"]["snapshot-refresh"]["pending_notification_event"]
        )
        self.assertIsNone(
            store.state["signals"]["snapshot-refresh"]["pending_notification_event"]
        )

    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=False)
    def test_failed_retry_keeps_pending_event_in_scan_snapshot(self, send):
        store = MemoryStore("url", "token")
        signal = {
            "signal_id": "snapshot-retry",
            "asset": "BTC",
            "timeframe": "15m",
            "expires_at": "2026-11-21T12:30:00+00:00",
            "alert_sent": True,
            "pending_notification_event": "SIGNAL_EXPIRED",
        }
        store.upsert(signal)
        state = store.load()

        refreshed = scheduled_scan._retry_pending_notifications(
            store, state, "15m", alerts_enabled=True
        )

        send.assert_called_once()
        self.assertEqual(
            refreshed["signals"]["snapshot-retry"]["pending_notification_event"],
            "SIGNAL_EXPIRED",
        )
        self.assertEqual(
            store.state["signals"]["snapshot-retry"]["pending_notification_event"],
            "SIGNAL_EXPIRED",
        )

    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=True)
    def test_successful_lifecycle_retry_clears_pending_event(self, send):
        store = MemoryStore("url", "token")
        signal = {
            "signal_id": "retry-expiry",
            "asset": "BTC",
            "timeframe": "15m",
            "expires_at": "2026-11-21T12:30:00+00:00",
            "alert_sent": True,
            "pending_notification_event": "SIGNAL_EXPIRED",
        }
        updated = scheduled_scan._notify_lifecycle_event(
            store, signal, "SIGNAL_EXPIRED", alerts_enabled=True
        )
        send.assert_called_once()
        self.assertIsNone(updated["pending_notification_event"])
        self.assertEqual(updated["last_notification_event"], "SIGNAL_EXPIRED")
        self.assertTrue(updated.get("last_notification_at"))
        self.assertIsNone(
            store.state["signals"]["retry-expiry"]["pending_notification_event"]
        )

    @patch.object(scheduled_scan.Bot, "send_telegram_message")
    def test_lifecycle_notification_is_gated_by_initial_alert(self, send):
        store = MemoryStore("url", "token")
        signal = {
            "signal_id": "never-alerted",
            "asset": "BTC",
            "timeframe": "15m",
            "expires_at": "2026-11-21T12:30:00+00:00",
            "alert_sent": False,
            "pending_notification_event": None,
        }
        unchanged = scheduled_scan._notify_lifecycle_event(
            store, signal, "SIGNAL_EXPIRED", alerts_enabled=True
        )
        send.assert_not_called()
        self.assertEqual(unchanged, signal)
        self.assertEqual(store.state["signals"], {})

    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=True)
    @patch.object(
        scheduled_scan.Bot, "generate_candidate_chart",
        side_effect=RuntimeError("chart renderer unavailable"),
    )
    @patch.object(
        scheduled_scan.Bot, "build_telegram_messages",
        return_value=["summary", "signal text"],
    )
    def test_chart_failure_falls_back_to_text_alert(
        self, build_messages, generate_chart, send_text
    ):
        candidate = make_approved_daily_candidate(self.now)
        with patch.object(scheduled_scan, "STRATEGY_VALIDATED", True):
            result = scheduled_scan._send_signal_report(
            self.scan, candidate,
            {"expires_at": "2026-11-21T12:30:00+00:00", "signal_id": "chart-fallback"},
            )
        self.assertTrue(result)
        build_messages.assert_called_once()
        generate_chart.assert_called_once()
        send_text.assert_called_once_with("signal text")

    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=True)
    @patch.object(scheduled_scan.Bot, "send_telegram_photo", return_value=False)
    @patch.object(scheduled_scan.Bot, "generate_candidate_chart", return_value=b"chart")
    @patch.object(
        scheduled_scan.Bot, "build_telegram_messages",
        return_value=["summary", "signal text"],
    )
    def test_photo_send_failure_falls_back_to_text(
        self, build_messages, generate_chart, send_photo, send_text
    ):
        candidate = make_approved_daily_candidate(self.now)
        with patch.object(scheduled_scan, "STRATEGY_VALIDATED", True):
            result = scheduled_scan._send_signal_report(
            self.scan, candidate,
            {"expires_at": "2026-11-21T12:30:00+00:00", "signal_id": "photo-fallback"},
            )
        self.assertTrue(result)
        send_photo.assert_called_once()
        self.assertIn("Gráfico técnico", send_photo.call_args.args[1])
        self.assertIn("informe completo se ha enviado", send_photo.call_args.args[1])
        self.assertNotEqual(send_photo.call_args.args[1], "signal text")
        send_text.assert_called_once_with("signal text")

    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=True)
    @patch.object(scheduled_scan.Bot, "send_telegram_photo", return_value=True)
    @patch.object(scheduled_scan.Bot, "generate_candidate_chart", return_value=b"chart")
    @patch.object(
        scheduled_scan.Bot, "build_telegram_messages",
        return_value=["summary", "X" * 1800],
    )
    def test_long_report_is_sent_in_full_and_photo_uses_short_caption(
        self, build_messages, generate_chart, send_photo, send_text
    ):
        """Ensure photo captions never replace or truncate the full text report."""
        candidate = make_approved_daily_candidate(self.now)
        with patch.object(scheduled_scan, "STRATEGY_VALIDATED", True):
            result = scheduled_scan._send_signal_report(
                self.scan,
                candidate,
                {
                    "generated_at": "2026-11-21T12:00:00+00:00",
                    "expires_at": "2026-11-21T12:30:00+00:00",
                    "signal_id": "long-report",
                },
            )

        self.assertTrue(result)
        send_text.assert_called_once_with("X" * 1800)
        send_photo.assert_called_once()
        caption = send_photo.call_args.args[1]
        self.assertLessEqual(len(caption), 1024)
        self.assertIn("informe completo se ha enviado", caption)
        self.assertNotEqual(caption, "X" * 1800)


    def test_scan_portfolio_status_uses_verified_ledger_not_gross_diagnostics(self):
        store = MemoryStore("url", "token")
        store.state["paper_forward_15m"] = new_paper_state()
        verified = new_paper_state()
        verified["trades"]["verified-open"] = {
            "status": "OPEN",
            "asset": "BTC",
            "timeframe": "15m",
            "risk_reserved_usd": 2.5,
            "risk_budget_usd": 2.5,
            "entry_fill_price": 100.0,
            "stop": 95.0,
            "quantity": 0.5,
            "notional_usd": 50.0,
        }
        verified["trades"]["verified-waiting"] = {
            "status": "WAITING",
            "asset": "ETH",
            "timeframe": "15m",
        }
        store.state["paper_forward_15m_verified"] = verified
        store.state["signals"]["verified-waiting"] = {
            "signal_id": "verified-waiting",
            "asset": "ETH",
            "timeframe": "15m",
            "status": "EXPIRED",
            "monitor_status": "STOP_TOUCHED",
            "generated_at": self.now.isoformat(),
            "expires_at": self.now.isoformat(),
        }
        scan = {
            "timeframes": ["15m"],
            "analyses_completed": 0,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 0,
            "results": [],
        }
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ) as run_scan, patch.object(
            scheduled_scan, "SIGNAL_ALERTS_ENABLED", False
        ):
            scheduled_scan.run_scheduled_scan("15m")

        portfolio_state = run_scan.call_args.kwargs["paper_portfolio_state"]
        self.assertIn("verified-open", portfolio_state["trades"])
        self.assertNotIn("verified-open", store.state["paper_forward_15m"]["trades"])
        self.assertEqual(run_scan.call_args.kwargs["paper_assets"], ["BTC", "ETH"])

    def test_invalid_timeframe_is_rejected_before_network_access(self):
        with self.assertRaises(ValueError):
            scheduled_scan.run_scheduled_scan("5m")


    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=False)
    def test_new_lifecycle_event_does_not_overtake_an_older_failed_event(self, send):
        store = MemoryStore("url", "token")
        signal_bar_timestamp = (
            self.now - timedelta(days=1)
        ).replace(hour=0, minute=0, second=0, microsecond=0)
        current_bar_timestamp = signal_bar_timestamp + timedelta(days=1)
        old = {
            "schema_version": 1,
            "signal_id": "ordered-signal",
            "asset": "BTC",
            "timeframe": "1d",
            "status": "PENDING",
            "monitor_status": "ACTIVE",
            "generated_at": signal_bar_timestamp.isoformat(),
            "expires_at": (self.now + timedelta(minutes=30)).isoformat(),
            "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
            "direction": "LONG",
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "alert_sent": True,
            "pending_notification_event": "SIGNAL_INVALIDATED",
            "pending_notification_events": ["SIGNAL_INVALIDATED"],
            "data_timestamp": signal_bar_timestamp.isoformat(),
        }
        store.upsert(old)
        current = {
            "action": "NO TRADE",
            "asset": "BTC",
            "timeframe": "1d",
            "data_valid": True,
            "last_price": 98.8,
            "last_high": 100.0,
            "last_low": 98.7,
            "data_timestamp": current_bar_timestamp.isoformat(),
        }
        scan = {
            "timeframes": ["1d"],
            "analyses_completed": 1,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 1,
            "results": [current],
        }

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(
            scheduled_scan, "SIGNAL_ALERTS_ENABLED", True
        ), patch.object(
            scheduled_scan, "STRATEGY_VALIDATED", True
        ), patch.object(
            scheduled_scan.Bot, "TELEGRAM_ENABLED", True
        ):
            scheduled_scan.run_scheduled_scan("1d")

        updated = store.state["signals"]["ordered-signal"]
        self.assertEqual(send.call_count, 1)
        self.assertEqual(
            updated["pending_notification_events"],
            ["SIGNAL_INVALIDATED", "SIGNAL_INVALIDATED_STOP_LEVEL"],
        )
        self.assertEqual(
            updated["pending_notification_event"], "SIGNAL_INVALIDATED"
        )
        self.assertEqual(updated["monitor_status"], "STOP_TOUCHED")

    @patch.object(scheduled_scan.Bot, "send_telegram_message", side_effect=[False, False, True, True])
    def test_multiple_failed_lifecycle_events_are_queued_and_retried_in_order(self, send):
        """Previously failed lifecycle alerts must never be overwritten."""
        store = MemoryStore("url", "token")
        signal = {
            "signal_id": "queued-events",
            "asset": "BTC",
            "timeframe": "15m",
            "expires_at": "2026-11-21T12:30:00+00:00",
            "alert_sent": True,
            "pending_notification_event": None,
        }

        first = scheduled_scan._notify_lifecycle_event(
            store, signal, "SIGNAL_INVALIDATED", alerts_enabled=True
        )
        second = scheduled_scan._notify_lifecycle_event(
            store, first, "SIGNAL_INVALIDATED_STOP_LEVEL", alerts_enabled=True
        )

        self.assertEqual(
            second["pending_notification_events"],
            ["SIGNAL_INVALIDATED", "SIGNAL_INVALIDATED_STOP_LEVEL"],
        )
        self.assertEqual(
            second["pending_notification_event"], "SIGNAL_INVALIDATED"
        )

        state = store.load()
        refreshed = scheduled_scan._retry_pending_notifications(
            store, state, "15m", alerts_enabled=True
        )
        updated = refreshed["signals"]["queued-events"]

        self.assertEqual(send.call_count, 4)
        self.assertEqual(updated["pending_notification_events"], [])
        self.assertIsNone(updated["pending_notification_event"])
        self.assertEqual(
            updated["last_notification_event"], "SIGNAL_INVALIDATED_STOP_LEVEL"
        )

    @patch.object(scheduled_scan.Bot, "send_telegram_message", side_effect=[False, False, False])
    def test_retry_failure_keeps_entire_notification_queue_in_order(self, send):
        store = MemoryStore("url", "token")
        signal = {
            "signal_id": "queued-failure",
            "asset": "BTC",
            "timeframe": "15m",
            "expires_at": "2026-11-21T12:30:00+00:00",
            "alert_sent": True,
            "pending_notification_event": "SIGNAL_INVALIDATED",
            "pending_notification_events": [
                "SIGNAL_INVALIDATED",
                "SIGNAL_INVALIDATED_STOP_LEVEL",
            ],
        }
        store.upsert(signal)
        refreshed = scheduled_scan._retry_pending_notifications(
            store, store.load(), "15m", alerts_enabled=True
        )
        updated = refreshed["signals"]["queued-failure"]

        self.assertEqual(send.call_count, 1)
        self.assertEqual(
            updated["pending_notification_events"],
            ["SIGNAL_INVALIDATED", "SIGNAL_INVALIDATED_STOP_LEVEL"],
        )
        self.assertEqual(
            store.state["signals"]["queued-failure"]["pending_notification_events"],
            ["SIGNAL_INVALIDATED", "SIGNAL_INVALIDATED_STOP_LEVEL"],
        )

    @patch.object(scheduled_scan.Bot, "send_telegram_message", return_value=True)
    def test_scan_summary_counts_successful_lifecycle_notification_retries(self, send):
        """Successful lifecycle retries must be visible in scan telemetry."""
        store = MemoryStore("url", "token")
        signal = {
            "signal_id": "retry-metric",
            "asset": "BTC",
            "timeframe": "1d",
            "status": "EXPIRED",
            "monitor_status": "ENDED",
            "expires_at": "2026-11-21T12:30:00+00:00",
            "alert_sent": True,
            "pending_notification_event": "SIGNAL_EXPIRED",
            "pending_notification_events": ["SIGNAL_EXPIRED"],
        }
        store.upsert(signal)
        scan = {
            "timeframes": ["1d"],
            "analyses_completed": 1,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 1,
            "results": [{
                "action": "NO TRADE",
                "asset": "BTC",
                "timeframe": "1d",
                "data_valid": False,
            }],
        }

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(
            scheduled_scan, "SIGNAL_ALERTS_ENABLED", True
        ), patch.object(
            scheduled_scan, "STRATEGY_VALIDATED", True
        ), patch.object(
            scheduled_scan.Bot, "TELEGRAM_ENABLED", True
        ):
            result = scheduled_scan.run_scheduled_scan("1d")

        self.assertEqual(result["lifecycle_notifications_retried"], 1)
        self.assertEqual(send.call_count, 1)
        self.assertIsNone(
            store.state["signals"]["retry-metric"]["pending_notification_event"]
        )



    def test_multiple_signals_replay_bars_chronologically_without_future_cash(self):
        store = MemoryStore("url", "token")
        signal_time = self.now - timedelta(minutes=45)
        first_bar_time = self.now - timedelta(minutes=30)
        second_bar_time = self.now - timedelta(minutes=15)
        for signal_id, asset in (("a-first", "BTC"), ("b-second", "ETH")):
            store.upsert({
                "schema_version": 1,
                "signal_id": signal_id,
                "asset": asset,
                "timeframe": "15m",
                "status": "PENDING",
                "monitor_status": "ACTIVE",
                "generated_at": signal_time.isoformat(),
                "data_timestamp": signal_time.isoformat(),
                "expires_at": (self.now + timedelta(hours=1)).isoformat(),
                "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
                "direction": "LONG",
                "entry_reference": 100.0,
                "stop": 99.0,
                "target": 102.0,
                "provisional_risk_pct": 0.01,
                "alert_sent": False,
                "position_status": "UNKNOWN",
            })

        bars = [
            {
                "timestamp": first_bar_time.isoformat(),
                "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0,
            },
            {
                "timestamp": second_bar_time.isoformat(),
                "open": 100.0, "high": 102.5, "low": 99.5, "close": 102.0,
            },
        ]
        results = []
        for asset in ("BTC", "ETH"):
            results.append({
                "action": "NO TRADE",
                "asset": asset,
                "timeframe": "15m",
                "data_valid": True,
                "data_timestamp": second_bar_time.isoformat(),
                "last_open": 100.0,
                "last_high": 102.5,
                "last_low": 99.5,
                "last_price": 102.0,
                "paper_bars": copy.deepcopy(bars),
            })
        scan = {
            "timeframes": ["15m"],
            "analyses_completed": 2,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 2,
            "results": results,
        }

        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            result = scheduled_scan.run_scheduled_scan("15m")

        diagnostic = store.state["paper_forward_15m"]["trades"]
        self.assertEqual(diagnostic["a-first"]["status"], "CLOSED")
        self.assertEqual(diagnostic["a-first"]["exit_reason"], "TARGET")
        self.assertEqual(
            diagnostic["b-second"]["status"],
            "REJECTED_NO_LEVERAGE_CASH",
        )
        self.assertEqual(result["paper_bars_processed"], 4)
        self.assertEqual(result["verified_paper_bars_processed"], 4)
        self.assertAlmostEqual(
            store.state["paper_forward_15m"]["equity_usd"], 1020.0
        )
        self.assertLessEqual(
            store.state["paper_forward_15m"]["open_risk_usd"], 30.0
        )


    def test_restart_after_atomic_paper_commit_does_not_replay_completed_bar(self):
        store = MemoryStore("url", "token")
        signal = {
            "schema_version": 1,
            "signal_id": "crash-recovery-paper-1",
            "asset": "BTC",
            "timeframe": "15m",
            "status": "PENDING",
            "monitor_status": "ACTIVE",
            "generated_at": (self.now - timedelta(minutes=45)).isoformat(),
            "data_timestamp": (self.now - timedelta(minutes=30)).isoformat(),
            "expires_at": (self.now - timedelta(minutes=10)).isoformat(),
            "monitoring_expires_at": (self.now + timedelta(hours=4)).isoformat(),
            "direction": "LONG",
            "entry_reference": 100.0,
            "stop": 99.0,
            "target": 102.0,
            "provisional_risk_pct": 0.0025,
            "alert_sent": False,
            "position_status": "UNKNOWN",
        }
        store.upsert(signal)
        bar_timestamp = (self.now - timedelta(minutes=15)).isoformat()
        current = {
            "action": "NO TRADE",
            "asset": "BTC",
            "timeframe": "15m",
            "data_valid": True,
            "data_timestamp": bar_timestamp,
            "last_open": 100.0,
            "last_high": 100.5,
            "last_low": 99.5,
            "last_price": 100.0,
            "paper_bars": [{
                "timestamp": bar_timestamp,
                "open": 100.0,
                "high": 100.5,
                "low": 99.5,
                "close": 100.0,
            }],
        }
        scan = {
            "timeframes": ["15m"],
            "analyses_completed": 1,
            "technical_candidates_found": 0,
            "candidates_blocked": 0,
            "validated_candidates": 0,
            "no_trade_count": 1,
            "results": [current],
        }
        original_update = store.update
        fail_once = {"enabled": True}

        def fail_after_atomic_ledger_commit(updated_signal):
            if fail_once["enabled"]:
                fail_once["enabled"] = False
                raise RuntimeError("simulated process crash after paper commit")
            original_update(updated_signal)

        store.update = fail_after_atomic_ledger_commit
        with patch.object(
            scheduled_scan, "UpstashSignalStateStore", return_value=store
        ), patch.object(
            scheduled_scan.Bot, "run_scan", return_value=scan
        ), patch.object(scheduled_scan, "SIGNAL_ALERTS_ENABLED", False):
            with self.assertRaisesRegex(RuntimeError, "simulated process crash"):
                scheduled_scan.run_scheduled_scan("15m")

            # Both ledgers were committed before the later lifecycle write failed.
            self.assertEqual(
                store.state["paper_forward_15m"]["processed_bars"]["crash-recovery-paper-1"],
                bar_timestamp,
            )
            self.assertEqual(
                store.state["paper_forward_15m_verified"]["processed_bars"]["crash-recovery-paper-1"],
                bar_timestamp,
            )

            # Simulate a fresh scheduler process: the same bar is returned again.
            restarted = scheduled_scan.run_scheduled_scan("15m")

        self.assertEqual(restarted["paper_bars_processed"], 0)
        self.assertEqual(restarted["verified_paper_bars_processed"], 0)
        self.assertEqual(
            store.state["paper_forward_15m"]["processed_bars"]["crash-recovery-paper-1"],
            bar_timestamp,
        )
        self.assertEqual(
            store.state["paper_forward_15m_verified"]["processed_bars"]["crash-recovery-paper-1"],
            bar_timestamp,
        )
        self.assertEqual(
            store.state["paper_forward_15m"]["trades"]["crash-recovery-paper-1"]["status"],
            "OPEN",
        )
        self.assertEqual(
            store.state["paper_forward_15m_verified"]["trades"]["crash-recovery-paper-1"]["status"],
            "REJECTED_COSTS_UNVERIFIED",
        )
        self.assertEqual(
            store.state["signals"]["crash-recovery-paper-1"]["status"],
            "EXPIRED",
        )

if __name__ == "__main__":
    unittest.main()
