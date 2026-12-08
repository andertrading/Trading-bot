"""Idempotent staging of immutable PAPER_ONLY archive records in Upstash.

This store only stages and reads back archive records/manifests. It never
updates the operational paper ledger or performs final compaction.
"""
from __future__ import annotations

import json
from urllib.parse import quote

import requests

from paper_archive import (
    verify_archive_manifest,
    verify_archive_record,
    verify_archive_segment_manifest,
)


class UpstashPaperArchiveStore:
    """Immutable, idempotent archive staging over the Upstash REST API."""

    _IMMUTABLE_PUT_SCRIPT = (
        "local existing = redis.call('GET', KEYS[1]); "
        "if not existing then redis.call('SET', KEYS[1], ARGV[1]); return 1 end; "
        "if existing == ARGV[1] then return 2 end; "
        "return -1"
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
