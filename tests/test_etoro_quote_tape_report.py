import hashlib
import json
import unittest
from datetime import datetime, timezone

from etoro_quote_tape_report import quote_snapshot_digest, summarize_quote_snapshots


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


class QuoteSnapshotDigestTests(unittest.TestCase):
    def test_digest_ignores_order_and_detects_changes_at_the_same_count(self):
        first = {"bid": "99.95", "ask": "100.05"}
        second = {"bid": "100.0", "ask": "100.10"}
        digest = quote_snapshot_digest([first, second])
        self.assertEqual(digest, quote_snapshot_digest([second, first]))
        self.assertNotEqual(digest, quote_snapshot_digest([first, {**second, "bid": "100.01"}]))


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
        self.assertEqual(report["assets"]["AAPL"]["status"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(report["assets"]["AAPL"]["pooled_diagnostic_statistics"]["median_spread_bps"], "150")
        self.assertEqual(report["assets"]["AAPL"]["pooled_diagnostic_statistics"]["p90_spread_bps"], "200")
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

    def test_distinct_snapshots_do_not_duplicate_or_resolve_conflicting_quotes(self):
        quote = {
            "status": "FRESH_REALTIME", "actionable_quote": True,
            "quote_timestamp": "2026-12-09T09:59:59Z", "quote_age_seconds": 1,
            "bid": "99.95", "ask": "100.05", "spread_bps": "10",
        }
        first = make_snapshot("2026-12-09T10:00:00+00:00", {"AAPL": quote})
        repeated = make_snapshot("2026-12-09T10:00:10+00:00", {
            "AAPL": {**quote, "quote_timestamp": "2026-12-09T10:59:59+01:00",
                     "quote_age_seconds": 11},
        })
        other_day = make_snapshot("2026-12-10T10:00:00+00:00", {
            "AAPL": {**quote, "quote_timestamp": "2026-12-10T09:59:59Z"},
        })
        report = summarize_quote_snapshots([first, repeated, other_day], min_samples=3)
        asset = report["assets"]["AAPL"]
        self.assertEqual(asset["fresh_realtime_captures"], 3)
        self.assertEqual(asset["pooled_diagnostic_statistics"]["fresh_realtime_samples"], 2)
        self.assertEqual(asset["pooled_diagnostic_statistics"]["fresh_quote_days_utc"], 2)
        self.assertEqual(asset["status"], "INSUFFICIENT_SAMPLE")

        conflict = make_snapshot("2026-12-09T10:00:20+00:00", {
            "AAPL": {**quote, "quote_age_seconds": 21,
                     "bid": "199.90", "ask": "200.10"},
        })
        report = summarize_quote_snapshots([first, repeated, other_day, conflict])
        asset = report["assets"]["AAPL"]
        self.assertEqual(asset["conflicting_quote_timestamps"], 1)
        self.assertEqual(asset["pooled_diagnostic_statistics"]["fresh_realtime_samples"], 1)
        self.assertEqual(asset["pooled_diagnostic_statistics"]["fresh_quote_days_utc"], 1)
        self.assertEqual(asset["pooled_diagnostic_statistics"]["median_spread_bps"], "10")

    def test_session_coverage_distinguishes_early_close_holiday_and_continuous_assets(self):
        missing = {"status": "MISSING_QUOTE", "actionable_quote": False}
        fresh = {
            "status": "FRESH_REALTIME", "actionable_quote": True,
            "quote_timestamp": "2026-11-27T17:59:58Z", "quote_age_seconds": 1,
            "bid": "99.95", "ask": "100.05", "spread_bps": "10",
        }
        snapshots = [
            make_snapshot("2026-11-27T17:59:59Z", {"AAPL": fresh, "BTC": missing}),
            make_snapshot("2026-11-27T18:00:00Z", {"AAPL": missing, "BTC": missing}),
            make_snapshot("2026-12-25T16:00:00Z", {"AAPL": missing, "UNKNOWN": missing}),
        ]
        report = summarize_quote_snapshots(snapshots)
        stock = report["assets"]["AAPL"]["coverage_by_capture_session"]
        self.assertEqual(stock["regular"]["fresh_realtime_captures"], 1)
        self.assertEqual(stock["outside_regular"]["missing_or_rejected"], 2)
        crypto = report["assets"]["BTC"]["coverage_by_capture_session"]
        self.assertEqual(crypto["continuous"]["missing_or_rejected"], 2)
        unknown = report["assets"]["UNKNOWN"]["coverage_by_capture_session"]
        self.assertEqual(unknown["unknown"]["captures"], 1)

    def test_spread_stratification_uses_quote_time_and_its_own_sample_count(self):
        quote = {
            "status": "FRESH_REALTIME", "actionable_quote": True,
            "quote_timestamp": "2026-11-27T17:59:59Z", "quote_age_seconds": 1,
            "bid": "99.95", "ask": "100.05", "spread_bps": "10",
        }
        snapshots = [
            make_snapshot("2026-11-27T18:00:00Z", {"AAPL": quote}),
            make_snapshot("2026-11-27T18:00:02Z", {
                "AAPL": {**quote, "quote_timestamp": "2026-11-27T18:00:01Z",
                         "bid": "99.5", "ask": "100.5", "spread_bps": "100"},
            }),
        ]
        asset = summarize_quote_snapshots(snapshots, min_samples=2)["assets"]["AAPL"]
        self.assertEqual(asset["status"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(asset["review_quote_session"], "regular")
        self.assertEqual(asset["median_spread_bps"], "10")
        self.assertEqual(asset["pooled_diagnostic_statistics"]["median_spread_bps"], "55")
        self.assertEqual(asset["coverage_by_capture_session"]["outside_regular"]["captures"], 2)

        stats = asset["spread_statistics_by_quote_session"]
        self.assertEqual(stats["regular"]["fresh_realtime_samples"], 1)
        self.assertEqual(stats["regular"]["median_spread_bps"], "10")
        self.assertEqual(stats["regular"]["status"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(stats["outside_regular"]["median_spread_bps"], "100")

    def test_review_uses_known_session_and_rejects_unknown_calendar(self):
        quote = {
            "status": "FRESH_REALTIME", "actionable_quote": True,
            "quote_timestamp": "2026-12-09T15:59:59Z", "quote_age_seconds": 1,
            "bid": "99.95", "ask": "100.05", "spread_bps": "10",
        }
        report = summarize_quote_snapshots([make_snapshot(
            "2026-12-09T16:00:00Z", {symbol: quote for symbol in ("AAPL", "BTC", "UNKNOWN")}
        )], min_samples=1)
        self.assertEqual(report["schema_version"], 2)
        for symbol, session in (("AAPL", "regular"), ("BTC", "continuous")):
            asset = report["assets"][symbol]
            self.assertEqual(asset["review_quote_session"], session)
            self.assertEqual(asset["status"], "READY_FOR_SPREAD_REVIEW")
            self.assertEqual(asset["fresh_realtime_samples"], 1)
        self.assertEqual(report["assets"]["UNKNOWN"]["status"], "UNKNOWN_MARKET_SESSION")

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
