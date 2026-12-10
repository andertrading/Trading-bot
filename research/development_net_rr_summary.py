"""Summarize hypothetical entry economics from development diagnostics only."""

import argparse
from pathlib import Path

import pandas as pd

GROUP_COLUMNS = ["strategy", "asset", "timeframe", "broker_scenario", "spread_bps_scenario"]
METRIC_COLUMNS = ["net_rr", "net_reward_positive", "binary_break_even_win_rate"]
INPUT_COLUMNS = [*GROUP_COLUMNS, "evaluation_period", "diagnostic_status", *METRIC_COLUMNS]


def summarize(diagnostics):
    development = diagnostics.loc[
        diagnostics["evaluation_period"].eq("DEVELOPMENT_ONLY")
    ].copy()
    if development.empty:
        raise ValueError("The diagnostic CSV contains no DEVELOPMENT_ONLY rows")

    valid = development["diagnostic_status"].eq("HYPOTHETICAL_ENTRY_TIME_DIAGNOSTIC")
    development["diagnostic_available"] = valid
    development["asset_outside_scenario"] = development["diagnostic_status"].eq(
        "ASSET_NOT_IN_SCENARIO"
    )
    development["positive_net_reward"] = valid & development["net_reward_positive"].eq("True")
    for metric in ("net_rr", "binary_break_even_win_rate"):
        development[metric] = pd.to_numeric(development[metric].where(valid), errors="raise")

    summary = development.groupby(GROUP_COLUMNS, dropna=False).agg(
        candidate_rows=("diagnostic_status", "size"),
        diagnostic_rows=("diagnostic_available", "sum"),
        asset_outside_scenario_rows=("asset_outside_scenario", "sum"),
        positive_net_reward_rows=("positive_net_reward", "sum"),
        median_net_rr=("net_rr", "median"),
        binary_break_even_rows=("binary_break_even_win_rate", "count"),
        median_binary_break_even_win_rate=("binary_break_even_win_rate", "median"),
    ).reset_index()
    summary.insert(0, "evaluation_period", "DEVELOPMENT_ONLY")
    summary.insert(1, "costs_verified", False)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("diagnostic_csv", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    diagnostics = pd.read_csv(
        args.diagnostic_csv,
        usecols=INPUT_COLUMNS,
        dtype={"net_reward_positive": "string", "net_rr": "string",
               "binary_break_even_win_rate": "string"},
    )
    summarize(diagnostics).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
