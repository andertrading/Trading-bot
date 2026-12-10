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


def weekly_trend_pullback(data, asset, timeframe, index):
    if timeframe != "1d" or index < 5 or data.index[index] < DEVELOPMENT_START:
        return {"action": "NO TRADE"}
    # A week is eligible at its first observed completed daily session.
    # This decision uses only the preceding bar and the current timestamp.
    if data.index[index].isocalendar()[:2] == data.index[index - 1].isocalendar()[:2]:
        return {"action": "NO TRADE"}

    row = data.iloc[index]
    close = row["Close"]
    if not (
        close > row["EMA200"]
        and row["EMA50"] > row["EMA200"]
        and data.iloc[index - 1]["Close"] < close <= data.iloc[index - 5]["Close"]
        and 0 < row["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
    ):
        return {"action": "NO TRADE"}

    return _candidate(data, asset, timeframe, index, [
        "Primer cierre diario de la semana UTC",
        "Tendencia EMA50 sobre EMA200 y cierre sobre EMA200",
        "Retroceso de cinco sesiones con rebote diario",
    ])


def replay_development(archive):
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
            signal_evaluator=weekly_trend_pullback,
        )
        if error:
            raise ValueError(f"{asset}: {error}")
        for trade in rows:
            entry = pd.Timestamp(trade["entry_time"])
            close = pd.Timestamp(trade["exit_time"])
            if DEVELOPMENT_START <= entry <= close < DEVELOPMENT_END:
                trades.append(trade)
    return trades


def audit(backtest_zip):
    with backtest_zip.open("rb") as handle:
        digest = file_digest(handle, "sha256").hexdigest()
    if digest != ARCHIVE_SHA256:
        raise ValueError("Expected the immutable backtest #107 artifact")
    with ZipFile(backtest_zip) as archive:
        trades = replay_development(archive)

    costs = {name: assumptions for name, assumptions, _ in _net_portfolio_cost_scenarios()}
    rows = []
    for scenario in ETORO_SCENARIOS:
        for spread in SPREADS:
            result = bt.simulate_portfolio(
                trades, capital_usd=1_000.0, max_risk_per_trade_pct=0.01,
                max_portfolio_risk_pct=0.03,
                execution_costs={**costs[scenario], "spread_bps": spread},
                reserve_net_stop_risk=True,
            )
            rows.append({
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
    args = parser.parse_args()
    audit(args.backtest_zip).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
