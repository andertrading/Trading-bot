"""Align forward eToro bid/ask observations with stored research signals.

This is an observation report, not a fill simulator or profitability validation.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import os

from etoro_quote_tape import UpstashEtoroQuoteTapeStore, _validate_snapshot_payload
from etoro_quote_tape_report import quote_report_cutoff, quote_snapshot_digest
from signal_lifecycle import UpstashSignalStateStore, _entry_zone_is_valid


def _aware_utc(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be an ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} is not a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _positive_decimal(value: object, field: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} is not a valid decimal") from None
    if not number.is_finite() or number <= 0:
        raise ValueError(f"{field} must be finite and positive")
    return number


def _fresh_quotes_by_asset(
    snapshots: list[dict],
) -> tuple[dict[str, list[dict]], dict[str, int]]:
    quotes: dict[str, list[dict]] = {}
    seen = set()
    for snapshot in snapshots:
        captured_at = _validate_snapshot_payload(snapshot)
        snapshot_id = snapshot["snapshot_id"]
        if snapshot_id in seen:
            continue
        seen.add(snapshot_id)
        assets = snapshot.get("assets")
        if not isinstance(assets, dict):
            raise ValueError("quote snapshot assets field is invalid")
        for symbol, record in assets.items():
            if (
                not isinstance(symbol, str)
                or not isinstance(record, dict)
                or record.get("status") != "FRESH_REALTIME"
                or record.get("actionable_quote") is not True
            ):
                continue
            quote_time = _aware_utc(record.get("quote_timestamp"), f"{symbol}.quote_timestamp")
            age = Decimal(str(record.get("quote_age_seconds")))
            capture_age = Decimal(str((captured_at - quote_time).total_seconds()))
            if (
                not age.is_finite()
                or age < Decimal("-5")
                or age > Decimal("30")
                or not capture_age.is_finite()
                or capture_age < Decimal("-5")
                or capture_age > Decimal("30")
                or abs(capture_age - age) > Decimal("0.01")
            ):
                continue
            bid = _positive_decimal(record.get("bid"), f"{symbol}.bid")
            ask = _positive_decimal(record.get("ask"), f"{symbol}.ask")
            if ask < bid:
                continue
            spread = Decimal(str(record.get("spread_bps")))
            midpoint = (bid + ask) / Decimal("2")
            expected_spread = (ask - bid) / midpoint * Decimal("10000")
            if (
                not spread.is_finite()
                or spread < 0
                or abs(spread - expected_spread) > Decimal("0.000001")
            ):
                continue
            quotes.setdefault(symbol.upper(), []).append({
                "captured_at": captured_at,
                "quote_timestamp": quote_time,
                "available_at": max(captured_at, quote_time),
                "bid": bid,
                "ask": ask,
                "spread_bps": spread,
                "quote_age_seconds": age,
                "snapshot_id": snapshot_id,
            })
    conflict_counts = {}
    for symbol, asset_quotes in quotes.items():
        asset_quotes.sort(key=lambda item: (
            item["available_at"], item["quote_timestamp"], item["captured_at"], item["snapshot_id"]
        ))
        first_by_timestamp = {}
        conflicts = set()
        for quote in asset_quotes:
            timestamp = quote["quote_timestamp"]
            first = first_by_timestamp.setdefault(timestamp, quote)
            if (quote["bid"], quote["ask"]) != (first["bid"], first["ask"]):
                conflicts.add(timestamp)
        quotes[symbol] = [
            quote for timestamp, quote in first_by_timestamp.items()
            if timestamp not in conflicts
        ]
        if conflicts:
            conflict_counts[symbol] = len(conflicts)
    return quotes, dict(sorted(conflict_counts.items()))


def align_signal_quote_evidence(
    signals: list[dict],
    snapshots: list[dict],
) -> dict:
    """Find sampled ASK entry and BID stop/target observations without look-ahead."""
    if not isinstance(signals, list):
        raise ValueError("signals must be a list")
    quotes_by_asset, conflict_counts = _fresh_quotes_by_asset(snapshots)
    results = []
    counts = {
        "signals_considered": 0,
        "entry_touch_observed": 0,
        "exit_level_observed": 0,
        "no_entry_touch_observed": 0,
        "entry_window_closed_before_quote": 0,
        "no_post_entry_quote_coverage": 0,
        "insufficient_quote_coverage": 0,
        "unsupported_or_invalid_signal": 0,
    }

    for signal in signals:
        if not isinstance(signal, dict):
            continue
        signal_id = str(signal.get("signal_id") or "")
        asset = str(signal.get("asset") or "").upper()
        if not signal_id or not asset:
            continue
        try:
            generated_at = _aware_utc(signal.get("generated_at"), "generated_at")
            expires_at = _aware_utc(signal.get("expires_at"), "expires_at")
            monitor_until = _aware_utc(
                signal.get("monitoring_expires_at") or signal.get("expires_at"),
                "monitoring_expires_at",
            )
            entry_window_end = expires_at
            persisted_close = signal.get("entry_window_closed_at")
            if persisted_close:
                entry_window_end = min(
                    entry_window_end,
                    _aware_utc(persisted_close, "entry_window_closed_at"),
                )
            elif str(signal.get("status", "")).upper() in {"INVALIDATED", "TARGET_REACHED"}:
                last_event = str(signal.get("last_event", "")).upper()
                if last_event in {
                    "SIGNAL_INVALIDATED",
                    "SIGNAL_ENTRY_ZONE_INVALIDATED",
                    "SIGNAL_INVALIDATED_STOP_LEVEL",
                    "TARGET_LEVEL_REACHED",
                }:
                    try:
                        entry_window_end = min(
                            entry_window_end,
                            _aware_utc(signal.get("last_checked_at"), "last_checked_at"),
                        )
                    except ValueError:
                        entry_window_end = generated_at
                else:
                    # Legacy records may have overwritten the invalidation
                    # event timestamp. Fail closed rather than invent a cutoff.
                    entry_window_end = generated_at
            entry_reference = _positive_decimal(signal.get("entry_reference"), "entry_reference")
            stop = _positive_decimal(signal.get("stop"), "stop")
            target = _positive_decimal(signal.get("target"), "target")
            direction = str(signal.get("direction") or "LONG").upper()
            if (
                direction != "LONG"
                or not (stop < entry_reference < target)
                or expires_at <= generated_at
                or monitor_until < expires_at
            ):
                raise ValueError("unsupported direction or invalid signal levels/window")
        except (ValueError, TypeError):
            counts["unsupported_or_invalid_signal"] += 1
            results.append({
                "signal_id": signal_id,
                "asset": asset,
                "status": "UNSUPPORTED_OR_INVALID_SIGNAL",
            })
            continue

        counts["signals_considered"] += 1
        asset_quotes = quotes_by_asset.get(asset, [])
        entry_quote = None
        rejected_entry_observations = 0
        for quote in asset_quotes:
            if (
                quote["captured_at"] < generated_at
                or quote["quote_timestamp"] < generated_at
                or quote["available_at"] >= entry_window_end
            ):
                continue
            if quote["ask"] > entry_reference:
                continue
            try:
                entry_is_valid = _entry_zone_is_valid(
                    signal, float(quote["ask"])
                )
            except (TypeError, ValueError, OverflowError):
                entry_is_valid = False
            if not entry_is_valid:
                rejected_entry_observations += 1
                continue
            entry_quote = quote
            break

        if entry_quote is None:
            had_window_quote = any(
                quote["captured_at"] >= generated_at
                and quote["quote_timestamp"] >= generated_at
                and quote["available_at"] < entry_window_end
                for quote in asset_quotes
            )
            had_quote_before_expiry = any(
                quote["captured_at"] >= generated_at
                and quote["quote_timestamp"] >= generated_at
                and quote["available_at"] < expires_at
                for quote in asset_quotes
            )
            if had_window_quote:
                status = "NO_ENTRY_TOUCH_OBSERVED"
                counts["no_entry_touch_observed"] += 1
            elif entry_window_end < expires_at and had_quote_before_expiry:
                status = "ENTRY_WINDOW_CLOSED_BEFORE_QUOTE"
                counts["entry_window_closed_before_quote"] += 1
            else:
                status = "NO_FRESH_QUOTE_COVERAGE"
                counts["insufficient_quote_coverage"] += 1
            results.append({
                "signal_id": signal_id,
                "asset": asset,
                "direction": direction,
                "status": status,
                "generated_at": generated_at.isoformat(),
                "entry_expires_at": entry_window_end.isoformat(),
                "rejected_entry_observations": rejected_entry_observations,
                "note": (
                    "No sampled ASK at/below the entry reference was observed. "
                    "A 15-minute sampling interval can miss intrainterval touches."
                ),
            })
            continue

        counts["entry_touch_observed"] += 1
        exit_quote = None
        post_entry_quotes = [
            quote for quote in asset_quotes
            if quote["captured_at"] > entry_quote["available_at"]
            and quote["quote_timestamp"] > entry_quote["available_at"]
            and quote["available_at"] <= monitor_until
        ]
        exit_status = (
            "NO_EXIT_LEVEL_OBSERVED"
            if post_entry_quotes
            else "NO_POST_ENTRY_QUOTE_COVERAGE"
        )
        if not post_entry_quotes:
            counts["no_post_entry_quote_coverage"] += 1
        for quote in post_entry_quotes:
            if quote["bid"] <= stop:
                exit_quote = quote
                exit_status = "STOP_LEVEL_OBSERVED"
                break
            if quote["bid"] >= target:
                exit_quote = quote
                exit_status = "TARGET_LEVEL_OBSERVED"
                break

        result = {
            "signal_id": signal_id,
            "asset": asset,
            "direction": direction,
            "status": exit_status,
            "entry_observation": {
                "quote_timestamp": entry_quote["quote_timestamp"].isoformat(),
                "captured_at": entry_quote["captured_at"].isoformat(),
                "ask": format(entry_quote["ask"], "f"),
                "bid": format(entry_quote["bid"], "f"),
                "spread_bps": format(entry_quote["spread_bps"], "f"),
                "quote_age_seconds": format(entry_quote["quote_age_seconds"], "f"),
                "snapshot_id": entry_quote["snapshot_id"],
            },
            "exit_observation": None,
            "entry_reference": format(entry_reference, "f"),
            "stop": format(stop, "f"),
            "target": format(target, "f"),
            "rejected_entry_observations": rejected_entry_observations,
            "interpretation": (
                "Observed quote-level threshold touch only; not a confirmed broker fill. "
                "Entry uses ASK and exit monitoring uses BID."
            ),
        }
        if exit_quote:
            counts["exit_level_observed"] += 1
            quote_to_quote_bps = (
                (exit_quote["bid"] - entry_quote["ask"])
                / entry_quote["ask"]
                * Decimal("10000")
            )
            result["exit_observation"] = {
                "quote_timestamp": exit_quote["quote_timestamp"].isoformat(),
                "captured_at": exit_quote["captured_at"].isoformat(),
                "bid": format(exit_quote["bid"], "f"),
                "ask": format(exit_quote["ask"], "f"),
                "spread_bps": format(exit_quote["spread_bps"], "f"),
                "quote_age_seconds": format(exit_quote["quote_age_seconds"], "f"),
                "snapshot_id": exit_quote["snapshot_id"],
            }
            result["observed_ask_to_bid_price_change_bps"] = format(
                quote_to_quote_bps, "f"
            )
        else:
            result["note"] = (
                ("No post-entry quote coverage was recorded." if not post_entry_quotes else
                "No sampled BID at/through stop or target was observed before the monitoring window ended.")
            )
        results.append(result)

    return {
        "schema_version": 1,
        "mode": "FORWARD_SIGNAL_QUOTE_ALIGNMENT",
        "evidence_scope": "SAMPLED_BID_ASK_OBSERVATIONS_NOT_EXECUTION_FILLS_OR_NET_PERFORMANCE",
        "account_data_accessed": False,
        "orders_submitted": False,
        "historical_replay": False,
        "counts": counts,
        "conflicting_quote_timestamps_by_asset": conflict_counts,
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.days <= 100:
        parser.error("--days must be between 1 and 100")
    url = os.getenv("UPSTASH_REDIS_REST_URL", "")
    token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "")
    now = quote_report_cutoff(os.getenv("QUOTE_REPORT_AS_OF_UTC"))
    start = now - timedelta(days=args.days)
    quote_store = UpstashEtoroQuoteTapeStore(url, token)
    signal_store = UpstashSignalStateStore(url, token)
    snapshots = quote_store.read_window(start, now)
    state = signal_store.load()
    signals = list(state.get("signals", {}).values())
    report = align_signal_quote_evidence(signals, snapshots)
    report["capture_window_days"] = args.days
    report["quote_snapshots_read"] = len(snapshots)
    report["quote_snapshots_sha256"] = quote_snapshot_digest(snapshots)
    report["quote_window_start_utc"] = start.isoformat()
    report["quote_window_end_utc"] = now.isoformat()
    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
