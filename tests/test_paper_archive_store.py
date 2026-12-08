import copy
import hashlib
import json
import unittest
from urllib.parse import unquote
from unittest.mock import patch

from paper_archive import (
    build_archive_manifest,
    build_archive_record,
    build_archive_segment_manifest,
    build_reconciled_archive_bundle,
)
from paper_archive_store import ArchiveFinalizeConflict, UpstashPaperArchiveStore
from signal_lifecycle import UpstashSignalStateStore


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def closed_trade(signal_id):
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


def archive_bundle(count=1):
    records = [
        build_archive_record(
            "paper_forward", f"signal-{index}", closed_trade(f"signal-{index}")
        )
        for index in range(1, count + 1)
    ]
    return {
        "manifest": build_archive_manifest("paper_forward", records),
        "records": records,
    }


def fake_upstash(remote, *, fail_on_call=None, corrupt_read_key=None):
    state = {"calls": 0, "created": 0, "gets": 0}

    def fake_post(url, data=None, **kwargs):
        command = json.loads(data)
        if (
            len(command) != 5
            or command[0] != "EVAL"
            or command[2] != 1
        ):
            raise AssertionError("unexpected archive EVAL command")
        state["calls"] += 1
        if fail_on_call == state["calls"]:
            raise RuntimeError("simulated interruption")
        _, script, _, key, raw_value = command
        if "SET', KEYS[1], ARGV[1]" not in script:
            raise AssertionError("archive write is not atomic")
        existing = remote.get(key)
        if existing is None:
            remote[key] = raw_value
            state["created"] += 1
            return FakeResponse({"result": 1})
        if existing == raw_value:
            return FakeResponse({"result": 2})
        return FakeResponse({"result": -1})

    def fake_get(url, **kwargs):
        state["gets"] += 1
        key = unquote(url.split("/get/", 1)[1])
        value = remote.get(key)
        if corrupt_read_key == key and value is not None:
            value = value + " "
        return FakeResponse({"result": value})

    return fake_get, fake_post, state




def empty_paper_state():
    return {
        "schema_version": 1,
        "currency": "USD",
        "initial_capital_usd": 1000.0,
        "equity_usd": 1000.0,
        "peak_equity_usd": 1000.0,
        "realized_gross_pnl_usd": 0.0,
        "realized_costs_usd": 0.0,
        "realized_net_pnl_usd": 0.0,
        "open_risk_usd": 0.0,
        "trades": {},
        "processed_bars": {},
        "costs_status": "NOT_INCLUDED_UNVERIFIED",
        "execution_mode": "PAPER_ONLY",
    }


def finalization_source():
    trade = closed_trade("signal-1")
    paper = empty_paper_state()
    paper["trades"] = {"signal-1": trade}
    paper["equity_usd"] = 1001.0
    paper["peak_equity_usd"] = 1001.0
    paper["realized_gross_pnl_usd"] = 1.0
    return {
        "schema_version": 1,
        "signals": {"keep": {"signal_id": "keep", "status": "PENDING"}},
        "paper_forward": paper,
        "paper_forward_verified": empty_paper_state(),
    }


