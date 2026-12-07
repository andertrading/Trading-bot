#!/usr/bin/env python3
"""Offline census of strategy candidates in immutable five-year stock artifacts.

This is NOT a backtest: it never looks forward, creates trades, computes exits,
or calculates P&L/win rates. It only counts where the current strategy evaluator
would label a completed historical bar as BUY CANDIDATE. It makes no network or
market-data-provider calls and never modifies the source ZIP.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
import hashlib
import json
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

import numpy as np
import pandas as pd

from indicators import add_indicators
import strategies as strategy_module
from strategies import evaluate_signal_at


RR_FLOAT_TOLERANCE = 1e-6


ASSETS = ("AAPL", "MSFT", "NVDA", "TSLA")
TIMEFRAME = "1d"
STATUS = "DIAGNOSTIC_ONLY_NOT_BACKTEST"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def read_backtest_constants():
    """Read literal runner settings without importing provider/data-engine modules."""
    source = (REPOSITORY_ROOT / "backtest_v3.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    values = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in {"MIN_BARS", "PERIODS"}:
                values[target.id] = ast.literal_eval(node.value)
    minimum_bars = values.get("MIN_BARS")
    periods = values.get("PERIODS")
    if type(minimum_bars) is not int or not isinstance(periods, dict):
        raise ValueError("No se pudieron leer MIN_BARS/PERIODS de backtest_v3.py")
    if TIMEFRAME not in periods or type(periods[TIMEFRAME].get("max_bars")) is not int:
        raise ValueError(f"No existe max_bars válido para {TIMEFRAME}")
    return minimum_bars, periods


@contextmanager
def open_artifact(path: Path):
    if path.is_dir():
        class DirectoryReader:
            def read(self, name):
                return (path / name).read_bytes()

        yield DirectoryReader()
    else:
        with zipfile.ZipFile(path) as archive:
            yield archive


def load_source(zip_path: Path):
    with open_artifact(zip_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if manifest.get("capture_type") != "research_only_daily_history":
            raise ValueError("El ZIP no es un artefacto de captura de investigación")
        if manifest.get("capture_status") != "COMPLETE":
            raise ValueError("La captura no está marcada como COMPLETE")
        if manifest.get("backtest_eligibility") != "NOT_GRANTED_BY_CAPTURE":
            raise ValueError("El estado de elegibilidad del artefacto no coincide")
        if manifest.get("no_orders_or_trading") is not True:
            raise ValueError("El manifiesto no confirma ausencia de órdenes/trading")
        if manifest.get("no_personal_broker_data") is not True:
            raise ValueError("El manifiesto no confirma ausencia de datos personales")
        entries = {
            item.get("asset"): item
            for item in manifest.get("snapshots", [])
            if isinstance(item, dict)
        }
        frames = {}
        for asset in ASSETS:
            metadata = entries.get(asset)
            if metadata is None:
                raise ValueError(f"Falta {asset} en el manifiesto")
            if metadata.get("provider") != "twelvedata":
                raise ValueError(f"{asset}: proveedor inesperado")
            if metadata.get("currency") != "USD" or metadata.get("configured_symbol") != asset:
                raise ValueError(f"{asset}: símbolo configurado o divisa inesperados")
            if metadata.get("timeframe") != TIMEFRAME:
                raise ValueError(f"{asset}: temporalidad inesperada")
            if metadata.get("approved_for_backtest") is not False:
                raise ValueError(f"{asset}: el artefacto no debe aprobar backtesting")
            if metadata.get("price_adjustment_verified") is not False:
                raise ValueError(f"{asset}: el estado de ajuste ya no es el esperado")
            csv_bytes = archive.read(metadata["csv_file"])
            if sha256_bytes(csv_bytes) != metadata.get("sha256"):
                raise ValueError(f"{asset}: SHA-256 no coincide con el manifiesto")
            from io import BytesIO

            frame = pd.read_csv(BytesIO(csv_bytes), parse_dates=["datetime"])
            frame = frame.set_index("datetime")
            frame.index = pd.DatetimeIndex(pd.to_datetime(frame.index, utc=True))
            if len(frame) != metadata.get("row_count"):
                raise ValueError(f"{asset}: número de filas no coincide")
            if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
                raise ValueError(f"{asset}: índice duplicado o desordenado")
            required = ("Open", "High", "Low", "Close", "Volume")
            if any(column not in frame.columns for column in required):
                raise ValueError(f"{asset}: faltan columnas OHLCV")
            for column in required:
                frame[column] = pd.to_numeric(frame[column], errors="coerce")
            if not np.isfinite(frame[list(required)].to_numpy(dtype=float)).all():
                raise ValueError(f"{asset}: hay valores OHLCV ausentes/no finitos")
            if (frame[["Open", "High", "Low", "Close"]] <= 0).any().any():
                raise ValueError(f"{asset}: hay precios no positivos")
            if (
                (frame.High < frame.Low)
                | (frame.High < frame.Open)
                | (frame.High < frame.Close)
                | (frame.Low > frame.Open)
                | (frame.Low > frame.Close)
            ).any():
                raise ValueError(f"{asset}: hay velas OHLC incoherentes")
            positive = int((frame.Volume > 0).sum())
            zero = int((frame.Volume == 0).sum())
            if (
                positive != metadata.get("volume_positive_count")
                or zero != metadata.get("volume_zero_count")
                or metadata.get("volume_values_finite") is not True
                or positive + zero != len(frame)
            ):
                raise ValueError(f"{asset}: procedencia/recuento de volumen no coincide")
            frame.attrs.update(
                volume_quality="contains_zero_bars" if zero else "available",
                volume_column_present=True,
                volume_invalid_count_before_normalization=0,
                volume_positive_count_before_normalization=positive,
                volume_zero_count_before_normalization=zero,
            )
            frames[asset] = (frame, metadata)
    return manifest, frames


def evaluate_with_rr_tolerance(data, asset, index):
    """Apply the proposed PR #279 float tolerance without editing strategy source."""
    original = strategy_module.MIN_RISK_REWARD
    strategy_module.MIN_RISK_REWARD = original - RR_FLOAT_TOLERANCE
    try:
        return evaluate_signal_at(data, asset, TIMEFRAME, index=index)
    finally:
        strategy_module.MIN_RISK_REWARD = original


