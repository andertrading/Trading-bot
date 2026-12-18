"""Portfolio-level, long-only backtest allocation and cost scenarios.

The default allocator remains the gross reference path. When explicit
execution_costs are supplied, a separate hypothetical net allocator
reallocates candidates against net equity and cash after modeled entry/exit
costs. Neither path is a tick-level execution engine, and hypothetical fee
assumptions are never treated as verified costs or validated performance.
"""
import math

import pandas as pd

from config import (
    ASSETS,
    INITIAL_CAPITAL_USD,
    MAX_PORTFOLIO_RISK,
    MAX_RISK_PER_TRADE,
)
from risk_manager import risk_pct_for_score
from transaction_costs import estimate_verified_registry_trade_costs


HARD_MAX_RISK_PER_TRADE = 0.01
HARD_MAX_PORTFOLIO_RISK = 0.03
_RISK_LIMIT_TOLERANCE_USD = 1e-9


def _exceeds_net_portfolio_risk(open_risk, equity, portfolio_pct):
    limit = equity * portfolio_pct + _RISK_LIMIT_TOLERANCE_USD
    # Re-summing open positions can round differently from the admission projection.
    return open_risk > limit and not math.isclose(open_risk, limit, rel_tol=1e-14)


def _finite(value):
    if isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _timestamp(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        raise ValueError("timestamp inválido")
    if stamp.tzinfo is None:
        return stamp.tz_localize("UTC")
    return stamp.tz_convert("UTC")


def _empty_result(capital):
    return {
        "summary": {
            "initial_capital_usd": float(capital),
            "ending_equity_usd": float(capital),
            "gross_pnl_usd": 0.0,
            "net_pnl_usd": None,
            "net_performance_validated": False,
            "gross_return_pct": 0.0,
            "net_return_pct": None,
            "return_pct": 0.0,
            "return_basis": "gross_before_costs",
            "trades_considered": 0,
            "trades_accepted": 0,
            "trades_rejected": 0,
            "win_rate_pct": 0.0,
            "profit_factor": None,
            "max_drawdown_usd": 0.0,
            "max_drawdown_pct": 0.0,
            "drawdown_basis": "realized_exit_events_only",
            "intratrade_drawdown_included": False,
            "unrealized_pnl_included": False,
            "peak_open_risk_usd": 0.0,
            "peak_open_risk_pct_of_equity": 0.0,
            "risk_limit_breach_events": 0,
            "trades_exceeding_planned_gross_stop_risk": 0,
            "total_loss_beyond_planned_gross_stop_risk_usd": 0.0,
            "max_loss_beyond_planned_gross_stop_risk_usd": 0.0,
            "stop_gap_trades": 0,
            "stop_gap_trade_pct": 0.0,
            "stop_gap_worst_result_R": None,
            "stop_gap_total_loss_R": 0.0,
            "stop_gap_realized_loss_usd": 0.0,
            "peak_open_notional_usd": 0.0,
            "portfolio_risk_limit_pct": 0.0,
            "costs_included": False,
        },
        "trades": [],
        "rejections": [],
    }


def _stop_gap_metrics(rows):
    """Summarize realized STOP_GAP outcomes without implying a maximum loss."""
    gap_rows = [
        row for row in rows
        if str(row.get("exit_reason", "")).strip().upper() == "STOP_GAP"
    ]
    gap_results = [
        float(row["result_R"])
        for row in gap_rows
        if _finite(row.get("result_R"))
    ]
    gap_loss_r = sum(max(0.0, -value) for value in gap_results)
    gap_loss_usd = sum(
        float(row.get("allocated_risk_usd", 0.0)) * max(
            0.0, -float(row["result_R"])
        )
        for row in gap_rows
        if _finite(row.get("allocated_risk_usd")) and _finite(row.get("result_R"))
    )
    return {
        "stop_gap_trades": len(gap_rows),
        "stop_gap_trade_pct": round(
            len(gap_rows) / len(rows) * 100, 6
        ) if rows else 0.0,
        "stop_gap_worst_result_R": (
            round(min(gap_results), 8) if gap_results else None
        ),
        "stop_gap_total_loss_R": round(gap_loss_r, 8),
        "stop_gap_realized_loss_usd": round(gap_loss_usd, 8),
    }


def _simulate_portfolio_gross(
    trades,
    capital_usd=None,
    max_portfolio_risk_pct=None,
    max_risk_per_trade_pct=None,
    economic_registry=None,
    _validation_only=False,
):
    """Allocate simultaneous long trades under shared risk and cash limits.

    Verified cost diagnostics use actual exit prices and allocated quantities,
    but never change gross allocation, equity or drawdown in this function.
    Drawdown is measured only from realized equity after grouped exit events.
    Intratrade mark-to-market losses and unrealized P&L are not available here.

    Entry events at a timestamp are allocated before exits at that same
    timestamp. This intentionally does not release capital early when an
    existing trade exits on the same timestamp as a new entry.

    Simultaneous candidates receive proportional allocation, avoiding an
    arbitrary alphabetical/asset-priority advantage. Risk budgets are based
    on current realized equity; open risk and notional are reserved until exit.
    """
    capital = INITIAL_CAPITAL_USD if capital_usd is None else capital_usd
    portfolio_pct = (
        MAX_PORTFOLIO_RISK
        if max_portfolio_risk_pct is None
        else max_portfolio_risk_pct
    )
    trade_pct = (
        MAX_RISK_PER_TRADE
        if max_risk_per_trade_pct is None
        else max_risk_per_trade_pct
    )

    if not _finite(capital) or float(capital) <= 0:
        raise ValueError("capital_usd debe ser positivo y finito")
    if not _finite(portfolio_pct) or float(portfolio_pct) <= 0:
        raise ValueError("max_portfolio_risk_pct debe ser positivo y finito")
    if not _finite(trade_pct) or float(trade_pct) <= 0:
        raise ValueError("max_risk_per_trade_pct debe ser positivo y finito")

    capital = float(capital)
    portfolio_limit_pct = min(float(portfolio_pct), HARD_MAX_PORTFOLIO_RISK)
    per_trade_limit_pct = min(float(trade_pct), HARD_MAX_RISK_PER_TRADE)

    result = _empty_result(capital)
    result["summary"]["trades_considered"] = len(trades or [])
    result["summary"]["portfolio_risk_limit_pct"] = portfolio_limit_pct * 100

    entries = {}
    exits = {}
    rejected = []
    normalized = []

    for index, trade in enumerate(trades or []):
        reason = None
        if not isinstance(trade, dict):
            reason = "registro_no_es_objeto"
        else:
            asset = str(trade.get("asset", "")).strip().upper()
            settings = ASSETS.get(asset)
            if not asset or not isinstance(settings, dict):
                reason = "activo_no_configurado"
            elif str(settings.get("currency", "")).upper() != "USD":
                reason = "moneda_distinta_de_usd_no_admitida"
            elif str(trade.get("timeframe", "")).strip() not in ("15m", "1d"):
                reason = "temporalidad_no_admitida"

        if reason is None:
            try:
                entry_time = _timestamp(trade["entry_time"])
                exit_time = _timestamp(trade["exit_time"])
                entry = float(trade["entry"])
                stop = float(trade["stop"])
                score = float(trade["score"])
                result_r = float(trade["result_R"])
                raw_exit_price = trade.get("exit")
                exit_price = (
                    float(raw_exit_price) if raw_exit_price is not None else None
                )
                raw_target = trade.get("target")
                target = float(raw_target) if raw_target is not None else None
                if not all(_finite(v) for v in (entry, stop, score, result_r)):
                    raise ValueError("valor no finito")
                if exit_price is not None and (
                    not _finite(exit_price) or exit_price <= 0
                ):
                    raise ValueError("precio de salida inválido")
                if entry <= 0 or stop <= 0 or stop >= entry:
                    raise ValueError("niveles long inválidos")
                if target is not None and (
                    not _finite(target) or target <= entry
                ):
                    raise ValueError("target long inválido")
                if exit_time < entry_time:
                    raise ValueError("salida anterior a entrada")
                requested_pct = min(
                    risk_pct_for_score(score),
                    per_trade_limit_pct,
                    HARD_MAX_RISK_PER_TRADE,
                )
                if requested_pct <= 0:
                    raise ValueError("score inferior al mínimo de riesgo")
                normalized.append({
                    "source_index": index,
                    "asset": asset,
                    "timeframe": str(trade["timeframe"]),
                    "entry_time": entry_time,
                    "exit_time": exit_time,
                    "entry": entry,
                    "stop": stop,
                    "target": target,
                    "score": score,
                    "result_R": result_r,
                    "exit_reason": str(trade.get("exit_reason", "UNKNOWN")).strip().upper(),
                    "exit_price": exit_price,
                    "requested_risk_pct": requested_pct,
                    "risk_per_unit": entry - stop,
                })
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                reason = "datos_de_operacion_invalidos: " + str(exc)

        if reason:
            rejected.append({
                "source_index": index,
                "asset": trade.get("asset") if isinstance(trade, dict) else None,
                "timeframe": trade.get("timeframe") if isinstance(trade, dict) else None,
                "reason": reason,
            })

    if _validation_only:
        result["trades"] = normalized
        result["rejections"] = rejected
        result["summary"]["validated_candidates"] = len(normalized)
        result["summary"]["trades_rejected"] = len(rejected)
        return result

    for item in normalized:
        entries.setdefault(item["entry_time"], []).append(item)
        exits.setdefault(item["exit_time"], []).append(item)

    timeline = sorted(set(entries) | set(exits))
    open_positions = {}
    accepted = []
    equity = capital
    equity_peak = capital
    max_drawdown = 0.0
    max_drawdown_pct = 0.0
    peak_open_risk = 0.0
    peak_open_risk_pct = 0.0
    risk_limit_breach_events = 0
    peak_open_notional = 0.0

    for event_time in timeline:
        # New entries are allocated while positions exiting at this timestamp
        # still reserve risk and cash: conservative same-bar ordering.
        batch = sorted(
            entries.get(event_time, []),
            key=lambda item: (-item["score"], item["asset"], item["timeframe"], item["source_index"]),
        )

        open_risk = sum(p["allocated_risk_usd"] for p in open_positions.values())
        open_notional = sum(p["notional_usd"] for p in open_positions.values())
        equity_for_limits = max(0.0, equity)
        available_risk = max(
            0.0,
            equity_for_limits * portfolio_limit_pct - open_risk,
        )
        available_cash = max(0.0, equity_for_limits - open_notional)

        requests = []
        for item in batch:
            requested_risk = equity_for_limits * item["requested_risk_pct"]
            quantity_per_risk = 1.0 / item["risk_per_unit"]
            notional_per_risk = item["entry"] * quantity_per_risk
            requested_notional = requested_risk * notional_per_risk
            requests.append((item, requested_risk, requested_notional))

        total_requested_risk = sum(row[1] for row in requests)
        total_requested_notional = sum(row[2] for row in requests)
        risk_factor = (
            min(1.0, available_risk / total_requested_risk)
            if total_requested_risk > 0 else 0.0
        )
        cash_factor = (
            min(1.0, available_cash / total_requested_notional)
            if total_requested_notional > 0 else 0.0
        )
        allocation_factor = min(risk_factor, cash_factor)

        for item, requested_risk, requested_notional in requests:
            allocated_risk = requested_risk * allocation_factor
            notional = requested_notional * allocation_factor
            if allocated_risk <= 1e-12 or notional <= 1e-12:
                rejected.append({
                    "source_index": item["source_index"],
                    "asset": item["asset"],
                    "timeframe": item["timeframe"],
                    "reason": "limite_de_riesgo_o_capital_disponible",
                })
                continue

            quantity = allocated_risk / item["risk_per_unit"]
            position = {
                **item,
                "allocated_risk_usd": allocated_risk,
                "notional_usd": notional,
                "quantity": quantity,
                "allocation_factor": allocation_factor,
            }
            open_positions[item["source_index"]] = position
            accepted.append(position)

        open_risk = sum(p["allocated_risk_usd"] for p in open_positions.values())
        open_notional = sum(p["notional_usd"] for p in open_positions.values())
        peak_open_risk = max(peak_open_risk, open_risk)
        peak_open_notional = max(peak_open_notional, open_notional)
        event_risk_breach = False
        if equity > 0:
            current_open_risk_pct = open_risk / equity * 100
            peak_open_risk_pct = max(peak_open_risk_pct, current_open_risk_pct)
            event_risk_breach = current_open_risk_pct > portfolio_limit_pct * 100 + 1e-10
        elif open_risk > 0:
            event_risk_breach = True

        # Realize exits only after allocating entries at this timestamp.
        closed_at_timestamp = []
        timestamp_pnl = 0.0
        for item in sorted(
            exits.get(event_time, []),
            key=lambda row: row["source_index"],
        ):
            position = open_positions.pop(item["source_index"], None)
            if position is None:
                continue
            pnl = position["allocated_risk_usd"] * position["result_R"]
            position["realized_pnl_usd"] = pnl
            loss_beyond_stop = max(
                0.0,
                -pnl - position["allocated_risk_usd"],
            )
            position["loss_beyond_planned_gross_stop_risk_usd"] = loss_beyond_stop
            position["exceeded_planned_gross_stop_risk"] = loss_beyond_stop > 1e-10
            position["status"] = "CLOSED"
            closed_at_timestamp.append(position)
            timestamp_pnl += pnl

        # All exits at one timestamp are realized as a single portfolio event;
        # the arbitrary order of same-time instruments must not distort DD.
        if closed_at_timestamp:
            equity += timestamp_pnl
            equity_peak = max(equity_peak, equity)
            current_drawdown = equity_peak - equity
            max_drawdown = max(max_drawdown, current_drawdown)
            current_drawdown_pct = (
                current_drawdown / equity_peak * 100
                if equity_peak > 0 else 0.0
            )
            max_drawdown_pct = max(
                max_drawdown_pct,
                current_drawdown_pct,
            )
            # A realized loss can increase the percentage risk of positions
            # that remain open, even though their USD stop risk is unchanged.
            remaining_open_risk = sum(
                p["allocated_risk_usd"] for p in open_positions.values()
            )
            if equity > 0:
                current_open_risk_pct = remaining_open_risk / equity * 100
                peak_open_risk_pct = max(peak_open_risk_pct, current_open_risk_pct)
                event_risk_breach = event_risk_breach or (
                    current_open_risk_pct > portfolio_limit_pct * 100 + 1e-10
                )
            elif remaining_open_risk > 0:
                event_risk_breach = True
            for position in closed_at_timestamp:
                position["equity_after_exit_usd"] = equity

        if event_risk_breach:
            risk_limit_breach_events += 1

    accepted_rows = []
    for position in accepted:
        verified_costs = None
        verified_costs_status = "EXIT_PRICE_MISSING"
        verified_costs_total = None
        verified_net_pnl = None
        verified_result_r = None
        gross_pnl_from_exit = None
        exit_pnl_difference = None
        unpriced_costs = ["exit_price_missing"]
        exit_price = position.get("exit_price")
        if exit_price is not None:
            gross_pnl_from_exit = (
                (exit_price - position["entry"]) * position["quantity"]
            )
            exit_pnl_difference = abs(
                gross_pnl_from_exit - position.get("realized_pnl_usd", 0.0)
            )
            if exit_pnl_difference > max(
                0.01, abs(position.get("realized_pnl_usd", 0.0)) * 1e-4
            ):
                verified_costs_status = "EXIT_PRICE_RESULT_R_MISMATCH"
                unpriced_costs = ["exit_price_inconsistent_with_result_R"]
            else:
                try:
                    verified_costs = estimate_verified_registry_trade_costs(
                        position["asset"],
                        position["entry"],
                        exit_price,
                        position["quantity"],
                        registry=economic_registry,
                    )
                    if verified_costs.get("complete"):
                        verified_costs_total = float(
                            verified_costs["known_costs_total"]
                        )
                        verified_net_pnl = gross_pnl_from_exit - verified_costs_total
                        verified_result_r = (
                            verified_net_pnl / position["allocated_risk_usd"]
                            if position["allocated_risk_usd"] > 0 else None
                        )
                        verified_costs_status = "VERIFIED_REGISTRY_COSTS_COMPLETE"
                        unpriced_costs = []
                    else:
                        verified_costs_status = "COSTS_UNVERIFIED"
                        unpriced_costs = verified_costs.get("unpriced_costs", [])
                except Exception as exc:
                    verified_costs_status = "COST_MODEL_ERROR"
                    unpriced_costs = [f"{type(exc).__name__}: {exc}"]
        accepted_rows.append({
            "source_index": position["source_index"],
            "asset": position["asset"],
            "timeframe": position["timeframe"],
            "entry_time": position["entry_time"].isoformat(),
            "exit_time": position["exit_time"].isoformat(),
            "score": position["score"],
            "entry": position["entry"],
            "stop": position["stop"],
            "exit_price": exit_price,
            "result_R": position["result_R"],
            "exit_reason": position["exit_reason"],
            "requested_risk_pct": position["requested_risk_pct"],
            "allocated_risk_usd": round(position["allocated_risk_usd"], 8),
            "planned_gross_stop_risk_usd": round(position["allocated_risk_usd"], 8),
            "loss_beyond_planned_gross_stop_risk_usd": round(
                position.get("loss_beyond_planned_gross_stop_risk_usd", 0.0), 8
            ),
            "exceeded_planned_gross_stop_risk": bool(
                position.get("exceeded_planned_gross_stop_risk", False)
            ),
            "quantity": round(position["quantity"], 10),
            "notional_usd": round(position["notional_usd"], 8),
            "allocation_factor": round(position["allocation_factor"], 8),
            "realized_pnl_usd": round(position.get("realized_pnl_usd", 0.0), 8),
            "equity_after_exit_usd": round(position.get("equity_after_exit_usd", equity), 8),
            "gross_pnl_from_exit_price_usd": (
                round(gross_pnl_from_exit, 8) if gross_pnl_from_exit is not None else None
            ),
            "exit_price_pnl_difference_usd": (
                round(exit_pnl_difference, 8) if exit_pnl_difference is not None else None
            ),
            "verified_costs_status": verified_costs_status,
            "verified_costs_complete": verified_costs_total is not None,
            "verified_costs_total_usd": (
                round(verified_costs_total, 8) if verified_costs_total is not None else None
            ),
            "verified_net_pnl_on_gross_allocation_usd": (
                round(verified_net_pnl, 8) if verified_net_pnl is not None else None
            ),
            "verified_net_R_on_gross_allocation": (
                round(verified_result_r, 8) if verified_result_r is not None else None
            ),
            "verified_unpriced_costs": ";".join(str(x) for x in unpriced_costs),
            "costs_included": False,
        })

    pnl_values = [row["realized_pnl_usd"] for row in accepted_rows]
    gains = sum(value for value in pnl_values if value > 0)
    losses = abs(sum(value for value in pnl_values if value < 0))
    summary = result["summary"]
    verified_costs_complete = bool(accepted_rows) and all(
        row["verified_costs_complete"] for row in accepted_rows
    )
    verified_costs_total_usd = (
        sum(row["verified_costs_total_usd"] for row in accepted_rows)
        if verified_costs_complete else None
    )
    verified_net_pnl_on_gross_allocations_usd = (
        sum(row["verified_net_pnl_on_gross_allocation_usd"] for row in accepted_rows)
        if verified_costs_complete else None
    )
    summary.update({
        "verified_costs_complete_trades": sum(
            row["verified_costs_complete"] for row in accepted_rows
        ),
        "verified_costs_unpriced_trades": sum(
            not row["verified_costs_complete"] for row in accepted_rows
        ),
        "verified_costs_total_usd": (
            round(verified_costs_total_usd, 8)
            if verified_costs_total_usd is not None else None
        ),
        "verified_net_pnl_on_gross_allocations_usd": (
            round(verified_net_pnl_on_gross_allocations_usd, 8)
            if verified_net_pnl_on_gross_allocations_usd is not None else None
        ),
        "verified_net_return_on_gross_allocations_pct": (
            round(verified_net_pnl_on_gross_allocations_usd / capital * 100, 6)
            if verified_net_pnl_on_gross_allocations_usd is not None else None
        ),
        "verified_net_costs_included_in_allocation": False,
        "verified_net_performance_validated": False,
        "ending_equity_usd": round(equity, 8),
        "gross_pnl_usd": round(equity - capital, 8),
        "net_pnl_usd": None,
        "net_performance_validated": False,
        "gross_return_pct": round((equity / capital - 1) * 100, 6),
        "net_return_pct": None,
        "return_pct": round((equity / capital - 1) * 100, 6),
        "return_basis": "gross_before_costs",
        "trades_accepted": len(accepted_rows),
        "trades_rejected": len(rejected),
        "win_rate_pct": round(
            sum(value > 0 for value in pnl_values) / len(pnl_values) * 100,
            4,
        ) if pnl_values else 0.0,
        "profit_factor": round(gains / losses, 6) if losses > 0 else (None if gains == 0 else None),
        "max_drawdown_usd": round(max_drawdown, 8),
        "max_drawdown_pct": round(max_drawdown_pct, 6),
        "drawdown_basis": "realized_exit_events_only",
        "intratrade_drawdown_included": False,
        "unrealized_pnl_included": False,
        "peak_open_risk_usd": round(peak_open_risk, 8),
        "peak_open_risk_pct_of_equity": round(peak_open_risk_pct, 6),
        "risk_limit_breach_events": risk_limit_breach_events,
        **_stop_gap_metrics(accepted_rows),
        "trades_exceeding_planned_gross_stop_risk": sum(
            row["exceeded_planned_gross_stop_risk"] for row in accepted_rows
        ),
        "total_loss_beyond_planned_gross_stop_risk_usd": round(sum(
            row["loss_beyond_planned_gross_stop_risk_usd"] for row in accepted_rows
        ), 8),
        "max_loss_beyond_planned_gross_stop_risk_usd": round(max(
            (row["loss_beyond_planned_gross_stop_risk_usd"] for row in accepted_rows),
            default=0.0,
        ), 8),
        "peak_open_notional_usd": round(peak_open_notional, 8),
        "costs_included": False,
    })
    result["trades"] = accepted_rows
    result["rejections"] = rejected
    return result

def _scenario_side_cost(asset, notional_usd, execution_costs):
    """One execution side's hypothetical commission plus half-spread."""
    if not _finite(notional_usd) or float(notional_usd) < 0:
        raise ValueError("notional de ejecución inválido")
    notional_usd = float(notional_usd)
    if notional_usd == 0:
        return 0.0

    asset_type = str(ASSETS[asset].get("type", "")).upper()
    if asset_type == "STOCK":
        commission = float(execution_costs["stock_fee_per_side_usd"])
    elif asset_type == "ETF":
        commission = 0.0
    elif asset_type == "CRYPTO":
        rates = execution_costs.get("crypto_rate_by_asset", {})
        rate = rates.get(asset, execution_costs["crypto_rate_per_side"])
        commission = notional_usd * float(rate)
    else:
        raise ValueError("tipo de activo no admitido para costes hipotéticos")

    # spread_bps is the full bid/ask spread; each side bears half of it.
    spread = notional_usd * float(execution_costs["spread_bps"]) / 20000.0
    return commission + spread



def estimate_candidate_net_rr(
    asset,
    entry,
    stop,
    target,
    score,
    execution_costs,
    capital_usd=None,
):
    """Estimate entry-time reward/risk after modeled costs, without future data.

    Quantity is sized from the configured score risk tier and reference
    capital, capped by cash notional. Reward and loss cases each include
    entry costs plus their own target/stop exit costs. This is diagnostic
    only: it does not change candidate admission or represent verified fees.
    """
    asset = str(asset or "").upper()
    if asset not in ASSETS:
        raise ValueError("activo no admitido")
    _validate_execution_costs(execution_costs)

    values = (entry, stop, target, score)
    if not all(_finite(value) for value in values):
        raise ValueError("entrada, stop, objetivo o score inválido")
    entry = float(entry)
    stop = float(stop)
    target = float(target)
    if entry <= 0 or stop <= 0 or target <= entry or stop >= entry:
        raise ValueError("niveles de entrada, stop u objetivo incoherentes")

    capital = INITIAL_CAPITAL_USD if capital_usd is None else capital_usd
    if not _finite(capital) or float(capital) <= 0:
        raise ValueError("capital de referencia inválido")
    capital = float(capital)

    risk_pct = float(risk_pct_for_score(int(score)))
    if not _finite(risk_pct) or risk_pct <= 0:
        raise ValueError("nivel de riesgo no válido")
    quantity = min(
        capital * risk_pct / (entry - stop),
        capital / entry,
    )
    if not _finite(quantity) or quantity <= 0:
        raise ValueError("cantidad hipotética no válida")

    entry_notional = entry * quantity
    target_notional = target * quantity
    stop_notional = stop * quantity
    entry_cost = _scenario_side_cost(asset, entry_notional, execution_costs)
    target_exit_cost = _scenario_side_cost(
        asset, target_notional, execution_costs
    )
    stop_exit_cost = _scenario_side_cost(
        asset, stop_notional, execution_costs
    )

    gross_reward = (target - entry) * quantity
    gross_risk = (entry - stop) * quantity
    total_target_cost = entry_cost + target_exit_cost
    total_stop_cost = entry_cost + stop_exit_cost
    net_reward = gross_reward - total_target_cost
    net_risk = gross_risk + total_stop_cost
    net_rr = net_reward / net_risk if net_risk > 0 else None

    return {
        "asset": asset,
        "quantity": quantity,
        "capital_reference_usd": capital,
        "gross_reward_usd": gross_reward,
        "gross_risk_usd": gross_risk,
        "entry_cost_usd": entry_cost,
        "target_exit_cost_usd": target_exit_cost,
        "stop_exit_cost_usd": stop_exit_cost,
        "net_reward_usd": net_reward,
        "net_risk_usd": net_risk,
        "gross_rr": gross_reward / gross_risk,
        "net_rr": net_rr,
        "net_reward_positive": net_reward > 0,
        "costs_verified": False,
        "diagnostic_only": True,
    }

def _validate_execution_costs(execution_costs):
    if not isinstance(execution_costs, dict):
        raise ValueError("execution_costs debe ser un objeto")
    venue = str(execution_costs.get("venue", "")).upper()
    if venue not in {"ETORO_REAL", "HYBRID_ETORO_BITVAVO_USDC", "BITVAVO_SPOT"}:
        raise ValueError("venue de costes no admitido")
    stock_fee = execution_costs.get("stock_fee_per_side_usd")
    crypto_rate = execution_costs.get("crypto_rate_per_side")
    spread_bps = execution_costs.get("spread_bps")
    if not _finite(stock_fee) or float(stock_fee) < 0:
        raise ValueError("stock_fee_per_side_usd inválido")
    if not _finite(crypto_rate) or not 0 <= float(crypto_rate) <= 1:
        raise ValueError("crypto_rate_per_side inválido")
    if not _finite(spread_bps) or not 0 <= float(spread_bps) <= 10000:
        raise ValueError("spread_bps inválido")
    minimum = execution_costs.get("minimum_order_usd", 0.0)
    if not _finite(minimum) or float(minimum) < 0:
        raise ValueError("minimum_order_usd inválido")
    cost_limit = execution_costs.get("max_flat_cost_fraction_of_stop_risk")
    if cost_limit is not None and (not _finite(cost_limit) or not 0 <= float(cost_limit) <= 1):
        raise ValueError("max_flat_cost_fraction_of_stop_risk inválido")
    rates = execution_costs.get("crypto_rate_by_asset", {})
    if not isinstance(rates, dict):
        raise ValueError("crypto_rate_by_asset debe ser un objeto")
    for asset, rate in rates.items():
        settings = ASSETS.get(str(asset).upper())
        if (
            not isinstance(settings, dict)
            or str(settings.get("type", "")).upper() != "CRYPTO"
            or str(settings.get("currency", "")).upper() != "USD"
            or not _finite(rate)
            or not 0 <= float(rate) <= 1
        ):
            raise ValueError("tarifa específica cripto inválida: " + str(asset))


def _simulate_portfolio_net(
    trades,
    capital_usd=None,
    max_portfolio_risk_pct=None,
    max_risk_per_trade_pct=None,
    economic_registry=None,
    execution_costs=None,
    reserve_net_stop_risk=False,
):
    """Run a separate hypothetical net-equity allocation simulation.

    The existing gross allocator supplies validated candidate trades only.
    This engine then reallocates those candidates using net equity, reserves
    entry/exit costs with cash, debits entry costs at entry and exit costs at
    exit, and never marks hypothetical assumptions as verified performance.
    """
    _validate_execution_costs(execution_costs)
    minimum_order_usd = float(execution_costs.get("minimum_order_usd", 0.0))
    cost_limit = execution_costs.get("max_flat_cost_fraction_of_stop_risk")
    if cost_limit is not None:
        if not reserve_net_stop_risk:
            raise ValueError("The cost screen requires reserving net stop risk")
        cost_limit = float(cost_limit)
    all_trades = list(trades or [])
    scenario_trades = []
    scenario_exclusions = []
    crypto_rates = execution_costs.get("crypto_rate_by_asset")
    for index, trade in enumerate(all_trades):
        asset = str(trade.get("asset", "")).upper() if isinstance(trade, dict) else ""
        settings = ASSETS.get(asset, {})
        if (
            isinstance(crypto_rates, dict)
            and str(settings.get("type", "")).upper() == "CRYPTO"
            and asset not in crypto_rates
        ):
            scenario_exclusions.append({
                "source_index": index,
                "asset": asset,
                "timeframe": trade.get("timeframe") if isinstance(trade, dict) else None,
                "reason": "asset_not_in_scenario_crypto_fee_schedule",
            })
        else:
            scenario_trades.append(trade)

    gross = _simulate_portfolio_gross(
        scenario_trades,
        capital_usd=capital_usd,
        max_portfolio_risk_pct=max_portfolio_risk_pct,
        max_risk_per_trade_pct=max_risk_per_trade_pct,
        economic_registry=economic_registry,
    )
    validated = _simulate_portfolio_gross(
        scenario_trades,
        capital_usd=capital_usd,
        max_portfolio_risk_pct=HARD_MAX_PORTFOLIO_RISK,
        max_risk_per_trade_pct=HARD_MAX_RISK_PER_TRADE,
        _validation_only=True,
    )
    capital = float(gross["summary"]["initial_capital_usd"])
    portfolio_pct = (
        MAX_PORTFOLIO_RISK
        if max_portfolio_risk_pct is None else float(max_portfolio_risk_pct)
    )
    trade_pct = (
        MAX_RISK_PER_TRADE
        if max_risk_per_trade_pct is None else float(max_risk_per_trade_pct)
    )
    portfolio_pct = min(portfolio_pct, HARD_MAX_PORTFOLIO_RISK)
    trade_pct = min(trade_pct, HARD_MAX_RISK_PER_TRADE)

    candidates = []
    for row in validated["trades"]:
        exit_price = row.get("exit_price")
        if exit_price is None or not _finite(exit_price) or float(exit_price) <= 0:
            raise ValueError(
                "NET_SCENARIO_BLOCKED: precio de salida ausente para "
                + str(row.get("asset"))
            )
        # backtest_v3 serializes entry/stop/exit to 6 decimals and result_R
        # to 4 decimals. For low-priced assets, price quantization can exceed
        # 0.00005 R, so derive a strict tolerance from the serialized precision.
        risk_per_unit = float(row["risk_per_unit"])
        implied_result_r = (
            float(exit_price) - float(row["entry"])
        ) / risk_per_unit
        serialized_r = float(row["result_R"])
        rounding_tolerance_r = (
            0.0000501
            + (1.000001 + abs(serialized_r)) * 0.000001
            / risk_per_unit
        )
        if abs(implied_result_r - serialized_r) > rounding_tolerance_r:
            raise ValueError(
                "NET_SCENARIO_BLOCKED: exit price no concuerda con result_R para "
                + str(row.get("asset"))
            )
        candidates.append({
            **row,
            "entry_time": _timestamp(row["entry_time"]),
            "exit_time": _timestamp(row["exit_time"]),
            "risk_per_unit": float(row["risk_per_unit"]),
            "requested_risk_pct": min(float(row["requested_risk_pct"]), trade_pct),
        })

    result = _empty_result(capital)
    result["summary"]["trades_considered"] = len(all_trades)
    result["summary"]["portfolio_risk_limit_pct"] = portfolio_pct * 100
    result["summary"]["allocation_stop_risk_basis"] = (
        "NET_INCLUDING_MODELED_COSTS" if reserve_net_stop_risk else "GROSS_BEFORE_COSTS"
    )
    result["summary"]["gross_ending_equity_usd"] = gross["summary"]["ending_equity_usd"]
    result["summary"]["gross_pnl_usd"] = gross["summary"]["gross_pnl_usd"]
    result["summary"]["gross_trades_accepted"] = gross["summary"]["trades_accepted"]
    result["summary"]["gross_trades_rejected"] = gross["summary"]["trades_rejected"]
    result["summary"]["net_candidates_validated"] = len(candidates)
    result["summary"]["gross_pnl_on_net_accepted_trades_usd"] = 0.0
    result["summary"]["gross_ending_equity_on_net_accepted_trades_usd"] = capital
    result["summary"]["gross_return_pct"] = gross["summary"]["gross_return_pct"]
    result["rejections"] = list(validated["rejections"]) + scenario_exclusions

    if not candidates:
        result["summary"].update({
            "scenario_status": "NO_ACCEPTED_GROSS_CANDIDATES",
            "trades_accepted": 0,
            "trades_rejected": len(result["rejections"]),
            "net_pnl_usd": 0.0,
            "net_return_pct": 0.0,
            "return_pct": 0.0,
            "return_basis": "net_hypothetical_cost_scenario",
            "net_performance_validated": False,
            "costs_included": True,
            "net_costs_total_usd": 0.0,
        })
        return result

    entries, exits = {}, {}
    for item in candidates:
        entries.setdefault(item["entry_time"], []).append(item)
        exits.setdefault(item["exit_time"], []).append(item)

    timeline = sorted(set(entries) | set(exits))
    open_positions = {}
    equity = capital
    equity_peak = capital
    max_drawdown = 0.0
    max_drawdown_pct = 0.0
    peak_open_risk = 0.0
    peak_open_risk_pct = 0.0
    peak_open_notional = 0.0
    risk_limit_breach_events = 0
    rejected = []
    gross_pnl_total = 0.0
    total_entry_costs = 0.0
    total_exit_costs = 0.0
    accepted_rows = []

    def update_drawdown():
        nonlocal equity_peak, max_drawdown, max_drawdown_pct
        equity_peak = max(equity_peak, equity)
        drawdown = equity_peak - equity
        max_drawdown = max(max_drawdown, drawdown)
        pct = drawdown / equity_peak * 100 if equity_peak > 0 else 0.0
        max_drawdown_pct = max(max_drawdown_pct, pct)

    for event_time in timeline:
        batch = sorted(
            entries.get(event_time, []),
            key=lambda item: (
                -float(item["score"]), item["asset"], item["timeframe"],
                int(item["source_index"]),
            ),
        )
        open_risk = sum(p["allocated_risk_usd"] for p in open_positions.values())
        open_notional = sum(p["notional_usd"] for p in open_positions.values())
        # Reserve the closing-side cost using entry notional only. The future
        # exit price must never influence position sizing at entry.
        reserved_exit_costs = sum(
            p["reserved_exit_cost_usd"] for p in open_positions.values()
        )
        available_cash = max(0.0, equity - open_notional - reserved_exit_costs)
        equity_for_limits = max(0.0, equity)
        available_risk = max(
            0.0, equity_for_limits * portfolio_pct - open_risk
        )

        requests = [
            (item, equity_for_limits * float(item["requested_risk_pct"]))
            for item in batch
        ]
        total_requested_risk = sum(requested_risk for _, requested_risk in requests)
        risk_factor = (
            min(1.0, available_risk / total_requested_risk)
            if total_requested_risk > 0 else 0.0
        )

        def project_allocation(item, gross_risk):
            quantity = gross_risk / float(item["risk_per_unit"])
            notional = float(item["entry"]) * quantity
            entry_cost = _scenario_side_cost(item["asset"], notional, execution_costs)
            # Cash covers the closing cost at the planned target. The target
            # is known at entry and bounds exit prices in this simulator.
            exit_reference = float(item["target"] or item["entry"])
            exit_cost = _scenario_side_cost(item["asset"], exit_reference * quantity, execution_costs)
            reserved_risk = gross_risk
            if reserve_net_stop_risk:
                stop_cost = _scenario_side_cost(item["asset"], float(item["stop"]) * quantity, execution_costs)
                reserved_risk += entry_cost + stop_cost
            return quantity, notional, entry_cost, exit_cost, reserved_risk

        def feasible(factor):
            projected = [project_allocation(item, risk * factor) for item, risk in requests]
            entry_cost = sum(row[2] for row in projected)
            post_entry_equity = max(0.0, equity - entry_cost)
            cash_required = sum(notional + opening + closing for _, notional, opening, closing, _ in projected)
            risk_after = open_risk + sum(row[4] for row in projected)
            if (
                cash_required > available_cash + 1e-9
                or risk_after > post_entry_equity * portfolio_pct + _RISK_LIMIT_TOLERANCE_USD
            ):
                return False
            return all(
                row[4] <= (
                    min(requested, post_entry_equity * trade_pct) if reserve_net_stop_risk
                    else post_entry_equity * trade_pct
                ) + 1e-9
                for (_, requested), row in zip(requests, projected)
            )

        low, high = 0.0, risk_factor
        if high > 0 and feasible(high):
            allocation_factor = high
        else:
            for _ in range(64):
                middle = (low + high) / 2.0
                if feasible(middle):
                    low = middle
                else:
                    high = middle
            allocation_factor = low

        new_positions = []
        for item, requested_risk in requests:
            gross_risk = requested_risk * allocation_factor
            if gross_risk <= 1e-12:
                rejected.append({
                    "source_index": item["source_index"],
                    "asset": item["asset"],
                    "timeframe": item["timeframe"],
                    "reason": "net_risk_or_cash_limit",
                })
                continue
            quantity, entry_notional, entry_cost, reserved_exit_cost, allocated_risk = project_allocation(
                item, gross_risk
            )
            # Skip undersized orders without redistributing the batch allocation.
            if entry_notional < minimum_order_usd:
                rejected.append({
                    "source_index": item["source_index"],
                    "asset": item["asset"],
                    "timeframe": item["timeframe"],
                    "reason": "below_minimum_order_usd",
                })
                continue
            # A flat exit has the same notional and modeled side costs as entry.
            if cost_limit is not None and 2 * entry_cost > cost_limit * allocated_risk:
                rejected.append({
                    "source_index": item["source_index"],
                    "asset": item["asset"],
                    "timeframe": item["timeframe"],
                    "reason": "flat_cost_exceeds_stop_risk_fraction",
                })
                continue
            position = {
                **item,
                "allocated_risk_usd": allocated_risk,
                "gross_stop_risk_usd": gross_risk,
                "quantity": quantity,
                "notional_usd": entry_notional,
                "allocation_factor": allocation_factor,
                "entry_cost_usd": entry_cost,
                "reserved_exit_cost_usd": reserved_exit_cost,
            }
            open_positions[int(item["source_index"])] = position
            new_positions.append(position)

        entry_cost_event = sum(p["entry_cost_usd"] for p in new_positions)
        equity -= entry_cost_event
        total_entry_costs += entry_cost_event
        update_drawdown()

        open_risk = sum(p["allocated_risk_usd"] for p in open_positions.values())
        open_notional = sum(p["notional_usd"] for p in open_positions.values())
        peak_open_risk = max(peak_open_risk, open_risk)
        peak_open_notional = max(peak_open_notional, open_notional)
        event_risk_breach = False
        if equity > 0:
            current_open_risk_pct = open_risk / equity * 100
            peak_open_risk_pct = max(peak_open_risk_pct, current_open_risk_pct)
            event_risk_breach = _exceeds_net_portfolio_risk(open_risk, equity, portfolio_pct)
        elif open_risk > 0:
            event_risk_breach = True

        closed = []
        timestamp_net_pnl = 0.0
        for item in sorted(
            exits.get(event_time, []), key=lambda row: int(row["source_index"])
        ):
            position = open_positions.pop(int(item["source_index"]), None)
            if position is None:
                continue
            # Use serialized execution prices as the accounting source of
            # truth. result_R is rounded by backtest_v3 for reporting and can
            # differ slightly from the exact realized USD P&L.
            gross_pnl = (
                float(position["exit_price"]) - float(position["entry"])
            ) * float(position["quantity"])
            actual_exit_notional = (
                float(position["exit_price"]) * float(position["quantity"])
            )
            exit_cost = _scenario_side_cost(
                position["asset"], actual_exit_notional, execution_costs
            )
            position["exit_cost_usd"] = exit_cost
            net_trade_pnl = (
                gross_pnl - float(position["entry_cost_usd"]) - exit_cost
            )
            position["gross_realized_pnl_usd"] = gross_pnl
            position["realized_pnl_usd"] = net_trade_pnl
            position["status"] = "CLOSED"
            position["loss_beyond_planned_gross_stop_risk_usd"] = max(
                0.0, -gross_pnl - position["gross_stop_risk_usd"]
            )
            position["exceeded_planned_gross_stop_risk"] = (
                position["loss_beyond_planned_gross_stop_risk_usd"] > 1e-10
            )
            closed.append(position)
            timestamp_net_pnl += gross_pnl - exit_cost
            gross_pnl_total += gross_pnl
            total_exit_costs += exit_cost

        if closed:
            equity += timestamp_net_pnl
            update_drawdown()
            remaining_risk = sum(
                p["allocated_risk_usd"] for p in open_positions.values()
            )
            if equity > 0:
                current_pct = remaining_risk / equity * 100
                peak_open_risk_pct = max(peak_open_risk_pct, current_pct)
                event_risk_breach = event_risk_breach or _exceeds_net_portfolio_risk(
                    remaining_risk, equity, portfolio_pct
                )
            elif remaining_risk > 0:
                event_risk_breach = True
            for position in closed:
                position["equity_after_exit_usd"] = equity
                position["gross_pnl_from_exit_price_usd"] = (
                    float(position["exit_price"]) - float(position["entry"])
                ) * float(position["quantity"])
                position["entry_cost_usd"] = round(
                    float(position["entry_cost_usd"]), 8
                )
                position["exit_cost_usd"] = round(
                    float(position["exit_cost_usd"]), 8
                )
                position["total_cost_usd"] = round(
                    position["entry_cost_usd"] + position["exit_cost_usd"], 8
                )
                position["net_result_R"] = (
                    position["realized_pnl_usd"] / position["allocated_risk_usd"]
                )
                accepted_rows.append({
                    "source_index": position["source_index"],
                    "asset": position["asset"],
                    "timeframe": position["timeframe"],
                    "entry_time": position["entry_time"].isoformat(),
                    "exit_time": position["exit_time"].isoformat(),
                    "score": position["score"],
                    "entry": position["entry"],
                    "stop": position["stop"],
                    "target": position["target"],
                    "exit_price": position["exit_price"],
                    "result_R": position["result_R"],
                    "exit_reason": position["exit_reason"],
                    "requested_risk_pct": position["requested_risk_pct"],
                    "allocated_risk_usd": round(position["allocated_risk_usd"], 8),
                    "gross_stop_risk_usd": round(position["gross_stop_risk_usd"], 8),
                    "quantity": round(position["quantity"], 10),
                    "notional_usd": round(position["notional_usd"], 8),
                    "allocation_factor": round(position["allocation_factor"], 8),
                    "gross_realized_pnl_usd": round(position["gross_realized_pnl_usd"], 8),
                    "entry_cost_usd": position["entry_cost_usd"],
                    "exit_cost_usd": position["exit_cost_usd"],
                    "total_cost_usd": position["total_cost_usd"],
                    "realized_pnl_usd": round(position["realized_pnl_usd"], 8),
                    "net_result_R": round(position["net_result_R"], 8),
                    "loss_beyond_planned_gross_stop_risk_usd": round(
                        position["loss_beyond_planned_gross_stop_risk_usd"], 8
                    ),
                    "exceeded_planned_gross_stop_risk": bool(
                        position["exceeded_planned_gross_stop_risk"]
                    ),
                    "equity_after_exit_usd": round(equity, 8),
                    "costs_included": True,
                    "costs_verified": False,
                })
        if event_risk_breach:
            risk_limit_breach_events += 1

    if open_positions:
        raise ValueError("NET_SCENARIO_BLOCKED: quedan posiciones sin cerrar")

    net_pnls = [row["realized_pnl_usd"] for row in accepted_rows]
    gains = sum(value for value in net_pnls if value > 0)
    losses = abs(sum(value for value in net_pnls if value < 0))
    total_costs = total_entry_costs + total_exit_costs
    gross_return = float(gross["summary"]["gross_return_pct"])
    net_return = (equity / capital - 1.0) * 100.0
    result["trades"] = accepted_rows
    result["rejections"].extend(rejected)
    result["summary"].update({
        "scenario_status": "HYPOTHETICAL_NET_SCENARIO_NOT_VERIFIED",
        "ending_equity_usd": round(equity, 8),
        "gross_pnl_on_net_accepted_trades_usd": round(gross_pnl_total, 8),
        "gross_ending_equity_on_net_accepted_trades_usd": round(
            capital + gross_pnl_total, 8
        ),
        "net_pnl_usd": round(equity - capital, 8),
        "net_costs_total_usd": round(total_costs, 8),
        "entry_costs_usd": round(total_entry_costs, 8),
        "exit_costs_usd": round(total_exit_costs, 8),
        "gross_return_pct": round(gross_pnl_total / capital * 100.0, 6),
        "net_return_pct": round(net_return, 6),
        "return_pct": round(net_return, 6),
        "return_basis": "net_hypothetical_cost_scenario",
        "net_performance_validated": False,
        "costs_included": True,
        "cost_model_venue": execution_costs["venue"],
        "spread_bps_scenario": float(execution_costs["spread_bps"]),
        "trades_accepted": len(accepted_rows),
        "trades_rejected": len(result["rejections"]),
        "win_rate_pct": (
            round(100.0 * sum(value > 0 for value in net_pnls) / len(net_pnls), 4)
            if net_pnls else 0.0
        ),
        "profit_factor": (
            round(gains / losses, 6) if losses > 0 else None
        ),
        "max_drawdown_usd": round(max_drawdown, 8),
        "max_drawdown_pct": round(max_drawdown_pct, 6),
        "drawdown_basis": "realized_net_entry_and_exit_events_only",
        "intratrade_drawdown_included": False,
        "unrealized_pnl_included": False,
        "peak_open_risk_usd": round(peak_open_risk, 8),
        "peak_open_risk_pct_of_equity": round(peak_open_risk_pct, 6),
        "risk_limit_breach_events": risk_limit_breach_events,
        **_stop_gap_metrics(accepted_rows),
        "trades_exceeding_planned_gross_stop_risk": sum(
            row["exceeded_planned_gross_stop_risk"] for row in accepted_rows
        ),
        "total_loss_beyond_planned_gross_stop_risk_usd": round(sum(
            row["loss_beyond_planned_gross_stop_risk_usd"] for row in accepted_rows
        ), 8),
        "max_loss_beyond_planned_gross_stop_risk_usd": round(max(
            (
                row["loss_beyond_planned_gross_stop_risk_usd"]
                for row in accepted_rows
            ),
            default=0.0,
        ), 8),
        "peak_open_notional_usd": round(peak_open_notional, 8),
        "portfolio_risk_limit_pct": portfolio_pct * 100,
    })
    return result


def simulate_portfolio(
    trades,
    capital_usd=None,
    max_portfolio_risk_pct=None,
    max_risk_per_trade_pct=None,
    economic_registry=None,
    execution_costs=None,
    *,
    reserve_net_stop_risk=False,
):
    """Dispatch to gross reference or isolated net scenario allocator."""
    if execution_costs is None:
        if reserve_net_stop_risk:
            raise ValueError("Net stop risk requires an execution-cost scenario")
        return _simulate_portfolio_gross(
            trades,
            capital_usd=capital_usd,
            max_portfolio_risk_pct=max_portfolio_risk_pct,
            max_risk_per_trade_pct=max_risk_per_trade_pct,
            economic_registry=economic_registry,
        )
    return _simulate_portfolio_net(
        trades,
        capital_usd=capital_usd,
        max_portfolio_risk_pct=max_portfolio_risk_pct,
        max_risk_per_trade_pct=max_risk_per_trade_pct,
        economic_registry=economic_registry,
        execution_costs=execution_costs,
        reserve_net_stop_risk=reserve_net_stop_risk,
    )

