"""Screen existing unfiltered daily strategies on closed development trades."""

import argparse
from pathlib import Path

import pandas as pd

from research.development_net_rr_replay import SCENARIO_KEY, load_replay

ETORO_SCENARIOS = (
    "ETORO_REAL_STOCK_1USD_CRYPTO_1PCT",
    "ETORO_REAL_STOCK_2USD_CRYPTO_1PCT",
)
SPREADS = (0, 5, 10, 20)
MIN_TRADES = 100


def screen(replayed, calendar):
    daily = replayed.loc[
        replayed["timeframe"].eq("1d")
        & replayed["broker_scenario"].isin(ETORO_SCENARIOS)
        & replayed["spread_bps_scenario"].isin(SPREADS)
    ].copy()
    daily["entry_time"] = pd.to_datetime(daily["entry_time"], utc=True, format="mixed")
    expected = {(scenario, spread) for scenario in ETORO_SCENARIOS for spread in SPREADS}
    rows = []
    for dates in calendar.loc[calendar["timeframe"].eq("1d")].itertuples(index=False):
        trades = daily.loc[daily["strategy"].eq(dates.strategy)]
        groups = trades.groupby(SCENARIO_KEY)
        complete_grid = set(groups.groups) == expected
        start = pd.Timestamp(dates.common_start_utc)
        end = pd.Timestamp(dates.validation_start_utc)
        midpoint = start + (end - start) / 2
        for (scenario, spread), sample in groups:
            before_midpoint = sample["entry_time"].lt(midpoint)
            first = sample.loc[before_midpoint, "net_pnl_usd"]
            second = sample.loc[~before_midpoint, "net_pnl_usd"]
            by_asset = sample.groupby("asset")["net_pnl_usd"].agg(["sum", "size"])
            leave_one_out = (by_asset["sum"].sum() - by_asset["sum"]) / (
                len(sample) - by_asset["size"]
            )
            worst_leave_one_out = leave_one_out.min()
            rows.append({
                "strategy": dates.strategy,
                "evaluation_period": "DEVELOPMENT_ONLY",
                "costs_verified": False,
                "broker_scenario": scenario,
                "spread_bps_scenario": spread,
                "complete_scenario_grid": complete_grid,
                "trade_count": len(sample),
                "asset_count": len(by_asset),
                "first_half_trades": len(first),
                "second_half_trades": len(second),
                "net_mean_usd": sample["net_pnl_usd"].mean(),
                "first_half_net_mean_usd": first.mean(),
                "second_half_net_mean_usd": second.mean(),
                "worst_leave_one_asset_out_net_mean_usd": worst_leave_one_out,
                "passes_scenario_screen": bool(
                    complete_grid and len(sample) >= MIN_TRADES
                    and first.mean() > 0 and second.mean() > 0 and worst_leave_one_out > 0
                ),
            })
    if not rows:
        raise ValueError("No matching closed daily development trades")
    report = pd.DataFrame(rows)
    report["passes_all_scenarios"] = report.groupby("strategy")["passes_scenario_screen"].transform("all")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    replayed, calendar = load_replay(args.backtest_zip)
    screen(replayed, calendar).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
