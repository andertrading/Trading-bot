import json
import unittest
from urllib.parse import unquote
from unittest.mock import patch

from paper_archive import (
    build_archive_manifest,
    build_archive_record,
    build_archive_segment_manifest,
)
from paper_archive_store import UpstashPaperArchiveStore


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


class UpstashPaperArchiveStoreTests(unittest.TestCase):
    def test_stage_bundle_writes_records_before_manifest_and_is_idempotent(self):
        remote = {}
        fake_get, fake_post, state = fake_upstash(remote)
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            first = store.stage_bundle(archive_bundle(2))
            created_after_first = state["created"]
            second = store.stage_bundle(archive_bundle(2))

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
                store.stage_bundle(bundle)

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
                store.stage_bundle(bundle)

        self.assertEqual(len(remote), 1)
        self.assertFalse(any(":manifest:" in key for key in remote))

        fake_get, fake_post, state = fake_upstash(remote)
        with patch("paper_archive_store.requests.get", side_effect=fake_get), patch(
            "paper_archive_store.requests.post", side_effect=fake_post
        ):
            receipt = store.stage_bundle(bundle)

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
                store.stage_bundle(bundle)



    def test_empty_archive_bundle_is_rejected_before_network_access(self):
        manifest = build_archive_manifest("paper_forward", [])
        store = UpstashPaperArchiveStore(
            "https://example.upstash.io", "test-token"
        )
        with patch("paper_archive_store.requests.post") as post_mock:
            with self.assertRaisesRegex(ValueError, "at least one record"):
                store.stage_bundle({"manifest": manifest, "records": []})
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
                store.stage_bundle(bundle)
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
            })
        self.assertEqual(receipt["manifest_id"], manifest["manifest_id"])


if __name__ == "__main__":
    unittest.main()
