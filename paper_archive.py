"""Deterministic, verifiable envelopes for PAPER_ONLY closed-trade archives.

This module deliberately performs no persistence, network access, or ledger
mutation. A caller must first reconcile the source paper ledger and must not
compact it until the archive has been durably written and read back.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Iterable

ARCHIVE_SCHEMA_VERSION = 1
SUPPORTED_LEDGERS = frozenset({
    "paper_forward", "paper_forward_verified",
    "paper_forward_1d", "paper_forward_1d_verified",
    "paper_forward_15m", "paper_forward_15m_verified",
})


def _canonical_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False,
            separators=(",", ":"), sort_keys=True,
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("archive payload must contain finite JSON values") from exc


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_bytes(value)).hexdigest()


def _validate_ledger_name(ledger_name: str) -> None:
    if not isinstance(ledger_name, str) or ledger_name not in SUPPORTED_LEDGERS:
        raise ValueError("unsupported paper archive ledger")


def build_archive_record(ledger_name: str, signal_id: str, trade: dict) -> dict:
    """Build a stable envelope for one CLOSED trade; hash detects corruption, not forgery."""
    _validate_ledger_name(ledger_name)
    if not isinstance(signal_id, str) or not signal_id.strip():
        raise ValueError("archive signal_id must be a non-empty string")
    if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
        raise ValueError("only CLOSED paper trades can be archived")
    if trade.get("signal_id") != signal_id:
        raise ValueError("archive signal_id does not match the trade")

    detached_trade = json.loads(_canonical_bytes(trade).decode("utf-8"))
    archive_id = _sha256({"ledger": ledger_name, "signal_id": signal_id})
    body = {
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "archive_id": archive_id,
        "ledger": ledger_name,
        "signal_id": signal_id,
        "trade": detached_trade,
    }
    return {**body, "checksum_sha256": _sha256(body)}


def verify_archive_record(record: dict) -> bool:
    """Fail closed unless identity, schema, CLOSED status and checksum agree."""
    if not isinstance(record, dict):
        raise ValueError("archive record must be an object")
    if set(record) != {
        "archive_schema_version", "archive_id", "ledger",
        "signal_id", "trade", "checksum_sha256",
    }:
        raise ValueError("archive record fields are invalid")
    if type(record.get("archive_schema_version")) is not int or record["archive_schema_version"] != ARCHIVE_SCHEMA_VERSION:
        raise ValueError("unsupported paper archive record schema")
    ledger_name = record.get("ledger")
    _validate_ledger_name(ledger_name)
    signal_id = record.get("signal_id")
    trade = record.get("trade")
    if not isinstance(signal_id, str) or not signal_id.strip():
        raise ValueError("archive signal_id must be a non-empty string")
    if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
        raise ValueError("archive record does not contain a CLOSED trade")
    if trade.get("signal_id") != signal_id:
        raise ValueError("archive signal_id does not match the trade")

    expected_id = _sha256({"ledger": ledger_name, "signal_id": signal_id})
    if not hmac.compare_digest(str(record.get("archive_id", "")), expected_id):
        raise ValueError("paper archive record identity is invalid")
    body = {
        "archive_schema_version": record["archive_schema_version"],
        "archive_id": record["archive_id"],
        "ledger": ledger_name,
        "signal_id": signal_id,
        "trade": trade,
    }
    expected_checksum = _sha256(body)
    if not hmac.compare_digest(
        str(record.get("checksum_sha256", "")), expected_checksum
    ):
        raise ValueError("paper archive record checksum does not match")
    return True


def build_archive_manifest(ledger_name: str, records: Iterable[dict]) -> dict:
    """Build a deterministic manifest over verified archive records."""
    _validate_ledger_name(ledger_name)
    verified = []
    seen_ids = set()
    for record in records:
        verify_archive_record(record)
        if record["ledger"] != ledger_name:
            raise ValueError("archive manifest cannot mix paper ledgers")
        archive_id = record["archive_id"]
        if archive_id in seen_ids:
            raise ValueError("archive manifest contains duplicate records")
        seen_ids.add(archive_id)
        verified.append({
            "archive_id": archive_id,
            "signal_id": record["signal_id"],
            "checksum_sha256": record["checksum_sha256"],
        })
    verified.sort(key=lambda item: item["archive_id"])
    body = {
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "ledger": ledger_name,
        "record_count": len(verified),
        "records": verified,
    }
    return {
        **body,
        "manifest_id": _sha256({"kind": "paper_archive_manifest", **body}),
        "checksum_sha256": _sha256(body),
    }


def verify_archive_manifest(manifest: dict, records: Iterable[dict]) -> bool:
    """Verify manifest integrity and exact membership; the trusted source must anchor it."""
    if not isinstance(manifest, dict):
        raise ValueError("archive manifest must be an object")
    if set(manifest) != {
        "archive_schema_version", "ledger", "record_count",
        "records", "manifest_id", "checksum_sha256",
    }:
        raise ValueError("archive manifest fields are invalid")
    if type(manifest.get("archive_schema_version")) is not int or manifest["archive_schema_version"] != ARCHIVE_SCHEMA_VERSION:
        raise ValueError("unsupported paper archive manifest schema")
    expected = build_archive_manifest(manifest.get("ledger"), records)
    if type(manifest.get("record_count")) is not int or manifest["record_count"] != expected["record_count"]:
        raise ValueError("paper archive manifest record count does not match")
    if manifest.get("records") != expected["records"]:
        raise ValueError("paper archive manifest membership does not match")
    if not hmac.compare_digest(
        str(manifest.get("manifest_id", "")), expected["manifest_id"]
    ):
        raise ValueError("paper archive manifest identity is invalid")
    if not hmac.compare_digest(
        str(manifest.get("checksum_sha256", "")), expected["checksum_sha256"]
    ):
        raise ValueError("paper archive manifest checksum does not match")
    return True


def build_reconciled_archive_bundle(ledger_name: str, paper_state: dict) -> dict:
    """Build the next archive segment from newly closed, not-yet-archived trades."""
    _validate_ledger_name(ledger_name)
    if not isinstance(paper_state, dict) or paper_state.get("execution_mode") != "PAPER_ONLY":
        raise ValueError("archive source must be a PAPER_ONLY ledger")

    from paper_forward import _validate_realized_ledger, _validate_state, _timestamp

    _validate_state(paper_state)
    closed_trades = []
    archived_trades = []
    new_closed_trades = []
    for signal_id, trade in paper_state["trades"].items():
        if trade.get("status") != "CLOSED":
            continue
        if trade.get("signal_id") != signal_id:
            raise ValueError("paper ledger trade key does not match signal_id")
        closed_trades.append(trade)
        if trade.get("archived") is True:
            archived_trades.append(trade)
        elif "archived" in trade or any(
            field in trade for field in (
                "archive_id", "archive_checksum_sha256", "archive_manifest_id"
            )
        ):
            raise ValueError("uncommitted archive references on a non-archived trade")
        else:
            new_closed_trades.append(trade)

    # Reconcile the complete realized ledger, including compact summaries from
    # earlier archive segments, before selecting only newly closed trades.
    _validate_realized_ledger(paper_state, closed_trades)

    parent_manifest_id = paper_state.get("archive_manifest_id")
    parent_record_count = paper_state.get("archive_record_count", 0)
    if (
        isinstance(parent_record_count, bool)
        or not isinstance(parent_record_count, int)
        or parent_record_count != len(archived_trades)
    ):
        raise ValueError("paper archive record count does not match archived summaries")
    if archived_trades:
        if not _valid_sha256(parent_manifest_id):
            raise ValueError("paper archive head manifest ID is missing or invalid")
    elif parent_manifest_id is not None or parent_record_count != 0:
        raise ValueError("paper archive head exists without archived trade summaries")

    for trade in archived_trades:
        expected_archive_id = _sha256({
            "ledger": ledger_name,
            "signal_id": trade["signal_id"],
        })
        if trade.get("archive_id") != expected_archive_id:
            raise ValueError("archived paper trade ID does not match its signal")
        if not _valid_sha256(trade.get("archive_checksum_sha256")):
            raise ValueError("archived paper trade checksum is missing or invalid")
        if not _valid_sha256(trade.get("archive_manifest_id")):
            raise ValueError("archived paper trade manifest reference is invalid")

    required_evidence = (
        "entry_fill_price", "exit_fill_price", "quantity", "risk_budget_usd",
        "gross_pnl_usd", "result_r", "entry_timestamp", "exit_timestamp",
        "exit_reason", "signal_evidence", "entry_bar", "exit_bar",
    )
    for trade in new_closed_trades:
        missing = [field for field in required_evidence if field not in trade]
        if missing:
            raise ValueError(
                "closed paper trade is missing archival evidence: " + ", ".join(missing)
            )
        if not isinstance(trade.get("signal_evidence"), dict):
            raise ValueError("closed paper trade signal_evidence must be an object")
        if not isinstance(trade.get("entry_bar"), dict) or not isinstance(trade.get("exit_bar"), dict):
            raise ValueError("closed paper trade entry/exit bar evidence must be objects")
        if not isinstance(trade.get("exit_reason"), str) or not trade["exit_reason"].strip():
            raise ValueError("closed paper trade exit_reason is invalid")
        _timestamp(trade["entry_timestamp"], "closed_trade.entry_timestamp")
        _timestamp(trade["exit_timestamp"], "closed_trade.exit_timestamp")

    records = [
        build_archive_record(ledger_name, trade["signal_id"], trade)
        for trade in new_closed_trades
    ]
    records.sort(key=lambda item: item["archive_id"])
    manifest = (
        build_archive_segment_manifest(
            ledger_name, parent_manifest_id, parent_record_count, records
        )
        if records else None
    )
    return {"manifest": manifest, "records": records}


def verify_reconciled_archive_bundle(
    ledger_name: str, paper_state: dict, bundle: dict
) -> bool:
    """Verify exact membership of the next segment against the source ledger."""
    if not isinstance(bundle, dict) or set(bundle) != {"manifest", "records"}:
        raise ValueError("paper archive bundle fields are invalid")
    expected = build_reconciled_archive_bundle(ledger_name, paper_state)
    records = bundle.get("records")
    if not isinstance(records, list):
        raise ValueError("paper archive bundle records are invalid")

    if expected["manifest"] is None:
        if records or bundle.get("manifest") is not None:
            raise ValueError("empty archive segment unexpectedly contains records")
        return True

    # A committed segment may contain a deterministic prefix of the remaining
    # archive records. This allows byte-bounded compaction to advance in safe
    # steps while preserving the source order and append-only manifest chain.
    expected_records = expected["records"]
    if (
        not records
        or len(records) > len(expected_records)
        or records != expected_records[:len(records)]
    ):
        raise ValueError(
            "paper archive bundle does not match a prefix of the reconciled source ledger"
        )

    expected_manifest = build_archive_segment_manifest(
        ledger_name,
        expected["manifest"]["parent_manifest_id"],
        expected["manifest"]["parent_record_count"],
        records,
    )
    if bundle.get("manifest") != expected_manifest:
        raise ValueError("paper archive bundle manifest does not match the source ledger")
    verify_archive_segment_manifest(bundle["manifest"], records)
    return True

_ARCHIVED_SUMMARY_FIELDS = (
    "signal_id",
    "asset",
    "timeframe",
    "status",
    "entry_fill_price",
    "exit_fill_price",
    "quantity",
    "exit_timestamp",
    "gross_pnl_usd",
    "result_r",
    "risk_budget_usd",
    "risk_conversion_rate_to_usd",
    "cost_mode",
    "costs_usd",
    "net_pnl_usd",
    "result_r_net",
)


def compact_archived_trade(record: dict, manifest: dict) -> dict:
    """Replace bulky signal/bar evidence with a compact, reconciliable summary."""
    verify_archive_record(record)
    if not isinstance(manifest, dict) or manifest.get("ledger") != record["ledger"]:
        raise ValueError("archive manifest ledger does not match the trade")
    manifest_id = manifest.get("manifest_id")
    if (
        not isinstance(manifest_id, str)
        or len(manifest_id) != 64
        or any(char not in "0123456789abcdef" for char in manifest_id)
    ):
        raise ValueError("archive manifest ID is invalid")

    descriptor = {
        "archive_id": record["archive_id"],
        "signal_id": record["signal_id"],
        "checksum_sha256": record["checksum_sha256"],
    }
    if descriptor not in manifest.get("records", []):
        raise ValueError("archive manifest does not contain this trade")

    trade = record["trade"]
    summary = {
        field: trade[field]
        for field in _ARCHIVED_SUMMARY_FIELDS
        if field in trade
    }
    summary.update({
        "archived": True,
        "archive_id": record["archive_id"],
        "archive_checksum_sha256": record["checksum_sha256"],
        "archive_manifest_id": manifest_id,
    })
    return summary


def compact_reconciled_paper_state(
    ledger_name: str, paper_state: dict, bundle: dict
) -> dict:
    """Purely compact closed trades after exact archive/source reconciliation.

    The caller must durably store and read back the archive bundle before
    persisting this returned state. This function performs no I/O or mutation
    of the supplied paper_state.
    """
    verify_reconciled_archive_bundle(ledger_name, paper_state, bundle)
    from paper_forward import (
        paper_portfolio_snapshot,
        paper_summary,
    )

    source_copy = json.loads(_canonical_bytes(paper_state).decode("utf-8"))
    compacted = json.loads(_canonical_bytes(paper_state).decode("utf-8"))
    if not bundle["records"]:
        return compacted

    manifest = bundle["manifest"]

    for record in bundle["records"]:
        signal_id = record["signal_id"]
        compacted["trades"][signal_id] = compact_archived_trade(
            record, manifest
        )
    compacted["archive_manifest_id"] = manifest["manifest_id"]
    compacted["archive_record_count"] = manifest["total_record_count"]

    # Re-run the production paper-engine validators and compare every public
    # accounting/statistics projection. Any metric drift blocks compaction.
    before_summary = paper_summary(source_copy)
    after_summary = paper_summary(compacted)
    if before_summary != after_summary:
        raise ValueError("paper summary changed after archive compaction")

    before_snapshot = paper_portfolio_snapshot(
        source_copy,
        expected_initial_capital_usd=source_copy["initial_capital_usd"],
    )
    after_snapshot = paper_portfolio_snapshot(
        compacted,
        expected_initial_capital_usd=compacted["initial_capital_usd"],
    )
    if before_snapshot != after_snapshot:
        raise ValueError("paper portfolio snapshot changed after archive compaction")
    return compacted


def _valid_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def build_archive_segment_manifest(
    ledger_name: str,
    parent_manifest_id: str | None,
    parent_record_count: int,
    records: Iterable[dict],
) -> dict:
    """Build a bounded immutable manifest segment linked to its prior segment."""
    _validate_ledger_name(ledger_name)
    if (
        isinstance(parent_record_count, bool)
        or not isinstance(parent_record_count, int)
        or parent_record_count < 0
    ):
        raise ValueError("archive parent record count is invalid")
    if parent_manifest_id is None:
        if parent_record_count != 0:
            raise ValueError("root archive segment cannot have a parent record count")
    elif not _valid_sha256(parent_manifest_id):
        raise ValueError("archive parent manifest ID is invalid")

    descriptors = []
    seen_ids = set()
    for record in records:
        verify_archive_record(record)
        if record["ledger"] != ledger_name:
            raise ValueError("archive segment cannot mix paper ledgers")
        archive_id = record["archive_id"]
        if archive_id in seen_ids:
            raise ValueError("archive segment contains duplicate records")
        seen_ids.add(archive_id)
        descriptors.append({
            "archive_id": archive_id,
            "signal_id": record["signal_id"],
            "checksum_sha256": record["checksum_sha256"],
        })
    if not descriptors:
        raise ValueError("archive segment must contain at least one record")
    descriptors.sort(key=lambda item: item["archive_id"])
    body = {
        "archive_schema_version": ARCHIVE_SCHEMA_VERSION,
        "ledger": ledger_name,
        "parent_manifest_id": parent_manifest_id,
        "parent_record_count": parent_record_count,
        "segment_record_count": len(descriptors),
        "total_record_count": parent_record_count + len(descriptors),
        "records": descriptors,
    }
    return {
        **body,
        "manifest_id": _sha256({"kind": "paper_archive_segment", **body}),
        "checksum_sha256": _sha256(body),
    }


def verify_archive_segment_manifest(manifest: dict, records: Iterable[dict]) -> bool:
    """Verify one segment against its exact immutable record set."""
    if not isinstance(manifest, dict) or set(manifest) != {
        "archive_schema_version", "ledger", "parent_manifest_id",
        "parent_record_count", "segment_record_count", "total_record_count",
        "records", "manifest_id", "checksum_sha256",
    }:
        raise ValueError("archive segment manifest fields are invalid")
    if (
        type(manifest.get("archive_schema_version")) is not int
        or manifest["archive_schema_version"] != ARCHIVE_SCHEMA_VERSION
    ):
        raise ValueError("unsupported archive segment schema")
    expected = build_archive_segment_manifest(
        manifest.get("ledger"),
        manifest.get("parent_manifest_id"),
        manifest.get("parent_record_count"),
        records,
    )
    for field in (
        "segment_record_count", "total_record_count", "records",
        "manifest_id", "checksum_sha256",
    ):
        if manifest.get(field) != expected[field]:
            raise ValueError(f"archive segment {field} does not match")
    if type(manifest.get("segment_record_count")) is not int:
        raise ValueError("archive segment record count is invalid")
    if type(manifest.get("total_record_count")) is not int:
        raise ValueError("archive total record count is invalid")
    return True


def verify_archive_manifest_chain(
    manifests: Iterable[dict],
    records_by_segment: Iterable[Iterable[dict]],
) -> dict:
    """Verify an ordered append-only chain and prevent cross-segment duplicates."""
    manifest_list = list(manifests)
    record_groups = [list(group) for group in records_by_segment]
    if len(manifest_list) != len(record_groups):
        raise ValueError("archive manifest chain segment count does not match")

    parent_id = None
    parent_count = 0
    seen_archive_ids = set()
    ledger_name = None
    for manifest, records in zip(manifest_list, record_groups):
        if not isinstance(manifest, dict):
            raise ValueError("archive manifest chain contains an invalid segment")
        if manifest.get("parent_manifest_id") != parent_id:
            raise ValueError("archive manifest chain parent ID does not match")
        if manifest.get("parent_record_count") != parent_count:
            raise ValueError("archive manifest chain parent count does not match")
        if ledger_name is None:
            ledger_name = manifest.get("ledger")
        elif manifest.get("ledger") != ledger_name:
            raise ValueError("archive manifest chain cannot mix paper ledgers")

        verify_archive_segment_manifest(manifest, records)
        for record in records:
            archive_id = record["archive_id"]
            if archive_id in seen_archive_ids:
                raise ValueError("archive manifest chain contains duplicate records")
            seen_archive_ids.add(archive_id)

        parent_id = manifest["manifest_id"]
        parent_count = manifest["total_record_count"]

    return {
        "ledger": ledger_name,
        "head_manifest_id": parent_id,
        "record_count": parent_count,
    }
