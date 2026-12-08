import copy
import json
import unittest

from paper_archive import (
    build_archive_manifest,
    build_archive_record,
    build_archive_segment_manifest,
    build_reconciled_archive_bundle,
    compact_reconciled_paper_state,
    verify_archive_manifest,
    verify_archive_record,
    verify_archive_manifest_chain,
    verify_archive_segment_manifest,
    verify_reconciled_archive_bundle,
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
        "entry_timestamp": "2026-12-08T10:00:00+00:00",
        "exit_timestamp": "2026-12-08T10:15:00+00:00",
        "exit_reason": "TARGET",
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

    def test_record_supports_both_isolated_timeframe_ledger_namespaces(self):
        for ledger_key, timeframe in (
            ("paper_forward_1d", "1d"),
            ("paper_forward_15m", "15m"),
        ):
            with self.subTest(ledger_key=ledger_key):
                trade = closed_trade()
                trade["timeframe"] = timeframe
                record = build_archive_record(
                    ledger_key, "signal-1", trade
                )
                self.assertEqual(record["ledger"], ledger_key)
                self.assertTrue(verify_archive_record(record))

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


def reconciled_paper_state(trade=None):
    trade = copy.deepcopy(trade or closed_trade())
    return {
        "schema_version": 1,
        "currency": "USD",
        "initial_capital_usd": 1000.0,
        "equity_usd": 1000.0 + trade["gross_pnl_usd"],
        "peak_equity_usd": max(1000.0, 1000.0 + trade["gross_pnl_usd"]),
        "realized_gross_pnl_usd": trade["gross_pnl_usd"],
        "realized_costs_usd": 0.0,
        "realized_net_pnl_usd": 0.0,
        "open_risk_usd": 0.0,
        "trades": {trade["signal_id"]: trade},
        "processed_bars": {},
        "costs_status": "NOT_INCLUDED_UNVERIFIED",
        "execution_mode": "PAPER_ONLY",
    }


class ReconciledPaperArchiveTests(unittest.TestCase):
    def test_bundle_requires_reconciled_paper_ledger(self):
        state = reconciled_paper_state()
        bundle = build_reconciled_archive_bundle("paper_forward", state)
        self.assertEqual(len(bundle["records"]), 1)
        self.assertTrue(
            verify_reconciled_archive_bundle("paper_forward", state, bundle)
        )

    def test_bundle_rejects_equity_or_realized_total_mismatch(self):
        state = reconciled_paper_state()
        state["equity_usd"] = 1000.0
        with self.assertRaisesRegex(ValueError, "equity"):
            build_reconciled_archive_bundle("paper_forward", state)
        state = reconciled_paper_state()
        state["realized_gross_pnl_usd"] = 7.0
        with self.assertRaisesRegex(ValueError, "realized_gross"):
            build_reconciled_archive_bundle("paper_forward", state)

    def test_bundle_rejects_non_paper_and_mismatched_trade_identity(self):
        state = reconciled_paper_state()
        state["execution_mode"] = "LIVE"
        with self.assertRaisesRegex(ValueError, "PAPER_ONLY"):
            build_reconciled_archive_bundle("paper_forward", state)
        state = reconciled_paper_state()
        state["trades"]["signal-1"]["signal_id"] = "forged"
        with self.assertRaisesRegex(ValueError, "key does not match"):
            build_reconciled_archive_bundle("paper_forward", state)


    def test_bundle_rejects_missing_entry_or_exit_evidence(self):
        state = reconciled_paper_state()
        del state["trades"]["signal-1"]["exit_bar"]
        with self.assertRaisesRegex(ValueError, "missing archival evidence"):
            build_reconciled_archive_bundle("paper_forward", state)

    def test_archive_rejects_boolean_schema_and_manifest_count(self):
        record = build_archive_record("paper_forward", "signal-1", closed_trade())
        record["archive_schema_version"] = True
        with self.assertRaisesRegex(ValueError, "schema"):
            verify_archive_record(record)
        record = build_archive_record("paper_forward", "signal-1", closed_trade())
        manifest = build_archive_manifest("paper_forward", [record])
        manifest["record_count"] = True
        with self.assertRaisesRegex(ValueError, "count"):
            verify_archive_manifest(manifest, [record])

    def test_bundle_verification_rejects_missing_or_tampered_records(self):
        state = reconciled_paper_state()
        bundle = build_reconciled_archive_bundle("paper_forward", state)
        tampered = copy.deepcopy(bundle)
        tampered["records"][0]["trade"]["gross_pnl_usd"] = 500.0
        with self.assertRaisesRegex(ValueError, "does not match"):
            verify_reconciled_archive_bundle("paper_forward", state, tampered)
        missing = {"manifest": bundle["manifest"], "records": []}
        with self.assertRaisesRegex(ValueError, "does not match"):
            verify_reconciled_archive_bundle("paper_forward", state, missing)


class PaperArchiveCompactionTests(unittest.TestCase):
    def test_compaction_preserves_all_paper_metrics_and_keeps_fill_reconciliation(self):
        from paper_forward import paper_portfolio_snapshot, paper_summary

        state = reconciled_paper_state()
        trade = state["trades"]["signal-1"]
        trade["signal_evidence"]["large_original_payload"] = "x" * 3000
        trade["entry_bar"]["provider_payload"] = "y" * 1500
        trade["exit_bar"]["provider_payload"] = "z" * 1500
        state["trades"]["waiting-1"] = {
            "signal_id": "waiting-1",
            "asset": "ETH",
            "timeframe": "15m",
            "status": "WAITING",
        }
        original = copy.deepcopy(state)
        bundle = build_reconciled_archive_bundle("paper_forward", state)

        compacted = compact_reconciled_paper_state(
            "paper_forward", state, bundle
        )

        self.assertEqual(paper_summary(original), paper_summary(compacted))
        self.assertEqual(
            paper_portfolio_snapshot(original),
            paper_portfolio_snapshot(compacted),
        )
        archived = compacted["trades"]["signal-1"]
        self.assertTrue(archived["archived"])
        self.assertEqual(archived["archive_id"], bundle["records"][0]["archive_id"])
        self.assertEqual(archived["entry_fill_price"], 100.0)
        self.assertEqual(archived["exit_fill_price"], 110.0)
        self.assertEqual(archived["quantity"], 0.1)
        self.assertNotIn("signal_evidence", archived)
        self.assertNotIn("entry_bar", archived)
        self.assertNotIn("exit_bar", archived)
        self.assertIn("waiting-1", compacted["trades"])
        self.assertEqual(
            bundle["records"][0]["trade"]["signal_evidence"]["large_original_payload"],
            "x" * 3000,
        )
        self.assertLess(
            len(json.dumps(compacted, sort_keys=True)),
            len(json.dumps(original, sort_keys=True)),
        )
        self.assertEqual(state, original, "compaction must not mutate its input")


    def test_compaction_preserves_multi_trade_drawdown_and_timeframe_groups(self):
        from paper_forward import paper_summary

        first = closed_trade("signal-1")
        second = closed_trade("signal-2")
        second.update({
            "asset": "ETH",
            "timeframe": "1d",
            "entry_fill_price": 200.0,
            "exit_fill_price": 190.0,
            "gross_pnl_usd": -1.0,
            "result_r": -0.4,
            "entry_timestamp": "2026-12-08T10:00:00+00:00",
            "exit_timestamp": "2026-12-08T10:15:00+00:00",
            "exit_reason": "STOP",
        })
        state = reconciled_paper_state(first)
        state["trades"]["signal-2"] = second
        state["realized_gross_pnl_usd"] = 0.0
        state["equity_usd"] = 1000.0
        state["peak_equity_usd"] = 1001.0
        bundle = build_reconciled_archive_bundle("paper_forward", state)

        compacted = compact_reconciled_paper_state(
            "paper_forward", state, bundle
        )

        self.assertEqual(paper_summary(state), paper_summary(compacted))
        self.assertEqual(len(bundle["records"]), 2)
        self.assertEqual(
            paper_summary(compacted)["by_timeframe"]["15m"]["closed_trades"], 1
        )
        self.assertEqual(
            paper_summary(compacted)["by_timeframe"]["1d"]["closed_trades"], 1
        )


    def test_append_only_manifest_chain_verifies_parent_and_exact_segments(self):
        first_record = build_archive_record(
            "paper_forward", "signal-1", closed_trade("signal-1")
        )
        second_record = build_archive_record(
            "paper_forward", "signal-2", closed_trade("signal-2")
        )
        with self.assertRaisesRegex(ValueError, "at least one record"):
            build_archive_segment_manifest("paper_forward", None, 0, [])
        first = build_archive_segment_manifest(
            "paper_forward", None, 0, [first_record]
        )
        second = build_archive_segment_manifest(
            "paper_forward", first["manifest_id"], 1, [second_record]
        )
        self.assertTrue(verify_archive_segment_manifest(first, [first_record]))
        result = verify_archive_manifest_chain(
            [first, second], [[first_record], [second_record]]
        )
        self.assertEqual(result["head_manifest_id"], second["manifest_id"])
        self.assertEqual(result["record_count"], 2)
        self.assertEqual(result["ledger"], "paper_forward")

    def test_manifest_chain_rejects_bad_parent_duplicate_or_wrong_record(self):
        first_record = build_archive_record(
            "paper_forward", "signal-1", closed_trade("signal-1")
        )
        second_record = build_archive_record(
            "paper_forward", "signal-2", closed_trade("signal-2")
        )
        first = build_archive_segment_manifest(
            "paper_forward", None, 0, [first_record]
        )
        wrong_parent = build_archive_segment_manifest(
            "paper_forward", "0" * 64, 1, [second_record]
        )
        with self.assertRaisesRegex(ValueError, "parent ID"):
            verify_archive_manifest_chain(
                [first, wrong_parent], [[first_record], [second_record]]
            )

        duplicate = build_archive_segment_manifest(
            "paper_forward", first["manifest_id"], 1, [first_record]
        )
        with self.assertRaisesRegex(ValueError, "duplicate"):
            verify_archive_manifest_chain(
                [first, duplicate], [[first_record], [first_record]]
            )

        tampered = copy.deepcopy(second_record)
        tampered["trade"]["gross_pnl_usd"] = 50
        valid_second = build_archive_segment_manifest(
            "paper_forward", first["manifest_id"], 1, [second_record]
        )
        with self.assertRaisesRegex(ValueError, "checksum"):
            verify_archive_manifest_chain(
                [first, valid_second], [[first_record], [tampered]]
            )


    def test_incremental_archive_segment_chains_after_prior_compaction(self):
        from paper_forward import paper_summary

        first_state = reconciled_paper_state()
        first_bundle = build_reconciled_archive_bundle(
            "paper_forward", first_state
        )
        first_compacted = compact_reconciled_paper_state(
            "paper_forward", first_state, first_bundle
        )
        self.assertEqual(first_compacted["archive_record_count"], 1)
        self.assertEqual(
            first_compacted["archive_manifest_id"],
            first_bundle["manifest"]["manifest_id"],
        )

        second_state = copy.deepcopy(first_compacted)
        second_trade = closed_trade("signal-2")
        second_trade.update({
            "asset": "ETH",
            "timeframe": "1d",
            "entry_fill_price": 200.0,
            "exit_fill_price": 190.0,
            "gross_pnl_usd": -1.0,
            "result_r": -0.4,
            "entry_timestamp": "2026-12-08T10:00:00+00:00",
            "exit_timestamp": "2026-12-08T10:15:00+00:00",
            "exit_reason": "STOP",
        })
        second_state["trades"]["signal-2"] = second_trade
        second_state["realized_gross_pnl_usd"] = 0.0
        second_state["equity_usd"] = 1000.0
        second_state["peak_equity_usd"] = 1001.0

        second_bundle = build_reconciled_archive_bundle(
            "paper_forward", second_state
        )
        self.assertEqual(len(second_bundle["records"]), 1)
        self.assertEqual(
            second_bundle["manifest"]["parent_manifest_id"],
            first_bundle["manifest"]["manifest_id"],
        )
        self.assertEqual(
            second_bundle["manifest"]["parent_record_count"], 1
        )
        self.assertEqual(
            second_bundle["manifest"]["total_record_count"], 2
        )
        self.assertEqual(
            second_bundle["records"][0]["signal_id"], "signal-2"
        )

        second_compacted = compact_reconciled_paper_state(
            "paper_forward", second_state, second_bundle
        )
        self.assertEqual(second_compacted["archive_record_count"], 2)
        self.assertEqual(
            second_compacted["archive_manifest_id"],
            second_bundle["manifest"]["manifest_id"],
        )
        self.assertTrue(second_compacted["trades"]["signal-1"]["archived"])
        self.assertTrue(second_compacted["trades"]["signal-2"]["archived"])
        self.assertEqual(
            paper_summary(second_state), paper_summary(second_compacted)
        )

    def test_already_archived_ledger_produces_no_empty_segment(self):
        state = reconciled_paper_state()
        first_bundle = build_reconciled_archive_bundle("paper_forward", state)
        compacted = compact_reconciled_paper_state(
            "paper_forward", state, first_bundle
        )
        empty_bundle = build_reconciled_archive_bundle(
            "paper_forward", compacted
        )
        self.assertIsNone(empty_bundle["manifest"])
        self.assertEqual(empty_bundle["records"], [])
        self.assertTrue(
            verify_reconciled_archive_bundle(
                "paper_forward", compacted, empty_bundle
            )
        )
        self.assertEqual(
            compact_reconciled_paper_state(
                "paper_forward", compacted, empty_bundle
            ),
            compacted,
        )

    def test_compaction_rejects_unverified_or_incomplete_archive_bundle(self):
        state = reconciled_paper_state()
        bundle = build_reconciled_archive_bundle("paper_forward", state)
        tampered = copy.deepcopy(bundle)
        tampered["records"][0]["trade"]["gross_pnl_usd"] = 99.0
        with self.assertRaisesRegex(ValueError, "does not match"):
            compact_reconciled_paper_state("paper_forward", state, tampered)

        missing = {"manifest": bundle["manifest"], "records": []}
        with self.assertRaisesRegex(ValueError, "does not match"):
            compact_reconciled_paper_state("paper_forward", state, missing)

    def test_partial_archive_segment_compacts_prefix_and_chains_remaining_trade(self):
        from paper_forward import paper_summary

        state = reconciled_paper_state()
        second = closed_trade("signal-2")
        second.update({
            "exit_fill_price": 95.0,
            "gross_pnl_usd": -0.5,
            "result_r": -0.2,
            "exit_reason": "STOP",
        })
        state["trades"]["signal-2"] = second
        state["realized_gross_pnl_usd"] = 0.5
        state["equity_usd"] = 1000.5
        state["peak_equity_usd"] = 1001.0

        complete = build_reconciled_archive_bundle("paper_forward", state)
        self.assertEqual(len(complete["records"]), 2)
        first_records = complete["records"][:1]
        first_manifest = build_archive_segment_manifest(
            "paper_forward", None, 0, first_records
        )
        first_bundle = {
            "manifest": first_manifest,
            "records": first_records,
        }

        self.assertTrue(
            verify_reconciled_archive_bundle("paper_forward", state, first_bundle)
        )
        first_compacted = compact_reconciled_paper_state(
            "paper_forward", state, first_bundle
        )
        self.assertEqual(first_compacted["archive_record_count"], 1)
        self.assertEqual(
            sum(bool(t.get("archived")) for t in first_compacted["trades"].values()),
            1,
        )
        self.assertEqual(paper_summary(state), paper_summary(first_compacted))

        second_bundle = build_reconciled_archive_bundle(
            "paper_forward", first_compacted
        )
        self.assertEqual(len(second_bundle["records"]), 1)
        self.assertEqual(
            second_bundle["manifest"]["parent_manifest_id"],
            first_manifest["manifest_id"],
        )
        self.assertEqual(second_bundle["manifest"]["parent_record_count"], 1)
        second_compacted = compact_reconciled_paper_state(
            "paper_forward", first_compacted, second_bundle
        )
        self.assertEqual(second_compacted["archive_record_count"], 2)
        self.assertTrue(
            all(t.get("archived") for t in second_compacted["trades"].values())
        )
        self.assertEqual(paper_summary(state), paper_summary(second_compacted))


if __name__ == "__main__":
    unittest.main()
