"""Read-only, forward-only eToro bid/ask quote tape.

This collector is intentionally separate from historical OHLC backtests and
PAPER ledgers. It never reads account data or submits trading actions.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

import requests

from config import ASSETS
from etoro_read_only import (
    EtoroAPIError,
    EtoroQuote,
    EtoroQuoteError,
    EtoroReadOnlyClient,
    EtoroResponse,
    normalize_realtime_quotes,
)


DEFAULT_REGISTRY_PATH = Path(__file__).with_name("asset_economic_registry.json")
DEFAULT_TAPE_KEY = "tradingbot:etoro-quote-tape:v1"
DEFAULT_MAX_RECORDS = 10000
MAX_REQUEST_BYTES = 1_000_000
_QUOTE_REJECTION_REASONS = frozenset({
    "DELAYED", "INVALID_BID_ASK", "INVALID_TIMESTAMP", "FUTURE_TIMESTAMP",
    "STALE", "STALE_OPEN_SESSION", "OUTSIDE_LAST_SESSION",
})

_APPEND_SCRIPT = (
    "local added = redis.call('ZADD', KEYS[1], 'NX', ARGV[1], ARGV[2]); "
    "redis.call('ZREMRANGEBYRANK', KEYS[1], 0, -tonumber(ARGV[3])-1); "
    "return {added, redis.call('ZCARD', KEYS[1])}"
)


def _utc(value: datetime) -> datetime:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() != timezone.utc.utcoffset(value)
    ):
        raise ValueError("now_utc must be an aware UTC datetime")
    return value.astimezone(timezone.utc)


def load_enabled_instruments(
    assets: Mapping[str, Mapping[str, Any]],
    registry: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Load exact confirmed instrument IDs for enabled assets only."""
    if not isinstance(assets, Mapping) or not isinstance(registry, Mapping):
        raise ValueError("assets and economic registry must be mappings")
    registry_assets = registry.get("assets")
    if not isinstance(registry_assets, Mapping):
        raise ValueError("economic registry has no assets mapping")

    instruments: dict[str, dict[str, Any]] = {}
    seen_ids: set[int] = set()
    for symbol, config in assets.items():
        if not isinstance(config, Mapping) or config.get("enabled") is not True:
            continue
        record = registry_assets.get(symbol)
        instrument = record.get("instrument") if isinstance(record, Mapping) else None
        if not isinstance(instrument, Mapping) or instrument.get("confirmed") is not True:
            raise ValueError(f"{symbol}: exact eToro instrument evidence is not confirmed")
        instrument_id = instrument.get("etoro_instrument_id")
        if isinstance(instrument_id, bool) or not isinstance(instrument_id, int) or instrument_id <= 0:
            raise ValueError(f"{symbol}: invalid eToro instrument ID")
        if instrument_id in seen_ids:
            raise ValueError(f"{symbol}: duplicate eToro instrument ID")
        seen_ids.add(instrument_id)

        expected_type = str(config.get("type", "")).strip().upper()
        actual_type = str(instrument.get("type", "")).strip().upper()
        if not expected_type or actual_type != expected_type:
            raise ValueError(f"{symbol}: eToro instrument type does not match configuration")
        calendar = config.get("market_calendar")
        if not isinstance(calendar, str) or not calendar.strip():
            raise ValueError(f"{symbol}: market calendar is missing")
        if instrument.get("calendar") != calendar:
            raise ValueError(f"{symbol}: eToro and configured market calendars do not match")
        etoro_symbol = instrument.get("etoro_symbol")
        if not isinstance(etoro_symbol, str) or not etoro_symbol.strip():
            raise ValueError(f"{symbol}: exact eToro symbol is missing")

        instruments[symbol] = {
            "instrument_id": instrument_id,
            "etoro_symbol": etoro_symbol.strip(),
            "instrument_type": expected_type,
            "calendar": calendar,
        }
    if not instruments:
        raise ValueError("no enabled assets have confirmed eToro instrument mappings")
    return instruments


