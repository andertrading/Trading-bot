"""Measure whole-share affordability on development month-opening quotes."""

import argparse
import json
from pathlib import Path

import pandas as pd

from trading_bot_4.etf_monthly import INITIAL_EUR, PERIODS, SYMBOLS, load_quotes


def stress_order_charge(notional):
    return max(1.25, 0.0005 * notional) + 0.92 + 0.001008 * notional


def affordable_notional(budget):
    # Solve the budget inequality for both branches of the commission minimum.
    return max(0.0, min(
        (budget - 0.92 - 1.25) / 1.001008,
        (budget - 0.92) / 1.001508,
    ))


def lot_summary(opens, budget):
    units = (affordable_notional(budget) // opens).astype(int)
    notionals = opens * units
    charges = notionals.map(stress_order_charge).where(units > 0, 0.0)
    cash_pct = 100 * (budget - notionals - charges) / budget
    next_notionals = notionals + opens
    if (cash_pct < -1e-8).any() or (
        next_notionals + next_notionals.map(stress_order_charge) <= budget
    ).any():
        raise ValueError("Whole-share sizing does not reconcile with the available budget")

    return {
        "monthly_openings": len(opens),
        "min_units": int(units.min()),
        "max_units": int(units.max()),
        "median_cash_pct": round(float(cash_pct.median()), 2),
        "max_cash_pct": round(float(cash_pct.max()), 2),
        "openings_over_10_pct_cash": int((cash_pct > 10).sum()),
        "opening_first": str(pd.Timestamp(opens.index[0]).date()),
        "opening_last": str(pd.Timestamp(opens.index[-1]).date()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_dir", type=Path)
    parser.add_argument("--include-iusq", action="store_true", help="Also size the IUSQ candidate")
    args = parser.parse_args()
    summaries = {}
    symbols = (*SYMBOLS, "IUSQ") if args.include_iusq else SYMBOLS
    for symbol in symbols:
        quotes = load_quotes(args.archive_dir / symbol, symbol)
        quotes = quotes.loc[quotes.index >= PERIODS[0][0]]
        monthly_opens = quotes.loc[~quotes.index.to_period("M").duplicated(), "reported_open"]
        # SPYI's vendor series is restated for the 25:1 split after development.
        historical_opens = monthly_opens * (25 if symbol == "SPYI" else 1)
        summaries[symbol] = lot_summary(historical_opens, INITIAL_EUR / len(SYMBOLS))
    print(json.dumps(summaries, indent=2))


if __name__ == "__main__":
    main()
