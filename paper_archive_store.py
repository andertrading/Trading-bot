"""Upstash PAPER archive storage with explicit, opt-in source compaction.

Staging writes immutable archive records. The separate finalize_bundle method
can compact the operational source ledger, but is disabled unless the caller
passes allow_source_compaction=True explicitly.
"""
from __future__ import annotations

import hashlib
import math
import json
from urllib.parse import quote, urlparse

import requests

from paper_archive import (
    build_archive_segment_manifest,
    build_reconciled_archive_bundle,
    verify_archive_manifest,
    verify_archive_manifest_chain,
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
        if (
            not isinstance(url, str) or not url.strip()
            or urlparse(url).scheme != "https"
            or not urlparse(url).netloc
            or not isinstance(token, str) or not token.strip()
        ):
            raise ValueError("Upstash REST URL and token are required")
        if not isinstance(namespace, str):
            raise ValueError("archive namespace is required")
        normalized_namespace = namespace.strip().strip(":")
        allowed_namespace_chars = (
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:_-"
        )
        if (
            not normalized_namespace
            or any(char not in allowed_namespace_chars for char in normalized_namespace)
        ):
            raise ValueError("archive namespace contains invalid characters")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(float(timeout))
            or timeout <= 0
        ):
            raise ValueError("Upstash timeout must be a positive number")
        self.url = url.rstrip("/")
        self.token = token
        self.namespace = normalized_namespace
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

    def _immutable_command_bytes(self, key: str, raw_value: str) -> bytes:
        command = [
            "EVAL",
            self._IMMUTABLE_PUT_SCRIPT,
            1,
            key,
            raw_value,
        ]
        return json.dumps(
            command, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    def _immutable_command_body(self, key: str, raw_value: str) -> bytes:
        body = self._immutable_command_bytes(key, raw_value)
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


    def estimate_bundle(self, bundle: dict) -> dict:
        """Estimate archive bytes and Redis command count without network access."""
        manifest, records = self._verify_bundle(bundle)
        record_values = [
            (self._record_key(record), self._canonical_json(record))
            for record in records
        ]
        manifest_value = self._canonical_json(manifest)
        request_sizes = [
            len(self._immutable_command_bytes(key, raw_value))
            for key, raw_value in record_values
        ]
        request_sizes.append(
            len(
                self._immutable_command_bytes(
                    self._manifest_key(manifest), manifest_value
                )
            )
        )
        record_bytes = [
            len(raw_value.encode("utf-8"))
            for _, raw_value in record_values
        ]
        manifest_bytes = len(manifest_value.encode("utf-8"))
        record_count = len(records)
        return {
            "ledger": manifest["ledger"],
            "manifest_id": manifest["manifest_id"],
            "record_count": record_count,
            "record_data_bytes": sum(record_bytes),
            "manifest_data_bytes": manifest_bytes,
            "estimated_archive_data_bytes": sum(record_bytes) + manifest_bytes,
            "largest_record_bytes": max(record_bytes, default=0),
            "largest_stage_write_request_bytes": max(request_sizes, default=0),
            "max_request_bytes": self.max_request_bytes,
            "within_stage_write_request_limit": (
                max(request_sizes, default=0) <= self.max_request_bytes
            ),
            "finalization_request_size_requires_source_snapshot": True,
            "estimated_stage_commands": 2 * record_count + 2,
            "estimated_finalize_commands": 4,
            "estimated_source_snapshot_commands": 1,
            "estimated_total_commands": 2 * record_count + 7,
            "note": "Byte estimate excludes Redis key/index overhead and existing database usage.",
        }

    def stage_bundle(
        self, bundle: dict, *, allow_archive_writes: bool = False
    ) -> dict:
        """Write immutable records, write the manifest last, then read all back.

        A crash during staging leaves only unreferenced immutable keys. Retrying
        the same bundle is safe: byte-identical values are accepted, while a
        different value under an existing deterministic key fails closed.
        """
        if allow_archive_writes is not True:
            raise PermissionError(
                "PAPER archive staging requires allow_archive_writes=True"
            )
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

    def _prepare_finalize_request(
        self,
        bundle: dict,
        expected_source_state_raw: str,
        ledger_name: str,
        *,
        source_state_key: str = "tradingbot:signals:v1",
    ) -> dict:
        """Build the exact atomic finalization request without performing I/O."""
        from paper_archive import compact_reconciled_paper_state

        if not isinstance(expected_source_state_raw, str):
            raise ValueError("expected source state must be its exact raw JSON string")
        if not isinstance(source_state_key, str) or not source_state_key.strip():
            raise ValueError("source state key is required")
        if (
            not isinstance(ledger_name, str)
            or ledger_name not in {"paper_forward", "paper_forward_verified", "paper_forward_1d", "paper_forward_1d_verified", "paper_forward_15m", "paper_forward_15m_verified"}
        ):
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
        compacted_payload = json.loads(self._canonical_json(source_payload))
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
        return {
            "body": body,
            "manifest": manifest,
            "records": records,
            "source_digest": source_digest,
            "compacted_state_raw": compacted_state_raw,
            "head_key": head_key,
            "commit_key": commit_key,
            "commit_marker": commit_marker,
        }

    def plan_next_archive_segment(
        self,
        expected_source_state_raw: str,
        ledger_name: str,
        *,
        source_state_key: str = "tradingbot:signals:v1",
    ) -> dict | None:
        """Plan the largest next archive prefix that fits every request guard.

        This method is entirely local: it performs no Upstash reads or writes.
        The caller must reload the source snapshot after each committed segment
        and call this planner again; plans must never be reused with stale state.
        """
        if not isinstance(expected_source_state_raw, str):
            raise ValueError("source state must be its exact raw JSON string")
        try:
            source_payload = json.loads(expected_source_state_raw)
        except json.JSONDecodeError as exc:
            raise ValueError("source state contains invalid JSON") from exc
        if (
            not isinstance(source_payload, dict)
            or source_payload.get("schema_version") != 1
            or not isinstance(source_payload.get("signals"), dict)
            or not isinstance(ledger_name, str)
            or ledger_name not in {"paper_forward", "paper_forward_verified", "paper_forward_1d", "paper_forward_1d_verified", "paper_forward_15m", "paper_forward_15m_verified"}
            or ledger_name not in source_payload
        ):
            raise ValueError("source state schema or paper ledger is invalid")

        source_paper_state = source_payload[ledger_name]
        complete_bundle = build_reconciled_archive_bundle(
            ledger_name, source_paper_state
        )
        complete_records = complete_bundle["records"]
        if not complete_records:
            return None

        parent_manifest_id = complete_bundle["manifest"]["parent_manifest_id"]
        parent_record_count = complete_bundle["manifest"]["parent_record_count"]
        for count in range(len(complete_records), 0, -1):
            records = complete_records[:count]
            manifest = build_archive_segment_manifest(
                ledger_name, parent_manifest_id, parent_record_count, records
            )
            candidate = {"manifest": manifest, "records": records}
            stage_estimate = self.estimate_bundle(candidate)
            if not stage_estimate["within_stage_write_request_limit"]:
                continue

            prepared = self._prepare_finalize_request(
                candidate,
                expected_source_state_raw,
                ledger_name,
                source_state_key=source_state_key,
            )
            finalization_bytes = len(prepared["body"])
            if finalization_bytes > self.max_request_bytes:
                continue

            largest_stage_bytes = stage_estimate[
                "largest_stage_write_request_bytes"
            ]
            largest_request_bytes = max(
                largest_stage_bytes, finalization_bytes
            )
            return {
                "bundle": candidate,
                "record_count": count,
                "remaining_record_count": len(complete_records) - count,
                "largest_stage_write_request_bytes": largest_stage_bytes,
                "finalization_request_bytes": finalization_bytes,
                "largest_request_bytes": largest_request_bytes,
                "max_request_bytes": self.max_request_bytes,
                "request_limit_utilization_pct": round(
                    largest_request_bytes / self.max_request_bytes * 100, 2
                ),
                "estimated_stage_commands": stage_estimate[
                    "estimated_stage_commands"
                ],
                "estimated_finalize_commands": stage_estimate[
                    "estimated_finalize_commands"
                ],
                "estimated_total_commands": stage_estimate[
                    "estimated_total_commands"
                ],
                "note": (
                    "Local preflight only. Reload the exact source state after "
                    "each committed segment and re-plan; never reuse this plan."
                ),
            }

        raise ValueError(
            "even one archive record exceeds the configured stage or finalization request limit"
        )

    def finalize_bundle(
        self,
        bundle: dict,
        expected_source_state_raw: str,
        ledger_name: str,
        *,
        allow_source_compaction: bool = False,
        source_state_key: str = "tradingbot:signals:v1",
    ) -> dict:
        """Atomically archive and compact only after an explicit opt-in.

        The exact source JSON read by the caller is required. The source digest,
        expected parent head, staged manifest and every staged record are checked
        inside one Redis-side EVAL before either the head or source state changes.
        The default is deny: callers must deliberately pass
        allow_source_compaction=True for this production-state mutation.
        """
        if allow_source_compaction is not True:
            raise PermissionError(
                "PAPER source compaction requires allow_source_compaction=True"
            )
        prepared = self._prepare_finalize_request(
            bundle,
            expected_source_state_raw,
            ledger_name,
            source_state_key=source_state_key,
        )
        body = prepared["body"]
        manifest = prepared["manifest"]
        records = prepared["records"]
        commit_key = prepared["commit_key"]
        commit_marker = prepared["commit_marker"]
        compacted_state_raw = prepared["compacted_state_raw"]
        head_key = prepared["head_key"]

        if len(body) > self.max_request_bytes:
            raise ValueError(
                "archive finalization exceeds the configured Upstash request byte limit"
            )

        # Preflight the final atomic request before staging anything. If it is
        # too large, fail without consuming archive storage or leaving orphans.
        self.stage_bundle(bundle, allow_archive_writes=True)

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


    @staticmethod
    def _is_hex_digest(value: str, length: int) -> bool:
        return (
            isinstance(value, str)
            and len(value) == length
            and all(char in "0123456789abcdef" for char in value)
        )

    def verify_committed_archive_chain(
        self,
        ledger_name: str,
        head_manifest_id: str | None,
        *,
        max_segments: int = 1000,
        max_records: int = 10000,
    ) -> dict:
        """Read-only audit of every committed segment, record and commit marker."""
        if (
            not isinstance(ledger_name, str)
            or ledger_name not in {"paper_forward", "paper_forward_verified", "paper_forward_1d", "paper_forward_1d_verified", "paper_forward_15m", "paper_forward_15m_verified"}
        ):
            raise ValueError("unsupported paper ledger key")
        for value, label in (
            (max_segments, "max_segments"),
            (max_records, "max_records"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{label} must be a positive integer")

        head_key = f"{self.namespace}:{ledger_name}:head"
        actual_head = self._get(head_key)
        if head_manifest_id is None:
            if actual_head is not None:
                raise ValueError("archive head exists but the paper state has no head reference")
            return {
                "ledger": ledger_name,
                "head_manifest_id": None,
                "segment_count": 0,
                "record_count": 0,
                "record_refs": {},
            }
        if not self._is_hex_digest(head_manifest_id, 64):
            raise ValueError("paper state archive head ID is invalid")
        if actual_head != head_manifest_id:
            raise ValueError("paper state archive head does not match Upstash")

        manifests_newest_first = []
        records_newest_first = []
        record_refs = {}
        seen_manifest_ids = set()
        current_manifest_id = head_manifest_id
        total_records = 0

        while current_manifest_id is not None:
            if current_manifest_id in seen_manifest_ids:
                raise ValueError("archive manifest chain contains a cycle")
            if len(manifests_newest_first) >= max_segments:
                raise ValueError("archive manifest chain exceeds the audit segment limit")
            seen_manifest_ids.add(current_manifest_id)

            manifest_key = (
                f"{self.namespace}:{ledger_name}:manifest:{current_manifest_id}"
            )
            manifest_raw = self._get(manifest_key)
            if manifest_raw is None:
                raise ValueError("committed archive manifest is missing")
            try:
                manifest = json.loads(manifest_raw)
            except json.JSONDecodeError as exc:
                raise ValueError("committed archive manifest contains invalid JSON") from exc
            if self._canonical_json(manifest) != manifest_raw:
                raise ValueError("committed archive manifest is not canonical JSON")
            if (
                not isinstance(manifest, dict)
                or manifest.get("manifest_id") != current_manifest_id
                or manifest.get("ledger") != ledger_name
                or "parent_manifest_id" not in manifest
            ):
                raise ValueError("committed archive manifest identity is invalid")

            descriptors = manifest.get("records")
            if not isinstance(descriptors, list) or not descriptors:
                raise ValueError("committed archive segment has no record descriptors")
            records = []
            for descriptor in descriptors:
                if total_records >= max_records:
                    raise ValueError("archive chain exceeds the audit record limit")
                if not isinstance(descriptor, dict):
                    raise ValueError("archive manifest record descriptor is invalid")
                archive_id = descriptor.get("archive_id")
                if not self._is_hex_digest(archive_id, 64):
                    raise ValueError("archive manifest record ID is invalid")
                record_key = (
                    f"{self.namespace}:{ledger_name}:record:{archive_id}"
                )
                record_raw = self._get(record_key)
                if record_raw is None:
                    raise ValueError("committed archive trade record is missing")
                try:
                    record = json.loads(record_raw)
                except json.JSONDecodeError as exc:
                    raise ValueError("committed archive trade contains invalid JSON") from exc
                if self._canonical_json(record) != record_raw:
                    raise ValueError("committed archive trade is not canonical JSON")
                verify_archive_record(record)
                records.append(record)
                record_refs[archive_id] = {
                    "signal_id": record["signal_id"],
                    "checksum_sha256": record["checksum_sha256"],
                    "manifest_id": current_manifest_id,
                }
                total_records += 1

            verify_archive_segment_manifest(manifest, records)

            commit_key = (
                f"{self.namespace}:{ledger_name}:commit:{current_manifest_id}"
            )
            commit_raw = self._get(commit_key)
            if commit_raw is None:
                raise ValueError("archive segment commit marker is missing")
            try:
                commit = json.loads(commit_raw)
            except json.JSONDecodeError as exc:
                raise ValueError("archive commit marker contains invalid JSON") from exc
            if self._canonical_json(commit) != commit_raw:
                raise ValueError("archive commit marker is not canonical JSON")
            if (
                not isinstance(commit, dict)
                or type(commit.get("archive_schema_version")) is not int
                or commit["archive_schema_version"] != 1
                or commit.get("ledger") != ledger_name
                or commit.get("manifest_id") != current_manifest_id
                or commit.get("parent_manifest_id") != manifest["parent_manifest_id"]
                or type(commit.get("record_count")) is not int
                or commit["record_count"] != manifest["segment_record_count"]
                or type(commit.get("total_record_count")) is not int
                or commit["total_record_count"] != manifest["total_record_count"]
                or not self._is_hex_digest(commit.get("source_state_sha1"), 40)
                or not self._is_hex_digest(commit.get("compacted_state_sha1"), 40)
            ):
                raise ValueError("archive commit marker does not reconcile to its manifest")

            manifests_newest_first.append(manifest)
            records_newest_first.append(records)
            current_manifest_id = manifest["parent_manifest_id"]

        manifests = list(reversed(manifests_newest_first))
        records_by_segment = list(reversed(records_newest_first))
        chain = verify_archive_manifest_chain(manifests, records_by_segment)
        if (
            chain["head_manifest_id"] != head_manifest_id
            or chain["record_count"] != total_records
            or chain["ledger"] != ledger_name
        ):
            raise ValueError("committed archive chain totals do not reconcile")

        return {
            "ledger": ledger_name,
            "head_manifest_id": head_manifest_id,
            "segment_count": len(manifests),
            "record_count": total_records,
            "record_refs": record_refs,
        }

    def verify_paper_state_archive(
        self,
        ledger_name: str,
        paper_state: dict,
        *,
        max_segments: int = 1000,
        max_records: int = 10000,
    ) -> dict:
        """Reconcile a PAPER_ONLY ledger against every archived record reference."""
        from paper_forward import _validate_realized_ledger, _validate_state

        if (
            not isinstance(ledger_name, str)
            or ledger_name not in {"paper_forward", "paper_forward_verified", "paper_forward_1d", "paper_forward_1d_verified", "paper_forward_15m", "paper_forward_15m_verified"}
        ):
            raise ValueError("unsupported paper ledger key")
        if not isinstance(paper_state, dict) or paper_state.get("execution_mode") != "PAPER_ONLY":
            raise ValueError("archive audit requires a PAPER_ONLY ledger")
        _validate_state(paper_state)
        closed_trades = []
        archived_trades = []
        for signal_id, trade in paper_state["trades"].items():
            if trade.get("status") != "CLOSED":
                continue
            if trade.get("signal_id") != signal_id:
                raise ValueError("paper trade key does not match signal_id")
            closed_trades.append(trade)
            has_archive_reference = any(
                field in trade for field in (
                    "archive_id", "archive_checksum_sha256", "archive_manifest_id"
                )
            )
            if trade.get("archived") is True:
                archived_trades.append(trade)
            elif "archived" in trade or has_archive_reference:
                raise ValueError("uncommitted archive reference in paper ledger")
        _validate_realized_ledger(paper_state, closed_trades)
        expected_count = paper_state.get("archive_record_count", 0)
        if (
            isinstance(expected_count, bool)
            or not isinstance(expected_count, int)
            or expected_count != len(archived_trades)
        ):
            raise ValueError("paper state archived trade count is invalid")

        chain = self.verify_committed_archive_chain(
            ledger_name,
            paper_state.get("archive_manifest_id"),
            max_segments=max_segments,
            max_records=max_records,
        )
        if chain["record_count"] != expected_count:
            raise ValueError("paper state and committed archive record counts differ")

        for trade in archived_trades:
            signal_id = trade.get("signal_id")
            expected_archive_id = hashlib.sha256(
                json.dumps(
                    {"ledger": ledger_name, "signal_id": signal_id},
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8")
            ).hexdigest()
            reference = chain["record_refs"].get(expected_archive_id)
            if (
                trade.get("archive_id") != expected_archive_id
                or reference is None
                or reference["signal_id"] != signal_id
                or reference["checksum_sha256"] != trade.get("archive_checksum_sha256")
                or reference["manifest_id"] != trade.get("archive_manifest_id")
            ):
                raise ValueError("paper trade archive reference does not match committed history")

        return {
            "status": "PAPER_STATE_ARCHIVE_VERIFIED",
            "ledger": ledger_name,
            "head_manifest_id": chain["head_manifest_id"],
            "segment_count": chain["segment_count"],
            "record_count": chain["record_count"],
        }
