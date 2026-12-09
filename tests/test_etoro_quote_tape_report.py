import hashlib
import json
import unittest
from datetime import datetime, timezone

from etoro_quote_tape_report import summarize_quote_snapshots


def make_snapshot(captured_at, assets):
    snapshot = {
        "mode": "FORWARD_READ_ONLY_QUOTE_TAPE",
        "captured_at": captured_at,
        "account_data_accessed": False,
        "orders_submitted": False,
        "historical_replay": False,
        "assets": assets,
    }
    canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    snapshot["snapshot_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return snapshot


class QuoteTapeReportTests(unittest.TestCase):
    def test_spread_distribution_uses_only_fresh_realtime_quotes(self):
        snapshots = [
            make_snapshot("2026-12-09T10:00:00+00:00", {
                "AAPL": {"status": "FRESH_REALTIME", "actionable_quote": True, "spread_bps": "200", "quote_timestamp": "2026-12-09T09:59:59+00:00", "quote_age_seconds": 1, "bid": "99", "ask": "101"},
                "BTC": {"status": "LAST_SESSION_NOT_EXECUTABLE", "actionable_quote": False, "spread_bps": None},
            }),
            make_snapshot("2026-12-09T10:15:00+00:00", {
                "AAPL": {"status": "FRESH_REALTIME", "actionable_quote": True, "spread_bps": "100", "quote_timestamp": "2026-12-09T10:14:59+00:00", "quote_age_seconds": 1, "bid": "99.5", "ask": "100.5"},
                "BTC": {"status": "MISSING_QUOTE", "actionable_quote": False, "spread_bps": None},
            }),
        ]
        report = summarize_quote_snapshots(snapshots, min_samples=2)
        self.assertEqual(report["snapshot_count"], 2)
        self.assertEqual(report["mode"], "FORWARD_QUOTE_SPREAD_DISTRIBUTION")
        self.assertEqual(report["assets"]["AAPL"]["status"], "READY_FOR_SPREAD_REVIEW")
        self.assertEqual(report["assets"]["AAPL"]["median_spread_bps"], "150")
        self.assertEqual(report["assets"]["AAPL"]["p90_spread_bps"], "200")
        self.assertEqual(report["assets"]["BTC"]["fresh_realtime_samples"], 0)
        self.assertEqual(report["assets"]["BTC"]["last_session_not_executable"], 1)
        self.assertEqual(report["assets"]["BTC"]["missing_or_rejected"], 1)
        self.assertEqual(report["assets"]["BTC"]["status"], "INSUFFICIENT_SAMPLE")

    def test_duplicate_snapshot_ids_are_counted_once(self):
        snapshot = make_snapshot("2026-12-09T10:00:00+00:00", {
            "BTC": {"status": "FRESH_REALTIME", "actionable_quote": True, "spread_bps": "10", "quote_timestamp": "2026-12-09T09:59:59+00:00", "quote_age_seconds": 1, "bid": "99.95", "ask": "100.05"},
        })
        report = summarize_quote_snapshots([snapshot, snapshot], min_samples=2)
        self.assertEqual(report["snapshot_count"], 1)
        self.assertEqual(report["assets"]["BTC"]["fresh_realtime_samples"], 1)

    def test_snapshot_payload_tampering_is_rejected(self):
        snapshot = make_snapshot("2026-12-09T10:00:00+00:00", {
            "BTC": {"status": "FRESH_REALTIME", "actionable_quote": True, "spread_bps": "5"},
        })
        snapshot["assets"]["BTC"]["spread_bps"] = "500"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            summarize_quote_snapshots([snapshot])

    def test_quote_age_must_reconcile_to_capture_and_quote_timestamps(self):
        snapshot = make_snapshot("2026-12-09T10:00:00+00:00", {
            "AAPL": {
                "status": "FRESH_REALTIME",
                "actionable_quote": True,
                "spread_bps": "10",
                "quote_age_seconds": 1,
                "quote_timestamp": "2026-12-09T09:59:30+00:00",
                "bid": "99.95",
                "ask": "100.05",
            },
        })
        with self.assertRaisesRegex(ValueError, "does not reconcile"):
            summarize_quote_snapshots([snapshot])

    def test_invalid_or_negative_spreads_are_rejected(self):
        snapshot = make_snapshot("2026-12-09T10:00:00+00:00", {
            "BTC": {"status": "FRESH_REALTIME", "actionable_quote": True, "spread_bps": "-1", "quote_timestamp": "2026-12-09T09:59:59+00:00", "quote_age_seconds": 1, "bid": "99.95", "ask": "100.05"},
        })
        with self.assertRaisesRegex(ValueError, "non-negative"):
            summarize_quote_snapshots([snapshot])


if __name__ == "__main__":
    unittest.main()
