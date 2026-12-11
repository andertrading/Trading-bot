"""Evaluate a fixed pre-entry cost screen on the weekly 6 ATR calendar rule."""

import argparse
from functools import partial
from pathlib import Path

from portfolio_backtest import estimate_candidate_net_rr
from research.development_daily_strategy_screen import ETORO_SCENARIOS
from research.weekly_trend_pullback import audit_rules, weekly_calendar_control
from strategy_research import _net_portfolio_cost_scenarios

MINIMUM_NET_RR = 1.5
REFERENCE_CAPITAL_USD = 1_000.0
STRESS_SPREAD_BPS = 20
weekly_candidate = partial(weekly_calendar_control, target_atr=6.0)


def screened_weekly_candidate(data, asset, timeframe, index, *, costs):
    signal = weekly_candidate(data, asset, timeframe, index)
    if signal["action"] != "BUY CANDIDATE":
        return signal

    estimate = estimate_candidate_net_rr(
        asset, signal["entry_reference"], signal["stop"], signal["target"],
        signal["score"], costs, capital_usd=REFERENCE_CAPITAL_USD,
    )
    if estimate["net_rr"] < MINIMUM_NET_RR:
        return {"action": "NO TRADE"}
    return signal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    models = {name: assumptions for name, assumptions, _ in _net_portfolio_cost_scenarios()}
    costs = {**models[ETORO_SCENARIOS[1]], "spread_bps": STRESS_SPREAD_BPS}
    audit_rules(
        args.backtest_zip,
        {
            "weekly_unfiltered": weekly_candidate,
            "weekly_fixed_net_rr_screen": partial(screened_weekly_candidate, costs=costs),
        },
        include_zero_cost=True,
    ).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