def cooldown_census(candidate_rows, minimum_gap_bars):
    """Descriptive alert throttling; minimum completed daily bars between alerts."""
    by_asset = defaultdict(list)
    for row in candidate_rows:
        by_asset[row["asset"]].append(int(row["bar_index"]))
    assets = {}
    total_candidates = 0
    total_alerts = 0
    for asset in ASSETS:
        indices = sorted(by_asset.get(asset, []))
        accepted = []
        last_alert_bar = None
        for bar_index in indices:
            if last_alert_bar is None or bar_index - last_alert_bar >= minimum_gap_bars:
                accepted.append(bar_index)
                last_alert_bar = bar_index
        assets[asset] = {
            "candidate_bars": len(indices),
            "hypothetical_alerts": len(accepted),
            "suppressed_candidates": len(indices) - len(accepted),
        }
        total_candidates += len(indices)
        total_alerts += len(accepted)
    return {
        "minimum_gap_completed_daily_bars": minimum_gap_bars,
        "candidate_bars": total_candidates,
        "hypothetical_alerts": total_alerts,
        "suppressed_candidates": total_candidates - total_alerts,
        "assets": assets,
        "status": "DESCRIPTIVE_POLICY_SIMULATION_NOT_ALERT_AUTHORIZATION",
    }


