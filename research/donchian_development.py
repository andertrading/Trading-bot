"""Compare fixed 20- and 55-session breakout entries with the same exits."""

import argparse
from functools import partial
from pathlib import Path

import strategies
from research.weekly_trend_pullback import DEVELOPMENT_START, audit_rules
from strategy_research import _candidate


def breakout(data, asset, timeframe, index, *, lookback):
    if timeframe != "1d" or index <= lookback or data.index[index] < DEVELOPMENT_START:
        return {"action": "NO TRADE"}

    row = data.iloc[index]
    prior_high = data["High"].iloc[index - lookback:index].max()
    previous_high = data["High"].iloc[index - lookback - 1:index - 1].max()
    if (
        0 < row["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
        and row["Close"] > prior_high
        and data["Close"].iloc[index - 1] <= previous_high
    ):
        return _candidate(
            data, asset, timeframe, index,
            [f"Primera ruptura al cierre de un máximo de {lookback} velas previas"],
            target_atr=6.0,
        )
    return {"action": "NO TRADE"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    audit_rules(
        args.archive,
        {f"donchian_{bars}": partial(breakout, lookback=bars) for bars in (20, 55)},
        include_zero_cost=True,
    ).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