def _validate_snapshot_payload(snapshot: Mapping[str, Any]) -> datetime:
    if (
        not isinstance(snapshot, Mapping)
        or snapshot.get("mode") != "FORWARD_READ_ONLY_QUOTE_TAPE"
        or snapshot.get("account_data_accessed") is not False
        or snapshot.get("orders_submitted") is not False
        or snapshot.get("historical_replay") is not False
    ):
        raise ValueError("quote snapshot violates the forward-only read-only safety boundary")
    snapshot_id = snapshot.get("snapshot_id")
    if not isinstance(snapshot_id, str) or len(snapshot_id) != 64:
        raise ValueError("quote snapshot is missing its SHA-256 identity")
    unsigned = dict(snapshot)
    unsigned.pop("snapshot_id", None)
    canonical = json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    expected_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if snapshot_id != expected_id:
        raise ValueError("quote snapshot SHA-256 identity does not match its payload")
    try:
        captured_at = datetime.fromisoformat(
            str(snapshot.get("captured_at")).replace("Z", "+00:00")
        )
    except ValueError as exc:
        raise ValueError("quote snapshot capture timestamp is invalid") from exc
    return _utc(captured_at)


def _quote_response_for_item(
    item: Mapping[str, Any],
    response: EtoroResponse,
    collection_key: str,
) -> EtoroResponse:
    # A bulk HTTP 206 may contain individually valid quotes alongside missing
    # instruments. Validate each returned record independently without treating
    # the partial collection as a complete quote set.
    return EtoroResponse(
        {collection_key: [dict(item)]},
        200,
        dict(response.headers or {}),
    )


