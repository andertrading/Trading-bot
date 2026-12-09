"""Research-only Coinbase volume-bonus ablation on identical source snapshots.

Compares the production strategy scorer with its volume bonus disabled by
removing only the validated volume-provenance metadata at the scoring boundary.
No price/volume rows are changed; no provider/network access is performed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Executing this file by path puts research/ rather than the repository root
# on sys.path; add the root explicitly so the research package is importable.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from research.run_segmented_crypto_backtest import (
    load_coinbase_snapshot,
    run_segmented_backtest,
)


def run_variant(data, asset, interval, volume_bonus_enabled):
    import backtest_v3

    original = backtest_v3.evaluate_signal_at

    def scorer(*args, **kwargs):
        if volume_bonus_enabled:
            return original(*args, **kwargs)

        # The backtest evaluates many historical bars against the same
        # indicator DataFrame. Do not copy that full DataFrame per bar:
        # temporarily remove only the provenance keys that authorize the
        # +10 bonus, call the original scorer, then restore attrs exactly.
        positional = list(args)
        frame = kwargs.get("data")
        if frame is None and positional:
            frame = positional[0]
        if frame is None or not hasattr(frame, "attrs"):
            return original(*args, **kwargs)

        attrs = frame.attrs
        original_attrs = dict(attrs)
        try:
            for key in (
                "volume_quality",
                "volume_column_present",
                "volume_invalid_count_before_normalization",
                "volume_positive_count_before_normalization",
                "volume_zero_count_before_normalization",
            ):
                attrs.pop(key, None)
            return original(*args, **kwargs)
        finally:
            attrs.clear()
            attrs.update(original_attrs)

    backtest_v3.evaluate_signal_at = scorer
    try:
        return run_segmented_backtest(
            data.copy(), asset, f"{asset}-USD", interval,
            backtest_module=backtest_v3,
        )
    finally:
        backtest_v3.evaluate_signal_at = original


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--asset", required=True)
    parser.add_argument("--interval", required=True, choices=("15m", "1d"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    data, manifest = load_coinbase_snapshot(
        args.csv, args.manifest, args.asset, args.interval
    )
    with_bonus = run_variant(data, args.asset, args.interval, True)
    without_bonus = run_variant(data, args.asset, args.interval, False)

    def compact(result):
        metrics = result["metrics"]
        return {
            "trades": metrics.get("trades"),
            "total_R": metrics.get("total_R"),
            "profit_factor_R": metrics.get("profit_factor_R"),
            "win_rate_pct": metrics.get("win_rate_pct"),
            "max_drawdown_R": metrics.get("max_drawdown_R"),
            "segments": result["segments"],
            "network_requests": result["network_requests"],
            "all_segments_completed": result["all_segments_completed"],
        }

    output = {
        "asset": args.asset,
        "interval": args.interval,
        "source": "coinbase_exchange_only",
        "research_only": True,
        "production_changes": False,
        "same_ohlcv_snapshot_for_both_variants": True,
        "volume_bonus_definition": "+10 score points when validated relative volume >= 1.2",
        "cost_adjusted_verified_performance": None,
        "capture_github_run_id": manifest.get("github_run_id"),
        "with_volume_bonus": compact(with_bonus),
        "without_volume_bonus": compact(without_bonus),
        "difference_with_minus_without": {
            "trades": (with_bonus["metrics"].get("trades", 0)
                       - without_bonus["metrics"].get("trades", 0)),
            "total_R": (with_bonus["metrics"].get("total_R", 0)
                        - without_bonus["metrics"].get("total_R", 0)),
        },
        "trade_rows_with_bonus": with_bonus["trades"],
        "trade_rows_without_bonus": without_bonus["trades"],
        "diagnostics": {
            "with_bonus": with_bonus["signal_diagnostics"],
            "without_bonus": without_bonus["signal_diagnostics"],
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "asset": args.asset,
        "interval": args.interval,
        "with_bonus_trades": output["with_volume_bonus"]["trades"],
        "without_bonus_trades": output["without_volume_bonus"]["trades"],
        "with_bonus_R": output["with_volume_bonus"]["total_R"],
        "without_bonus_R": output["without_volume_bonus"]["total_R"],
        "network_requests": 0,
    }, indent=2))


if __name__ == "__main__":
    main()
