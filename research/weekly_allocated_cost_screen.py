"""Compare allocated-order friction and a smaller universe in development."""

import argparse
from functools import partial
from hashlib import file_digest
from pathlib import Path
from statistics import median
from zipfile import ZipFile

import pandas as pd

from portfolio_backtest import _scenario_side_cost, simulate_portfolio
from research.development_daily_strategy_screen import ETORO_SCENARIOS, SPREADS
from research.weekly_trend_pullback import ARCHIVE_SHA256, replay_development, weekly_calendar_control
from strategy_research import _net_portfolio_cost_scenarios

STOCKS = {"AAPL", "MSFT", "NVDA", "TSLA", "TTWO"}
COST_LIMIT = 0.25


def breakeven_pct(trade, costs):
    notional = trade["notional_usd"]
    asset = trade["asset"]
    opening_cost = _scenario_side_cost(asset, notional, costs)
    extra_cost_per_notional = _scenario_side_cost(asset, 2 * notional, costs) - opening_cost
    return 100 * 2 * opening_cost / (notional - extra_cost_per_notional)


def audit(snapshot, *, minimum_order_usd=10.0):
    with snapshot.open("rb") as handle:
        if file_digest(handle, "sha256").hexdigest() != ARCHIVE_SHA256:
            raise ValueError("Expected the immutable backtest #107 artifact")
    with ZipFile(snapshot) as archive:
        trades = replay_development(archive, partial(weekly_calendar_control, target_atr=6.0))

    cohorts = {"all": trades, "five_stocks": [t for t in trades if t["asset"] in STOCKS]}
    models = {name: assumptions for name, assumptions, _ in _net_portfolio_cost_scenarios()}
    rows = []
    for cohort, candidates in cohorts.items():
        for scenario in ETORO_SCENARIOS:
            for spread in SPREADS:
                costs = {**models[scenario], "spread_bps": spread, "minimum_order_usd": minimum_order_usd}
                for screened in (False, True):
                    model = {**costs, "max_flat_cost_fraction_of_stop_risk": COST_LIMIT} if screened else costs
                    portfolio = simulate_portfolio(
                        candidates, capital_usd=1000.0, max_risk_per_trade_pct=0.01,
                        max_portfolio_risk_pct=0.03, execution_costs=model,
                        reserve_net_stop_risk=True,
                    )
                    filled = portfolio["trades"]
                    rows.append({
                        "universe": cohort,
                        "screened": screened,
                        "broker_scenario": scenario,
                        "evaluation_period": "DEVELOPMENT_ONLY",
                        **portfolio["summary"],
                        "cost_screen_rejections": sum(
                            row["reason"] == "flat_cost_exceeds_stop_risk_fraction"
                            for row in portfolio["rejections"]
                        ),
                        "median_entry_usd": median(t["notional_usd"] for t in filled) if filled else None,
                        "median_breakeven_pct": median(breakeven_pct(t, costs) for t in filled) if filled else None,
                    })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("summary_csv", type=Path)
    parser.add_argument("--minimum-order-usd", type=float, default=10.0)
    args = parser.parse_args()
    audit(args.archive, minimum_order_usd=args.minimum_order_usd).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
