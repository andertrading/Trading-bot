"""Replay daily strategies as separate hypothetical development portfolios."""

import argparse
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from portfolio_backtest import _scenario_side_cost, simulate_portfolio
from research.development_daily_strategy_screen import ETORO_SCENARIOS, SPREADS
from research.development_net_rr_replay import TRADE_KEY, load_replay
from strategy_research import _net_portfolio_cost_scenarios

STRATEGY = "daily_swing_volume_confirmed_breakout"
CAPITAL_USD = 1_000.0


def net_stop_exposure(trades, model):
    """Measure stop exposure with round-trip costs after gross-risk allocation."""
    entries = defaultdict(float)
    exits = defaultdict(float)
    largest = 0.0
    for trade in trades:
        quantity = trade["quantity"]
        stop_cost = _scenario_side_cost(trade["asset"], trade["stop"] * quantity, model)
        exposure = ((trade["entry"] - trade["stop"]) * quantity
                    + trade["entry_cost_usd"] + stop_cost)
        largest = max(largest, exposure)
        entries[pd.Timestamp(trade["entry_time"])] += exposure
        exits[pd.Timestamp(trade["exit_time"])] += exposure
    current = peak = 0.0
    for timestamp in sorted(entries.keys() | exits.keys()):
        current += entries.get(timestamp, 0)
        peak = max(peak, current)
        current -= exits.get(timestamp, 0)
    return {
        "largest_net_stop_usd_diagnostic": round(largest, 8),
        "peak_net_stop_exposure_usd_diagnostic": round(peak, 8),
    }


def net_target_diagnostics(trades, model):
    """Measure target feasibility at allocated sizes without reallocating."""
    positive = 0
    non_positive = 0
    positive_net_pnl = 0.0
    for trade in trades:
        target = trade["target"]
        quantity = trade["quantity"]
        target_cost = _scenario_side_cost(trade["asset"], target * quantity, model)
        payoff = (target - trade["entry"]) * quantity - trade["entry_cost_usd"] - target_cost
        if payoff > 0:
            positive += 1
            positive_net_pnl += trade["realized_pnl_usd"]
        else:
            non_positive += 1
    return {
        "positive_net_target_trades": positive,
        "non_positive_net_target_trades": non_positive,
        "positive_net_target_subset_pnl_usd_no_reallocation": round(positive_net_pnl, 8),
    }


def audit(backtest_zip, *, all_daily=False, leave_one_asset_out=False):
    replayed, _ = load_replay(backtest_zip)
    daily = replayed.loc[replayed["timeframe"].eq("1d")]
    if not all_daily:
        daily = daily.loc[daily["strategy"].eq(STRATEGY)]
    closed = daily[TRADE_KEY].drop_duplicates()
    if closed.empty:
        raise ValueError("No matching closed daily development trades")
    with ZipFile(backtest_zip) as archive, archive.open("strategy_research_trades.csv") as handle:
        trades = pd.read_csv(handle, usecols=[
            *TRADE_KEY, "exit_time", "exit", "score", "result_R", "exit_reason",
        ])
    cohort = closed.merge(trades, on=TRADE_KEY, validate="one_to_one", how="left")
    if cohort[["exit", "exit_time", "result_R"]].isna().any().any():
        raise ValueError("Development cohort does not reconcile to the trade archive")
    scenarios = {name: assumptions for name, assumptions, _ in _net_portfolio_cost_scenarios()}
    rows = []
    for strategy, strategy_trades in cohort.groupby("strategy"):
        cohorts = [(None, strategy_trades)]
        if leave_one_asset_out:
            cohorts.extend([
                (asset, strategy_trades.loc[strategy_trades["asset"].ne(asset)])
                for asset in sorted(strategy_trades["asset"].unique())
            ])
        for omitted_asset, subset in cohorts:
            records = subset.to_dict("records")
            risk_modes = (True,) if leave_one_asset_out else (False, True)
            for scenario in ETORO_SCENARIOS:
                for spread in SPREADS:
                    model = {**scenarios[scenario], "spread_bps": spread}
                    for reserve_net_stop_risk in risk_modes:
                        portfolio = simulate_portfolio(
                            records, capital_usd=CAPITAL_USD,
                            max_risk_per_trade_pct=0.01, max_portfolio_risk_pct=0.03,
                            execution_costs=model, reserve_net_stop_risk=reserve_net_stop_risk,
                        )
                        rows.append({
                            "strategy": strategy,
                            **({"omitted_asset": omitted_asset} if leave_one_asset_out else {}),
                            "evaluation_period": "DEVELOPMENT_ONLY",
                            "costs_verified": False,
                            "broker_scenario": scenario,
                            **portfolio["summary"],
                            **net_stop_exposure(portfolio["trades"], model),
                            **net_target_diagnostics(portfolio["trades"], model),
                        })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("summary_csv", type=Path)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--all-daily", action="store_true", help="Compare every archived daily strategy")
    scope.add_argument(
        "--leave-one-asset-out", action="store_true",
        help="Replay volume breakout with net stop risk, omitting each asset in turn",
    )
    args = parser.parse_args()
    audit(
        args.backtest_zip, all_daily=args.all_daily,
        leave_one_asset_out=args.leave_one_asset_out,
    ).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