def fake_finalization_backend(remote, *, mutate_before_finalize=None, lose_response_once=False):
    state = {"lost": False, "finalize_calls": 0}

    def fake_get(url, **kwargs):
        key = unquote(url.split("/get/", 1)[1])
        return FakeResponse({"result": remote.get(key)})

    def fake_post(url, data=None, **kwargs):
        command = json.loads(data)
        if command[0] != "EVAL":
            raise AssertionError("only EVAL is expected")
        script = command[1]
        numkeys = command[2]
        keys = command[3:3 + numkeys]
        args = command[3 + numkeys:]

        if "PAPER_ARCHIVE_FINALIZE_V1" not in script:
            if len(keys) != 1 or len(args) != 1:
                raise AssertionError("unexpected immutable put command")
            key, raw_value = keys[0], args[0]
            existing = remote.get(key)
            if existing is None:
                remote[key] = raw_value
                return FakeResponse({"result": 1})
            if existing == raw_value:
                return FakeResponse({"result": 2})
            return FakeResponse({"result": -1})

        state["finalize_calls"] += 1
        source_key, head_key, manifest_key, commit_key = keys[:4]
        source_digest, expected_parent, manifest_digest, commit_raw, new_head, compacted_raw = args[:6]

        prior_commit = remote.get(commit_key)
        if prior_commit is not None:
            if prior_commit == commit_raw:
                return FakeResponse({"result": 2})
            return FakeResponse({"result": -1})

        if mutate_before_finalize is not None:
            mutate_before_finalize(remote, source_key)

        current_source = remote.get(source_key)
        if (
            current_source is None
            or hashlib.sha1(current_source.encode("utf-8")).hexdigest() != source_digest
        ):
            return FakeResponse({"result": 0})

        current_head = remote.get(head_key)
        missing = "__TRADING_BOT_STATE_MISSING__"
        if expected_parent == missing:
            if current_head is not None:
                return FakeResponse({"result": 0})
        else:
            if current_head != expected_parent:
                return FakeResponse({"result": 0})
            parent_commit_raw = remote.get(keys[4])
            if parent_commit_raw is None:
                return FakeResponse({"result": -1})
            try:
                parent_commit = json.loads(parent_commit_raw)
            except json.JSONDecodeError:
                return FakeResponse({"result": -1})
            if parent_commit.get("manifest_id") != expected_parent:
                return FakeResponse({"result": -1})

        manifest_raw = remote.get(manifest_key)
        if (
            manifest_raw is None
            or hashlib.sha1(manifest_raw.encode("utf-8")).hexdigest() != manifest_digest
        ):
            return FakeResponse({"result": -1})

        record_keys = keys[5:]
        record_digests = args[6:]
        if len(record_keys) != len(record_digests):
            raise AssertionError("record key/digest count mismatch")
        for key, expected_digest in zip(record_keys, record_digests):
            raw_record = remote.get(key)
            if (
                raw_record is None
                or hashlib.sha1(raw_record.encode("utf-8")).hexdigest() != expected_digest
            ):
                return FakeResponse({"result": -1})

        remote[head_key] = new_head
        remote[source_key] = compacted_raw
        remote[commit_key] = commit_raw
        if lose_response_once and not state["lost"]:
            state["lost"] = True
            raise RuntimeError("simulated lost response after commit")
        return FakeResponse({"result": 1})

    return fake_get, fake_post, state