def census(zip_path: Path):
    manifest, frames = load_source(zip_path)
    minimum_bars, periods = read_backtest_constants()
    max_bars = periods[TIMEFRAME]["max_bars"]
    summaries = []
    candidate_rows = []
    yearly = defaultdict(Counter)
    yearly_with_tolerance = defaultdict(Counter)

    for asset, (raw, metadata) in frames.items():
        data = add_indicators(raw)
        if data is None or len(data) < minimum_bars + max_bars:
            raise ValueError(f"{asset}: histórico insuficiente para el horizonte configurado")
        first_index = minimum_bars - 1
        last_index = len(data) - max_bars - 1
        evaluated = last_index - first_index + 1
        with_volume = 0
        without_volume = 0
        with_volume_tolerance = 0
        without_volume_tolerance = 0
        score_counts = Counter()
        rejection_counts = Counter()
        original_attrs = dict(data.attrs)

        for index in range(first_index, last_index + 1):
            signal = evaluate_signal_at(data, asset, TIMEFRAME, index=index)
            if signal.get("action") == "BUY CANDIDATE":
                with_volume += 1
                score = int(signal["score"])
                score_counts[score] += 1
                timestamp = data.index[index]
                yearly[asset][str(timestamp.year)] += 1
            elif signal.get("reason"):
                rejection_counts[str(signal["reason"])] += 1

            tolerance_signal = evaluate_with_rr_tolerance(data, asset, index)
            if tolerance_signal.get("action") == "BUY CANDIDATE":
                with_volume_tolerance += 1
                timestamp = data.index[index]
                yearly_with_tolerance[asset][str(timestamp.year)] += 1
                candidate_rows.append(
                    {
                        "asset": asset,
                        "timestamp_utc": timestamp.isoformat(),
                        "bar_index": index,
                        "score": int(tolerance_signal["score"]),
                        "reasons": "; ".join(tolerance_signal.get("reasons", [])),
                        "close": float(data["Close"].iloc[index]),
                        "source_sha256": metadata["sha256"],
                        "rr_tolerance": RR_FLOAT_TOLERANCE,
                        "status": STATUS,
                    }
                )

            data.attrs["volume_quality"] = "not_available"
            signal_without_volume = evaluate_signal_at(data, asset, TIMEFRAME, index=index)
            if signal_without_volume.get("action") == "BUY CANDIDATE":
                without_volume += 1
            tolerance_without_volume = evaluate_with_rr_tolerance(data, asset, index)
            if tolerance_without_volume.get("action") == "BUY CANDIDATE":
                without_volume_tolerance += 1
            data.attrs.update(original_attrs)

        summaries.append(
            {
                "asset": asset,
                "rows": len(raw),
                "evaluated_bars": evaluated,
                "candidates_with_volume_bonus": with_volume,
                "candidates_without_volume_bonus": without_volume,
                "candidates_due_to_volume_bonus": with_volume - without_volume,
                "candidates_with_rr_float_tolerance": with_volume_tolerance,
                "candidates_without_volume_with_rr_float_tolerance": without_volume_tolerance,
                "candidate_rate_pct": round(with_volume / evaluated * 100, 2),
                "first_candidate_utc": next(
                    (row["timestamp_utc"] for row in candidate_rows if row["asset"] == asset),
                    None,
                ),
                "last_candidate_utc": next(
                    (row["timestamp_utc"] for row in reversed(candidate_rows) if row["asset"] == asset),
                    None,
                ),
                "score_counts": dict(sorted(score_counts.items())),
                "rejection_reason_counts": dict(sorted(rejection_counts.items())),
                "price_adjustment_verification_status": metadata.get(
                    "price_adjustment_verification_status"
                ),
                "backtest_eligibility": "NOT_GRANTED",
                "status": STATUS,
            }
        )

    summary = {
        "status": STATUS,
        "capture_artifact": zip_path.name,
        "capture_type": manifest["capture_type"],
        "assets": list(ASSETS),
        "timeframe": TIMEFRAME,
        "strategy_version": "repository-current evaluator; separate diagnostic replay with PR #279 proposed RR float tolerance",
        "rr_float_tolerance": RR_FLOAT_TOLERANCE,
        "minimum_bars": minimum_bars,
        "forward_horizon_bars_excluded_at_end": max_bars,
        "evaluated_bar_rule": "indices MIN_BARS-1 through len(data)-max_bars-1 inclusive",
        "total_candidates_with_volume_bonus": sum(
            item["candidates_with_volume_bonus"] for item in summaries
        ),
        "total_candidates_without_volume_bonus": sum(
            item["candidates_without_volume_bonus"] for item in summaries
        ),
        "total_candidates_with_rr_float_tolerance": sum(
            item["candidates_with_rr_float_tolerance"] for item in summaries
        ),
        "total_candidates_without_volume_with_rr_float_tolerance": sum(
            item["candidates_without_volume_with_rr_float_tolerance"] for item in summaries
        ),
        "alert_cooldown_scenarios": [cooldown_census(candidate_rows, gap) for gap in (1, 2, 3, 5)],
        "asset_summaries": summaries,
        "yearly_candidate_counts": {
            asset: dict(sorted(counts.items())) for asset, counts in yearly.items()
        },
        "yearly_candidate_counts_with_rr_float_tolerance": {
            asset: dict(sorted(counts.items())) for asset, counts in yearly_with_tolerance.items()
        },
        "explicit_limitations": [
            "No trade entries/exits, forward returns, P&L, win rate, drawdown, or profitability were calculated.",
            "Signal counts are descriptive only and do not grant backtest eligibility.",
            "Original daily price adjustment remains unverified in the immutable capture manifests.",
            "No network access or market-data-provider calls are made.",
            "The original artifact ZIP is read-only and never modified.",
        ],
    }
    return summary, candidate_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_path", type=Path, help="ZIP original o directorio extraído del artefacto")
    parser.add_argument("--output-dir", type=Path, default=Path("research_output"))
    args = parser.parse_args()
    summary, candidates = census(args.artifact_path)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "equity_signal_census.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    pd.DataFrame(candidates).to_csv(
        args.output_dir / "equity_signal_candidates.csv", index=False
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
