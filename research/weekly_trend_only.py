"""Isolate the weekly long-term trend filter on the fixed 6 ATR calendar rule."""

import argparse
from functools import partial
from pathlib import Path

from research.weekly_trend_pullback import audit_rules, weekly_calendar_control

weekly_control = partial(weekly_calendar_control, target_atr=6.0)


def weekly_trend_only(data, asset, timeframe, index):
    signal = weekly_control(data, asset, timeframe, index)
    if signal["action"] != "BUY CANDIDATE":
        return signal
    row = data.iloc[index]
    if min(row["Close"], row["EMA50"]) > row["EMA200"]:
        return signal
    return {"action": "NO TRADE"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    audit_rules(
        args.archive,
        {"weekly_control": weekly_control, "weekly_trend_only": weekly_trend_only},
        include_zero_cost=True,
    ).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
