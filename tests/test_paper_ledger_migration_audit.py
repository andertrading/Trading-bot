import copy
import unittest

from paper_forward import new_paper_state
from paper_ledger_migration_audit import audit_legacy_state


class ArchiveStoreStub:
    def __init__(self, error=None):
        self.error = error
        self.calls = []
        self.chain_calls = []

    def verify_committed_archive_chain(self, ledger_key, head_manifest_id):
        self.chain_calls.append((ledger_key, head_manifest_id))
        if self.error:
            raise self.error
        if head_manifest_id is not None:
            raise AssertionError("missing-ledger audit must not assume a manifest head")
        return {"segment_count": 0, "record_count": 0}

    def verify_paper_state_archive(self, ledger_key, ledger):
        self.calls.append(ledger_key)
        if self.error:
            raise self.error
        return {
            "status": "PAPER_STATE_ARCHIVE_VERIFIED",
            "segment_count": 0,
            "record_count": 0,
        }


class PaperLedgerMigrationAuditTests(unittest.TestCase):
    def test_pristine_legacy_books_are_reported_without_history(self):
        state = {
            "schema_version": 1,
            "signals": {},
            "paper_forward": new_paper_state(),
            "paper_forward_verified": new_paper_state(),
        }
        archive = ArchiveStoreStub()

        report = audit_legacy_state(state, archive)

        self.assertEqual(report["audit_mode"], "READ_ONLY")
        self.assertFalse(report["writes_performed"])
        self.assertEqual(report["migration_readiness"], "NO_LEGACY_PAPER_HISTORY")
        self.assertTrue(report["legacy_ledgers"]["paper_forward"]["pristine"])
        self.assertEqual(
            archive.calls,
            ["paper_forward", "paper_forward_verified"],
        )

    def test_unclassified_trades_and_orphan_cursors_block_attribution(self):
        ledger = new_paper_state()
        ledger["trades"]["unknown-timeframe"] = {
            "signal_id": "unknown-timeframe",
            "asset": "BTC",
            "timeframe": "weekly",
            "status": "CLOSED",
            "gross_pnl_usd": 12.0,
        }
        ledger["processed_bars"]["orphan-cursor"] = "2026-12-01T00:00:00+00:00"
        state = {
            "schema_version": 1,
            "signals": {},
            "paper_forward": ledger,
        }
        archive = ArchiveStoreStub()

        report = audit_legacy_state(state, archive)
        result = report["legacy_ledgers"]["paper_forward"]

        self.assertEqual(report["migration_readiness"], "BLOCKED_REQUIRES_MANUAL_RECONCILIATION")
        self.assertEqual(result["unclassified_trade_count"], 1)
        self.assertEqual(result["orphan_processed_cursor_count"], 1)
        self.assertIn("trades_with_missing_or_unsupported_timeframe", result["blockers"])
        self.assertIn("processed_cursor_without_trade", result["blockers"])

    def test_signal_trade_timeframe_mismatch_blocks_attribution(self):
        ledger = new_paper_state()
        ledger["trades"]["signal-1"] = {
            "signal_id": "signal-1",
            "asset": "BTC",
            "timeframe": "1d",
            "status": "WAITING",
        }
        state = {
            "schema_version": 1,
            "signals": {
                "signal-1": {
                    "signal_id": "signal-1",
                    "asset": "BTC",
                    "timeframe": "15m",
                }
            },
            "paper_forward": ledger,
        }

        report = audit_legacy_state(state, ArchiveStoreStub())
        result = report["legacy_ledgers"]["paper_forward"]

        self.assertEqual(result["signal_timeframe_mismatch_count"], 1)
        self.assertIn("signal_trade_timeframe_mismatch", result["blockers"])

    def test_archive_verification_failure_is_a_blocker(self):
        ledger = new_paper_state()
        ledger["peak_equity_usd"] = 1010.0
        state = {
            "schema_version": 1,
            "signals": {},
            "paper_forward": ledger,
        }

        report = audit_legacy_state(
            state, ArchiveStoreStub(error=ValueError("archive chain mismatch"))
        )
        result = report["legacy_ledgers"]["paper_forward"]

        self.assertEqual(result["archive"]["status"], "INVALID")
        self.assertIn("archive_chain_invalid:ValueError", result["blockers"])
        self.assertNotEqual(report["migration_readiness"], "NO_LEGACY_PAPER_HISTORY")

    def test_missing_legacy_ledger_still_checks_for_orphan_archive_head(self):
        state = {"schema_version": 1, "signals": {}}
        archive = ArchiveStoreStub(error=ValueError("archive head exists"))

        report = audit_legacy_state(state, archive)

        self.assertEqual(
            report["migration_readiness"],
            "BLOCKED_REQUIRES_MANUAL_RECONCILIATION",
        )
        self.assertEqual(
            archive.chain_calls,
            [("paper_forward", None), ("paper_forward_verified", None)],
        )
        self.assertIn(
            "orphan_or_invalid_archive_chain:ValueError",
            report["legacy_ledgers"]["paper_forward"]["blockers"],
        )

    def test_audit_does_not_mutate_loaded_state(self):
        ledger = new_paper_state()
        state = {
            "schema_version": 1,
            "signals": {},
            "paper_forward": ledger,
        }
        before = copy.deepcopy(state)

        audit_legacy_state(state, ArchiveStoreStub())

        self.assertEqual(state, before)


if __name__ == "__main__":
    unittest.main()
