"""Replay hypothetical entry filters against closed development trades."""

import argparse
from math import isclose, isfinite
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from portfolio_backtest import _scenario_side_cost
from strategy_research import _net_portfolio_cost_scenarios

TRADE_KEY = ["strategy", "asset", "timeframe", "entry_time", "entry", "stop", "target"]
CALENDAR_KEY = ["strategy", "timeframe"]
SCENARIO_KEY = ["broker_scenario", "spread_bps_scenario"]
DIAGNOSTIC_COLUMNS = [
    *TRADE_KEY, *SCENARIO_KEY, "evaluation_period", "diagnostic_status",
    "quantity", "net_rr", "entry_cost_usd", "net_risk_usd",
]
RR_FILTERS = (None, 1.0, 1.5, 2.0)


def replay(diagnostics, trades, calendar):
    entries = diagnostics.loc[
        diagnostics["evaluation_period"].eq("DEVELOPMENT_ONLY")
        & diagnostics["diagnostic_status"].eq("HYPOTHETICAL_ENTRY_TIME_DIAGNOSTIC")
    ]
    if entries.empty or entries.duplicated(TRADE_KEY + SCENARIO_KEY).any():
        raise ValueError("Expected distinct development entries within each scenario")
    # Restrict the trade archive to development identities before using exit data.
    identities = entries[TRADE_KEY].drop_duplicates()
    outcomes = identities.merge(trades, on=TRADE_KEY, validate="one_to_one", how="left")
    outcomes = outcomes.merge(calendar, on=CALENDAR_KEY, validate="many_to_one", how="left")
    exit_time = pd.to_datetime(outcomes["exit_time"], utc=True, format="mixed")
    boundary = pd.to_datetime(outcomes["validation_start_utc"], utc=True, format="mixed")
    if exit_time.isna().any() or boundary.isna().any():
        raise ValueError("Missing development outcome or calendar boundary")
    entry_time = pd.to_datetime(outcomes["entry_time"], utc=True, format="mixed")
    if not ((entry_time < boundary) & (entry_time <= exit_time)).all():
        raise ValueError("Outcome chronology conflicts with the development calendar")
    closed_keys = outcomes.loc[exit_time.lt(boundary), [*TRADE_KEY, "exit_time", "exit"]]
    closed = entries.merge(closed_keys, on=TRADE_KEY, validate="many_to_one")
    costs = {name: assumptions for name, assumptions, _ in _net_portfolio_cost_scenarios()}
    gross, net = [], []
    for row in closed.itertuples(index=False):
        if not all(isfinite(value) and value > 0 for value in (row.exit, row.quantity, row.net_risk_usd)):
            raise ValueError("Expected positive exit price, quantity and planned net risk")
        model = {**costs[row.broker_scenario], "spread_bps": row.spread_bps_scenario}
        entry_cost = _scenario_side_cost(row.asset, row.entry * row.quantity, model)
        if not isclose(entry_cost, row.entry_cost_usd, rel_tol=1e-8, abs_tol=1e-8):
            raise ValueError("Exported entry cost conflicts with the scenario model")
        exit_cost = _scenario_side_cost(row.asset, row.exit * row.quantity, model)
        gross_pnl = (row.exit - row.entry) * row.quantity
        gross.append(gross_pnl)
        net.append(gross_pnl - entry_cost - exit_cost)
    return closed.assign(gross_pnl_usd=gross, net_pnl_usd=net)


def summarize(replayed):
    rows = []
    for grouping in ([*CALENDAR_KEY, *SCENARIO_KEY], [*CALENDAR_KEY, *SCENARIO_KEY, "asset"]):
        for key, trades in replayed.groupby(grouping):
            baseline = trades["net_pnl_usd"].mean()
            for threshold in RR_FILTERS:
                selected = trades if threshold is None else trades.loc[trades["net_rr"].ge(threshold)]
                pnl = selected["net_pnl_usd"]
                losses = -pnl[pnl.lt(0)].sum()
                rows.append({
                    **dict(zip(grouping, key)),
                    "scope": "ASSET" if "asset" in grouping else "POOLED",
                    "evaluation_period": "DEVELOPMENT_ONLY",
                    "costs_verified": False,
                    "minimum_net_rr": threshold,
                    "baseline_trades": len(trades),
                    "selected_trades": len(selected),
                    "net_expectancy_usd": pnl.mean(),
                    "net_expectancy_delta_usd": pnl.mean() - baseline,
                    "mean_net_result_R": (pnl / selected["net_risk_usd"]).mean(),
                    "net_profit_factor": pnl[pnl.gt(0)].sum() / losses if losses > 0 else None,
                    "net_win_rate": pnl.gt(0).mean(),
                })
    return pd.DataFrame(rows)


def load_replay(backtest_zip):
    with ZipFile(backtest_zip) as archive:
        with archive.open("strategy_research_net_rr_by_trade.csv") as handle:
            diagnostics = pd.read_csv(handle, usecols=DIAGNOSTIC_COLUMNS)
        with archive.open("strategy_research_trades.csv") as handle:
            trades = pd.read_csv(handle, usecols=[*TRADE_KEY, "exit_time", "exit"])
        with archive.open("strategy_research_synchronized_calendar.csv") as handle:
            calendar = pd.read_csv(handle, usecols=[*CALENDAR_KEY, "common_start_utc", "validation_start_utc"])
    return replay(diagnostics, trades, calendar), calendar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    replayed, _ = load_replay(args.backtest_zip)
    summarize(replayed).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
