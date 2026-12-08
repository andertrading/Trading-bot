"""Idempotent staging of immutable PAPER_ONLY archive records in Upstash.

This store only stages and reads back archive records/manifests. It never
updates the operational paper ledger or performs final compaction.
"""
from __future__ import annotations

import hashlib
import json
from urllib.parse import quote

import requests

from paper_archive import (
    verify_archive_manifest,
    verify_archive_record,
    verify_archive_segment_manifest,
)


class ArchiveFinalizeConflict(RuntimeError):
    """The source ledger or archive head changed before atomic finalization."""


class UpstashPaperArchiveStore:
    """Immutable, idempotent archive staging over the Upstash REST API."""

    _MISSING_VALUE = "__TRADING_BOT_STATE_MISSING__"
    _IMMUTABLE_PUT_SCRIPT = (
        "local existing = redis.call('GET', KEYS[1]); "
        "if not existing then redis.call('SET', KEYS[1], ARGV[1]); return 1 end; "
        "if existing == ARGV[1] then return 2 end; "
        "return -1"
    )
    _FINALIZE_SCRIPT = (
        "-- PAPER_ARCHIVE_FINALIZE_V1\n"
        "local prior = redis.call('GET', KEYS[4]); "
        "if prior then if prior == ARGV[4] then return 2 else return -1 end end; "
        "local source = redis.call('GET', KEYS[1]); "
        "if (not source) or redis.sha1hex(source) ~= ARGV[1] then return 0 end; "
        "local head = redis.call('GET', KEYS[2]); "
        "local parent = ARGV[2]; "
        "if parent == '" + _MISSING_VALUE + "' then "
        "if head then return 0 end; "
        "else if (not head) or head ~= parent then return 0 end; "
        "local parent_commit = redis.call('GET', KEYS[5]); "
        "if not parent_commit then return -1 end; "
        "local parent_ok, parent_data = pcall(cjson.decode, parent_commit); "
        "if (not parent_ok) or type(parent_data) ~= 'table' or parent_data.manifest_id ~= parent then return -1 end; end; "
        "local manifest = redis.call('GET', KEYS[3]); "
        "if (not manifest) or redis.sha1hex(manifest) ~= ARGV[3] then return -1 end; "
        "for i = 6, #KEYS do "
        "local record = redis.call('GET', KEYS[i]); "
        "if (not record) or redis.sha1hex(record) ~= ARGV[i + 1] then return -1 end; "
        "end; "
        "redis.call('SET', KEYS[2], ARGV[5]); "
        "redis.call('SET', KEYS[1], ARGV[6]); "
        "redis.call('SET', KEYS[4], ARGV[4]); "
        "return 1"
    )

    def __init__(
        self,
        url: str,
        token: str,
        namespace: str = "tradingbot:paper-archive:v1",
        timeout: int = 10,
        max_request_bytes: int = 8_000_000,
    ):
        if not url or not token:
            raise ValueError("Upstash REST URL and token are required")
        if not isinstance(namespace, str) or not namespace.strip():
            raise ValueError("archive namespace is required")
        self.url = url.rstrip("/")
        self.token = token
        self.namespace = namespace.strip(":")
        if (
            isinstance(max_request_bytes, bool)
            or not isinstance(max_request_bytes, int)
            or max_request_bytes <= 0
            or max_request_bytes > 10_000_000
        ):
            raise ValueError("archive request byte limit must be between 1 and 10 MB")
        self.timeout = timeout
        self.max_request_bytes = max_request_bytes
        self._headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _canonical_json(value: dict) -> str:
        try:
            return json.dumps(
                value,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("archive values must be finite JSON objects") from exc

    def _record_key(self, record: dict) -> str:
        return (
            f"{self.namespace}:{record['ledger']}:record:"
            f"{record['archive_id']}"
        )

    def _manifest_key(self, manifest: dict) -> str:
        return (
            f"{self.namespace}:{manifest['ledger']}:manifest:"
            f"{manifest['manifest_id']}"
        )

    def _immutable_command_body(self, key: str, raw_value: str) -> bytes:
        command = [
            "EVAL",
            self._IMMUTABLE_PUT_SCRIPT,
            1,
            key,
            raw_value,
        ]
        body = json.dumps(
            command, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        if len(body) > self.max_request_bytes:
            raise ValueError(
                "archive write exceeds the configured Upstash request byte limit"
            )
        return body

    def _immutable_put(self, key: str, raw_value: str) -> str:
        body = self._immutable_command_body(key, raw_value)
        response = requests.post(
            self.url,
            data=body,
            headers=self._headers,
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise RuntimeError("Upstash immutable archive write failed")
        result = payload.get("result")
        if type(result) is int and result == 1:
            return "CREATED"
        if type(result) is int and result == 2:
            return "ALREADY_PRESENT_IDENTICAL"
        if type(result) is int and result == -1:
            raise ValueError("archive key already exists with different content")
        raise RuntimeError("Upstash immutable archive write returned an invalid result")

    def _get(self, key: str) -> str | None:
        endpoint = f"{self.url}/get/{quote(key, safe=':')}"
        response = requests.get(
            endpoint, headers=self._headers, timeout=self.timeout
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise RuntimeError("Upstash archive read failed")
        value = payload.get("result")
        if value is not None and not isinstance(value, str):
            raise ValueError("Upstash archive value must be a JSON string")
        return value

    @staticmethod
    def _verify_bundle(bundle: dict) -> tuple[dict, list[dict]]:
        if not isinstance(bundle, dict) or set(bundle) != {"manifest", "records"}:
            raise ValueError("archive bundle fields are invalid")
        manifest = bundle["manifest"]
        records = bundle["records"]
        if not isinstance(manifest, dict) or not isinstance(records, list):
            raise ValueError("archive bundle manifest or records are invalid")
        if not records:
            raise ValueError("archive bundle must contain at least one record")
        if "parent_manifest_id" in manifest:
            verify_archive_segment_manifest(manifest, records)
        else:
            verify_archive_manifest(manifest, records)
        for record in records:
            verify_archive_record(record)
            if record["ledger"] != manifest["ledger"]:
                raise ValueError("archive bundle cannot mix paper ledgers")
        return manifest, records

    def stage_bundle(self, bundle: dict) -> dict:
        """Write immutable records, write the manifest last, then read all back.

        A crash during staging leaves only unreferenced immutable keys. Retrying
        the same bundle is safe: byte-identical values are accepted, while a
        different value under an existing deterministic key fails closed.
        """
        manifest, records = self._verify_bundle(bundle)
        record_values = [
            (self._record_key(record), self._canonical_json(record))
            for record in records
        ]
        manifest_key = self._manifest_key(manifest)
        manifest_value = self._canonical_json(manifest)

        # Preflight every request before writing anything. A manifest that is
        # too large must not leave a partially staged batch behind.
        for key, raw_value in record_values + [(manifest_key, manifest_value)]:
            self._immutable_command_body(key, raw_value)

        # Stage all trade records before publishing their manifest.
        write_results = []
        for key, raw_value in record_values:
            write_results.append(self._immutable_put(key, raw_value))

        manifest_write_result = self._immutable_put(
            manifest_key, manifest_value
        )

        # Read-back verification is required before the caller may finalize.
        verified_records = []
        for (key, expected_raw), original in zip(record_values, records):
            actual_raw = self._get(key)
            if actual_raw != expected_raw:
                raise ValueError("archived trade read-back does not match")
            decoded = json.loads(actual_raw)
            verify_archive_record(decoded)
            verified_records.append(decoded)

        actual_manifest_raw = self._get(manifest_key)
        if actual_manifest_raw != manifest_value:
            raise ValueError("archive manifest read-back does not match")
        decoded_manifest = json.loads(actual_manifest_raw)
        if "parent_manifest_id" in decoded_manifest:
            verify_archive_segment_manifest(decoded_manifest, verified_records)
        else:
            verify_archive_manifest(decoded_manifest, verified_records)

        return {
            "status": "STAGED_AND_READ_BACK_VERIFIED",
            "ledger": manifest["ledger"],
            "manifest_id": manifest["manifest_id"],
            "record_count": len(records),
            "record_write_results": write_results,
            "manifest_write_result": manifest_write_result,
            "manifest_key": manifest_key,
        }



    def read_source_state_raw(
        self, source_state_key: str = "tradingbot:signals:v1"
    ) -> str | None:
        """Read the exact source JSON needed for a later digest-guarded finalize."""
        if not isinstance(source_state_key, str) or not source_state_key.strip():
            raise ValueError("source state key is required")
        return self._get(source_state_key)

    def finalize_bundle(
        self,
        bundle: dict,
        expected_source_state_raw: str,
        ledger_name: str,
        *,
        source_state_key: str = "tradingbot:signals:v1",
    ) -> dict:
        """Atomically advance the archive head and compact the source PAPER_ONLY ledger.

        The exact source JSON read by the caller is required. The source digest,
        expected parent head, staged manifest and every staged record are checked
        inside one Redis-side EVAL before either the head or source state changes.
        """
        from paper_archive import compact_reconciled_paper_state

        if not isinstance(expected_source_state_raw, str):
            raise ValueError("expected source state must be its exact raw JSON string")
        if not isinstance(source_state_key, str) or not source_state_key.strip():
            raise ValueError("source state key is required")
        if ledger_name not in {"paper_forward", "paper_forward_verified"}:
            raise ValueError("unsupported paper ledger key")

        manifest, records = self._verify_bundle(bundle)
        if "parent_manifest_id" not in manifest:
            raise ValueError("atomic finalization requires an append-only manifest segment")
        if not records:
            raise ValueError("cannot finalize an empty archive segment")

        try:
            source_payload = json.loads(expected_source_state_raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("expected source state contains invalid JSON") from exc
        if (
            not isinstance(source_payload, dict)
            or source_payload.get("schema_version") != 1
            or not isinstance(source_payload.get("signals"), dict)
            or ledger_name not in source_payload
        ):
            raise ValueError("expected source state schema or paper ledger is invalid")

        source_paper_state = source_payload[ledger_name]
        compacted_paper_state = compact_reconciled_paper_state(
            ledger_name, source_paper_state, bundle
        )
        compacted_payload = json.loads(
            self._canonical_json(source_payload)
        )
        compacted_payload[ledger_name] = compacted_paper_state
        compacted_state_raw = self._canonical_json(compacted_payload)

        source_digest = hashlib.sha1(
            expected_source_state_raw.encode("utf-8")
        ).hexdigest()
        manifest_raw = self._canonical_json(manifest)
        manifest_digest = hashlib.sha1(
            manifest_raw.encode("utf-8")
        ).hexdigest()
        record_values = [
            (self._record_key(record), self._canonical_json(record))
            for record in records
        ]
        record_digests = [
            hashlib.sha1(raw.encode("utf-8")).hexdigest()
            for _, raw in record_values
        ]

        parent_manifest_id = manifest.get("parent_manifest_id")
        expected_parent = (
            self._MISSING_VALUE
            if parent_manifest_id is None else parent_manifest_id
        )
        head_key = f"{self.namespace}:{ledger_name}:head"
        manifest_key = self._manifest_key(manifest)
        commit_key = (
            f"{self.namespace}:{ledger_name}:commit:{manifest['manifest_id']}"
        )
        parent_commit_key = (
            f"{self.namespace}:{ledger_name}:commit:{parent_manifest_id}"
            if parent_manifest_id is not None
            else f"{self.namespace}:{ledger_name}:commit:root"
        )
        compacted_digest = hashlib.sha1(
            compacted_state_raw.encode("utf-8")
        ).hexdigest()
        commit_marker = self._canonical_json({
            "archive_schema_version": 1,
            "ledger": ledger_name,
            "manifest_id": manifest["manifest_id"],
            "parent_manifest_id": parent_manifest_id,
            "source_state_sha1": source_digest,
            "compacted_state_sha1": compacted_digest,
            "record_count": manifest["segment_record_count"],
            "total_record_count": manifest["total_record_count"],
        })

        # Ensure staged immutable records and manifest exist and read back
        # exactly before attempting the single atomic source/head transition.
        self.stage_bundle(bundle)

        keys = [
            source_state_key,
            head_key,
            manifest_key,
            commit_key,
            parent_commit_key,
            *[key for key, _ in record_values],
        ]
        args = [
            source_digest,
            expected_parent,
            manifest_digest,
            commit_marker,
            manifest["manifest_id"],
            compacted_state_raw,
            *record_digests,
        ]
        command = ["EVAL", self._FINALIZE_SCRIPT, len(keys), *keys, *args]
        body = json.dumps(
            command, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        if len(body) > self.max_request_bytes:
            raise ValueError(
                "archive finalization exceeds the configured Upstash request byte limit"
            )

        response = requests.post(
            self.url,
            data=body,
            headers=self._headers,
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise RuntimeError("Upstash atomic archive finalization failed")
        result = payload.get("result")
        if type(result) is int and result == 0:
            raise ArchiveFinalizeConflict(
                "source state or archive head changed; reload and rebuild the segment"
            )
        if type(result) is int and result == -1:
            raise ValueError("archive finalization found a missing or mismatched immutable value")
        if type(result) is int and result not in {1, 2}:
            raise RuntimeError("Upstash archive finalization returned an invalid result")

        # A first commit must read back all atomically changed values. For an
        # idempotent retry, the immutable commit marker is authoritative: later
        # scheduler runs may already have advanced the source state and archive
        # head beyond this batch.
        if self._get(commit_key) != commit_marker:
            raise ValueError("archive commit marker read-back does not match")
        if result == 1:
            if self._get(source_state_key) != compacted_state_raw:
                raise ValueError("compacted source state read-back does not match")
            if self._get(head_key) != manifest["manifest_id"]:
                raise ValueError("archive head read-back does not match")

        return {
            "status": (
                "COMMITTED" if result == 1 else "ALREADY_COMMITTED"
            ),
            "ledger": ledger_name,
            "manifest_id": manifest["manifest_id"],
            "record_count": manifest["segment_record_count"],
            "total_record_count": manifest["total_record_count"],
            "source_state_key": source_state_key,
            "commit_key": commit_key,
        }
