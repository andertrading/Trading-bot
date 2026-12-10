import hashlib
import json
import unittest
from datetime import datetime, timezone
from decimal import Decimal

from etoro_quote_tape_signal_alignment import align_signal_quote_evidence


def quote_snapshot(captured_at, bid, ask, quote_timestamp=None):
    quote_timestamp = quote_timestamp or captured_at
    captured_dt = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
    quote_dt = datetime.fromisoformat(quote_timestamp.replace("Z", "+00:00"))
    quote_age_seconds = Decimal(str((captured_dt - quote_dt).total_seconds()))
    spread = (Decimal(str(ask)) - Decimal(str(bid))) / (
        (Decimal(str(ask)) + Decimal(str(bid))) / Decimal("2")
    ) * Decimal("10000")
    snapshot = {
        "mode": "FORWARD_READ_ONLY_QUOTE_TAPE",
        "captured_at": captured_at,
        "account_data_accessed": False,
        "orders_submitted": False,
        "historical_replay": False,
        "assets": {
            "AAPL": {
                "status": "FRESH_REALTIME",
                "actionable_quote": True,
                "quote_timestamp": quote_timestamp,
                "quote_age_seconds": format(quote_age_seconds, "f"),
                "bid": str(bid),
                "ask": str(ask),
                "spread_bps": format(spread, "f"),
            }
        },
    }
    canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    snapshot["snapshot_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return snapshot


def make_signal(**overrides):
    signal = {
        "signal_id": "sig-aapl-1",
        "asset": "AAPL",
        "direction": "LONG",
        "status": "PENDING",
        "generated_at": "2026-12-09T10:00:00+00:00",
        "expires_at": "2026-12-09T11:00:00+00:00",
        "monitoring_expires_at": "2026-12-09T12:00:00+00:00",
        "entry_reference": 100.0,
        "stop": 95.0,
        "target": 110.0,
        "minimum_risk_reward": 2.0,
        "minimum_remaining_risk_fraction": 0.5,
    }
    signal.update(overrides)
    return signal


class QuoteSignalAlignmentTests(unittest.TestCase):
    def test_long_signal_uses_ask_entry_and_bid_exit_observations(self):
        snapshots = [
            quote_snapshot("2026-12-09T10:15:00+00:00", "99.4", "99.5"),
            quote_snapshot("2026-12-09T10:30:00+00:00", "110.5", "110.6"),
        ]
        report = align_signal_quote_evidence([make_signal()], snapshots)
        result = report["results"][0]
        self.assertEqual(result["status"], "TARGET_LEVEL_OBSERVED")
        self.assertEqual(result["entry_observation"]["ask"], "99.5")
        self.assertEqual(result["exit_observation"]["bid"], "110.5")
        self.assertEqual(len(result["entry_observation"]["snapshot_id"]), 64)
        self.assertEqual(len(result["exit_observation"]["snapshot_id"]), 64)
        self.assertEqual(report["counts"]["entry_touch_observed"], 1)
        self.assertEqual(report["counts"]["exit_level_observed"], 1)
        self.assertFalse(report["account_data_accessed"])
        self.assertFalse(report["orders_submitted"])
        self.assertFalse(report["historical_replay"])

    def test_no_entry_touch_is_not_reported_as_a_confirmed_no_trade(self):
        snapshots = [
            quote_snapshot("2026-12-09T10:15:00+00:00", "100.4", "100.5"),
        ]
        report = align_signal_quote_evidence([make_signal()], snapshots)
        result = report["results"][0]
        self.assertEqual(result["status"], "NO_ENTRY_TOUCH_OBSERVED")
        self.assertIn("can miss intrainterval touches", result["note"])
        self.assertEqual(report["counts"]["no_entry_touch_observed"], 1)

    def test_quote_before_signal_generation_cannot_trigger_entry(self):
        snapshots = [
            quote_snapshot("2026-12-09T09:59:00+00:00", "99.4", "99.5"),
        ]
        report = align_signal_quote_evidence([make_signal()], snapshots)
        self.assertEqual(report["results"][0]["status"], "NO_FRESH_QUOTE_COVERAGE")

    def test_invalidated_signal_cannot_enter_after_invalidation_timestamp(self):
        signal = make_signal(
            status="INVALIDATED",
            last_event="SIGNAL_ENTRY_ZONE_INVALIDATED",
            last_checked_at="2026-12-09T10:10:00+00:00",
        )
        snapshots = [
            quote_snapshot("2026-12-09T10:15:00+00:00", "99.4", "99.5"),
        ]
        report = align_signal_quote_evidence([signal], snapshots)
        self.assertEqual(report["results"][0]["status"], "ENTRY_WINDOW_CLOSED_BEFORE_QUOTE")
        self.assertEqual(
            report["results"][0]["entry_expires_at"],
            "2026-12-09T10:10:00+00:00",
        )

    def test_persistent_entry_close_survives_later_monitoring_event(self):
        signal = make_signal(
            status="INVALIDATED",
            last_event="SIGNAL_MONITORING_ENDED",
            last_checked_at="2026-12-09T10:20:00+00:00",
            entry_window_closed_at="2026-12-09T10:10:00+00:00",
        )
        snapshots = [
            quote_snapshot("2026-12-09T10:15:00+00:00", "99.4", "99.5"),
        ]
        report = align_signal_quote_evidence([signal], snapshots)
        self.assertEqual(
            report["results"][0]["status"],
            "ENTRY_WINDOW_CLOSED_BEFORE_QUOTE",
        )
        self.assertEqual(
            report["results"][0]["entry_expires_at"],
            "2026-12-09T10:10:00+00:00",
        )

    def test_entry_quote_captured_after_expiry_cannot_create_entry_touch(self):
        snapshots = [
            quote_snapshot(
                "2026-12-09T11:00:10+00:00",
                "99.4",
                "99.5",
                quote_timestamp="2026-12-09T11:00:00+00:00",
            ),
        ]
        report = align_signal_quote_evidence([make_signal()], snapshots)
        self.assertEqual(report["results"][0]["status"], "NO_FRESH_QUOTE_COVERAGE")
        self.assertEqual(report["counts"]["entry_touch_observed"], 0)

    def test_conflicting_entry_quotes_are_excluded(self):
        observations = [
            quote_snapshot("2026-12-09T10:15:00Z", "99.4", "99.5"),
            quote_snapshot("2026-12-09T10:15:05Z", "100.4", "100.5",
                           quote_timestamp="2026-12-09T10:15:00Z"),
        ]
        report = align_signal_quote_evidence([make_signal()], observations)
        self.assertEqual(report["conflicting_quote_timestamps_by_asset"], {"AAPL": 1})
        self.assertEqual(report["results"][0]["status"], "NO_FRESH_QUOTE_COVERAGE")

    def test_identical_repeated_entry_keeps_earliest_receipt_and_conflicting_exit_is_excluded(self):
        observations = [
            quote_snapshot("2026-12-09T10:15:05Z", "99.40", "99.50",
                           quote_timestamp="2026-12-09T10:15:00Z"),
            quote_snapshot("2026-12-09T10:15:00Z", "99.4", "99.5"),
            quote_snapshot("2026-12-09T10:20:00Z", "94", "94.1"),
            quote_snapshot("2026-12-09T10:20:02Z", "101", "101.1",
                           quote_timestamp="2026-12-09T10:20:00Z"),
            quote_snapshot("2026-12-09T10:30:00Z", "110.5", "110.6"),
        ]
        report = align_signal_quote_evidence([make_signal()], observations)
        self.assertEqual(report["conflicting_quote_timestamps_by_asset"], {"AAPL": 1})
        result = report["results"][0]
        self.assertEqual(result["entry_observation"]["captured_at"], "2026-12-09T10:15:00+00:00")
        self.assertEqual(result["status"], "TARGET_LEVEL_OBSERVED")

    def test_exact_expiry_capture_is_outside_entry_window(self):
        quote = quote_snapshot(
            "2026-12-09T11:00:00Z", "99.4", "99.5",
            quote_timestamp="2026-12-09T10:59:59Z",
        )
        result = align_signal_quote_evidence([make_signal()], [quote])["results"][0]
        self.assertEqual(result["status"], "NO_FRESH_QUOTE_COVERAGE")

    def test_earliest_available_entry_wins_and_pre_entry_bid_cannot_close_it(self):
        quotes = [
            quote_snapshot("2026-12-09T10:15:15Z", "99.4", "99.5",
                           quote_timestamp="2026-12-09T10:15:00Z"),
            quote_snapshot("2026-12-09T10:15:10Z", "99.5", "99.6",
                           quote_timestamp="2026-12-09T10:15:08Z"),
            quote_snapshot("2026-12-09T10:15:12Z", "94", "94.1",
                           quote_timestamp="2026-12-09T10:15:09Z"),
            quote_snapshot("2026-12-09T10:16:00Z", "110.5", "110.6"),
        ]
        result = align_signal_quote_evidence([make_signal()], quotes)["results"][0]
        self.assertEqual(result["entry_observation"]["ask"], "99.6")
        self.assertEqual(result["status"], "TARGET_LEVEL_OBSERVED")
        self.assertEqual(result["exit_observation"]["bid"], "110.5")

    def test_exit_quote_captured_after_monitoring_expiry_cannot_create_exit_touch(self):
        snapshots = [
            quote_snapshot("2026-12-09T10:15:00+00:00", "99.4", "99.5"),
            quote_snapshot(
                "2026-12-09T12:00:10+00:00",
                "110.5",
                "110.6",
                quote_timestamp="2026-12-09T12:00:00+00:00",
            ),
        ]
        report = align_signal_quote_evidence([make_signal()], snapshots)
        self.assertEqual(
            report["results"][0]["status"],
            "NO_POST_ENTRY_QUOTE_COVERAGE",
        )
        self.assertEqual(report["counts"]["exit_level_observed"], 0)

    def test_short_or_invalid_signal_is_rejected(self):
        report = align_signal_quote_evidence(
            [make_signal(direction="SHORT")],
            [quote_snapshot("2026-12-09T10:15:00+00:00", "99.4", "99.5")],
        )
        self.assertEqual(report["results"][0]["status"], "UNSUPPORTED_OR_INVALID_SIGNAL")
        self.assertEqual(report["counts"]["unsupported_or_invalid_signal"], 1)

    def test_missing_quote_window_is_reported_as_insufficient_coverage(self):
        report = align_signal_quote_evidence([make_signal()], [])
        self.assertEqual(report["results"][0]["status"], "NO_FRESH_QUOTE_COVERAGE")
        self.assertEqual(report["counts"]["insufficient_quote_coverage"], 1)

    def test_entry_without_later_quotes_reports_missing_exit_coverage(self):
        snapshots = [
            quote_snapshot("2026-12-09T10:15:00+00:00", "99.4", "99.5"),
        ]
        report = align_signal_quote_evidence([make_signal()], snapshots)
        self.assertEqual(
            report["results"][0]["status"],
            "NO_POST_ENTRY_QUOTE_COVERAGE",
        )
        self.assertEqual(report["counts"]["no_post_entry_quote_coverage"], 1)

    def test_stop_level_is_observed_on_bid_not_ask(self):
        snapshots = [
            quote_snapshot("2026-12-09T10:15:00+00:00", "99.4", "99.5"),
            quote_snapshot("2026-12-09T10:30:00+00:00", "94.8", "95.0"),
        ]
        report = align_signal_quote_evidence([make_signal()], snapshots)
        result = report["results"][0]
        self.assertEqual(result["status"], "STOP_LEVEL_OBSERVED")
        self.assertEqual(result["exit_observation"]["bid"], "94.8")


if __name__ == "__main__":
    unittest.main()
