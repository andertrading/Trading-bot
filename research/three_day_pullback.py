"""Test a fixed three-session pullback in the existing US stock universe."""

import argparse
from functools import partial
from pathlib import Path

import strategies
from research.weekly_allocated_cost_screen import STOCKS
from research.weekly_trend_pullback import DEVELOPMENT_START, audit_rules
from strategy_research import _candidate


def three_day_pullback(data, asset, timeframe, index, *, first_in_streak=False, target_atr=None):
    if asset not in STOCKS or timeframe != "1d" or index < 3 or data.index[index] < DEVELOPMENT_START:
        return {"action": "NO TRADE"}

    if first_in_streak and (index < 4 or data["Close"].iloc[index - 3] < data["Close"].iloc[index - 4]):
        return {"action": "NO TRADE"}

    row = data.iloc[index]
    closes = data["Close"].iloc[index - 3:index + 1]
    if (
        0 < row["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
        and row["Close"] > row["EMA200"]
        and closes.diff().iloc[1:].lt(0).all()
    ):
        return _candidate(data, asset, timeframe, index, [
            "Tres cierres consecutivos a la baja por encima de EMA200",
        ], target_atr=target_atr)
    return {"action": "NO TRADE"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("summary_csv", type=Path)
    parser.add_argument("--compare-fewer-entries", action="store_true")
    args = parser.parse_args()
    rules = {"three_day_pullback": three_day_pullback}
    if args.compare_fewer_entries:
        rules["first_pullback_target_6_atr"] = partial(
            three_day_pullback, first_in_streak=True, target_atr=6.0,
        )
    audit_rules(args.archive, rules, include_zero_cost=True).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
