"""Audit the fixed daily baseline RR 1.5 hypothesis in development."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from research.coinbase_joint_block_bootstrap import _sample_week_indices
from research.development_net_rr_replay import SCENARIO_KEY, load_replay
from research.oos_trade_overlap_audit import _pairs

THRESHOLD = 1.5
BLOCK_WEEKS = (4, 8)
SEED = 20261210
REPLICATES = 10_000


def _week_start(timestamps):
    return timestamps.dt.normalize() - pd.to_timedelta(timestamps.dt.weekday, unit="D")


def paired_bootstrap(weekly, length, *, replicates=REPLICATES, seed=SEED):
    """Use the same calendar draws for unfiltered and filtered trades."""
    rng = np.random.default_rng(seed)
    pnl_and_count = weekly[["all_pnl", "all_n", "filtered_pnl", "filtered_n"]].to_numpy()
    values = []
    for _ in range(replicates):
        indices = _sample_week_indices(len(weekly), length, rng)
        all_pnl, all_n, filtered_pnl, filtered_n = pnl_and_count[indices].sum(axis=0)
        if all_n and filtered_n:
            mean = filtered_pnl / filtered_n
            values.append((mean, mean - all_pnl / all_n))
    bounds = np.quantile(values, [0.025, 0.975], axis=0).T.tolist() if values else [None, None]
    return dict(block_weeks=length, valid_draws=len(values), replicates=replicates,
                filtered_mean_usd_interval=bounds[0], paired_delta_usd_interval=bounds[1])


def audit(replayed, calendar):
    baseline = replayed.loc[
        replayed["strategy"].eq("baseline") & replayed["timeframe"].eq("1d")
        & replayed["broker_scenario"].str.startswith("ETORO_REAL_STOCK_")
    ].copy()
    baseline["_entry"] = pd.to_datetime(baseline["entry_time"], utc=True, format="mixed")
    baseline["_exit"] = pd.to_datetime(baseline["exit_time"], utc=True, format="mixed")
    baseline["week"] = _week_start(baseline["_entry"])
    dates = calendar.loc[calendar["strategy"].eq("baseline") & calendar["timeframe"].eq("1d")]
    start = pd.Timestamp(dates["common_start_utc"].item())
    end = pd.Timestamp(dates["validation_start_utc"].item())
    midpoint = start + (end - start) / 2
    week_start = _week_start(pd.Series([start, end - pd.Timedelta(nanoseconds=1)]))
    weeks = pd.date_range(*week_start, freq="W-MON")
    results = []
    for (scenario, spread), trades in baseline.groupby(SCENARIO_KEY):
        selected = trades.loc[trades["net_rr"].ge(THRESHOLD)]
        weekly = trades.groupby("week")["net_pnl_usd"].agg(all_pnl="sum", all_n="size")
        filtered = selected.groupby("week")["net_pnl_usd"].agg(filtered_pnl="sum", filtered_n="size")
        weekly = weekly.join(filtered, how="outer").reindex(weeks, fill_value=0).fillna(0)
        halves = []
        for name, before_midpoint in (("first", True), ("second", False)):
            population = trades.loc[trades["_entry"].lt(midpoint).eq(before_midpoint)]
            subset = population.loc[population["net_rr"].ge(THRESHOLD)]
            halves.append(dict(half=name, baseline_n=len(population), filtered_n=len(subset),
                               baseline_mean_usd=population["net_pnl_usd"].mean() if len(population) else None,
                               filtered_mean_usd=subset["net_pnl_usd"].mean() if len(subset) else None))
        results.append(dict(
            scenario=scenario, spread_bps=int(spread), selected_n=len(selected),
            active_entry_weeks=int(weekly["filtered_n"].gt(0).sum()),
            overlap=_pairs(selected.to_dict("records"), lambda _a, _b: True),
            halves=halves, bootstrap=[paired_bootstrap(weekly, length) for length in BLOCK_WEEKS],
        ))
    return dict(evaluation_period="DEVELOPMENT_ONLY", costs_verified=False, minimum_net_rr=THRESHOLD,
                midpoint_utc=midpoint.isoformat(), calendar_weeks=len(weeks), seed=SEED, scenarios=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backtest_zip", type=Path)
    parser.add_argument("output_json", type=Path)
    args = parser.parse_args()
    replayed, calendar = load_replay(args.backtest_zip)
    args.output_json.write_text(json.dumps(audit(replayed, calendar), indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