class UpstashPaperArchiveStoreTests(unittest.TestCase):


    def test_oversized_atomic_finalize_fails_before_archive_staging(self):
        source = finalization_source()
        source_raw = json.dumps(source, sort_keys=True, separators=(",", ":"))
        bundle = build_reconciled_archive_bundle(
            "paper_forward", source["paper_forward"]
        )
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io",
            "test-token",
            max_request_bytes=1,
        )
        with patch.object(store, "stage_bundle") as stage_mock:
            with self.assertRaisesRegex(ValueError, "finalization exceeds"):
                store.finalize_bundle(bundle, source_raw, "paper_forward", allow_source_compaction=True)
        stage_mock.assert_not_called()


    def test_plan_next_archive_segment_is_offline_and_reports_exact_request_sizes(self):
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "token"
        )
        source_raw = store._canonical_json(finalization_source())
        with patch("paper_archive_store.requests.get") as get, patch(
            "paper_archive_store.requests.post"
        ) as post:
            plan = store.plan_next_archive_segment(
                source_raw, "paper_forward"
            )
        get.assert_not_called()
        post.assert_not_called()
        self.assertEqual(plan["record_count"], 1)
        self.assertEqual(plan["remaining_record_count"], 0)
        self.assertGreater(plan["largest_stage_write_request_bytes"], 0)
        self.assertGreater(plan["finalization_request_bytes"], 0)
        self.assertEqual(
            plan["largest_request_bytes"],
            max(
                plan["largest_stage_write_request_bytes"],
                plan["finalization_request_bytes"],
            ),
        )
        self.assertLessEqual(
            plan["largest_request_bytes"], plan["max_request_bytes"]
        )

    def test_plan_next_archive_segment_splits_prefix_and_reloads_parent_chain(self):
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "token"
        )
        source = finalization_source()
        second = closed_trade("signal-2")
        second.update({
            "exit_fill_price": 95.0,
            "gross_pnl_usd": -0.5,
            "result_r": -0.2,
            "exit_reason": "STOP",
        })
        source["paper_forward"]["trades"]["signal-2"] = second
        source["paper_forward"]["equity_usd"] = 1000.5
        source["paper_forward"]["peak_equity_usd"] = 1001.0
        source["paper_forward"]["realized_gross_pnl_usd"] = 0.5
        source_raw = store._canonical_json(source)

        original_estimate = store.estimate_bundle

        def force_one_record_per_segment(bundle):
            estimate = original_estimate(bundle)
            if len(bundle["records"]) > 1:
                estimate["within_stage_write_request_limit"] = False
            return estimate

        store.estimate_bundle = force_one_record_per_segment
        with patch("paper_archive_store.requests.get") as get, patch(
            "paper_archive_store.requests.post"
        ) as post:
            first_plan = store.plan_next_archive_segment(
                source_raw, "paper_forward"
            )
            first_prepared = store._prepare_finalize_request(
                first_plan["bundle"], source_raw, "paper_forward"
            )
            second_plan = store.plan_next_archive_segment(
                first_prepared["compacted_state_raw"], "paper_forward"
            )
        get.assert_not_called()
        post.assert_not_called()
        self.assertEqual(first_plan["record_count"], 1)
        self.assertEqual(first_plan["remaining_record_count"], 1)
        self.assertEqual(second_plan["record_count"], 1)
        self.assertEqual(second_plan["remaining_record_count"], 0)
        self.assertEqual(
            second_plan["bundle"]["manifest"]["parent_manifest_id"],
            first_plan["bundle"]["manifest"]["manifest_id"],
        )
        self.assertEqual(
            second_plan["bundle"]["manifest"]["parent_record_count"], 1
        )

    def test_plan_next_archive_segment_fails_closed_when_one_record_cannot_fit(self):
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "token", max_request_bytes=1
        )
        source_raw = store._canonical_json(finalization_source())
        with patch("paper_archive_store.requests.get") as get, patch(
            "paper_archive_store.requests.post"
        ) as post:
            with self.assertRaisesRegex(ValueError, "even one archive record"):
                store.plan_next_archive_segment(
                    source_raw, "paper_forward"
                )
        get.assert_not_called()
        post.assert_not_called()

    def test_estimate_bundle_reports_bytes_and_command_budget_without_network(self):
        bundle = archive_bundle(2)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        estimate = store.estimate_bundle(bundle)
        self.assertEqual(estimate["record_count"], 2)
        self.assertEqual(estimate["estimated_total_commands"], 11)
        self.assertEqual(
            estimate["estimated_archive_data_bytes"],
            estimate["record_data_bytes"] + estimate["manifest_data_bytes"],
        )
        self.assertTrue(estimate["within_stage_write_request_limit"])

        tiny_limit_store = UpstashPaperArchiveStore(
            "https://example.upstash.io",
            "test-token",
            max_request_bytes=1,
        )
        tiny_estimate = tiny_limit_store.estimate_bundle(bundle)
        self.assertFalse(tiny_estimate["within_stage_write_request_limit"])

    def test_signal_state_budget_measurement_is_read_only(self):
        raw = json.dumps(
            {"schema_version": 1, "signals": {"x": {"status": "PENDING"}}},
            sort_keys=True,
            separators=(",", ":"),
        )

        def fake_get(url, **kwargs):
            return FakeResponse({"result": raw})

        store = UpstashSignalStateStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post"
        ) as post_mock:
            report = store.measure_state_write_budget()
        self.assertEqual(report["status"], "OK")
        self.assertEqual(report["state_bytes"], len(raw.encode("utf-8")))
        self.assertGreater(
            report["estimated_cas_request_bytes"], report["state_bytes"]
        )
        post_mock.assert_not_called()

    def test_signal_state_budget_reports_over_limit_without_writing(self):
        raw = json.dumps(
            {"schema_version": 1, "signals": {"x": {"status": "PENDING"}}},
            sort_keys=True,
            separators=(",", ":"),
        )

        def fake_get(url, **kwargs):
            return FakeResponse({"result": raw})

        store = UpstashSignalStateStore(
            "https://example.upstash.io",
            "test-token",
            max_request_bytes=1,
        )
        with patch("signal_lifecycle.requests.get", side_effect=fake_get), patch(
            "signal_lifecycle.requests.post"
        ) as post_mock:
            report = store.measure_state_write_budget()
        self.assertEqual(report["status"], "OVER_LIMIT")
        post_mock.assert_not_called()

    def test_archive_store_rejects_unsafe_connection_configuration(self):
        invalid_configs = [
            {"url": "http://example.upstash.io"},
            {"url": "https://"},
            {"namespace": ":"},
            {"namespace": "bad/name"},
            {"timeout": float("nan")},
            {"timeout": float("inf")},
            {"token": 123},
        ]
        for overrides in invalid_configs:
            with self.subTest(overrides=overrides):
                kwargs = {
                    "url": "https://example.upstash.io",
                    "token": "test-token",
                }
                kwargs.update(overrides)
                with self.assertRaises(ValueError):
                    UpstashPaperArchiveStore(**kwargs)

    def test_archive_audit_rejects_invalid_ledger_names_without_network(self):
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get") as get_mock:
            with self.assertRaisesRegex(ValueError, "unsupported paper ledger"):
                store.verify_committed_archive_chain([], None)
            with self.assertRaisesRegex(ValueError, "unsupported paper ledger"):
                store.verify_paper_state_archive([], empty_paper_state())
        get_mock.assert_not_called()

    def test_archive_audit_accepts_isolated_timeframe_ledgers_without_writes(self):
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )

        def fake_get(url, **kwargs):
            return FakeResponse({"result": None})

        isolated_keys = (
            "paper_forward_1d",
            "paper_forward_1d_verified",
            "paper_forward_15m",
            "paper_forward_15m_verified",
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get) as get_mock, patch(
            "paper_archive_store.requests.post"
        ) as post_mock:
            for ledger_key in isolated_keys:
                with self.subTest(ledger_key=ledger_key):
                    result = store.verify_paper_state_archive(
                        ledger_key, empty_paper_state()
                    )
                    self.assertEqual(
                        result["status"], "PAPER_STATE_ARCHIVE_VERIFIED"
                    )
                    self.assertEqual(result["record_count"], 0)

        self.assertEqual(get_mock.call_count, len(isolated_keys))
        post_mock.assert_not_called()

    def test_archive_staging_is_denied_without_explicit_opt_in(self):
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get") as get_mock, patch(
            "paper_archive_store.requests.post"
        ) as post_mock:
            with self.assertRaisesRegex(
                PermissionError, "allow_archive_writes=True"
            ):
                store.stage_bundle({})

        get_mock.assert_not_called()
        post_mock.assert_not_called()

    def test_source_compaction_is_denied_without_explicit_opt_in(self):
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get") as get_mock, patch(
            "paper_archive_store.requests.post"
        ) as post_mock:
            with self.assertRaisesRegex(
                PermissionError, "allow_source_compaction=True"
            ):
                store.finalize_bundle({}, "{}", "paper_forward")

        get_mock.assert_not_called()
        post_mock.assert_not_called()

    def test_stage_bundle_writes_records_before_manifest_and_is_idempotent(self):
        remote = {}
        fake_get, fake_post, state = fake_upstash(remote)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            first = store.stage_bundle(archive_bundle(2), allow_archive_writes=True)
            created_after_first = state["created"]
            second = store.stage_bundle(archive_bundle(2), allow_archive_writes=True)

        self.assertEqual(first["status"], "STAGED_AND_READ_BACK_VERIFIED")
        self.assertEqual(first["record_count"], 2)
        self.assertEqual(created_after_first, 3)
        self.assertEqual(state["created"], created_after_first)
        self.assertEqual(
            second["record_write_results"],
            ["ALREADY_PRESENT_IDENTICAL", "ALREADY_PRESENT_IDENTICAL"],
        )
        self.assertEqual(second["manifest_write_result"], "ALREADY_PRESENT_IDENTICAL")
        self.assertEqual(state["gets"], 6)

    def test_conflicting_existing_record_fails_before_manifest_write(self):
        bundle = archive_bundle()
        record = bundle["records"][0]
        key = (
            "tradingbot:paper-archive:v1:paper_forward:record:"
            + record["archive_id"]
        )
        remote = {key: '{"different":"record"}'}
        fake_get, fake_post, _ = fake_upstash(remote)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            with self.assertRaisesRegex(ValueError, "different content"):
                store.stage_bundle(bundle, allow_archive_writes=True)

        self.assertEqual(set(remote), {key})

    def test_interrupted_staging_can_be_retried_without_duplicate_or_loss(self):
        bundle = archive_bundle(2)
        remote = {}
        fake_get, fake_post, state = fake_upstash(remote, fail_on_call=2)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            with self.assertRaisesRegex(RuntimeError, "interruption"):
                store.stage_bundle(bundle, allow_archive_writes=True)

        self.assertEqual(len(remote), 1)
        self.assertFalse(any(":manifest:" in key for key in remote))

        fake_get, fake_post, state = fake_upstash(remote)
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            receipt = store.stage_bundle(bundle, allow_archive_writes=True)

        self.assertEqual(receipt["record_count"], 2)
        self.assertEqual(len(remote), 3)
        self.assertEqual(state["created"], 2)

    def test_readback_mismatch_blocks_success_receipt(self):
        bundle = archive_bundle()
        record = bundle["records"][0]
        key = (
            "tradingbot:paper-archive:v1:paper_forward:record:"
            + record["archive_id"]
        )
        remote = {}
        fake_get, fake_post, _ = fake_upstash(
            remote, corrupt_read_key=key
        )
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            with self.assertRaisesRegex(ValueError, "read-back"):
                store.stage_bundle(bundle, allow_archive_writes=True)



    def test_empty_archive_bundle_is_rejected_before_network_access(self):
        manifest = build_archive_manifest("paper_forward", [])
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.post") as post_mock:
            with self.assertRaisesRegex(ValueError, "at least one record"):
                store.stage_bundle({"manifest": manifest, "records": []}, allow_archive_writes=True)
        post_mock.assert_not_called()

    def test_request_size_is_preflighted_before_any_write(self):
        bundle = archive_bundle()
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io",
            "test-token",
            max_request_bytes=100,
        )
        with patch("paper_archive_store.requests.post") as post_mock:
            with self.assertRaisesRegex(ValueError, "byte limit"):
                store.stage_bundle(bundle, allow_archive_writes=True)
        post_mock.assert_not_called()

    def test_stage_supports_append_only_manifest_segments(self):
        record = build_archive_record(
            "paper_forward", "signal-1", closed_trade("signal-1")
        )
        manifest = build_archive_segment_manifest(
            "paper_forward", None, 0, [record]
        )
        remote = {}
        fake_get, fake_post, _ = fake_upstash(remote)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            receipt = store.stage_bundle({
                "manifest": manifest,
                "records": [record],
            }, allow_archive_writes=True)
        self.assertEqual(receipt["manifest_id"], manifest["manifest_id"])


