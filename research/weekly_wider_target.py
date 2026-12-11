"""Compare the fixed weekly calendar rule at targets of 3 ATR and 6 ATR."""

import argparse
from functools import partial
from pathlib import Path

from research.weekly_trend_pullback import audit_rules, weekly_calendar_control


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    audit_rules(
        args.backtest_zip,
        {
            "weekly_calendar_target_3_atr": weekly_calendar_control,
            "weekly_calendar_target_6_atr": partial(weekly_calendar_control, target_atr=6.0),
        },
        include_zero_cost=True,
    ).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
