"""Screen one fixed US equity overnight gap recovery in development."""

import argparse
from pathlib import Path

import strategies
from research.weekly_allocated_cost_screen import STOCKS
from research.weekly_trend_pullback import DEVELOPMENT_START, audit_rules
from strategy_research import _candidate


def gap_recovery(data, asset, timeframe, index):
    if asset not in STOCKS or timeframe != "1d" or index < 1 or data.index[index] < DEVELOPMENT_START:
        return {"action": "NO TRADE"}

    prior = data.iloc[index - 1]
    row = data.iloc[index]
    if (
        0 < row["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
        and prior["ATR"] > 0
        and row["Open"] <= prior["Close"] - 0.5 * prior["ATR"]
        and row["Close"] > prior["Close"]
    ):
        return _candidate(data, asset, timeframe, index, [
            "Apertura al menos medio ATR por debajo del cierre previo y recuperación al cierre",
        ], target_atr=6.0)
    return {"action": "NO TRADE"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    report = audit_rules(args.archive, {"gap_recovery": gap_recovery}, include_zero_cost=True)
    report.to_csv(args.summary_csv, index=False)
    stress = report[report["spread_bps_scenario"].eq(20)]
    passed = stress["trades_accepted"].ge(30).all() and stress["net_pnl_usd"].gt(0).all()
    print("DEVELOPMENT_SCREEN_PASS" if passed else "STOP_AFTER_DEVELOPMENT_SCREEN")


if __name__ == "__main__":
    main()
