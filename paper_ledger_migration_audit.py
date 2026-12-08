"""Read-only audit of legacy shared PAPER ledgers before timeframe isolation.

This module only reads the Upstash signal-state key and archive keys. It never
writes, deletes, stages, compacts, migrates, or changes any persisted value.
"""
from __future__ import annotations

import copy
import json
import os
from collections import Counter

import Bot
from paper_forward import new_paper_state, paper_portfolio_snapshot
from paper_archive_store import UpstashPaperArchiveStore
from signal_lifecycle import UpstashSignalStateStore


LEGACY_LEDGER_KEYS = ("paper_forward", "paper_forward_verified")
ISOLATED_LEDGER_KEYS = (
    "paper_forward_1d",
    "paper_forward_1d_verified",
    "paper_forward_15m",
    "paper_forward_15m_verified",
)
SUPPORTED_TIMEFRAMES = ("1d", "15m")


def _safe_float(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _audit_ledger(
    ledger_key: str,
    ledger,
    signals: dict,
    archive_store,
) -> dict:
    if ledger is None:
        blockers = []
        try:
            # Even without a source ledger, check that no committed archive head
            # exists orphaned under the legacy namespace.
            archive = archive_store.verify_committed_archive_chain(
                ledger_key, None
            )
            archive_result = {
                "status": "EMPTY_VERIFIED",
                "segment_count": archive.get("segment_count", 0),
                "record_count": archive.get("record_count", 0),
            }
        except Exception as exc:
            archive_result = {
                "status": "INVALID",
                "segment_count": None,
                "record_count": None,
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
            blockers.append("orphan_or_invalid_archive_chain:" + type(exc).__name__)
        return {
            "status": "MISSING" if not blockers else "BLOCKED",
            "pristine": not blockers,
            "trade_count": 0,
            "processed_cursor_count": 0,
            "timeframes": {},
            "blockers": blockers,
            "archive": archive_result,
        }
    if not isinstance(ledger, dict):
        return {
            "status": "INVALID",
            "pristine": False,
            "trade_count": None,
            "processed_cursor_count": None,
            "timeframes": {},
            "blockers": ["ledger_not_object"],
            "archive": {"status": "NOT_CHECKED"},
        }

    blockers = []
    trades = ledger.get("trades")
    cursors = ledger.get("processed_bars")
    if not isinstance(trades, dict):
        trades = {}
        blockers.append("trades_not_object")
    if not isinstance(cursors, dict):
        cursors = {}
        blockers.append("processed_bars_not_object")

    per_timeframe = {
        timeframe: {
            "trade_count": 0,
            "status_counts": {},
            "closed_gross_pnl_usd": 0.0,
            "closed_net_pnl_usd": 0.0,
            "closed_net_pnl_complete": True,
            "open_risk_usd": 0.0,
            "open_notional_usd": 0.0,
        }
        for timeframe in SUPPORTED_TIMEFRAMES
    }
    unclassified = 0
    signal_timeframe_mismatches = 0
    malformed_trades = 0

    for signal_id, trade in trades.items():
        if not isinstance(trade, dict):
            malformed_trades += 1
            continue
        timeframe = trade.get("timeframe")
        if timeframe not in per_timeframe:
            unclassified += 1
            continue
        item = per_timeframe[timeframe]
        item["trade_count"] += 1
        status = str(trade.get("status", "UNKNOWN"))
        counts = item["status_counts"]
        counts[status] = counts.get(status, 0) + 1

        signal = signals.get(signal_id)
        if isinstance(signal, dict) and signal.get("timeframe") not in (None, timeframe):
            signal_timeframe_mismatches += 1

        if status == "CLOSED":
            gross = _safe_float(trade.get("gross_pnl_usd"))
            net = _safe_float(trade.get("net_pnl_usd"))
            if gross is None:
                blockers.append("closed_trade_missing_finite_gross_pnl")
            else:
                item["closed_gross_pnl_usd"] += gross
            if net is None:
                item["closed_net_pnl_complete"] = False
            else:
                item["closed_net_pnl_usd"] += net
        elif status == "OPEN":
            risk = _safe_float(trade.get("risk_reserved_usd"))
            notional = _safe_float(trade.get("notional_usd"))
            if risk is None or notional is None:
                blockers.append("open_trade_missing_risk_or_notional")
            else:
                item["open_risk_usd"] += risk
                item["open_notional_usd"] += notional

    orphan_cursors = sum(1 for signal_id in cursors if signal_id not in trades)
    if unclassified:
        blockers.append("trades_with_missing_or_unsupported_timeframe")
    if malformed_trades:
        blockers.append("malformed_trade_records")
    if signal_timeframe_mismatches:
        blockers.append("signal_trade_timeframe_mismatch")
    if orphan_cursors:
        blockers.append("processed_cursor_without_trade")

    snapshot_status = "VALID"
    try:
        # Snapshot validation may refresh a derived label in memory; use a copy
        # so even the audit process cannot mutate its loaded source object.
        paper_portfolio_snapshot(
            copy.deepcopy(ledger),
            expected_initial_capital_usd=Bot.INITIAL_CAPITAL_USD,
        )
    except Exception as exc:
        snapshot_status = "INVALID"
        blockers.append("paper_portfolio_snapshot_invalid:" + type(exc).__name__)

    try:
        archive = archive_store.verify_paper_state_archive(ledger_key, ledger)
        archive_result = {
            "status": archive.get("status", "VERIFIED"),
            "segment_count": archive.get("segment_count", 0),
            "record_count": archive.get("record_count", 0),
        }
    except Exception as exc:
        archive_result = {
            "status": "INVALID",
            "segment_count": None,
            "record_count": None,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        blockers.append("archive_chain_invalid:" + type(exc).__name__)

    pristine = ledger == new_paper_state(Bot.INITIAL_CAPITAL_USD)
    return {
        "status": "VALID" if not blockers else "BLOCKED",
        "pristine": pristine,
        "trade_count": len(trades),
        "processed_cursor_count": len(cursors),
        "unclassified_trade_count": unclassified,
        "malformed_trade_count": malformed_trades,
        "orphan_processed_cursor_count": orphan_cursors,
        "signal_timeframe_mismatch_count": signal_timeframe_mismatches,
        "snapshot_status": snapshot_status,
        "timeframes": per_timeframe,
        "blockers": sorted(set(blockers)),
        "archive": archive_result,
    }


def audit_legacy_state(state: dict, archive_store, state_metadata: dict | None = None) -> dict:
    """Produce a non-mutating report; never split or rewrite the shared book."""
    if not isinstance(state, dict) or not isinstance(state.get("signals"), dict):
        raise ValueError("Upstash signal-state payload is invalid")

    signals = state["signals"]
    legacy = {
        key: _audit_ledger(key, state.get(key), signals, archive_store)
        for key in LEGACY_LEDGER_KEYS
    }
    signal_counts = {
        timeframe: {
            "total": 0,
            "active": 0,
            "alert_sent": 0,
        }
        for timeframe in SUPPORTED_TIMEFRAMES
    }
    unclassified_signals = 0
    for signal in signals.values():
        if not isinstance(signal, dict):
            unclassified_signals += 1
            continue
        timeframe = signal.get("timeframe")
        if timeframe not in signal_counts:
            unclassified_signals += 1
            continue
        signal_counts[timeframe]["total"] += 1
        if signal.get("monitor_status", "ACTIVE") == "ACTIVE":
            signal_counts[timeframe]["active"] += 1
        if signal.get("alert_sent") is True:
            signal_counts[timeframe]["alert_sent"] += 1

    blockers = []
    for key, result in legacy.items():
        blockers.extend(f"{key}:{item}" for item in result["blockers"])
    if unclassified_signals:
        blockers.append("signals:unclassified_signal_records")

    if blockers:
        readiness = "BLOCKED_REQUIRES_MANUAL_RECONCILIATION"
    elif all(result["pristine"] for result in legacy.values()):
        readiness = "NO_LEGACY_PAPER_HISTORY"
    else:
        readiness = "ATTRIBUTION_AUDITED_MANUAL_ACCOUNTING_DECISION_REQUIRED"

    return {
        "schema_version": 1,
        "audit_mode": "READ_ONLY",
        "writes_performed": False,
        "source_state_key": "tradingbot:signals:v1",
        "source_state_metadata": state_metadata or {"state_exists": None, "state_bytes": None},
        "legacy_ledgers": legacy,
        "isolated_ledger_keys_present": {
            key: key in state for key in ISOLATED_LEDGER_KEYS
        },
        "signals_by_timeframe": signal_counts,
        "unclassified_signal_count": unclassified_signals,
        "migration_readiness": readiness,
        "blockers": sorted(set(blockers)),
        "important_note": (
            "This is attribution evidence only. The old ledger used one shared "
            "capital/risk pool, so timeframe attribution does not prove that two "
            "independent portfolios can inherit its historical sizing. No automatic "
            "migration is performed."
        ),
    }


def main() -> int:
    url = os.getenv("UPSTASH_REDIS_REST_URL", "")
    token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "")
    if not url or not token:
        raise SystemExit(
            "Missing UPSTASH_REDIS_REST_URL or UPSTASH_REDIS_REST_TOKEN; values are never printed."
        )

    # Both clients are used only through GET/load and archive verification methods.
    state_store = UpstashSignalStateStore(url, token)
    archive_store = UpstashPaperArchiveStore(url, token)
    state = state_store.load()
    budget = state_store.measure_state_write_budget()
    report = audit_legacy_state(
        state,
        archive_store,
        state_metadata={
            "state_exists": budget["state_exists"],
            "state_bytes": budget["state_bytes"],
            "max_request_bytes": budget["max_request_bytes"],
        },
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
