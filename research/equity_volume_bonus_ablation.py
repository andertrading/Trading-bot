"""Research-only paired volume-bonus ablation on verified Yahoo stock snapshots.

Uses immutable daily OHLCV snapshots produced by backtest run #93. Only the
walk-forward validation window is evaluated; the final holdout is excluded
before indicators are calculated. ON/OFF variants differ only by validated
volume-provenance metadata at the scoring boundary.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def load_stock_snapshot(root: Path, asset: str):
    directory = root / "historicos_backtest_v3"
    csv_path = directory / f"{asset}__1d.csv"
    metadata_path = directory / f"{asset}__1d.json"
    walkforward_path = root / "strategy_research_walkforward.csv"
    if not csv_path.is_file() or not metadata_path.is_file() or not walkforward_path.is_file():
        raise FileNotFoundError(f"Missing immutable snapshot or walk-forward boundaries for {asset}")

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if metadata.get("asset") != asset or metadata.get("timeframe") != "1d":
        raise ValueError(f"{asset}: snapshot identity mismatch")
    if metadata.get("provider") != "yahoo":
        raise ValueError(f"{asset}: expected Yahoo source snapshot")
    if metadata.get("price_adjustment_verified") is not True:
        raise ValueError(f"{asset}: price adjustment is not verified")
    if metadata.get("adjustment_policy") != "split_adjusted_ohlc_no_dividend_adjustment":
        raise ValueError(f"{asset}: unexpected stock price adjustment policy")
    if metadata.get("volume_quality") != "available":
        raise ValueError(f"{asset}: source volume is not marked available")
    if metadata.get("volume_column_present") is not True:
        raise ValueError(f"{asset}: source volume column is missing")
    if metadata.get("volume_invalid_count_before_normalization") != 0:
        raise ValueError(f"{asset}: source volume contains invalid rows")

    raw_bytes = csv_path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()
    if digest != metadata.get("sha256"):
        raise ValueError(f"{asset}: SHA-256 does not match immutable metadata")

    wf = pd.read_csv(walkforward_path)
    asset_wf = wf[(wf["asset"] == asset) & (wf["timeframe"] == "1d")]
    folds = asset_wf[
        asset_wf["period"].isin((
            "OUT_OF_SAMPLE_FOLD_1",
            "OUT_OF_SAMPLE_FOLD_2",
            "OUT_OF_SAMPLE_FOLD_3",
        ))
    ][["period", "fold_start_utc", "fold_end_utc"]].drop_duplicates()
    folds = folds.sort_values("fold_start_utc")
    holdout_starts = asset_wf.loc[
        asset_wf["period"] == "FINAL_HOLDOUT_LOCKED_NOT_EVALUATED", "fold_start_utc"
    ].dropna().unique()
    if len(folds) != 3 or len(holdout_starts) != 1:
        raise ValueError(f"{asset}: expected exactly three OOS folds and one locked holdout")
    fold_starts = [pd.Timestamp(value) for value in folds["fold_start_utc"]]
    fold_ends = [pd.Timestamp(value) for value in folds["fold_end_utc"]]
    if any(pd.isna(value) for value in fold_starts + fold_ends):
        raise ValueError(f"{asset}: OOS fold boundaries contain invalid timestamps")
    if any(fold_starts[i].tzinfo is None or fold_ends[i].tzinfo is None for i in range(3)):
        raise ValueError(f"{asset}: OOS fold boundaries must be timezone-aware")
    if any(fold_ends[i] != fold_starts[i + 1] for i in range(2)):
        raise ValueError(f"{asset}: OOS validation folds are not contiguous")
    validation_start = fold_starts[0]
    holdout_start = pd.Timestamp(holdout_starts[0])
    if fold_ends[-1] != holdout_start:
        raise ValueError(f"{asset}: final OOS fold does not end at locked holdout start")
    if validation_start.tzinfo is None or holdout_start.tzinfo is None:
        raise ValueError(f"{asset}: walk-forward boundaries must be timezone-aware")
    validation_start = validation_start.tz_convert("UTC")
    holdout_start = holdout_start.tz_convert("UTC")
    if validation_start >= holdout_start:
        raise ValueError(f"{asset}: invalid validation/holdout ordering")

    raw = pd.read_csv(csv_path)
    required = {"timestamp", "Open", "High", "Low", "Close", "Volume"}
    if not required.issubset(raw.columns):
        raise ValueError(f"{asset}: missing columns {sorted(required - set(raw.columns))}")
    if len(raw) != metadata.get("row_count"):
        raise ValueError(f"{asset}: row count does not match metadata")

    timestamps = pd.to_datetime(raw.pop("timestamp"), utc=True, errors="coerce")
    if timestamps.isna().any():
        raise ValueError(f"{asset}: invalid timestamps")
    if not timestamps.is_monotonic_increasing or timestamps.duplicated().any():
        raise ValueError(f"{asset}: timestamps are not strictly increasing")

    raw.index = pd.DatetimeIndex(timestamps, name="timestamp")
    for column in ("Open", "High", "Low", "Close", "Volume"):
        raw[column] = pd.to_numeric(raw[column], errors="coerce")
    values = raw[["Open", "High", "Low", "Close", "Volume"]].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError(f"{asset}: non-finite OHLCV value")
    if (raw[["Open", "High", "Low", "Close"]] <= 0).any().any():
        raise ValueError(f"{asset}: non-positive OHLC price")
    if (raw["Volume"] <= 0).any():
        raise ValueError(f"{asset}: stock snapshot must have positive volume on every row")
    invalid_ohlc = (
        (raw["High"] < raw["Low"])
        | (raw["High"] < raw["Open"])
        | (raw["High"] < raw["Close"])
        | (raw["Low"] > raw["Open"])
        | (raw["Low"] > raw["Close"])
    )
    if invalid_ohlc.any():
        raise ValueError(f"{asset}: incoherent OHLC candle")

    zero_count_full = int((raw["Volume"] == 0).sum())
    positive_count_full = int((raw["Volume"] > 0).sum())
    if zero_count_full != metadata.get("volume_zero_count_before_normalization"):
        raise ValueError(f"{asset}: full-history zero-volume count mismatch")
    if positive_count_full != metadata.get("volume_positive_count_before_normalization"):
        raise ValueError(f"{asset}: full-history positive-volume count mismatch")
    if zero_count_full + positive_count_full != len(raw):
        raise ValueError(f"{asset}: full-history volume provenance counts do not reconcile")

    full_row_count = len(raw)
    # Drop the locked final holdout before indicators are calculated. Keep the
    # development history for indicator warm-up, but score trades only in OOS.
    frame = raw.loc[raw.index < holdout_start].copy()
    if not (frame.index >= validation_start).any():
        raise ValueError(f"{asset}: no validation candles remain before locked holdout")
    zero_count = int((frame["Volume"] == 0).sum())
    positive_count = int((frame["Volume"] > 0).sum())
    frame.attrs.update({
        "volume_quality": "available",
        "volume_column_present": True,
        "volume_zero_count_before_normalization": zero_count,
        "volume_positive_count_before_normalization": positive_count,
        "volume_invalid_count_before_normalization": 0,
        "data_provider": metadata["provider"],
        "price_adjustment_policy": metadata["adjustment_policy"],
        "price_adjustment_verified": metadata["price_adjustment_verified"],
        "research_source_provider": "yahoo",
        "source_snapshot_sha256": digest,
    })
    return frame, metadata, digest, validation_start, holdout_start, full_row_count, len(folds)


def run_variant(data, asset: str, volume_bonus_enabled: bool,
                validation_start: pd.Timestamp, holdout_start: pd.Timestamp):
    import backtest_v3

    original_download = backtest_v3.download_history
    original_scorer = backtest_v3.evaluate_signal_at
    state_names = (
        "DOWNLOAD_ERRORS",
        "EXCLUDED_OHLC_CANDLES",
        "RR_REJECTIONS",
        "SIGNAL_DIAGNOSTICS",
    )
    original_state = {
        name: getattr(backtest_v3, name)
        for name in state_names
        if hasattr(backtest_v3, name)
    }
    for name, value in original_state.items():
        setattr(backtest_v3, name, {} if isinstance(value, dict) else [])

    def scorer(*args, **kwargs):
        positional = list(args)
        frame = kwargs.get("data")
        if frame is None and positional:
            frame = positional[0]
        if frame is None or not hasattr(frame, "attrs"):
            raise RuntimeError("Scorer did not receive a DataFrame with provenance attrs")
        index = kwargs.get("index")
        if index is None and len(positional) > 3:
            index = positional[3]
        if isinstance(index, bool) or not isinstance(index, int):
            raise RuntimeError(f"{asset}: scorer received invalid candle index")
        timestamp = frame.index[index]
        # Keep development candles solely for indicator warm-up. Evaluate and
        # count signals only inside OOS validation; never enter locked holdout.
        if timestamp < validation_start or timestamp >= holdout_start:
            return {"action": "NO TRADE"}

        attrs = frame.attrs
        original_attrs = dict(attrs)
        required = {
            "volume_quality": "available",
            "volume_column_present": True,
            "volume_invalid_count_before_normalization": 0,
        }
        if volume_bonus_enabled:
            for key, expected in required.items():
                if attrs.get(key) != expected:
                    raise RuntimeError(
                        f"{asset}: ON variant lost verified volume provenance ({key})"
                    )
            if type(attrs.get("volume_positive_count_before_normalization")) is not int:
                raise RuntimeError(f"{asset}: ON variant has invalid positive-volume count")
            if type(attrs.get("volume_zero_count_before_normalization")) is not int:
                raise RuntimeError(f"{asset}: ON variant has invalid zero-volume count")
            if (
                attrs["volume_positive_count_before_normalization"]
                + attrs["volume_zero_count_before_normalization"]
                != len(frame)
            ):
                raise RuntimeError(f"{asset}: ON variant volume counts do not reconcile")
            return original_scorer(*args, **kwargs)

        try:
            for key in (
                "volume_quality",
                "volume_column_present",
                "volume_invalid_count_before_normalization",
                "volume_positive_count_before_normalization",
                "volume_zero_count_before_normalization",
            ):
                attrs.pop(key, None)
            return original_scorer(*args, **kwargs)
        finally:
            attrs.clear()
            attrs.update(original_attrs)

    backtest_v3.download_history = (
        lambda _ticker, _interval, asset=None: data.copy()
    )
    backtest_v3.evaluate_signal_at = scorer
    try:
        trades, error = backtest_v3.run_backtest(asset, asset, "1d")
        if error:
            raise RuntimeError(f"{asset}: backtest failed: {error}")
        for trade in trades:
            # The shared backtest engine labels providers from the live
            # asset map, but this isolated runner supplies a Yahoo snapshot.
            # Override that label so every exported trade retains true source
            # provenance instead of inheriting the production provider map.
            trade["data_source"] = "yahoo_snapshot"
            trade["source_provider"] = "yahoo"
            trade["source_snapshot_sha256"] = data.attrs["source_snapshot_sha256"]
            trade["price_adjustment_policy"] = (
                "split_adjusted_ohlc_no_dividend_adjustment"
            )
            trade["price_adjustment_verified"] = True
            signal_time = pd.Timestamp(trade["signal_time"])
            exit_time = pd.Timestamp(trade["exit_time"])
            if signal_time < validation_start or signal_time >= holdout_start:
                raise RuntimeError(f"{asset}: trade signal escaped OOS validation")
            if exit_time >= holdout_start:
                raise RuntimeError(f"{asset}: trade exit entered locked holdout")
        metrics = backtest_v3.calculate_metrics(trades)
        diagnostics = list(backtest_v3.SIGNAL_DIAGNOSTICS)
        return {
            "trades": trades,
            "metrics": metrics,
            "signal_diagnostics_count": len(diagnostics),
        }
    finally:
        backtest_v3.download_history = original_download
        backtest_v3.evaluate_signal_at = original_scorer
        for name, value in original_state.items():
            setattr(backtest_v3, name, value)


def compact(result, row_count):
    metrics = result["metrics"]
    return {
        "trades": metrics.get("trades"),
        "total_R": metrics.get("total_R"),
        "profit_factor_R": metrics.get("profit_factor_R"),
        "win_rate_pct": metrics.get("win_rate_pct"),
        "max_drawdown_R": metrics.get("max_drawdown_R"),
        "network_requests": 0,
        "all_history_completed": True,
        "row_count": row_count,
        "signal_diagnostics_count": result["signal_diagnostics_count"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot-root", required=True, type=Path)
    parser.add_argument("--asset", required=True, choices=("AAPL", "MSFT", "NVDA", "TSLA", "TTWO"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    (
        data, metadata, digest, validation_start, holdout_start,
        full_row_count, validation_fold_count,
    ) = load_stock_snapshot(args.snapshot_root, args.asset)
    with_bonus = run_variant(data, args.asset, True, validation_start, holdout_start)
    without_bonus = run_variant(data, args.asset, False, validation_start, holdout_start)

    output = {
        "asset": args.asset,
        "interval": "1d",
        "source": "yahoo_split_adjusted_daily_snapshot",
        "research_only": True,
        "production_changes": False,
        "same_ohlcv_snapshot_for_both_variants": True,
        "evaluation_period": "VALIDATION_ONLY",
        "validation_fold_count": validation_fold_count,
        "validation_start_utc": validation_start.isoformat(),
        "locked_holdout_start_utc": holdout_start.isoformat(),
        "final_holdout_used": False,
        "volume_bonus_definition": "+10 score points when validated relative volume >= 1.2",
        "cost_adjusted_verified_performance": None,
        "capture_github_run_id": "48180062966",
        "source_snapshot_sha256": digest,
        "source_snapshot_row_count": full_row_count,
        "source_row_count": len(data),
        "source_first_timestamp": str(data.index[0]),
        "source_last_timestamp": str(data.index[-1]),
        "with_volume_bonus": compact(with_bonus, len(data)),
        "without_volume_bonus": compact(without_bonus, len(data)),
        "difference_with_minus_without": {
            "trades": (
                with_bonus["metrics"].get("trades", 0)
                - without_bonus["metrics"].get("trades", 0)
            ),
            "total_R": (
                with_bonus["metrics"].get("total_R", 0)
                - without_bonus["metrics"].get("total_R", 0)
            ),
        },
        "trade_rows_with_bonus": with_bonus["trades"],
        "trade_rows_without_bonus": without_bonus["trades"],
        "diagnostics": {
            "with_bonus_count": with_bonus["signal_diagnostics_count"],
            "without_bonus_count": without_bonus["signal_diagnostics_count"],
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "asset": args.asset,
        "interval": "1d",
        "validation_start_utc": output["validation_start_utc"],
        "locked_holdout_start_utc": output["locked_holdout_start_utc"],
        "with_bonus_trades": output["with_volume_bonus"]["trades"],
        "without_bonus_trades": output["without_volume_bonus"]["trades"],
        "with_bonus_R": output["with_volume_bonus"]["total_R"],
        "without_bonus_R": output["without_volume_bonus"]["total_R"],
        "network_requests": 0,
    }, indent=2))


if __name__ == "__main__":
    main()
