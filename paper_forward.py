"""Prospective, execution-free paper portfolio engine.

This module simulates research signals against subsequent completed OHLC bars.
It has no broker/API integration and never places or manages real orders.
It supports an explicitly labelled gross-diagnostic mode and an optional
verified-registry cost mode. The latter blocks entries without complete
instrument evidence, reserves round-trip costs at the stop, and books verified
net costs at close. Neither mode validates live execution or net profitability.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

from config import (
    EXECUTION_RR_TOLERANCE,
    MIN_EXECUTION_RR,
    MIN_REMAINING_RISK_FRACTION,
)
from data_engine import is_last_intraday_session_bar
from transaction_costs import estimate_verified_net_target_usd

PAPER_SCHEMA_VERSION = 1
DEFAULT_INITIAL_CAPITAL_USD = 1000.0
DEFAULT_RISK_PER_TRADE = 0.0025
MAX_RISK_PER_TRADE = 0.01
MAX_PORTFOLIO_RISK = 0.03
TERMINAL_PAPER_TRADE_STATUSES = frozenset({
    "CLOSED",
    "NO_FILL_AMBIGUOUS_ENTRY_STOP",
    "NO_FILL_AMBIGUOUS_ENTRY_TARGET",
    "NO_FILL_STOP_TOUCHED",
    "NO_FILL_GAP_PAST_TARGET",
    "NOT_FILLED_EXPIRED_OR_INVALID",
    "REJECTED_INVALID_RISK_POLICY",
    "REJECTED_COSTS_UNVERIFIED",
    "REJECTED_PORTFOLIO_RISK",
    "REJECTED_NO_LEVERAGE_CASH",
    "REJECTED_ENTRY_GAP_CONSUMED_RISK",
    "REJECTED_EXECUTION_RR",
    "REJECTED_UNSUPPORTED_DIRECTION",
})


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite positive number")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite positive number") from exc
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return result


def _timestamp(value: Any, name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be an ISO-8601 timestamp")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"{name} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _positive_integer(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive integer")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if not math.isfinite(number) or number < 1 or not number.is_integer():
        raise ValueError(f"{name} must be a positive integer")
    return int(number)


def new_paper_state(initial_capital_usd: float = DEFAULT_INITIAL_CAPITAL_USD) -> dict:
    capital = _number(initial_capital_usd, "initial_capital_usd")
    return {
        "schema_version": PAPER_SCHEMA_VERSION,
        "currency": "USD",
        "initial_capital_usd": capital,
        "equity_usd": capital,
        "peak_equity_usd": capital,
        "realized_gross_pnl_usd": 0.0,
        "realized_costs_usd": 0.0,
        "realized_net_pnl_usd": 0.0,
        "open_risk_usd": 0.0,
        "trades": {},
        "processed_bars": {},
        "costs_status": "NOT_INCLUDED_UNVERIFIED",
        "execution_mode": "PAPER_ONLY",
    }


def _validate_state(state: dict) -> None:
    if not isinstance(state, dict) or state.get("schema_version") != PAPER_SCHEMA_VERSION:
        raise ValueError("unsupported paper state schema")
    if not isinstance(state.get("trades"), dict) or not isinstance(state.get("processed_bars"), dict):
        raise ValueError("paper state collections are invalid")
    _number(state.get("initial_capital_usd"), "initial_capital_usd")
    # Stop gaps can legitimately exhaust the simulated account. Preserve the
    # signed equity for diagnostics instead of making the whole ledger unreadable.
    _finite_amount(state.get("equity_usd"), "equity_usd")
    _number(state.get("peak_equity_usd"), "peak_equity_usd")

    allowed_statuses = {
        "WAITING",
        "OPEN",
        "CLOSED",
        "NO_FILL_AMBIGUOUS_ENTRY_STOP",
        "NO_FILL_AMBIGUOUS_ENTRY_TARGET",
        "NO_FILL_STOP_TOUCHED",
        "NO_FILL_GAP_PAST_TARGET",
        "NOT_FILLED_EXPIRED_OR_INVALID",
        "REJECTED_INVALID_RISK_POLICY",
        "REJECTED_COSTS_UNVERIFIED",
        "REJECTED_PORTFOLIO_RISK",
        "REJECTED_NO_LEVERAGE_CASH",
        "REJECTED_ENTRY_GAP_CONSUMED_RISK",
        "REJECTED_EXECUTION_RR",
        "REJECTED_UNSUPPORTED_DIRECTION",
    }
    for signal_id, trade in state["trades"].items():
        if not isinstance(signal_id, str) or not signal_id.strip():
            raise ValueError("paper trade identifiers must be non-empty strings")
        if not isinstance(trade, dict):
            raise ValueError(f"{signal_id} paper trade record is invalid")
        if trade.get("status") not in allowed_statuses:
            raise ValueError(f"{signal_id} paper trade status is invalid")
        if trade.get("bars_held") is not None:
            bars_held = _positive_integer(
                trade["bars_held"], f"{signal_id}.bars_held"
            )
        else:
            bars_held = None
        if trade.get("max_hold_bars") is not None:
            max_hold_bars = _positive_integer(
                trade["max_hold_bars"], f"{signal_id}.max_hold_bars"
            )
            if bars_held is None or bars_held > max_hold_bars:
                raise ValueError(f"{signal_id} paper holding-bar counter is invalid")

    for signal_id, processed_at in state["processed_bars"].items():
        if not isinstance(signal_id, str) or not signal_id.strip():
            raise ValueError("processed bar identifiers must be non-empty strings")
        _timestamp(processed_at, f"{signal_id}.processed_bar")


def _open_risk(state: dict, *, require_reconciled: bool = False) -> float:
    """Sum open risk and optionally require full stop-loss evidence for new entries."""
    total = 0.0
    for signal_id, trade in state["trades"].items():
        if not isinstance(trade, dict):
            raise ValueError(f"{signal_id} paper trade record is invalid")
        if trade.get("status") != "OPEN":
            continue

        risk_usd = _number(
            trade.get("risk_reserved_usd"),
            f"{signal_id}.risk_reserved_usd",
        )
        required_fields = ("entry_fill_price", "stop", "quantity", "risk_budget_usd")
        has_any_risk_evidence = any(field in trade for field in required_fields)
        if not all(field in trade for field in required_fields):
            if require_reconciled or has_any_risk_evidence:
                raise ValueError(
                    f"{signal_id} open risk is missing entry, stop, quantity, or risk-budget evidence"
                )
            # Legacy records remain reportable, but are never accepted as a
            # basis for sizing another entry until their risk can be reconciled.
            total += risk_usd
            if not math.isfinite(total):
                raise ValueError("paper portfolio open risk total is invalid")
            continue

        entry = _number(trade["entry_fill_price"], f"{signal_id}.entry_fill_price")
        stop = _number(trade["stop"], f"{signal_id}.stop")
        quantity = _number(trade["quantity"], f"{signal_id}.quantity")
        risk_budget = _number(trade["risk_budget_usd"], f"{signal_id}.risk_budget_usd")
        if stop >= entry:
            raise ValueError(f"{signal_id} open stop must be below its entry")

        cost_mode = trade.get("cost_mode")
        if cost_mode == "VERIFIED_REGISTRY":
            conversion_rate = _number(
                trade.get("risk_conversion_rate_to_usd"),
                f"{signal_id}.risk_conversion_rate_to_usd",
            )
        else:
            conversion_rate = 1.0
            if trade.get("risk_conversion_rate_to_usd") is not None:
                recorded_rate = _number(
                    trade["risk_conversion_rate_to_usd"],
                    f"{signal_id}.risk_conversion_rate_to_usd",
                )
                if not math.isclose(recorded_rate, 1.0, rel_tol=0.0, abs_tol=1e-8):
                    raise ValueError(
                        f"{signal_id} gross-diagnostic risk must use USD-normalized prices"
                    )

        gross_stop_risk = (entry - stop) * quantity * conversion_rate
        if not math.isfinite(gross_stop_risk) or gross_stop_risk <= 0:
            raise ValueError(f"{signal_id} calculated gross stop risk is invalid")

        has_cost_estimate = trade.get("estimated_stop_costs_usd") is not None
        if cost_mode not in (None, "GROSS_DIAGNOSTIC", "VERIFIED_REGISTRY"):
            raise ValueError(f"{signal_id} paper trade cost mode is invalid")
        if cost_mode != "VERIFIED_REGISTRY" and has_cost_estimate:
            raise ValueError(
                f"{signal_id} estimated stop costs require VERIFIED_REGISTRY cost mode"
            )

        if cost_mode == "VERIFIED_REGISTRY":
            if "gross_stop_risk_usd" not in trade:
                raise ValueError(f"{signal_id} verified open risk is missing gross stop-risk evidence")
            raw_cost_reserve = trade.get("estimated_stop_costs_usd")
            if isinstance(raw_cost_reserve, bool):
                raise ValueError(f"{signal_id} estimated stop costs are invalid")
            try:
                cost_reserve = float(raw_cost_reserve)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"{signal_id} estimated stop costs are invalid") from exc
            if not math.isfinite(cost_reserve) or cost_reserve < 0:
                raise ValueError(f"{signal_id} estimated stop costs are invalid")
            expected_risk_reserve = gross_stop_risk + cost_reserve
            if "gross_stop_risk_usd" in trade:
                recorded_gross = _number(
                    trade["gross_stop_risk_usd"],
                    f"{signal_id}.gross_stop_risk_usd",
                )
                tolerance = max(1e-8, gross_stop_risk * 1e-8)
                if abs(recorded_gross - gross_stop_risk) > tolerance:
                    raise ValueError(
                        f"{signal_id} gross stop risk does not match entry, stop, and quantity"
                    )
        else:
            expected_risk_reserve = gross_stop_risk

        tolerance = max(1e-8, expected_risk_reserve * 1e-8)
        if risk_usd + tolerance < expected_risk_reserve:
            raise ValueError(
                f"{signal_id} risk reservation is below its calculated stop-loss exposure"
            )
        if risk_usd > risk_budget + tolerance:
            raise ValueError(
                f"{signal_id} risk reservation exceeds its recorded risk budget"
            )

        total += risk_usd
        if not math.isfinite(total):
            raise ValueError("paper portfolio open risk total is invalid")
    return total


def _unreconciled_open_risk_count(state: dict) -> int:
    """Count legacy open rows whose stored risk cannot be rebuilt from fills."""
    required = ("entry_fill_price", "stop", "quantity", "risk_budget_usd")
    return sum(
        1
        for trade in state["trades"].values()
        if trade.get("status") == "OPEN"
        and not all(field in trade for field in required)
    )


def _trade_cash_reserved(trade: dict, notional_usd: float) -> float:
    """Return a reconciled USD cash reserve, including verified stop costs."""
    cost_mode = trade.get("cost_mode")
    has_cost_estimate = trade.get("estimated_stop_costs_usd") is not None
    if cost_mode not in (None, "GROSS_DIAGNOSTIC", "VERIFIED_REGISTRY"):
        raise ValueError("paper trade cost mode is invalid")
    if cost_mode != "VERIFIED_REGISTRY" and has_cost_estimate:
        raise ValueError("estimated stop costs require VERIFIED_REGISTRY cost mode")

    has_entry_evidence = any(
        field in trade
        for field in ("entry_fill_price", "quantity", "entry_timestamp")
    )
    if has_entry_evidence:
        if "entry_fill_price" not in trade or "quantity" not in trade:
            raise ValueError(
                "open paper trade is missing quantity or entry fill price"
            )
        entry_price = _number(trade["entry_fill_price"], "entry_fill_price")
        quantity = _number(trade["quantity"], "quantity")
        conversion_rate = 1.0
        if cost_mode == "VERIFIED_REGISTRY":
            conversion_rate = _number(
                trade.get("risk_conversion_rate_to_usd"),
                "risk_conversion_rate_to_usd",
            )
        elif trade.get("risk_conversion_rate_to_usd") is not None:
            recorded_rate = _number(
                trade["risk_conversion_rate_to_usd"],
                "risk_conversion_rate_to_usd",
            )
            if not math.isclose(recorded_rate, 1.0, rel_tol=0.0, abs_tol=1e-8):
                raise ValueError(
                    "gross-diagnostic cash notional must use USD-normalized prices"
                )
        calculated_notional_usd = entry_price * quantity * conversion_rate
        if not math.isfinite(calculated_notional_usd):
            raise ValueError("calculated paper trade USD notional is invalid")
        tolerance = max(1e-8, abs(notional_usd) * 1e-8)
        if abs(calculated_notional_usd - notional_usd) > tolerance:
            raise ValueError(
                "paper trade USD notional does not match entry fill, quantity, and conversion rate"
            )

    if cost_mode == "VERIFIED_REGISTRY":
        if "estimated_stop_costs_usd" not in trade:
            raise ValueError("verified open trade is missing its estimated cost reserve")
        raw_estimated_costs = trade["estimated_stop_costs_usd"]
        if isinstance(raw_estimated_costs, bool):
            raise ValueError("estimated_stop_costs_usd must be a finite non-negative number")
        try:
            estimated_costs = float(raw_estimated_costs)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "estimated_stop_costs_usd must be a finite non-negative number"
            ) from exc
        if not math.isfinite(estimated_costs) or estimated_costs < 0:
            raise ValueError("estimated_stop_costs_usd must be a finite non-negative number")
        minimum_verified_reserve = notional_usd + estimated_costs
        if "cash_reserved_usd" in trade:
            reserved = _number(trade["cash_reserved_usd"], "cash_reserved_usd")
            tolerance = max(1e-8, abs(minimum_verified_reserve) * 1e-8)
            if reserved + tolerance < minimum_verified_reserve:
                raise ValueError(
                    "verified paper trade cash reserve is below notional plus estimated costs"
                )
        else:
            reserved = minimum_verified_reserve
    elif "cash_reserved_usd" in trade:
        reserved = _number(trade["cash_reserved_usd"], "cash_reserved_usd")
    else:
        reserved = notional_usd

    if reserved + 1e-9 < notional_usd:
        raise ValueError("paper trade cash reserve cannot be below its notional")
    return reserved


def _open_cash_reserved(state: dict) -> float:
    """Reserve entry notional plus conservative verified cost reserves."""
    total = 0.0
    for trade in state["trades"].values():
        if trade.get("status") != "OPEN":
            continue
        notional = _number(trade.get("notional_usd"), "notional_usd")
        total += _trade_cash_reserved(trade, notional)
    return total


def new_bar_admission_context(state: dict, bar_timestamp: str) -> dict:
    """Freeze pre-bar exposure so same-candle exits cannot fund new entries."""
    _validate_state(state)
    timestamp = _timestamp(bar_timestamp, "bar_timestamp")
    return {
        "bar_timestamp": timestamp.isoformat(),
        "initial_open_risk_usd": _open_risk(state),
        "initial_cash_reserved_usd": _open_cash_reserved(state),
        "initial_unreconciled_open_risk_positions": _unreconciled_open_risk_count(state),
        "new_entry_risk_usd": 0.0,
        "new_entry_cash_reserved_usd": 0.0,
    }


def discard_equity_history_cache(state: dict) -> bool:
    """Remove the obsolete, non-authoritative equity-history cache."""
    _validate_state(state)
    return state.pop("equity_history", None) is not None


def prune_terminal_processed_bars(
    state: dict,
    terminal_signal_ids: set[str],
) -> int:
    """Drop replay cursors only for signals terminal in both paper ledgers.

    Closed/rejected trade records remain untouched: they are the authoritative
    accounting evidence used by reconciliation, performance metrics and audit.
    """
    _validate_state(state)
    if not isinstance(terminal_signal_ids, (set, frozenset)):
        raise ValueError("terminal_signal_ids must be a set")
    removable = [
        signal_id
        for signal_id, trade in state["trades"].items()
        if signal_id in terminal_signal_ids
        and trade.get("status") in TERMINAL_PAPER_TRADE_STATUSES
        and signal_id in state["processed_bars"]
    ]
    for signal_id in removable:
        del state["processed_bars"][signal_id]
    return len(removable)


def paper_portfolio_snapshot(
    state: dict,
    expected_initial_capital_usd: float = DEFAULT_INITIAL_CAPITAL_USD,
) -> dict:
    """Return a validated cash/risk snapshot from the isolated paper ledger.

    Gross-only realized gains are not allowed to increase the risk/cash base
    above the original reference capital while trading costs remain unverified.
    Open positions must carry both reserved risk and notional evidence.
    """
    _validate_state(state)
    if any(not isinstance(trade, dict) for trade in state["trades"].values()):
        raise ValueError("paper trade record is invalid")
    closed_trades = [
        trade for trade in state["trades"].values()
        if trade.get("status") == "CLOSED"
    ]
    _validate_realized_ledger(state, closed_trades)
    # Re-derive this persisted label on every snapshot; older saved ledgers
    # may contain a status written before the full-ledger reconciliation.
    _refresh_costs_status(state)
    if state.get("execution_mode") != "PAPER_ONLY" or state.get("currency") != "USD":
        raise ValueError("paper portfolio must be PAPER_ONLY and denominated in USD")

    expected_capital = _number(
        expected_initial_capital_usd, "expected_initial_capital_usd"
    )
    initial_capital = _number(
        state.get("initial_capital_usd"), "initial_capital_usd"
    )
    if not math.isclose(initial_capital, expected_capital, rel_tol=0.0, abs_tol=1e-8):
        raise ValueError("paper portfolio initial capital does not match the configured reference")

    equity = _finite_amount(state.get("equity_usd"), "equity_usd")
    # Keep the capital base conservative and never size from a negative balance.
    capital_base = max(0.0, min(equity, initial_capital))

    open_positions = []
    open_risk_usd = 0.0
    invested_notional_usd = 0.0
    cash_reserved_usd = 0.0
    for signal_id, trade in state["trades"].items():
        if not isinstance(trade, dict):
            raise ValueError("paper trade record is invalid")
        if trade.get("status") != "OPEN":
            continue
        risk_usd = _number(
            trade.get("risk_reserved_usd"), f"{signal_id}.risk_reserved_usd"
        )
        notional_usd = _number(
            trade.get("notional_usd"), f"{signal_id}.notional_usd"
        )
        open_risk_usd += risk_usd
        invested_notional_usd += notional_usd
        trade_cash_reserved = _trade_cash_reserved(trade, notional_usd)
        cash_reserved_usd += trade_cash_reserved
        if (
            not math.isfinite(open_risk_usd)
            or not math.isfinite(invested_notional_usd)
            or not math.isfinite(cash_reserved_usd)
        ):
            raise ValueError("paper portfolio open-position totals are invalid")
        open_positions.append({
            "signal_id": str(signal_id),
            "asset": str(trade.get("asset") or ""),
            "risk_usd": risk_usd,
            "notional_usd": notional_usd,
            "cash_reserved_usd": trade_cash_reserved,
            "estimated_cost_reserve_usd": max(0.0, trade_cash_reserved - notional_usd),
        })

    cash_reserve_shortfall_usd = max(0.0, cash_reserved_usd - capital_base)
    available_capital_usd = max(0.0, capital_base - cash_reserved_usd)

    reported_costs_status = state.get("costs_status")
    if reported_costs_status not in {
        "NOT_INCLUDED_UNVERIFIED",
        "VERIFIED_COSTS_RESERVED_AT_STOP",
        "VERIFIED_NET_COSTS_INCLUDED",
        "UNRESOLVED_CLOSE_COSTS",
    }:
        reported_costs_status = "NOT_INCLUDED_UNVERIFIED"

    return {
        "execution_mode": "PAPER_ONLY",
        "portfolio_basis": (
            "PAPER_NET_CONSERVATIVE_CAPITAL"
            if reported_costs_status == "VERIFIED_NET_COSTS_INCLUDED"
            else "PAPER_GROSS_CONSERVATIVE_CAPITAL"
        ),
        "initial_capital_usd": initial_capital,
        "equity_usd": equity,
        "capital_usd": capital_base,
        "open_positions": open_positions,
        "positions_confirmed": True,
        "current_portfolio_risk_usd": open_risk_usd,
        "invested_notional_usd": invested_notional_usd,
        "estimated_cost_reserve_usd": max(0.0, cash_reserved_usd - invested_notional_usd),
        "cash_reserved_usd": cash_reserved_usd,
        "cash_reserve_shortfall_usd": cash_reserve_shortfall_usd,
        "available_capital_usd": available_capital_usd,
        # VERIFIED_NET_COSTS_INCLUDED is set only after _finish_trade has
        # booked complete verified close costs into paper equity.
        "costs_status": reported_costs_status,
    }


def _bar_values(bar: dict) -> tuple[datetime, float, float, float, float]:
    if not isinstance(bar, dict):
        raise ValueError("bar must be a dictionary")
    timestamp = _timestamp(bar.get("timestamp"), "bar.timestamp")
    opening = _number(bar.get("open"), "bar.open")
    high = _number(bar.get("high"), "bar.high")
    low = _number(bar.get("low"), "bar.low")
    close = _number(bar.get("close"), "bar.close")
    if low > min(opening, close) or high < max(opening, close) or high < low:
        raise ValueError("bar OHLC envelope is inconsistent")
    return timestamp, opening, high, low, close


def _bar_evidence(bar: dict, timestamp, opening, high, low, close) -> dict:
    evidence = {
        "timestamp": timestamp.isoformat(),
        "open": opening,
        "high": high,
        "low": low,
        "close": close,
    }
    for field in (
        "data_provider",
        "price_adjustment_policy",
        "price_adjustment_verified",
        "price_adjustment_verification_status",
        "price_adjustment_verification_source",
        "price_adjustment_verified_at",
        "currency",
    ):
        if field in bar:
            evidence[field] = bar[field]
    return evidence


def _levels(signal: dict) -> tuple[float, float, float]:
    entry = _number(signal.get("entry_reference"), "signal.entry_reference")
    stop = _number(signal.get("stop"), "signal.stop")
    target = _number(signal.get("target"), "signal.target")
    direction = str(signal.get("direction", "LONG")).upper()
    if direction != "LONG" or not stop < entry < target:
        raise ValueError("paper engine currently accepts LONG signals with stop < entry < target")
    return entry, stop, target


def _refresh_costs_status(state: dict) -> None:
    """Derive the portfolio cost label from every open and closed ledger row."""
    trades = list(state["trades"].values())
    closed = [trade for trade in trades if trade.get("status") == "CLOSED"]
    opened = [trade for trade in trades if trade.get("status") == "OPEN"]

    unresolved_close = any(
        trade.get("cost_mode") == "VERIFIED_REGISTRY"
        and (trade.get("costs_usd") is None or trade.get("net_pnl_usd") is None)
        for trade in closed
    )
    closed_net_complete = bool(closed) and all(
        trade.get("cost_mode") == "VERIFIED_REGISTRY"
        and trade.get("costs_usd") is not None
        and trade.get("net_pnl_usd") is not None
        for trade in closed
    )
    has_unverified_open = any(
        trade.get("cost_mode") != "VERIFIED_REGISTRY" for trade in opened
    )
    has_verified_open = any(
        trade.get("cost_mode") == "VERIFIED_REGISTRY" for trade in opened
    )

    if unresolved_close:
        state["costs_status"] = "UNRESOLVED_CLOSE_COSTS"
    elif closed_net_complete and not has_unverified_open:
        state["costs_status"] = "VERIFIED_NET_COSTS_INCLUDED"
    elif has_verified_open and not closed and not has_unverified_open:
        state["costs_status"] = "VERIFIED_COSTS_RESERVED_AT_STOP"
    else:
        state["costs_status"] = "NOT_INCLUDED_UNVERIFIED"


def _finish_trade(
    state: dict,
    trade: dict,
    exit_price: float,
    exit_timestamp: str,
    reason: str,
    *,
    economic_registry: dict | None = None,
    exit_bar: dict | None = None,
) -> None:
    quantity = float(trade["quantity"])
    conversion_rate = 1.0
    if trade.get("cost_mode") == "VERIFIED_REGISTRY":
        conversion_rate = _number(
            trade.get("risk_conversion_rate_to_usd"),
            "risk_conversion_rate_to_usd",
        )
    pnl = (exit_price - float(trade["entry_fill_price"])) * quantity * conversion_rate
    costs = None
    net_pnl = None
    if trade.get("cost_mode") == "VERIFIED_REGISTRY":
        from transaction_costs import estimate_verified_registry_trade_costs

        estimate = estimate_verified_registry_trade_costs(
            str(trade.get("asset") or ""),
            float(trade["entry_fill_price"]),
            exit_price,
            quantity,
            registry=economic_registry,
        )
        if estimate.get("complete"):
            costs = float(estimate["known_costs_total"])
            net_pnl = pnl - costs
            state["realized_costs_usd"] = float(state.get("realized_costs_usd", 0.0)) + costs
            state["realized_net_pnl_usd"] = float(state.get("realized_net_pnl_usd", 0.0)) + net_pnl
            state["equity_usd"] += net_pnl
        else:
            trade["costs_blockers"] = list(estimate.get("unpriced_costs", []))
            # Do not book a gross gain as spendable equity when close costs
            # unexpectedly become unavailable. Gross losses remain conservative.
            state["equity_usd"] += min(pnl, 0.0)
    else:
        state["equity_usd"] += pnl

    trade.update({
        "status": "CLOSED",
        "exit_fill_price": exit_price,
        "exit_timestamp": exit_timestamp,
        "exit_reason": reason,
        "gross_pnl_usd": pnl,
        "result_r": pnl / float(trade["risk_budget_usd"]),
        "risk_reserved_usd": 0.0,
        "costs_usd": costs,
        "net_pnl_usd": net_pnl,
        "result_r_net": (
            net_pnl / float(trade["risk_budget_usd"])
            if net_pnl is not None else None
        ),
    })
    if exit_bar is not None:
        trade["exit_bar"] = dict(exit_bar)
    _refresh_costs_status(state)
    state["realized_gross_pnl_usd"] += pnl
    state["peak_equity_usd"] = max(state["peak_equity_usd"], state["equity_usd"])


def process_signal_bar(
    state: dict,
    signal: dict,
    bar: dict,
    *,
    risk_fraction: float = DEFAULT_RISK_PER_TRADE,
    max_risk_per_trade: float = MAX_RISK_PER_TRADE,
    max_portfolio_risk: float = MAX_PORTFOLIO_RISK,
    require_verified_costs: bool = False,
    economic_registry: dict | None = None,
    admission_context: dict | None = None,
) -> dict:
    """Advance one signal by one *new completed* bar; mutate and return state.

    A LONG entry is triggered when the completed bar reaches the entry
    reference and fills at max(reference, open); this is intentionally more
    conservative than a next-open fill when the bar opens below reference.
    If that bar opens below entry and later touches both entry and stop, OHLC
    cannot establish their order, so no fill is assumed. If it opens at/above
    entry, the fill is established at the open and same-bar stop/target touches
    are processed with stop priority. Stop gaps fill at the bar open; favorable
    target gaps fill at the bar open.
    """
    _validate_state(state)
    if not isinstance(signal, dict) or not signal.get("signal_id"):
        raise ValueError("signal must contain signal_id")
    signal_id = str(signal["signal_id"])
    timestamp, opening, high, low, close = _bar_values(bar)
    bar_evidence = _bar_evidence(bar, timestamp, opening, high, low, close)
    prior_bar = state["processed_bars"].get(signal_id)
    if prior_bar and timestamp <= _timestamp(prior_bar, "processed_bar"):
        return state

    trade = state["trades"].get(signal_id)
    if trade is None:
        trade = {"signal_id": signal_id, "asset": signal.get("asset"),
                 "timeframe": signal.get("timeframe"), "status": "WAITING"}
        state["trades"][signal_id] = trade

    direction = str(signal.get("direction", "LONG")).upper()
    if direction != "LONG":
        if trade["status"] == "OPEN":
            raise ValueError("PAPER simulator supports LONG positions only")
        if trade["status"] == "WAITING":
            trade.update({
                "status": "REJECTED_UNSUPPORTED_DIRECTION",
                "completed_at": timestamp.isoformat(),
                "rejection_reason": "PAPER simulator supports LONG positions only",
            })

    trade.setdefault("signal_evidence", {
        field: signal.get(field)
        for field in (
            "generated_at",
            "data_timestamp",
            "signal_bar_evidence",
            "data_provider",
            "price_adjustment_policy",
            "price_adjustment_verified",
            "price_adjustment_verification_status",
            "price_adjustment_verification_source",
            "price_adjustment_verified_at",
            "currency",
            "score",
            "provisional_risk_pct",
            "max_hold_bars",
        )
    })

    if trade["status"] in {"WAITING", "OPEN"}:
        signal_time = _timestamp(signal.get("data_timestamp") or signal.get("generated_at"),
                                  "signal.data_timestamp")
        expiry = _timestamp(signal.get("expires_at"), "signal.expires_at")
        signal_max_hold_bars = (
            _positive_integer(signal["max_hold_bars"], "signal.max_hold_bars")
            if signal.get("max_hold_bars") is not None else None
        )
        if timestamp > signal_time and trade["status"] == "WAITING":
            entry, stop, target = _levels(signal)
            if timestamp < expiry and signal.get("status", "PENDING") == "PENDING":
                entry_touched = high >= entry
                stop_touched = low <= stop
                target_touched = high >= target
                # Ambiguous path: assume stop happened before entry; do not
                # manufacture a fill from an OHLC candle with unknown ordering.
                if opening <= stop:
                    # A gap through the stop invalidates the setup before
                    # any entry can be assumed.
                    trade.update({
                        "status": "NO_FILL_STOP_TOUCHED",
                        "completed_at": timestamp.isoformat(),
                    })
                elif entry_touched and stop_touched and opening < entry:
                    # The bar opened below entry: OHLC cannot establish
                    # whether entry or stop was touched first.
                    trade.update({"status": "NO_FILL_AMBIGUOUS_ENTRY_STOP",
                                  "completed_at": timestamp.isoformat()})
                elif stop_touched and opening < entry:
                    # Stop was touched before the reference entry.
                    trade.update({"status": "NO_FILL_STOP_TOUCHED",
                                  "completed_at": timestamp.isoformat()})
                elif opening >= target:
                    trade.update({"status": "NO_FILL_GAP_PAST_TARGET",
                                  "completed_at": timestamp.isoformat()})
                elif entry_touched and target_touched and opening < entry:
                    # The candle opened below entry and later touched both
                    # entry and target. OHLC cannot establish their order;
                    # do not assume the entry preceded the target.
                    trade.update({
                        "status": "NO_FILL_AMBIGUOUS_ENTRY_TARGET",
                        "completed_at": timestamp.isoformat(),
                    })
                elif entry_touched:
                    fill = max(entry, opening)
                    planned_risk = entry - stop
                    actual_risk = fill - stop
                    minimum_remaining = _number(
                        signal.get("minimum_remaining_risk_fraction", MIN_REMAINING_RISK_FRACTION),
                        "signal.minimum_remaining_risk_fraction",
                    )
                    minimum_rr = _number(
                        signal.get("minimum_risk_reward", MIN_EXECUTION_RR),
                        "signal.minimum_risk_reward",
                    )
                    if minimum_remaining > 1.0:
                        raise ValueError(
                            "signal.minimum_remaining_risk_fraction must be at most 1"
                        )
                    remaining_risk_fraction = (
                        actual_risk / planned_risk if planned_risk > 0 else 0.0
                    )
                    actual_execution_rr = (
                        (target - fill) / actual_risk if actual_risk > 0 else 0.0
                    )
                    if (
                        actual_risk <= 0
                        or remaining_risk_fraction < minimum_remaining
                    ):
                        trade.update({
                            "status": "REJECTED_ENTRY_GAP_CONSUMED_RISK",
                            "proposed_entry_price": fill,
                            "remaining_risk_fraction": remaining_risk_fraction,
                            "actual_execution_rr": actual_execution_rr,
                            "completed_at": timestamp.isoformat(),
                        })
                    elif actual_execution_rr < (minimum_rr - EXECUTION_RR_TOLERANCE):
                        trade.update({
                            "status": "REJECTED_EXECUTION_RR",
                            "proposed_entry_price": fill,
                            "remaining_risk_fraction": remaining_risk_fraction,
                            "actual_execution_rr": actual_execution_rr,
                            "minimum_execution_rr": minimum_rr,
                            "completed_at": timestamp.isoformat(),
                        })
                    elif (
                        isinstance(risk_fraction, bool)
                        or not math.isfinite(float(risk_fraction))
                        or float(risk_fraction) <= 0
                    ):
                        # Low-quality candidates can exist for diagnostics,
                        # but a zero provisional risk must never become a fill.
                        trade.update({
                            "status": "REJECTED_INVALID_RISK_POLICY",
                            "completed_at": timestamp.isoformat(),
                        })
                    else:
                        risk_fraction = _number(risk_fraction, "risk_fraction")
                        max_risk_per_trade = _number(max_risk_per_trade, "max_risk_per_trade")
                        max_portfolio_risk = _number(max_portfolio_risk, "max_portfolio_risk")
                        if risk_fraction > max_risk_per_trade or max_risk_per_trade > MAX_RISK_PER_TRADE:
                            raise ValueError("per-trade risk policy exceeds the hard 1% cap")
                        if max_portfolio_risk > MAX_PORTFOLIO_RISK:
                            raise ValueError("portfolio risk policy exceeds the hard 3% cap")
                        equity = float(state["equity_usd"])
                        capital_base = max(
                            0.0,
                            min(equity, float(state["initial_capital_usd"])),
                        )
                        risk_budget = capital_base * risk_fraction
                        if admission_context is None:
                            reserved = _open_risk(state, require_reconciled=True)
                            cash_reserved_before = _open_cash_reserved(state)
                        else:
                            if not isinstance(admission_context, dict):
                                raise ValueError("admission_context must be a dictionary")
                            context_timestamp = _timestamp(
                                admission_context.get("bar_timestamp"),
                                "admission_context.bar_timestamp",
                            )
                            if context_timestamp != timestamp:
                                raise ValueError(
                                    "admission_context timestamp does not match completed bar"
                                )
                            raw_unreconciled = admission_context.get(
                                "initial_unreconciled_open_risk_positions", 0
                            )
                            if (
                                isinstance(raw_unreconciled, bool)
                                or not isinstance(raw_unreconciled, int)
                                or raw_unreconciled < 0
                            ):
                                raise ValueError(
                                    "admission_context unreconciled position count is invalid"
                                )
                            if raw_unreconciled:
                                raise ValueError(
                                    "unreconciled legacy open risk blocks new paper entries"
                                )

                            def context_amount(field):
                                raw = admission_context.get(field)
                                if isinstance(raw, bool):
                                    raise ValueError(
                                        f"admission_context.{field} must be finite and non-negative"
                                    )
                                try:
                                    value = float(raw)
                                except (TypeError, ValueError, OverflowError) as exc:
                                    raise ValueError(
                                        f"admission_context.{field} must be finite and non-negative"
                                    ) from exc
                                if not math.isfinite(value) or value < 0:
                                    raise ValueError(
                                        f"admission_context.{field} must be finite and non-negative"
                                    )
                                return value

                            reserved = (
                                context_amount("initial_open_risk_usd")
                                + context_amount("new_entry_risk_usd")
                            )
                            cash_reserved_before = (
                                context_amount("initial_cash_reserved_usd")
                                + context_amount("new_entry_cash_reserved_usd")
                            )
                            actual_open_risk = _open_risk(
                                state, require_reconciled=True
                            )
                            actual_cash_reserved = _open_cash_reserved(state)
                            if reserved + 1e-8 < actual_open_risk:
                                raise ValueError(
                                    "admission_context understates current open paper risk"
                                )
                            if cash_reserved_before + 1e-8 < actual_cash_reserved:
                                raise ValueError(
                                    "admission_context understates current paper cash reserves"
                                )
                        cost_sizing = None
                        if require_verified_costs and capital_base > 0:
                            cost_sizing = calculate_verified_cost_aware_quantity(
                                str(signal.get("asset") or ""),
                                fill,
                                stop,
                                risk_budget,
                                registry=economic_registry,
                            )
                            if not cost_sizing.get("valid"):
                                trade.update({
                                    "status": "REJECTED_COSTS_UNVERIFIED",
                                    "costs_blockers": list(cost_sizing.get("unpriced_costs", [])),
                                    "completed_at": timestamp.isoformat(),
                                })
                        unresolved_verified_close = require_verified_costs and any(
                            prior.get("status") == "CLOSED"
                            and prior.get("cost_mode") == "VERIFIED_REGISTRY"
                            and (
                                prior.get("costs_usd") is None
                                or prior.get("net_pnl_usd") is None
                            )
                            for prior in state["trades"].values()
                            if isinstance(prior, dict)
                        )
                        if unresolved_verified_close:
                            trade.update({
                                "status": "REJECTED_COSTS_UNVERIFIED",
                                "costs_blockers": [
                                    "unresolved_prior_verified_close_costs"
                                ],
                                "completed_at": timestamp.isoformat(),
                            })
                        elif capital_base <= 0:
                            trade.update({
                                "status": "REJECTED_NO_LEVERAGE_CASH",
                                "rejection_reason": "paper_equity_depleted",
                                "available_capital_before_entry_usd": 0.0,
                                "completed_at": timestamp.isoformat(),
                            })
                        elif not require_verified_costs or (cost_sizing and cost_sizing.get("valid")):
                            quantity = (
                                float(cost_sizing["quantity"])
                                if cost_sizing else risk_budget / (fill - stop)
                            )
                            risk_to_reserve = (
                                float(cost_sizing["reserved_stop_risk_usd"])
                                if cost_sizing else risk_budget
                            )
                            notional = (
                                float(cost_sizing["notional_usd"])
                                if cost_sizing else quantity * fill
                            )
                            cash_reserved = notional + (
                                float(cost_sizing["estimated_round_trip_costs_usd"])
                                if cost_sizing else 0.0
                            )
                            net_target = None
                            if cost_sizing:
                                net_target = estimate_verified_net_target_usd(
                                    str(signal.get("asset") or ""), fill, target, quantity,
                                    cost_sizing["quote_to_usd"], registry=economic_registry,
                                )
                            if cost_sizing and net_target is None:
                                trade.update({
                                    "status": "REJECTED_COSTS_UNVERIFIED",
                                    "costs_blockers": ["net_target_cost_unverified"],
                                    "completed_at": timestamp.isoformat(),
                                })
                            elif net_target is not None and net_target <= 0:
                                trade.update({
                                    "status": "REJECTED_EXECUTION_RR",
                                    "rejection_reason": "non_positive_net_target",
                                    "estimated_net_target_usd": net_target,
                                    "completed_at": timestamp.isoformat(),
                                })
                            elif reserved + risk_to_reserve > capital_base * max_portfolio_risk + 1e-9:
                                trade.update({"status": "REJECTED_PORTFOLIO_RISK",
                                              "completed_at": timestamp.isoformat()})
                            elif cash_reserved_before + cash_reserved > capital_base + 1e-9:
                                available_cash = max(
                                    0.0, capital_base - cash_reserved_before
                                )
                                trade.update({
                                    "status": "REJECTED_NO_LEVERAGE_CASH",
                                    "notional_usd": notional,
                                    "estimated_stop_costs_usd": (
                                        float(cost_sizing["estimated_round_trip_costs_usd"])
                                        if cost_sizing else 0.0
                                    ),
                                    "cash_reservation_required_usd": cash_reserved,
                                    "available_cash_before_entry_usd": available_cash,
                                    "completed_at": timestamp.isoformat(),
                                })
                            else:
                                trade.update({
                                    "status": "OPEN", "entry_fill_price": fill,
                                    "entry_timestamp": timestamp.isoformat(),
                                    "entry_bar": dict(bar_evidence),
                                    "stop": stop, "target": target,
                                    "quantity": quantity, "notional_usd": notional,
                                    "cash_reserved_usd": cash_reserved,
                                    "risk_budget_usd": risk_budget,
                                    "risk_reserved_usd": risk_to_reserve,
                                    "gross_stop_risk_usd": (
                                        float(cost_sizing["gross_stop_risk_usd"])
                                        if cost_sizing else risk_budget
                                    ),
                                    "risk_conversion_rate_to_usd": (
                                        float(cost_sizing["quote_to_usd"])
                                        if cost_sizing else 1.0
                                    ),
                                    "risk_fraction": risk_fraction,
                                    "bars_held": 1,
                                    "max_hold_bars": signal_max_hold_bars,
                                    "remaining_risk_fraction": remaining_risk_fraction,
                                    "actual_execution_rr": actual_execution_rr,
                                    "minimum_execution_rr": minimum_rr,
                                    "risk_capital_base_usd": capital_base,
                                    "costs_usd": None, "net_pnl_usd": None,
                                    "cost_mode": (
                                        "VERIFIED_REGISTRY" if cost_sizing else "GROSS_DIAGNOSTIC"
                                    ),
                                    "estimated_stop_costs_usd": (
                                        float(cost_sizing["estimated_round_trip_costs_usd"])
                                        if cost_sizing else None
                                    ),
                                })
                                if admission_context is not None:
                                    admission_context["new_entry_risk_usd"] = (
                                        float(admission_context["new_entry_risk_usd"])
                                        + risk_to_reserve
                                    )
                                    admission_context["new_entry_cash_reserved_usd"] = (
                                        float(admission_context["new_entry_cash_reserved_usd"])
                                        + cash_reserved
                                    )
                                _refresh_costs_status(state)
                                # The open can establish entry before later
                                # intrabar touches. Stop wins if both levels are hit.
                                if stop_touched:
                                    _finish_trade(
                                        state, trade, stop, timestamp.isoformat(), "STOP",
                                        economic_registry=economic_registry,
                                        exit_bar=bar_evidence,
                                    )
                                elif target_touched:
                                    _finish_trade(
                                        state, trade, target, timestamp.isoformat(), "TARGET",
                                        economic_registry=economic_registry,
                                        exit_bar=bar_evidence,
                                    )
                                elif (
                                    signal.get("timeframe") == "15m"
                                    and is_last_intraday_session_bar(
                                        signal.get("asset"), timestamp.isoformat()
                                    )
                                ):
                                    _finish_trade(
                                        state, trade, close, timestamp.isoformat(),
                                        "SESSION_CLOSE",
                                        economic_registry=economic_registry,
                                        exit_bar=bar_evidence,
                                    )
                                elif signal_max_hold_bars == 1:
                                    _finish_trade(
                                        state, trade, close, timestamp.isoformat(),
                                        "MAX_HOLD",
                                        economic_registry=economic_registry,
                                        exit_bar=bar_evidence,
                                    )
            elif timestamp >= expiry or signal.get("status") != "PENDING":
                trade.update({"status": "NOT_FILLED_EXPIRED_OR_INVALID",
                              "completed_at": timestamp.isoformat()})

        elif trade["status"] == "OPEN" and timestamp > _timestamp(
            trade["entry_timestamp"], "entry_timestamp"
        ):
            max_hold_bars = (
                _positive_integer(trade["max_hold_bars"], "trade.max_hold_bars")
                if trade.get("max_hold_bars") is not None else None
            )
            bars_held = None
            if max_hold_bars is not None:
                bars_held = _positive_integer(
                    trade.get("bars_held", 1), "trade.bars_held"
                ) + 1
                trade["bars_held"] = bars_held
            stop = float(trade["stop"])
            target = float(trade["target"])
            stop_hit = low <= stop
            target_hit = high >= target
            if stop_hit:
                # A gap through the stop is filled at the worse opening price.
                exit_price = min(opening, stop) if opening <= stop else stop
                _finish_trade(state, trade, exit_price, timestamp.isoformat(), "STOP", economic_registry=economic_registry, exit_bar=bar_evidence)
            elif target_hit:
                # A favorable gap is filled at the opening price.
                exit_price = max(opening, target) if opening >= target else target
                _finish_trade(state, trade, exit_price, timestamp.isoformat(), "TARGET", economic_registry=economic_registry, exit_bar=bar_evidence)
            elif (
                signal.get("timeframe") == "15m"
                and is_last_intraday_session_bar(
                    signal.get("asset"), timestamp.isoformat()
                )
            ):
                # Match the backtest: stock/ETF intraday positions do not
                # carry overnight risk. Stop/target touches above take priority.
                _finish_trade(
                    state, trade, close, timestamp.isoformat(), "SESSION_CLOSE",
                    economic_registry=economic_registry,
                    exit_bar=bar_evidence,
                )
            elif max_hold_bars is not None and bars_held >= max_hold_bars:
                _finish_trade(
                    state, trade, close, timestamp.isoformat(), "MAX_HOLD",
                    economic_registry=economic_registry,
                    exit_bar=bar_evidence,
                )
            elif max_hold_bars is None:
                monitoring_expiry = signal.get("monitoring_expires_at")
                if monitoring_expiry and timestamp >= _timestamp(
                    monitoring_expiry, "signal.monitoring_expires_at"
                ):
                    _finish_trade(
                        state, trade, close, timestamp.isoformat(), "TIME_EXIT",
                        economic_registry=economic_registry,
                        exit_bar=bar_evidence,
                    )

    state["processed_bars"][signal_id] = timestamp.isoformat()
    state["open_risk_usd"] = _open_risk(state)
    return state



def _finite_amount(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be finite")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be finite") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _validate_realized_ledger(state: dict, closed_trades: list[dict]) -> None:
    """Fail closed if cached realized totals or equity diverge from closed trades."""
    initial_capital = _finite_amount(
        state.get("initial_capital_usd"), "initial_capital_usd"
    )
    gross_total = 0.0
    costs_total = 0.0
    net_total = 0.0
    equity_delta = 0.0

    for trade in closed_trades:
        if not isinstance(trade, dict):
            raise ValueError("closed paper trade record is invalid")
        cost_mode = trade.get("cost_mode")
        if cost_mode not in (None, "GROSS_DIAGNOSTIC", "VERIFIED_REGISTRY"):
            raise ValueError("closed trade cost mode is invalid")
        gross = _finite_amount(
            trade.get("gross_pnl_usd"), "closed_trade.gross_pnl_usd"
        )
        fill_fields = ("entry_fill_price", "exit_fill_price", "quantity")
        has_fill_evidence = any(field in trade for field in fill_fields)
        if has_fill_evidence:
            if any(field not in trade for field in fill_fields):
                raise ValueError("closed trade is missing entry, exit, or quantity fill evidence")
            entry_fill = _number(
                trade["entry_fill_price"], "closed_trade.entry_fill_price"
            )
            exit_fill = _number(
                trade["exit_fill_price"], "closed_trade.exit_fill_price"
            )
            quantity = _number(trade["quantity"], "closed_trade.quantity")
            conversion_rate = 1.0
            if trade.get("cost_mode") == "VERIFIED_REGISTRY":
                raw_conversion_rate = trade.get("risk_conversion_rate_to_usd")
                if raw_conversion_rate is None:
                    from config import ASSETS

                    quote_currency = str(
                        ASSETS.get(str(trade.get("asset") or ""), {}).get("currency") or "USD"
                    ).upper()
                    if quote_currency != "USD":
                        raise ValueError(
                            "verified closed trade is missing its USD conversion-rate evidence"
                        )
                else:
                    conversion_rate = _number(
                        raw_conversion_rate,
                        "closed_trade.risk_conversion_rate_to_usd",
                    )
            expected_gross = (exit_fill - entry_fill) * quantity * conversion_rate
            if not math.isfinite(expected_gross) or not math.isclose(
                gross, expected_gross, rel_tol=1e-8, abs_tol=1e-8
            ):
                raise ValueError(
                    "closed trade gross PnL does not reconcile to entry and exit fills"
                )
        gross_total += gross
        if not math.isfinite(gross_total):
            raise ValueError("closed paper gross PnL total is invalid")

        gross_r = _finite_amount(
            trade.get("result_r"), "closed_trade.result_r"
        )
        raw_risk_budget = trade.get("risk_budget_usd")
        risk_budget = (
            _number(raw_risk_budget, "closed_trade.risk_budget_usd")
            if raw_risk_budget is not None else None
        )
        if risk_budget is not None and not math.isclose(
            gross_r, gross / risk_budget, rel_tol=1e-8, abs_tol=1e-8
        ):
            raise ValueError("closed trade result_r does not reconcile to gross PnL and risk budget")

        if trade.get("cost_mode") == "VERIFIED_REGISTRY":
            raw_costs = trade.get("costs_usd")
            raw_net = trade.get("net_pnl_usd")
            if raw_costs is None and raw_net is None:
                if trade.get("result_r_net") is not None:
                    raise ValueError("unresolved verified close cannot report net R")
                # The close-side cost evidence was unresolved. Gains are not
                # credited to spendable equity; losses remain conservative.
                equity_delta += min(gross, 0.0)
            elif raw_costs is None or raw_net is None:
                raise ValueError("verified closed trade has incomplete cost accounting")
            else:
                costs = _finite_amount(raw_costs, "closed_trade.costs_usd")
                net = _finite_amount(raw_net, "closed_trade.net_pnl_usd")
                if costs < 0:
                    raise ValueError("closed trade costs cannot be negative")
                expected_net = gross - costs
                if not math.isclose(net, expected_net, rel_tol=1e-8, abs_tol=1e-8):
                    raise ValueError("closed trade net PnL does not reconcile to gross PnL minus costs")
                if risk_budget is None:
                    raise ValueError("verified closed trade is missing its risk budget")
                raw_net_r = trade.get("result_r_net")
                if raw_net_r is not None:
                    net_r = _finite_amount(
                        raw_net_r, "closed_trade.result_r_net"
                    )
                    if not math.isclose(
                        net_r, net / risk_budget, rel_tol=1e-8, abs_tol=1e-8
                    ):
                        raise ValueError("closed trade result_r_net does not reconcile to net PnL and risk budget")
                costs_total += costs
                net_total += net
                equity_delta += net
        else:
            if (
                trade.get("costs_usd") is not None
                or trade.get("net_pnl_usd") is not None
                or trade.get("result_r_net") is not None
            ):
                raise ValueError("non-verified closed trade cannot report net costs or net R")
            equity_delta += gross

    if not all(math.isfinite(value) for value in (costs_total, net_total, equity_delta)):
        raise ValueError("closed paper ledger totals are invalid")

    cached_totals = (
        ("realized_gross_pnl_usd", gross_total),
        ("realized_costs_usd", costs_total),
        ("realized_net_pnl_usd", net_total),
    )
    for field, expected in cached_totals:
        actual = _finite_amount(state.get(field, 0.0), field)
        if not math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-8):
            raise ValueError(f"{field} does not reconcile to the closed paper ledger")

    expected_equity = initial_capital + equity_delta
    actual_equity = _finite_amount(state.get("equity_usd"), "equity_usd")
    if not math.isfinite(expected_equity) or not math.isclose(
        actual_equity, expected_equity, rel_tol=1e-8, abs_tol=1e-8
    ):
        raise ValueError("paper equity does not reconcile to the closed paper ledger")


def paper_summary(state: dict) -> dict:
    _validate_state(state)
    trades = list(state["trades"].values())
    closed = [trade for trade in trades if trade.get("status") == "CLOSED"]
    open_trades = [trade for trade in trades if trade.get("status") == "OPEN"]
    _validate_realized_ledger(state, closed)
    wins = [trade for trade in closed if float(trade["gross_pnl_usd"]) > 0]
    losses = [trade for trade in closed if float(trade["gross_pnl_usd"]) < 0]
    gross = float(state["realized_gross_pnl_usd"])
    initial_capital = float(state["initial_capital_usd"])

    def _drawdown_pct(equity_curve):
        running_peak = initial_capital
        maximum = 0.0
        for equity_point in equity_curve:
            running_peak = max(running_peak, equity_point)
            if running_peak > 0:
                maximum = max(
                    maximum,
                    (running_peak - equity_point) / running_peak * 100.0,
                )
        return maximum

    def _group_trade_pnl(trade_list, pnl_field):
        grouped = {}
        for trade in trade_list:
            exit_time = _timestamp(
                trade.get("exit_timestamp"),
                "closed_trade.exit_timestamp",
            )
            pnl = float(trade[pnl_field])
            if not math.isfinite(pnl):
                raise ValueError(f"closed trade {pnl_field} must be finite")
            grouped.setdefault(exit_time, []).append(pnl)
        return grouped

    def _close_to_close_drawdown(grouped_pnl):
        # Trades closed on the same bar are one portfolio observation.
        # Their arbitrary dictionary/insertion order must not create a fake
        # intermediate equity peak or trough.
        equity_curve = [initial_capital]
        equity = initial_capital
        for timestamp in sorted(grouped_pnl):
            equity += sum(grouped_pnl[timestamp])
            equity_curve.append(equity)
        return _drawdown_pct(equity_curve)

    def _worst_case_intrabar_drawdown(grouped_pnl):
        # OHLC bars do not reveal the ordering of different instruments'
        # exits within the same timestamp. Bound drawdown conservatively by
        # applying all losses before gains within each timestamp bucket.
        equity = initial_capital
        running_peak = initial_capital
        maximum = 0.0
        for timestamp in sorted(grouped_pnl):
            outcomes = grouped_pnl[timestamp]
            losses_at_timestamp = sum(value for value in outcomes if value < 0)
            gains_at_timestamp = sum(value for value in outcomes if value > 0)
            equity += losses_at_timestamp
            if running_peak > 0:
                maximum = max(
                    maximum,
                    (running_peak - equity) / running_peak * 100.0,
                )
            equity += gains_at_timestamp
            running_peak = max(running_peak, equity)
        return maximum

    gross_grouped = _group_trade_pnl(closed, "gross_pnl_usd")
    max_drawdown_pct_gross = _worst_case_intrabar_drawdown(gross_grouped)
    max_drawdown_pct_gross_close_to_close = _close_to_close_drawdown(
        gross_grouped
    )

    # Rebuild equity drawdown from the validated closed-trade ledger.
    # Persisted equity_history was only a cache and is intentionally ignored.
    equity_grouped = {}
    for trade in closed:
        exit_time = _timestamp(
            trade.get("exit_timestamp"),
            "closed_trade.exit_timestamp",
        )
        gross_pnl = _finite_amount(
            trade.get("gross_pnl_usd"),
            "closed_trade.gross_pnl_usd",
        )
        if trade.get("cost_mode") == "VERIFIED_REGISTRY":
            if trade.get("costs_usd") is not None and trade.get("net_pnl_usd") is not None:
                equity_pnl = _finite_amount(
                    trade.get("net_pnl_usd"),
                    "closed_trade.net_pnl_usd",
                )
            else:
                # Match conservative equity booking when close costs are unresolved.
                equity_pnl = min(gross_pnl, 0.0)
        else:
            equity_pnl = gross_pnl
        equity_grouped.setdefault(exit_time, []).append(equity_pnl)
    max_drawdown_pct_equity = _close_to_close_drawdown(equity_grouped)

    net_complete = bool(closed) and all(
        trade.get("cost_mode") == "VERIFIED_REGISTRY"
        and trade.get("costs_usd") is not None
        and trade.get("net_pnl_usd") is not None
        and trade.get("risk_budget_usd") is not None
        for trade in closed
    )
    max_drawdown_pct_net = None
    max_drawdown_pct_net_close_to_close = None
    net_win_rate_pct = None
    profit_factor_net = None
    expectancy_r_net = None
    return_pct_net = None
    net_wins = []
    net_losses = []
    if net_complete:
        net_grouped = _group_trade_pnl(closed, "net_pnl_usd")
        max_drawdown_pct_net = _worst_case_intrabar_drawdown(net_grouped)
        max_drawdown_pct_net_close_to_close = _close_to_close_drawdown(
            net_grouped
        )
        net_wins = [
            trade for trade in closed if float(trade["net_pnl_usd"]) > 0
        ]
        net_losses = [
            trade for trade in closed if float(trade["net_pnl_usd"]) < 0
        ]
        net_winning_pnl = sum(float(trade["net_pnl_usd"]) for trade in net_wins)
        net_losing_pnl = abs(
            sum(float(trade["net_pnl_usd"]) for trade in net_losses)
        )
        net_win_rate_pct = len(net_wins) / len(closed) * 100.0
        profit_factor_net = (
            net_winning_pnl / net_losing_pnl
            if net_losing_pnl > 0 else None
        )
        net_r_values = [
            float(trade["net_pnl_usd"]) / float(trade["risk_budget_usd"])
            for trade in closed
        ]
        if not all(math.isfinite(value) for value in net_r_values):
            raise ValueError("net trade R-multiples must be finite")
        expectancy_r_net = sum(net_r_values) / len(net_r_values)
        return_pct_net = (
            float(state.get("realized_net_pnl_usd", 0.0))
            / initial_capital * 100.0
        )

    # Keep intraday and daily evidence separate. Their trade counts and
    # descriptive performance must not be hidden inside one blended figure.
    timeframe_groups = {}
    for trade in closed:
        timeframe = str(trade.get("timeframe") or "UNKNOWN")
        timeframe_groups.setdefault(timeframe, []).append(trade)

    by_timeframe = {}
    for timeframe, timeframe_trades in sorted(timeframe_groups.items()):
        timeframe_wins = [
            trade for trade in timeframe_trades
            if float(trade["gross_pnl_usd"]) > 0
        ]
        timeframe_losses = [
            trade for trade in timeframe_trades
            if float(trade["gross_pnl_usd"]) < 0
        ]
        timeframe_gross_wins = sum(
            float(trade["gross_pnl_usd"]) for trade in timeframe_wins
        )
        timeframe_gross_losses = abs(sum(
            float(trade["gross_pnl_usd"]) for trade in timeframe_losses
        ))
        timeframe_net_complete = all(
            trade.get("cost_mode") == "VERIFIED_REGISTRY"
            and trade.get("costs_usd") is not None
            and trade.get("net_pnl_usd") is not None
            and trade.get("risk_budget_usd") is not None
            for trade in timeframe_trades
        )
        timeframe_net = None
        timeframe_net_win_rate = None
        timeframe_net_pf = None
        timeframe_net_expectancy_r = None
        if timeframe_net_complete:
            timeframe_net_wins = [
                trade for trade in timeframe_trades
                if float(trade["net_pnl_usd"]) > 0
            ]
            timeframe_net_losses = [
                trade for trade in timeframe_trades
                if float(trade["net_pnl_usd"]) < 0
            ]
            net_winning_pnl = sum(
                float(trade["net_pnl_usd"]) for trade in timeframe_net_wins
            )
            net_losing_pnl = abs(sum(
                float(trade["net_pnl_usd"]) for trade in timeframe_net_losses
            ))
            net_r_values = [
                float(trade["net_pnl_usd"]) / float(trade["risk_budget_usd"])
                for trade in timeframe_trades
            ]
            if not all(math.isfinite(value) for value in net_r_values):
                raise ValueError("timeframe net trade R-multiples must be finite")
            timeframe_net = sum(
                float(trade["net_pnl_usd"]) for trade in timeframe_trades
            )
            timeframe_net_win_rate = (
                len(timeframe_net_wins) / len(timeframe_trades) * 100.0
            )
            timeframe_net_pf = (
                net_winning_pnl / net_losing_pnl
                if net_losing_pnl > 0 else None
            )
            timeframe_net_expectancy_r = (
                sum(net_r_values) / len(net_r_values)
            )

        timeframe_gross_pnl = sum(
            float(trade["gross_pnl_usd"]) for trade in timeframe_trades
        )
        timeframe_gross_r = [
            float(trade["result_r"]) for trade in timeframe_trades
        ]
        by_timeframe[timeframe] = {
            "closed_trades": len(timeframe_trades),
            "gross_pnl_usd": timeframe_gross_pnl,
            "win_rate_pct_gross": (
                len(timeframe_wins) / len(timeframe_trades) * 100.0
            ),
            "profit_factor_gross": (
                timeframe_gross_wins / timeframe_gross_losses
                if timeframe_gross_losses > 0 else None
            ),
            "expectancy_r_gross": (
                sum(timeframe_gross_r) / len(timeframe_gross_r)
            ),
            "costs_included": timeframe_net_complete,
            "net_pnl_usd": timeframe_net,
            "win_rate_pct_net": timeframe_net_win_rate,
            "profit_factor_net": timeframe_net_pf,
            "expectancy_r_net": timeframe_net_expectancy_r,
            "performance_status": "DESCRIPTIVE_ONLY_NOT_VALIDATED",
        }

    closed_r = [float(trade["result_r"]) for trade in closed]
    gross_wins = sum(float(trade["gross_pnl_usd"]) for trade in wins)
    gross_losses = abs(sum(float(trade["gross_pnl_usd"]) for trade in losses))
    return {
        "mode": "PAPER_ONLY",
        "initial_capital_usd": state["initial_capital_usd"],
        "equity_usd": state["equity_usd"],
        "realized_gross_pnl_usd": gross,
        "return_pct_gross": gross / state["initial_capital_usd"] * 100.0,
        "open_trades": len(open_trades),
        "closed_trades": len(closed),
        "waiting_or_rejected": len(trades) - len(open_trades) - len(closed),
        "win_rate_pct_gross": len(wins) / len(closed) * 100.0 if closed else None,
        "profit_factor_gross": gross_wins / gross_losses if gross_losses > 0 else None,
        "expectancy_r_gross": sum(closed_r) / len(closed_r) if closed_r else None,
        "by_timeframe": by_timeframe,
        "net_closed_trades": len(closed) if net_complete else 0,
        "return_pct_net": return_pct_net,
        "win_rate_pct_net": net_win_rate_pct,
        "profit_factor_net": profit_factor_net,
        "expectancy_r_net": expectancy_r_net,
        "max_drawdown_pct_gross": max_drawdown_pct_gross,
        "max_drawdown_pct_gross_close_to_close": max_drawdown_pct_gross_close_to_close,
        "max_drawdown_pct_net": max_drawdown_pct_net,
        "max_drawdown_pct_net_close_to_close": max_drawdown_pct_net_close_to_close,
        "max_drawdown_pct_equity": max_drawdown_pct_equity,
        "max_drawdown_pct_equity_close_to_close": max_drawdown_pct_equity,
        "drawdown_scope": "REALIZED_CLOSED_TRADES_ONLY",
        "open_trade_unrealized_pnl_included": False,
        "drawdown_scope_note": (
            "Drawdown uses realized closed-trade equity only; unrealized "
            "P&L on open trades is excluded."
        ),
        "open_risk_usd": _open_risk(state),
        "open_risk_validation_status": (
            "VERIFIED" if _unreconciled_open_risk_count(state) == 0
            else "UNVERIFIED_LEGACY_OPEN_RECORDS"
        ),
        "unreconciled_open_risk_positions": _unreconciled_open_risk_count(state),
        "realized_costs_usd": float(state.get("realized_costs_usd", 0.0)),
        "realized_net_pnl_usd": float(state.get("realized_net_pnl_usd", 0.0)),
        "costs_included": net_complete,
        "net_performance_validated": False,
    }


def calculate_verified_cost_aware_quantity(
    asset: str,
    entry_price: float,
    stop_price: float,
    risk_budget_usd: float,
    *,
    registry: dict | None = None,
) -> dict:
    """Size a long position so gross stop loss plus verified round-trip costs
    do not exceed the USD risk budget. Fixed fees are reserved once; variable
    fees, spread and FX are charged per unit. Unknown evidence never means zero.
    """
    from transaction_costs import estimate_verified_registry_unit_costs

    result = {
        "valid": False, "complete": False, "asset": asset,
        "quantity": None, "risk_budget_usd": None,
        "gross_stop_risk_usd": None,
        "estimated_round_trip_costs_usd": None,
        "reserved_stop_risk_usd": None, "notional_usd": None,
        "unpriced_costs": [],
    }
    try:
        entry = _number(entry_price, "entry_price")
        stop = _number(stop_price, "stop_price")
        budget = _number(risk_budget_usd, "risk_budget_usd")
    except ValueError as error:
        result["unpriced_costs"].append(str(error))
        return result
    if stop >= entry:
        result["unpriced_costs"].append("stop_must_be_below_entry")
        return result

    unit = estimate_verified_registry_unit_costs(
        asset, entry, stop, registry=registry
    )
    result["registry_status"] = unit.get("registry_status")
    result["unpriced_costs"].extend(unit.get("unpriced_costs", []))
    if not unit.get("complete"):
        return result

    rate = float(unit["quote_to_usd"])
    fixed_cost_usd = float(unit["fixed_costs_quote"]) * rate
    variable_cost_per_unit_usd = float(unit["costs_per_unit_quote"]) * rate
    gross_risk_per_unit = (entry - stop) * rate
    total_risk_per_unit = gross_risk_per_unit + variable_cost_per_unit_usd
    if (
        not all(math.isfinite(value) for value in (
            rate, fixed_cost_usd, variable_cost_per_unit_usd, total_risk_per_unit
        ))
        or rate <= 0 or fixed_cost_usd < 0
        or variable_cost_per_unit_usd < 0 or total_risk_per_unit <= 0
    ):
        result["unpriced_costs"].append("verified_cost_values_invalid")
        return result

    remaining_budget = budget - fixed_cost_usd
    if remaining_budget <= 0:
        result["unpriced_costs"].append("fixed_costs_exceed_risk_budget")
        return result
    quantity = remaining_budget / total_risk_per_unit
    if not unit["fractional_allowed"]:
        quantity = math.floor(quantity)
    if not math.isfinite(quantity) or quantity <= 0:
        result["unpriced_costs"].append("risk_budget_below_minimum_executable_quantity")
        return result

    notional_usd = quantity * entry * rate
    if notional_usd + 1e-9 < float(unit["minimum_order_notional_usd"]):
        result["unpriced_costs"].append("position_below_verified_minimum_order")
        return result

    gross_stop_risk = quantity * gross_risk_per_unit
    estimated_costs = fixed_cost_usd + quantity * variable_cost_per_unit_usd
    reserved = gross_stop_risk + estimated_costs
    if reserved > budget + 1e-8:
        result["unpriced_costs"].append("calculated_stop_risk_exceeds_budget")
        return result

    result.update({
        "valid": True, "complete": True, "quantity": quantity,
        "risk_budget_usd": budget, "gross_stop_risk_usd": gross_stop_risk,
        "quote_to_usd": rate,
        "estimated_round_trip_costs_usd": estimated_costs,
        "reserved_stop_risk_usd": reserved, "notional_usd": notional_usd,
        "fixed_costs_usd": fixed_cost_usd,
        "variable_cost_per_unit_usd": variable_cost_per_unit_usd,
        "minimum_order_notional_usd": float(unit["minimum_order_notional_usd"]),
        "fractional_allowed": bool(unit["fractional_allowed"]),
        "cost_source": "VERIFIED_ASSET_ECONOMIC_REGISTRY",
        "cost_estimation_exit_price": stop,
    })
    return result
