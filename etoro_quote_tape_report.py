"""Read-only spread-distribution report for the forward eToro quote tape."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os

import pandas as pd

from data_engine import _exchange_calendar_for_asset, _market_calendar_name
from etoro_quote_tape import (
    DEFAULT_MAX_RECORDS,
    UpstashEtoroQuoteTapeStore,
    _validate_snapshot_payload,
)


def _decimal(value: object, field: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} is not a valid decimal") from None
    if not number.is_finite() or number < 0:
        raise ValueError(f"{field} must be finite and non-negative")
    return number


def _validated_fresh_quote(
    record: dict,
    symbol: str,
    captured_at: datetime,
) -> tuple[datetime, Decimal, Decimal, Decimal]:
    try:
        age = Decimal(str(record.get("quote_age_seconds")))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{symbol}.quote_age_seconds is invalid") from None
    if not age.is_finite() or age < Decimal("-5") or age > Decimal("30"):
        raise ValueError(f"{symbol}.quote_age_seconds is outside the accepted freshness window")
    timestamp = record.get("quote_timestamp")
    if not isinstance(timestamp, str) or not timestamp.strip():
        raise ValueError(f"{symbol}.quote_timestamp is missing")
    try:
        parsed_timestamp = datetime.fromisoformat(
            timestamp.strip().replace("Z", "+00:00")
        )
    except ValueError:
        raise ValueError(f"{symbol}.quote_timestamp is invalid") from None
    if parsed_timestamp.tzinfo is None or parsed_timestamp.utcoffset() is None:
        raise ValueError(f"{symbol}.quote_timestamp must include a timezone")
    capture_age = Decimal(str(
        (captured_at - parsed_timestamp.astimezone(timezone.utc)).total_seconds()
    ))
    if (
        not capture_age.is_finite()
        or capture_age < Decimal("-5")
        or capture_age > Decimal("30")
        or abs(capture_age - age) > Decimal("0.01")
    ):
        raise ValueError(
            f"{symbol}.quote_age_seconds does not reconcile to captured_at and quote_timestamp"
        )
    bid = _decimal(record.get("bid"), f"{symbol}.bid")
    ask = _decimal(record.get("ask"), f"{symbol}.ask")
    if bid <= 0 or ask <= 0 or ask < bid:
        raise ValueError(f"{symbol} has an invalid bid/ask pair")
    midpoint = (bid + ask) / Decimal("2")
    expected = (ask - bid) / midpoint * Decimal("10000")
    observed = _decimal(record.get("spread_bps"), f"{symbol}.spread_bps")
    if abs(expected - observed) > Decimal("0.000001"):
        raise ValueError(f"{symbol}.spread_bps does not reconcile to bid/ask")
    return parsed_timestamp.astimezone(timezone.utc), bid, ask, expected.normalize()


def _median(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    count = len(ordered)
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal("2")


def _nearest_rank(values: list[Decimal], percentile: Decimal) -> Decimal:
    ordered = sorted(values)
    index = max(0, int((percentile * len(ordered)).to_integral_value(rounding="ROUND_CEILING")) - 1)
    return ordered[index]


def _market_session_at(symbol: str, instant: datetime) -> str:
    """Classify an instant by the exchange calendar."""
    if _market_calendar_name(symbol) == "24/7":
        return "continuous"
    calendar = _exchange_calendar_for_asset(symbol)
    if calendar is None:
        return "unknown"
    timestamp = pd.Timestamp(instant)
    date = timestamp.tz_convert("UTC").tz_localize(None).normalize()
    if not calendar.first_session <= date <= calendar.last_session:
        return "unknown"
    if (
        calendar.is_session(date)
        and calendar.session_open(date) <= timestamp < calendar.session_close(date)
    ):
        return "regular"
    return "outside_regular"


def _spread_statistics(quotes: dict[datetime, Decimal], min_samples: int) -> dict:
    spreads = list(quotes.values())
    count = len(spreads)
    return {
        "status": "READY_FOR_SPREAD_REVIEW" if count >= min_samples else "INSUFFICIENT_SAMPLE",
        "fresh_realtime_samples": count,
        "fresh_quote_days_utc": len({timestamp.date() for timestamp in quotes}),
        "median_spread_bps": format(_median(spreads), "f") if spreads else None,
        "p90_spread_bps": format(_nearest_rank(spreads, Decimal("0.90")), "f") if spreads else None,
        "max_spread_bps": format(max(spreads), "f") if spreads else None,
    }


def summarize_quote_snapshots(
    snapshots: list[dict],
    *,
    min_samples: int = 100,
) -> dict:
    """Summarize only fresh realtime quote spreads; stale quotes never enter stats."""
    if not isinstance(snapshots, list):
        raise ValueError("snapshots must be a list")
    if isinstance(min_samples, bool) or not isinstance(min_samples, int) or min_samples < 1:
        raise ValueError("min_samples must be a positive integer")

    seen_ids = set()
    grouped: dict[str, dict[str, object]] = {}
    captured_times = []
    for snapshot in snapshots:
        captured_at = _validate_snapshot_payload(snapshot)
        snapshot_id = snapshot["snapshot_id"]
        if snapshot_id in seen_ids:
            continue
        seen_ids.add(snapshot_id)
        captured_times.append(captured_at)
        assets = snapshot.get("assets")
        if not isinstance(assets, dict):
            raise ValueError("quote snapshot assets field is invalid")
        for symbol, record in assets.items():
            if not isinstance(symbol, str) or not isinstance(record, dict):
                raise ValueError("quote snapshot asset record is invalid")
            item = grouped.setdefault(symbol, {
                "fresh_quotes_by_timestamp": {},
                "fresh_capture_count": 0,
                "last_session_count": 0,
                "missing_or_rejected_count": 0,
                "capture_count": 0,
                "coverage_by_capture_session": {},
            })
            item["capture_count"] += 1
            session = item["coverage_by_capture_session"].setdefault(
                _market_session_at(symbol, captured_at),
                {"captures": 0, "fresh_realtime_captures": 0,
                 "last_session_not_executable": 0, "missing_or_rejected": 0},
            )
            session["captures"] += 1
            if record.get("status") == "FRESH_REALTIME" and record.get("actionable_quote") is True:
                timestamp, bid, ask, spread = _validated_fresh_quote(record, symbol, captured_at)
                quotes = item["fresh_quotes_by_timestamp"].setdefault(timestamp, set())
                quotes.add((bid, ask, spread))
                item["fresh_capture_count"] += 1
                session["fresh_realtime_captures"] += 1
            elif record.get("status") == "LAST_SESSION_NOT_EXECUTABLE":
                item["last_session_count"] += 1
                session["last_session_not_executable"] += 1
            else:
                item["missing_or_rejected_count"] += 1
                session["missing_or_rejected"] += 1

    assets_report = {}
    for symbol, item in sorted(grouped.items()):
        by_timestamp = item["fresh_quotes_by_timestamp"]
        unambiguous_quotes = {
            timestamp: next(iter(quotes))[2]
            for timestamp, quotes in by_timestamp.items()
            if len(quotes) == 1
        }
        calendar_name = _market_calendar_name(symbol)
        expected_session = (
            "continuous" if calendar_name == "24/7"
            else "regular" if calendar_name is not None
            else "unknown"
        )
        quotes_by_session = {expected_session: {}}
        for timestamp, spread in unambiguous_quotes.items():
            session_name = _market_session_at(symbol, timestamp)
            quotes_by_session.setdefault(session_name, {})[timestamp] = spread

        pooled = _spread_statistics(unambiguous_quotes, min_samples)
        session_stats = {
            name: _spread_statistics(quotes, min_samples)
            for name, quotes in sorted(quotes_by_session.items())
        }
        review = dict(session_stats[expected_session])
        if expected_session == "unknown":
            review["status"] = "UNKNOWN_MARKET_SESSION"
        assets_report[symbol] = {
            **review,
            "review_quote_session": expected_session,
            "pooled_diagnostic_statistics": pooled,
            "fresh_realtime_captures": item["fresh_capture_count"],
            "conflicting_quote_timestamps": len(by_timestamp) - len(unambiguous_quotes),
            "capture_count": item["capture_count"],
            "coverage_by_capture_session": item["coverage_by_capture_session"],
            "spread_statistics_by_quote_session": session_stats,
            "last_session_not_executable": item["last_session_count"],
            "missing_or_rejected": item["missing_or_rejected_count"],
        }

    ordered_times = sorted(captured_times)
    return {
        "schema_version": 2,
        "mode": "FORWARD_QUOTE_SPREAD_DISTRIBUTION",
        "evidence_scope": "SAMPLED_REALTIME_QUOTES_NOT_EXECUTION_FILL_HISTORY",
        "account_data_accessed": False,
        "orders_submitted": False,
        "historical_replay": False,
        "snapshot_count": len(seen_ids),
        "from_utc": ordered_times[0].isoformat() if ordered_times else None,
        "to_utc": ordered_times[-1].isoformat() if ordered_times else None,
        "minimum_samples_for_review": min_samples,
        "assets": assets_report,
    }


def quote_snapshot_digest(snapshots: list[dict]) -> str:
    """Fingerprint the exact snapshot contents independently of read order."""
    records = sorted(json.dumps(row, sort_keys=True, separators=(",", ":")) for row in snapshots)
    return sha256("\n".join(records).encode("utf-8")).hexdigest()


def quote_report_cutoff(value: str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    cutoff = datetime.fromisoformat(value)
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError("QUOTE_REPORT_AS_OF_UTC must include a timezone")
    return cutoff.astimezone(timezone.utc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--min-samples", type=int, default=100)
    args = parser.parse_args()
    if not 1 <= args.days <= 100:
        parser.error("--days must be between 1 and 100")
    now = quote_report_cutoff(os.getenv("QUOTE_REPORT_AS_OF_UTC"))
    store = UpstashEtoroQuoteTapeStore(
        os.getenv("UPSTASH_REDIS_REST_URL", ""),
        os.getenv("UPSTASH_REDIS_REST_TOKEN", ""),
        max_records=DEFAULT_MAX_RECORDS,
    )
    start = now - timedelta(days=args.days)
    snapshots = store.read_window(start, now)
    report = summarize_quote_snapshots(snapshots, min_samples=args.min_samples)
    report.update(
        quote_window_start_utc=start.isoformat(),
        quote_window_end_utc=now.isoformat(),
        quote_snapshots_sha256=quote_snapshot_digest(snapshots),
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
