"""Re-run the fixed low-turnover rules and controls with a zero-cost reference."""

import argparse
from pathlib import Path

from research.monthly_momentum import monthly_calendar_control, monthly_momentum
from research.weekly_trend_pullback import audit_rules, weekly_calendar_control, weekly_trend_pullback


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    audit_rules(
        args.backtest_zip,
        {
            "weekly_trend_pullback": weekly_trend_pullback,
            "weekly_calendar_control": weekly_calendar_control,
            "monthly_momentum": monthly_momentum,
            "monthly_calendar_control": monthly_calendar_control,
        },
        include_zero_cost=True,
    ).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
