"""Replay the frozen whole-share IUSQ/EUNA development study."""

import argparse
from hashlib import sha256
import json
from math import floor
from pathlib import Path

import numpy as np

from trading_bot_4.etf_lot_diagnostics import affordable_notional, stress_order_charge
from trading_bot_4.etf_monthly import INITIAL_EUR, PERIODS, load_quotes


ASSETS = ("IUSQ", "EUNA")


def execute_targets(holdings, cash, prices, targets, priority):
    """Fill affordable whole lots, executing sales before purchases."""
    orders = 0
    costs = 0.0
    for asset in ASSETS:
        quantity = holdings[asset] - targets[asset]
        if quantity > 0:
            notional = quantity * prices[asset]
            charge = stress_order_charge(notional)
            if notional > charge:
                cash += notional - charge
                holdings[asset] -= quantity
                orders += 1
                costs += charge

    for asset in priority:
        price = prices[asset]
        quantity = min(targets[asset] - holdings[asset], floor(affordable_notional(cash) / price))
        if quantity > 0:
            notional = quantity * price
            charge = stress_order_charge(notional)
            cash -= notional + charge
            holdings[asset] += quantity
            orders += 1
            costs += charge
    if cash < -1e-8:
        raise ValueError("Whole-share purchase exceeded available cash")
    return cash, orders, costs


def replay(quotes, start, end, *, rebalance):
    quotes = {asset: frame.loc[(frame.index >= start) & (frame.index < end)] for asset, frame in quotes.items()}
    sessions = quotes["IUSQ"].index
    cash = INITIAL_EUR
    equity = [cash]
    event_dates = []
    costs = 0.0
    orders = 0
    holdings = dict.fromkeys(ASSETS, 0)
    previous_date = None
    previous_close = {}

    for date in sessions:
        opening = {asset: float(frame.at[date, "reported_open"]) for asset, frame in quotes.items()}
        closing = {asset: float(frame.at[date, "reported_close"]) for asset, frame in quotes.items()}
        if previous_date is None:
            initial_targets = {
                asset: floor(affordable_notional(INITIAL_EUR / 2) / opening[asset]) for asset in ASSETS
            }
            cash, orders, costs = execute_targets(holdings, cash, opening, initial_targets, ASSETS)
            initial_holdings = dict(holdings)
        elif rebalance and date.month != previous_date.month:
            invested = {asset: holdings[asset] * previous_close[asset] for asset in ASSETS}
            invested_total = sum(invested.values())
            weight = invested["IUSQ"] / invested_total if invested_total else 0.5
            if weight < 0.40 or weight > 0.60:
                target_value = (invested_total + cash) / 2
                targets = {asset: floor(target_value / previous_close[asset]) for asset in ASSETS}
                priority = sorted(ASSETS, key=invested.__getitem__)
                cash, fills, fees = execute_targets(holdings, cash, opening, targets, priority)
                if fills:
                    event_dates.append(date.date().isoformat())
                    orders += fills
                    costs += fees

        equity.append(cash + sum(holdings[asset] * closing[asset] for asset in ASSETS))
        previous_date = date
        previous_close = closing

    cash, close_orders, close_costs = execute_targets(
        holdings, cash, previous_close, dict.fromkeys(ASSETS, 0), (),
    )
    if any(holdings.values()):
        raise ValueError("Unable to liquidate all holdings under the frozen costs")
    equity.append(cash)
    curve = np.array(equity)
    return {
        "ending_eur": round(cash, 8),
        "max_drawdown_pct": round(float(100 * (1 - curve / np.maximum.accumulate(curve)).max()), 8),
        "rebalance_events": len(event_dates),
        "rebalance_dates": event_dates,
        "orders": orders + close_orders,
        "execution_cost_eur": round(costs + close_costs, 8),
        "initial_holdings": initial_holdings,
    }


def audit(archive_dir):
    paths = {asset: archive_dir / asset for asset in ASSETS}
    quotes = {asset: load_quotes(path, asset) for asset, path in paths.items()}
    if not quotes["IUSQ"].index.equals(quotes["EUNA"].index) or len(quotes["IUSQ"]) != 1467:
        raise ValueError("Expected 1,467 matching development sessions")

    periods = []
    for start, end in PERIODS:
        band = replay(quotes, start, end, rebalance=True)
        passive = replay(quotes, start, end, rebalance=False)
        periods.append({
            "start": str(start.date()), "end_exclusive": str(end.date()),
            "band": band, "passive": passive,
            "passes": (
                band["rebalance_events"] >= 1 and band["ending_eur"] > passive["ending_eur"]
                and band["max_drawdown_pct"] <= passive["max_drawdown_pct"]
            ),
        })
    return {
        "archive_sha256": {asset: sha256(path.read_bytes()).hexdigest() for asset, path in paths.items()},
        "decision": "PASS_DEVELOPMENT" if all(row["passes"] for row in periods) else "STOP_HYPOTHESIS",
        "periods": periods,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_dir", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.archive_dir), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
