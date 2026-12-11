"""Evaluate one fixed weekly decision rule on the archived development period."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

import backtest_v3 as bt
import strategies
from research.development_daily_strategy_screen import ETORO_SCENARIOS, SPREADS
from strategy_research import _candidate, _net_portfolio_cost_scenarios

ARCHIVE_SHA256 = "43741c7cddc52fe75c03bb15a86b8860da5e28e473bc58bc2263f0339416a566"
DEVELOPMENT_START = pd.Timestamp("2020-08-11T00:00:00Z")
DEVELOPMENT_END = pd.Timestamp("2023-10-10T00:00:00Z")
ASSETS = ("AAPL", "BTC", "ETH", "MSFT", "NVDA", "SOL", "TSLA", "TTWO", "XLM", "XRP")


def _weekly_decision(data, timeframe, index):
    if timeframe != "1d" or index < 5 or data.index[index] < DEVELOPMENT_START:
        return False
    # Compare only current and preceding timestamps. Waiting for the last
    # observed bar of a week would require knowing whether another is coming.
    return (
        data.index[index].isocalendar()[:2] != data.index[index - 1].isocalendar()[:2]
        and 0 < data.iloc[index]["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
    )


def weekly_calendar_control(data, asset, timeframe, index, *, target_atr=None):
    if not _weekly_decision(data, timeframe, index):
        return {"action": "NO TRADE"}
    return _candidate(data, asset, timeframe, index, [
        "Control de calendario: primer cierre diario de la semana UTC",
    ], target_atr=target_atr)


def weekly_trend_pullback(data, asset, timeframe, index):
    if not _weekly_decision(data, timeframe, index):
        return {"action": "NO TRADE"}

    row = data.iloc[index]
    close = row["Close"]
    if not (
        close > row["EMA200"]
        and row["EMA50"] > row["EMA200"]
        and data.iloc[index - 1]["Close"] < close <= data.iloc[index - 5]["Close"]
    ):
        return {"action": "NO TRADE"}

    return _candidate(data, asset, timeframe, index, [
        "Primer cierre diario de la semana UTC",
        "Tendencia EMA50 sobre EMA200 y cierre sobre EMA200",
        "Retroceso de cinco sesiones con rebote diario",
    ])


def replay_development(archive, evaluator=weekly_trend_pullback):
    manifest = json.loads(archive.read("historicos_backtest_v3/manifest.json"))
    metadata = {row["asset"]: row for row in manifest if row["timeframe"] == "1d"}
    trades = []
    for asset in ASSETS:
        details = metadata[asset]
        with archive.open(f"historicos_backtest_v3/{asset}__1d.csv") as handle:
            history = pd.read_csv(handle, index_col="timestamp")
        history.index = pd.to_datetime(history.index, utc=True, format="mixed")
        # No validation/holdout candle can initialize indicators or close a trade.
        history = history.loc[history.index < DEVELOPMENT_END].copy()
        history.attrs.update({
            "data_provider": details["provider"],
            "price_adjustment_policy": details["adjustment_policy"],
            "price_adjustment_verified": details["price_adjustment_verified"],
        })
        rows, error = bt.run_backtest(
            asset, details["ticker"], "1d", history=history,
            signal_evaluator=evaluator,
        )
        if error:
            raise ValueError(f"{asset}: {error}")
        for trade in rows:
            entry = pd.Timestamp(trade["entry_time"])
            close = pd.Timestamp(trade["exit_time"])
            if DEVELOPMENT_START <= entry <= close < DEVELOPMENT_END:
                trades.append(trade)
    return trades


def audit(backtest_zip, *, include_calendar_control=False):
    evaluators = {"weekly_trend_pullback": weekly_trend_pullback}
    if include_calendar_control:
        evaluators["weekly_calendar_control"] = weekly_calendar_control
    return audit_rules(backtest_zip, evaluators)


def audit_rules(backtest_zip, evaluators, *, include_zero_cost=False):
    with backtest_zip.open("rb") as handle:
        digest = file_digest(handle, "sha256").hexdigest()
    if digest != ARCHIVE_SHA256:
        raise ValueError("Expected the immutable backtest #107 artifact")
    costs = {name: assumptions for name, assumptions, _ in _net_portfolio_cost_scenarios()}
    scenarios = [(name, costs[name], spread) for name in ETORO_SCENARIOS for spread in SPREADS]
    if include_zero_cost:
        zero_cost = {**costs[ETORO_SCENARIOS[0]], "stock_fee_per_side_usd": 0.0, "crypto_rate_per_side": 0.0}
        scenarios.insert(0, ("ZERO_COST_REFERENCE", zero_cost, 0))

    rows = []
    with ZipFile(backtest_zip) as archive:
        for strategy, evaluator in evaluators.items():
            trades = replay_development(archive, evaluator)
            for scenario, model, spread in scenarios:
                result = bt.simulate_portfolio(
                    trades, capital_usd=1_000.0, max_risk_per_trade_pct=0.01,
                    max_portfolio_risk_pct=0.03,
                    execution_costs={**model, "spread_bps": spread},
                    reserve_net_stop_risk=True,
                )
                rows.append({
                    "strategy": strategy,
                    "evaluation_period": "DEVELOPMENT_ONLY",
                    "costs_verified": False,
                    "broker_scenario": scenario,
                    **result["summary"],
                })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("summary_csv", type=Path)
    parser.add_argument("--calendar-control", action="store_true", help="Add the fixed weekly calendar control")
    args = parser.parse_args()
    audit(args.backtest_zip, include_calendar_control=args.calendar_control).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