class UpstashArchiveFinalizationTests(unittest.TestCase):
    def test_finalize_atomically_updates_source_and_archive_head(self):
        source = finalization_source()
        source_raw = json.dumps(source, separators=(",", ":"), sort_keys=True)
        bundle = build_reconciled_archive_bundle(
            "paper_forward", source["paper_forward"]
        )
        remote = {"tradingbot:signals:v1": source_raw}
        fake_get, fake_post, _ = fake_finalization_backend(remote)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )

        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            self.assertEqual(store.read_source_state_raw(), source_raw)
            receipt = store.finalize_bundle(
                bundle, source_raw, "paper_forward",
                allow_source_compaction=True,
            )
            compacted_payload = json.loads(remote["tradingbot:signals:v1"])
            audit = store.verify_paper_state_archive(
                "paper_forward", compacted_payload["paper_forward"]
            )

        self.assertEqual(receipt["status"], "COMMITTED")
        self.assertEqual(audit["status"], "PAPER_STATE_ARCHIVE_VERIFIED")
        self.assertEqual(audit["record_count"], 1)
        self.assertEqual(
            remote["tradingbot:paper-archive:v1:paper_forward:head"],
            bundle["manifest"]["manifest_id"],
        )
        compacted_payload = json.loads(remote["tradingbot:signals:v1"])
        compacted = compacted_payload["paper_forward"]
        self.assertTrue(compacted["trades"]["signal-1"]["archived"])
        self.assertIn("signal_evidence", bundle["records"][0]["trade"])
        self.assertEqual(
            compacted_payload["paper_forward_verified"],
            source["paper_forward_verified"],
        )
        self.assertEqual(compacted_payload["signals"], source["signals"])


    def test_archive_audit_rejects_tampered_trade_reference_and_record(self):
        source = finalization_source()
        source_raw = json.dumps(source, separators=(",", ":"), sort_keys=True)
        bundle = build_reconciled_archive_bundle(
            "paper_forward", source["paper_forward"]
        )
        remote = {"tradingbot:signals:v1": source_raw}
        fake_get, fake_post, _ = fake_finalization_backend(remote)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            store.finalize_bundle(bundle, source_raw, "paper_forward", allow_source_compaction=True)
            compacted_payload = json.loads(remote["tradingbot:signals:v1"])
            bad_paper_state = copy.deepcopy(compacted_payload["paper_forward"])
            bad_paper_state["trades"]["signal-1"]["archive_checksum_sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "reference does not match"):
                store.verify_paper_state_archive(
                    "paper_forward", bad_paper_state
                )

            record = bundle["records"][0]
            record_key = (
                "tradingbot:paper-archive:v1:paper_forward:record:"
                + record["archive_id"]
            )
            remote[record_key] = remote[record_key] + " "
            with self.assertRaisesRegex(ValueError, "not canonical JSON"):
                store.verify_paper_state_archive(
                    "paper_forward", compacted_payload["paper_forward"]
                )

    def test_finalize_retries_safely_after_commit_response_is_lost(self):
        source = finalization_source()
        source_raw = json.dumps(source, separators=(",", ":"), sort_keys=True)
        bundle = build_reconciled_archive_bundle(
            "paper_forward", source["paper_forward"]
        )
        remote = {"tradingbot:signals:v1": source_raw}
        fake_get, fake_post, state = fake_finalization_backend(
            remote, lose_response_once=True
        )
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )

        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            with self.assertRaisesRegex(RuntimeError, "lost response"):
                store.finalize_bundle(bundle, source_raw, "paper_forward", allow_source_compaction=True)
            later_state = json.loads(remote["tradingbot:signals:v1"])
            later_state["later_scheduler_update"] = "preserved"
            remote["tradingbot:signals:v1"] = json.dumps(
                later_state, sort_keys=True
            )
            remote["tradingbot:paper-archive:v1:paper_forward:head"] = "later-head"
            receipt = store.finalize_bundle(
                bundle, source_raw, "paper_forward",
                allow_source_compaction=True,
            )

        self.assertEqual(receipt["status"], "ALREADY_COMMITTED")
        self.assertEqual(state["finalize_calls"], 2)
        compacted_payload = json.loads(remote["tradingbot:signals:v1"])
        self.assertTrue(compacted_payload["later_scheduler_update"] == "preserved")
        self.assertTrue(
            compacted_payload["paper_forward"]["trades"]["signal-1"]["archived"]
        )


    def test_finalize_second_segment_requires_parent_commit_marker(self):
        source = finalization_source()
        first_source_raw = json.dumps(
            source, sort_keys=True, separators=(",", ":")
        )
        first_bundle = build_reconciled_archive_bundle(
            "paper_forward", source["paper_forward"]
        )
        remote = {"tradingbot:signals:v1": first_source_raw}
        fake_get, fake_post, _ = fake_finalization_backend(remote)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )

        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            first_receipt = store.finalize_bundle(
                first_bundle, first_source_raw, "paper_forward",
                allow_source_compaction=True,
            )
            first_payload = json.loads(remote["tradingbot:signals:v1"])
            second_paper = copy.deepcopy(first_payload["paper_forward"])
            second_trade = closed_trade("signal-2")
            second_trade.update({
                "asset": "ETH",
                "timeframe": "1d",
                "entry_fill_price": 200.0,
                "exit_fill_price": 190.0,
                "gross_pnl_usd": -1.0,
                "result_r": -0.4,
                "exit_reason": "STOP",
            })
            second_paper["trades"]["signal-2"] = second_trade
            second_paper["realized_gross_pnl_usd"] = 0.0
            second_paper["equity_usd"] = 1000.0
            second_paper["peak_equity_usd"] = 1001.0
            second_payload = copy.deepcopy(first_payload)
            second_payload["paper_forward"] = second_paper
            second_source_raw = json.dumps(
                second_payload, sort_keys=True, separators=(",", ":")
            )
            second_bundle = build_reconciled_archive_bundle(
                "paper_forward", second_paper
            )

            first_manifest_id = first_bundle["manifest"]["manifest_id"]
            head_key = "tradingbot:paper-archive:v1:paper_forward:head"
            parent_commit_key = (
                "tradingbot:paper-archive:v1:paper_forward:commit:"
                + first_manifest_id
            )
            parent_commit_raw = remote[parent_commit_key]
            # Model the scheduler's legitimate update that adds the new CLOSED trade.
            remote["tradingbot:signals:v1"] = second_source_raw
            remote.pop(parent_commit_key)

            with self.assertRaisesRegex(ValueError, "missing or mismatched"):
                store.finalize_bundle(
                    second_bundle, second_source_raw, "paper_forward",
                    allow_source_compaction=True,
                )
            self.assertEqual(
                remote["tradingbot:signals:v1"], second_source_raw
            )
            self.assertEqual(remote[head_key], first_manifest_id)

            remote[parent_commit_key] = parent_commit_raw
            second_receipt = store.finalize_bundle(
                second_bundle, second_source_raw, "paper_forward",
                allow_source_compaction=True,
            )
            updated = json.loads(remote["tradingbot:signals:v1"])
            audit = store.verify_paper_state_archive(
                "paper_forward", updated["paper_forward"]
            )

        self.assertEqual(first_receipt["status"], "COMMITTED")
        self.assertEqual(second_receipt["status"], "COMMITTED")
        self.assertEqual(audit["segment_count"], 2)
        self.assertEqual(audit["record_count"], 2)
        self.assertEqual(
            updated["paper_forward"]["archive_record_count"], 2
        )
        self.assertTrue(
            updated["paper_forward"]["trades"]["signal-2"]["archived"]
        )

    def test_lost_finalize_retry_then_next_segment_preserves_paper_metrics(self):
        from paper_forward import paper_summary

        source = finalization_source()
        first_source_raw = json.dumps(
            source, sort_keys=True, separators=(",", ":")
        )
        first_expected_summary = paper_summary(source["paper_forward"])
        first_bundle = build_reconciled_archive_bundle(
            "paper_forward", source["paper_forward"]
        )
        remote = {"tradingbot:signals:v1": first_source_raw}
        fake_get, fake_post, state = fake_finalization_backend(
            remote, lose_response_once=True
        )
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )

        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            with self.assertRaisesRegex(RuntimeError, "lost response"):
                store.finalize_bundle(
                    first_bundle, first_source_raw, "paper_forward",
                    allow_source_compaction=True,
                )

            # The first atomic commit succeeded despite the lost response.
            retry_receipt = store.finalize_bundle(
                first_bundle, first_source_raw, "paper_forward",
                allow_source_compaction=True,
            )
            first_payload = json.loads(remote["tradingbot:signals:v1"])
            self.assertEqual(
                paper_summary(first_payload["paper_forward"]),
                first_expected_summary,
            )

            # Simulate the next scheduler update adding one more closed trade.
            second_paper = copy.deepcopy(first_payload["paper_forward"])
            second_trade = closed_trade("signal-2")
            second_trade.update({
                "asset": "ETH",
                "timeframe": "1d",
                "entry_fill_price": 200.0,
                "exit_fill_price": 190.0,
                "gross_pnl_usd": -1.0,
                "result_r": -0.4,
                "exit_reason": "STOP",
            })
            second_paper["trades"]["signal-2"] = second_trade
            second_paper["realized_gross_pnl_usd"] = 0.0
            second_paper["equity_usd"] = 1000.0
            second_paper["peak_equity_usd"] = 1001.0
            expected_final_summary = paper_summary(second_paper)

            second_source = copy.deepcopy(first_payload)
            second_source["paper_forward"] = second_paper
            second_source_raw = store._canonical_json(second_source)
            remote["tradingbot:signals:v1"] = second_source_raw

            # Re-plan against the exact post-commit source snapshot.
            plan = store.plan_next_archive_segment(
                second_source_raw, "paper_forward"
            )
            self.assertEqual(plan["record_count"], 1)
            self.assertEqual(
                plan["bundle"]["manifest"]["parent_manifest_id"],
                first_bundle["manifest"]["manifest_id"],
            )
            second_receipt = store.finalize_bundle(
                plan["bundle"], second_source_raw, "paper_forward",
                allow_source_compaction=True,
            )

            final_payload = json.loads(remote["tradingbot:signals:v1"])
            audit = store.verify_paper_state_archive(
                "paper_forward", final_payload["paper_forward"]
            )

        self.assertEqual(retry_receipt["status"], "ALREADY_COMMITTED")
        self.assertEqual(second_receipt["status"], "COMMITTED")
        self.assertEqual(state["finalize_calls"], 3)
        self.assertEqual(
            paper_summary(final_payload["paper_forward"]),
            expected_final_summary,
        )
        self.assertEqual(audit["segment_count"], 2)
        self.assertEqual(audit["record_count"], 2)
        self.assertEqual(
            final_payload["paper_forward"]["archive_record_count"], 2
        )

    def test_finalize_rejects_stale_source_without_compacting_it(self):
        source = finalization_source()
        source_raw = json.dumps(source, separators=(",", ":"), sort_keys=True)
        bundle = build_reconciled_archive_bundle(
            "paper_forward", source["paper_forward"]
        )

        def mutate_source(remote, source_key):
            changed = json.loads(remote[source_key])
            changed["external_writer_marker"] = "preserved"
            remote[source_key] = json.dumps(changed, sort_keys=True)

        remote = {"tradingbot:signals:v1": source_raw}
        fake_get, fake_post, _ = fake_finalization_backend(
            remote, mutate_before_finalize=mutate_source
        )
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            with self.assertRaises(ArchiveFinalizeConflict):
                store.finalize_bundle(bundle, source_raw, "paper_forward", allow_source_compaction=True)

        changed_payload = json.loads(remote["tradingbot:signals:v1"])
        self.assertEqual(changed_payload["external_writer_marker"], "preserved")
        self.assertFalse(any(":head" in key for key in remote))
        self.assertFalse(any(":commit:" in key for key in remote))


if __name__ == "__main__":
    unittest.main()