def collect_forward_quote_snapshot(
    client: Any,
    *,
    assets: Mapping[str, Mapping[str, Any]] = ASSETS,
    registry: Mapping[str, Any],
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Capture one timestamped bid/ask snapshot; never use historical bars."""
    now = _utc(now_utc) if now_utc is not None else None
    instruments = load_enabled_instruments(assets, registry)
    expected_by_id = {
        item["instrument_id"]: (symbol, item)
        for symbol, item in instruments.items()
    }
    ids = sorted(expected_by_id)
    response = client.get_rates(ids)
    if now is None:
        # Age quotes at receipt. Request or retry latency is not provider clock skew.
        now = datetime.now(timezone.utc)
    if response.status_code not in {200, 206}:
        raise EtoroAPIError(
            f"eToro rates request returned HTTP {response.status_code}"
        )
    if not isinstance(response.data, Mapping):
        raise EtoroAPIError("eToro rates response is not a JSON object")
    collection_key = "rates" if "rates" in response.data else "results"
    items = response.data.get(collection_key)
    if not isinstance(items, list):
        raise EtoroAPIError("eToro rates response has no quote list")

    items_by_id: dict[int, Mapping[str, Any]] = {}
    id_fields = ("instrumentID", "instrumentId")
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise EtoroAPIError(f"Invalid eToro quote record at index {index}")
        present = [field for field in id_fields if field in item]
        if len(present) != 1:
            raise EtoroAPIError(f"Invalid instrument ID in quote record {index}")
        instrument_id = item[present[0]]
        if isinstance(instrument_id, bool) or not isinstance(instrument_id, int):
            raise EtoroAPIError(f"Invalid instrument ID in quote record {index}")
        if instrument_id not in expected_by_id:
            raise EtoroAPIError(f"Unexpected eToro instrument ID {instrument_id}")
        if instrument_id in items_by_id:
            raise EtoroAPIError(f"Duplicate eToro quote for instrument {instrument_id}")
        items_by_id[instrument_id] = item

    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "mode": "FORWARD_READ_ONLY_QUOTE_TAPE",
        "source": "eToro Public Market Data API",
        "captured_at": now.isoformat(),
        "source_http_status": response.status_code,
        "account_data_accessed": False,
        "orders_submitted": False,
        "historical_replay": False,
        "execution_assumption": (
            "LONG entry reference=ASK; LONG exit reference=BID. "
            "Quotes are observations, not broker fills."
        ),
        "assets": {},
    }

    fresh_count = 0
    last_session_count = 0
    missing_count = 0
    for symbol, item in instruments.items():
        instrument_id = item["instrument_id"]
        raw_quote = items_by_id.get(instrument_id)
        asset_record: dict[str, Any] = {
            "instrument_id": instrument_id,
            "etoro_symbol": item["etoro_symbol"],
            "calendar": item["calendar"],
            "status": "MISSING_QUOTE",
            "actionable_quote": False,
            "quote_timestamp": None,
            "quote_age_seconds": None,
            "bid": None,
            "ask": None,
            "spread_bps": None,
            "error": None,
        }
        if raw_quote is None:
            missing_count += 1
            snapshot["assets"][symbol] = asset_record
            continue
        try:
            normalized = normalize_realtime_quotes(
                _quote_response_for_item(raw_quote, response, collection_key),
                [instrument_id],
                now,
                max_age_seconds=30,
                asset_calendars={instrument_id: item["calendar"]},
                max_closed_age_seconds=604800,
            )[instrument_id]
        except (EtoroAPIError, ValueError, TypeError) as exc:
            asset_record["status"] = "QUOTE_REJECTED"
            asset_record["rejection_reason"] = (
                exc.reason if isinstance(exc, EtoroQuoteError) else "UNCLASSIFIED"
            )
            missing_count += 1
            snapshot["assets"][symbol] = asset_record
            continue

        age_seconds = (now - normalized.timestamp).total_seconds()
        asset_record["quote_timestamp"] = normalized.timestamp.isoformat()
        asset_record["quote_age_seconds"] = round(age_seconds, 3)
        if normalized.quote_type != "realtime":
            asset_record["status"] = "LAST_SESSION_NOT_EXECUTABLE"
            last_session_count += 1
            snapshot["assets"][symbol] = asset_record
            continue

        bid = normalized.bid
        ask = normalized.ask
        midpoint = (bid + ask) / Decimal("2")
        if midpoint <= 0:
            asset_record["status"] = "QUOTE_REJECTED"
            asset_record["rejection_reason"] = "INVALID_BID_ASK"
            missing_count += 1
            snapshot["assets"][symbol] = asset_record
            continue
        spread_bps = (ask - bid) / midpoint * Decimal("10000")
        asset_record.update({
            "status": "FRESH_REALTIME",
            "actionable_quote": True,
            "bid": format(bid, "f"),
            "ask": format(ask, "f"),
            "midpoint": format(midpoint, "f"),
            "spread_bps": format(spread_bps, "f"),
        })
        fresh_count += 1
        snapshot["assets"][symbol] = asset_record

    snapshot["summary"] = {
        "configured_enabled_assets": len(instruments),
        "fresh_realtime_quotes": fresh_count,
        "last_session_quotes_not_executable": last_session_count,
        "missing_or_rejected_quotes": missing_count,
        "coverage_complete": fresh_count == len(instruments),
    }
    canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    snapshot["snapshot_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return snapshot


class UpstashEtoroQuoteTapeStore:
    """Append-only sorted-set tape under a dedicated key, separate from PAPER state."""

    def __init__(
        self,
        url: str,
        token: str,
        key: str = DEFAULT_TAPE_KEY,
        *,
        max_records: int = DEFAULT_MAX_RECORDS,
        timeout: float = 10,
        session: Any = None,
    ):
        parsed = urlparse(url) if isinstance(url, str) else None
        if not parsed or parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("Upstash HTTPS REST URL is required")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("Upstash REST token is required")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("quote tape key is required")
        if isinstance(max_records, bool) or not isinstance(max_records, int) or max_records < 100:
            raise ValueError("max_records must be an integer >= 100")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout must be positive")
        self.url = url.rstrip("/")
        self.token = token
        self.key = key
        self.max_records = max_records
        self.timeout = float(timeout)
        self.session = session or requests

    def read_window(
        self,
        start_utc: datetime,
        end_utc: datetime,
        *,
        limit: int = DEFAULT_MAX_RECORDS,
    ) -> list[dict[str, Any]]:
        """Read stored snapshots by capture time for later signal/quote alignment."""
        start = _utc(start_utc)
        end = _utc(end_utc)
        if end < start:
            raise ValueError("quote tape window end precedes start")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= self.max_records
        ):
            raise ValueError("quote tape read limit is outside the configured retention")
        command = [
            "ZRANGEBYSCORE",
            self.key,
            str(int(start.timestamp() * 1000)),
            str(int(end.timestamp() * 1000)),
            "LIMIT",
            "0",
            str(limit),
        ]
        body = json.dumps(command, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_REQUEST_BYTES:
            raise ValueError("quote tape read request exceeds the request-size limit")
        response = self.session.post(
            self.url,
            data=body,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, Mapping) or "error" in payload:
            raise RuntimeError("Upstash quote-tape read failed")
        result = payload.get("result")
        if not isinstance(result, list) or len(result) > limit:
            raise RuntimeError("Upstash quote-tape read returned an invalid result")
        snapshots = []
        for raw in result:
            if not isinstance(raw, str):
                raise RuntimeError("Upstash quote-tape record is not a JSON string")
            try:
                snapshot = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RuntimeError("Upstash quote-tape record contains invalid JSON") from exc
            try:
                captured_at = _validate_snapshot_payload(snapshot)
            except ValueError as exc:
                raise RuntimeError("Upstash quote-tape record failed its safety/integrity check") from exc
            if captured_at < start or captured_at > end:
                raise RuntimeError("Upstash quote-tape record is outside the requested time window")
            snapshots.append(snapshot)
        return snapshots

    def append(self, snapshot: Mapping[str, Any]) -> dict[str, Any]:
        captured_at = _validate_snapshot_payload(snapshot)
        encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        command = [
            "EVAL",
            _APPEND_SCRIPT,
            1,
            self.key,
            str(int(captured_at.timestamp() * 1000)),
            encoded,
            str(self.max_records),
        ]
        body = json.dumps(command, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_REQUEST_BYTES:
            raise ValueError("quote snapshot exceeds the Upstash request-size limit")
        response = self.session.post(
            self.url,
            data=body,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, Mapping) or "error" in payload:
            raise RuntimeError("Upstash quote-tape append failed")
        result = payload.get("result")
        if (
            not isinstance(result, list)
            or len(result) != 2
            or type(result[0]) is not int
            or type(result[1]) is not int
            or result[0] not in {0, 1}
            or result[1] < 0
        ):
            raise RuntimeError("Upstash quote-tape append returned an invalid result")
        return {
            "inserted": result[0] == 1,
            "retained_records": result[1],
            "snapshot_id": snapshot.get("snapshot_id"),
        }


def summarize_quote_capture_assets(snapshot: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return per-asset status and allowlisted diagnostics without raw provider errors."""
    assets = snapshot.get("assets") if isinstance(snapshot, Mapping) else None
    if not isinstance(assets, Mapping):
        raise ValueError("quote snapshot assets field is invalid")

    diagnostics = {}
    for symbol, record in sorted(assets.items()):
        if not isinstance(symbol, str) or not symbol or not isinstance(record, Mapping):
            raise ValueError("quote snapshot asset diagnostic is invalid")
        status = record.get("status")
        if status not in {
            "FRESH_REALTIME",
            "LAST_SESSION_NOT_EXECUTABLE",
            "MISSING_QUOTE",
            "QUOTE_REJECTED",
        }:
            raise ValueError(f"{symbol}: quote status is invalid")
        diagnostics[symbol] = {
            "status": status,
            "actionable_quote": (
                status == "FRESH_REALTIME"
                and record.get("actionable_quote") is True
            ),
            "quote_age_seconds": record.get("quote_age_seconds"),
            "spread_bps": record.get("spread_bps") if status == "FRESH_REALTIME" else None,
        }
        if status == "QUOTE_REJECTED":
            reason = record.get("rejection_reason")
            diagnostics[symbol]["rejection_reason"] = (
                reason if isinstance(reason, str) and reason in _QUOTE_REJECTION_REASONS
                else "UNCLASSIFIED"
            )
    return diagnostics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY_PATH))
    parser.add_argument("--max-records", type=int, default=DEFAULT_MAX_RECORDS)
    args = parser.parse_args()

    registry = json.loads(Path(args.registry).read_text(encoding="utf-8"))
    client = EtoroReadOnlyClient()
    snapshot = collect_forward_quote_snapshot(client, registry=registry)
    store = UpstashEtoroQuoteTapeStore(
        os.getenv("UPSTASH_REDIS_REST_URL", ""),
        os.getenv("UPSTASH_REDIS_REST_TOKEN", ""),
        max_records=args.max_records,
    )
    stored = store.append(snapshot)
    print(json.dumps({
        "status": "STORED" if stored["inserted"] else "DUPLICATE",
        "captured_at": snapshot["captured_at"],
        "source_http_status": snapshot["source_http_status"],
        "summary": snapshot["summary"],
        "asset_diagnostics": summarize_quote_capture_assets(snapshot),
        "retained_records": stored["retained_records"],
        "snapshot_id": stored["snapshot_id"],
        "account_data_accessed": False,
        "orders_submitted": False,
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
