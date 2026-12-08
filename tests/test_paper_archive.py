import copy
import unittest

from paper_archive import (
    build_archive_manifest,
    build_archive_record,
    verify_archive_manifest,
    verify_archive_record,
)


def closed_trade(signal_id="signal-1"):
    return {
        "signal_id": signal_id,
        "asset": "BTC",
        "timeframe": "15m",
        "status": "CLOSED",
        "entry_fill_price": 100.0,
        "exit_fill_price": 110.0,
        "quantity": 0.1,
        "gross_pnl_usd": 1.0,
        "result_r": 0.4,
        "risk_budget_usd": 2.5,
        "exit_timestamp": "2026-12-08T10:15:00+00:00",
        "signal_evidence": {"score": 82},
        "entry_bar": {"timestamp": "2026-12-08T10:00:00+00:00"},
        "exit_bar": {"timestamp": "2026-12-08T10:15:00+00:00"},
    }


class PaperArchiveEnvelopeTests(unittest.TestCase):
    def test_record_is_deterministic_and_detached(self):
        trade = closed_trade()
        first = build_archive_record("paper_forward", "signal-1", trade)
        second = build_archive_record("paper_forward", "signal-1", trade)
        self.assertEqual(first, second)
        trade["signal_evidence"]["score"] = 1
        self.assertEqual(first["trade"]["signal_evidence"]["score"], 82)
        self.assertTrue(verify_archive_record(first))

    def test_record_detects_trade_tampering(self):
        record = build_archive_record("paper_forward", "signal-1", closed_trade())
        record["trade"]["gross_pnl_usd"] = 999.0
        with self.assertRaisesRegex(ValueError, "checksum"):
            verify_archive_record(record)

    def test_record_rejects_nonterminal_or_mismatched_trade(self):
        waiting = closed_trade()
        waiting["status"] = "WAITING"
        with self.assertRaisesRegex(ValueError, "CLOSED"):
            build_archive_record("paper_forward", "signal-1", waiting)
        with self.assertRaisesRegex(ValueError, "does not match"):
            build_archive_record("paper_forward", "other", closed_trade())

    def test_record_rejects_nonfinite_json_values(self):
        trade = closed_trade()
        trade["gross_pnl_usd"] = float("nan")
        with self.assertRaisesRegex(ValueError, "finite JSON"):
            build_archive_record("paper_forward", "signal-1", trade)

    def test_manifest_is_order_independent_and_verifies_exact_membership(self):
        records = [
            build_archive_record("paper_forward", "signal-1", closed_trade("signal-1")),
            build_archive_record("paper_forward", "signal-2", closed_trade("signal-2")),
        ]
        manifest = build_archive_manifest("paper_forward", records)
        reversed_manifest = build_archive_manifest("paper_forward", reversed(records))
        self.assertEqual(manifest, reversed_manifest)
        self.assertTrue(verify_archive_manifest(manifest, records))
        with self.assertRaisesRegex(ValueError, "count|membership"):
            verify_archive_manifest(manifest, records[:1])

    def test_manifest_rejects_mixed_ledgers_and_duplicate_records(self):
        record = build_archive_record("paper_forward", "signal-1", closed_trade())
        other = build_archive_record(
            "paper_forward_verified", "signal-2", closed_trade("signal-2")
        )
        with self.assertRaisesRegex(ValueError, "mix"):
            build_archive_manifest("paper_forward", [record, other])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            build_archive_manifest("paper_forward", [record, copy.deepcopy(record)])

    def test_archive_rejects_unchecksummed_extra_fields(self):
        record = build_archive_record("paper_forward", "signal-1", closed_trade())
        record["untrusted_extra"] = "not covered by checksum"
        with self.assertRaisesRegex(ValueError, "fields"):
            verify_archive_record(record)

    def test_manifest_detects_tampering(self):
        record = build_archive_record("paper_forward", "signal-1", closed_trade())
        manifest = build_archive_manifest("paper_forward", [record])
        manifest["record_count"] = 4
        with self.assertRaisesRegex(ValueError, "count"):
            verify_archive_manifest(manifest, [record])


if __name__ == "__main__":
    unittest.main()
