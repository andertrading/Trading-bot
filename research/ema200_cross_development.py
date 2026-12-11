"""Evaluate a fixed daily EMA200 crossover against development entry gates."""

import argparse
from pathlib import Path

import strategies
from research.weekly_trend_pullback import DEVELOPMENT_START, audit_rules
from strategy_research import _candidate

MIN_CLOSED_TRADES = 30
GATE_SPREAD_BPS = 20


def ema200_cross(data, asset, timeframe, index):
    if timeframe != "1d" or index < 1 or data.index[index] < DEVELOPMENT_START:
        return {"action": "NO TRADE"}

    row = data.iloc[index]
    prior = data.iloc[index - 1]
    if (
        0 < row["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
        and prior["Close"] <= prior["EMA200"]
        and row["Close"] > row["EMA200"]
    ):
        return _candidate(data, asset, timeframe, index, [
            "Primer cierre por encima de EMA200 tras estar en ella o por debajo",
        ], target_atr=6.0)
    return {"action": "NO TRADE"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    report = audit_rules(args.archive, {"ema200_cross": ema200_cross}, include_zero_cost=True)
    report.to_csv(args.summary_csv, index=False)
    stress = report[report["spread_bps_scenario"].eq(GATE_SPREAD_BPS)]
    sufficient = stress["trades_accepted"].ge(MIN_CLOSED_TRADES).all()
    profitable = stress["net_pnl_usd"].gt(0).all()
    print("FULL_DEVELOPMENT_PASS" if sufficient and profitable else "STOP_AFTER_FULL_DEVELOPMENT")


if __name__ == "__main__":
    main()
