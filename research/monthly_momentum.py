"""Compare a fixed monthly momentum rule with a monthly calendar control."""

import argparse
from pathlib import Path

import strategies
from research.weekly_trend_pullback import DEVELOPMENT_START, audit_rules
from strategy_research import _candidate

LOOKBACK_BARS = 126


def monthly_decision(data, timeframe, index):
    if timeframe != "1d" or index < LOOKBACK_BARS or data.index[index] < DEVELOPMENT_START:
        return False

    timestamp, prior = data.index[index], data.index[index - 1]
    return (
        (timestamp.year, timestamp.month) != (prior.year, prior.month)
        and 0 < data.iloc[index]["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
    )


def monthly_momentum(data, asset, timeframe, index):
    if monthly_decision(data, timeframe, index):
        row = data.iloc[index]
        if row["Close"] > max(row["EMA200"], data.iloc[index - LOOKBACK_BARS]["Close"]):
            return _candidate(data, asset, timeframe, index, [
                "Primer cierre diario del mes UTC",
                "Cierre por encima de EMA200 y del cierre de hace 126 velas",
            ])
    return {"action": "NO TRADE"}


def monthly_calendar_control(data, asset, timeframe, index):
    if monthly_decision(data, timeframe, index):
        return _candidate(data, asset, timeframe, index, [
            "Control de calendario: primer cierre diario del mes UTC",
        ])
    return {"action": "NO TRADE"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    audit_rules(
        args.backtest_zip,
        {"monthly_momentum": monthly_momentum, "monthly_calendar_control": monthly_calendar_control},
    ).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
