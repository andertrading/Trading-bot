"""Capture five years of daily market history for research, without promoting it to live use.

This script deliberately bypasses backtest_v3.download_history's strategy eligibility
gate only in the narrow sense that it stores raw, provenance-labelled research data.
It does not mark unverified corporate-action adjustments as verified and does not
run a backtest or alter production data.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import ASSETS
from data_engine import PROVIDER_MAP, download_data

ALL_ASSETS = (
    "CSPX", "CNDX",
    "TSLA", "NVDA", "AAPL", "MSFT", "TTWO",
    "BTC", "ETH", "SOL", "XLM", "XRP",
)
requested_assets = {
    item.strip().upper()
    for item in os.getenv("CAPTURE_ASSETS", "").split(",")
    if item.strip()
}
unknown_assets = requested_assets.difference(ALL_ASSETS)
if unknown_assets:
    raise ValueError("CAPTURE_ASSETS contains unknown assets: " + ", ".join(sorted(unknown_assets)))
ASSET_ORDER = tuple(asset for asset in ALL_ASSETS if not requested_assets or asset in requested_assets)
LOOKBACK_DAYS = 1825
OUTPUT_DIR = Path("research_artifacts/daily_history_5y")
REQUIRED_OHLC = ("Open", "High", "Low", "Close")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_frame(frame: pd.DataFrame) -> list[str]:
    errors: list[str] = []
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return ["empty_or_non_dataframe"]
    if not isinstance(frame.index, pd.DatetimeIndex):
        return ["index_not_datetime"]
    if frame.index.tz is None:
        errors.append("timestamps_without_timezone")
    if frame.index.hasnans:
        errors.append("invalid_timestamps")
    if frame.index.has_duplicates:
        errors.append("duplicate_timestamps")
    if not frame.index.is_monotonic_increasing:
        errors.append("timestamps_not_monotonic")
    missing = [column for column in REQUIRED_OHLC if column not in frame.columns]
    if missing:
        errors.append("missing_ohlc:" + ",".join(missing))
        return errors
    values = frame.loc[:, REQUIRED_OHLC].apply(pd.to_numeric, errors="coerce")
    matrix = values.to_numpy(dtype=float)
    finite = np.isfinite(matrix).all(axis=1)
    positive = (values > 0).all(axis=1)
    coherent = (
        (values["High"] >= values["Low"])
        & (values["High"] >= values["Open"])
        & (values["High"] >= values["Close"])
        & (values["Low"] <= values["Open"])
        & (values["Low"] <= values["Close"])
    )
    if not finite.all():
        errors.append(f"non_finite_ohlc_rows:{int((~finite).sum())}")
    if not positive.all():
        errors.append(f"non_positive_ohlc_rows:{int((~positive).sum())}")
    if not coherent.all():
        errors.append(f"incoherent_ohlc_rows:{int((~coherent).sum())}")
    return errors


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    captured_at = datetime.now(timezone.utc)
    cutoff = pd.Timestamp(captured_at) - pd.Timedelta(days=LOOKBACK_DAYS)
    manifest = {
        "schema_version": 1,
        "capture_type": "research_only_daily_history",
        "captured_at_utc": captured_at.isoformat(),
        "requested_lookback_days": LOOKBACK_DAYS,
        "requested_start_utc": cutoff.isoformat(),
        "requested_end_utc": captured_at.isoformat(),
        "assets_expected": list(ASSET_ORDER),
        "provider_policy": {
            "CSPX": "Yahoo Finance; extended daily repair path; no EODHD",
            "CNDX": "Yahoo Finance; extended daily repair path; no EODHD",
            "other_assets": "Twelve Data daily endpoint",
        },
        "no_personal_broker_data": True,
        "no_orders_or_trading": True,
        "backtest_eligibility": "NOT_GRANTED_BY_CAPTURE",
        "snapshots": [],
        "errors": [],
    }

    for asset in ASSET_ORDER:
        print(f"CAPTURE_START asset={asset}", flush=True)
        config = ASSETS.get(asset)
        expected_provider = "yahoo" if asset in {"CSPX", "CNDX"} else "twelvedata"
        if not isinstance(config, dict) or not config.get("enabled", False):
            manifest["errors"].append({"asset": asset, "error": "asset_not_enabled_in_config"})
            continue
        if PROVIDER_MAP.get(asset) != expected_provider:
            manifest["errors"].append({"asset": asset, "error": "provider_map_mismatch"})
            continue

        try:
            frame = download_data(asset, "1d")
            if frame is None or frame.empty:
                manifest["errors"].append({"asset": asset, "error": "provider_returned_no_valid_daily_history"})
                print(f"CAPTURE_FAILED asset={asset} reason=no_valid_history", flush=True)
                continue

            if not isinstance(frame.index, pd.DatetimeIndex):
                manifest["errors"].append({"asset": asset, "error": "index_not_datetime"})
                continue
            if frame.index.tz is None:
                frame.index = frame.index.tz_localize("UTC")
            else:
                frame.index = frame.index.tz_convert("UTC")
            frame = frame.loc[frame.index >= cutoff].copy()
            frame = frame.sort_index()

            validation_errors = validate_frame(frame)
            if validation_errors:
                manifest["errors"].append({
                    "asset": asset,
                    "error": "validation_failed",
                    "details": validation_errors,
                })
                print(f"CAPTURE_FAILED asset={asset} reason=validation", flush=True)
                continue

            first = frame.index[0]
            last = frame.index[-1]
            coverage_days = int((last - first).total_seconds() // 86400)
            start_coverage_ok = first <= cutoff + pd.Timedelta(days=45)
            end_coverage_ok = last >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=7)
            coverage_status = (
                "FIVE_YEAR_WINDOW_CAPTURED"
                if start_coverage_ok and end_coverage_ok
                else "PARTIAL_WINDOW"
            )

            csv_name = f"{asset}__1d.csv"
            csv_path = OUTPUT_DIR / csv_name
            frame.to_csv(csv_path, index_label="datetime")
            csv_hash = sha256_file(csv_path)

            attrs = dict(frame.attrs)
            volume = (
                pd.to_numeric(frame["Volume"], errors="coerce")
                if "Volume" in frame.columns
                else pd.Series(index=frame.index, dtype=float)
            )
            volume_valid = bool(np.isfinite(volume.to_numpy(dtype=float)).all()) if len(volume) else False
            zero_volume = int((volume == 0).sum()) if len(volume) else None
            positive_volume = int((volume > 0).sum()) if len(volume) else None
            adjustment_status = attrs.get(
                "price_adjustment_verification_status", "NOT_REPORTED"
            )
            independently_adjustment_verified = (
                adjustment_status == "INDEPENDENTLY_VERIFIED"
                and bool(attrs.get("price_adjustment_verification_source"))
                and bool(attrs.get("price_adjustment_verified_at"))
            )
            configured_symbol = (
                config.get("yahoo") if expected_provider == "yahoo"
                else config.get("twelvedata_symbol", asset)
            )
            source_ticker = attrs.get("data_source_ticker", configured_symbol)
            if asset in {"BTC", "ETH", "SOL", "XLM", "XRP"} and expected_provider == "twelvedata":
                volume_data_status = "NOT_PROVIDED_FOR_DIGITAL_CURRENCY"
            elif source_ticker != configured_symbol:
                volume_data_status = "ALTERNATE_LISTING_NOT_COMPARABLE_TO_CONFIGURED_LISTING"
            elif positive_volume and positive_volume > 0:
                volume_data_status = "AVAILABLE_FOR_CONFIGURED_LISTING"
            elif zero_volume == len(frame):
                volume_data_status = "ALL_ZERO_OR_UNAVAILABLE"
            else:
                volume_data_status = "MISSING_OR_INVALID"
            volume_usable_for_configured_listing = (
                volume_data_status == "AVAILABLE_FOR_CONFIGURED_LISTING"
                and volume_valid
                and (attrs.get("volume_invalid_count_before_normalization", 0) == 0)
            )

            snapshot = {
                "asset": asset,
                "timeframe": "1d",
                "provider": attrs.get("data_provider"),
                "expected_provider": expected_provider,
                "configured_symbol": configured_symbol,
                "source_ticker": source_ticker,
                "market_calendar": attrs.get("market_calendar_override", config.get("market_calendar")),
                "market_data_note": attrs.get("market_data_note"),
                "volume_provenance_note": attrs.get("volume_provenance_note"),
                "currency": config.get("currency"),
                "row_count": int(len(frame)),
                "first_timestamp_utc": first.isoformat(),
                "last_timestamp_utc": last.isoformat(),
                "coverage_days": coverage_days,
                "coverage_status": coverage_status,
                "csv_file": csv_name,
                "sha256": csv_hash,
                "price_adjustment_policy": attrs.get("price_adjustment_policy"),
                "price_adjustment_verified": independently_adjustment_verified,
                "price_adjustment_policy_accepted": adjustment_status == "PROVIDER_POLICY_ACCEPTED",
                "price_adjustment_verification_status": adjustment_status,
                "price_adjustment_verification_source": attrs.get("price_adjustment_verification_source"),
                "price_adjustment_verified_at": attrs.get("price_adjustment_verified_at"),
                "volume_column_present_at_source": attrs.get(
                    "volume_column_present", "Volume" in frame.columns
                ),
                "volume_quality": attrs.get("volume_quality"),
                "volume_values_finite_after_normalization": volume_valid,
                "volume_zero_count": zero_volume,
                "volume_positive_count": positive_volume,
                "volume_invalid_count_before_normalization": attrs.get(
                    "volume_invalid_count_before_normalization"
                ),
                "volume_data_status": volume_data_status,
                "volume_usable_for_configured_listing": volume_usable_for_configured_listing,
                "research_only": True,
                "approved_for_backtest": False,
            }
            manifest["snapshots"].append(snapshot)
            print(
                f"CAPTURE_OK asset={asset} rows={len(frame)} "
                f"provider={snapshot['provider']} coverage={coverage_status} "
                f"adjustment_verified={snapshot['price_adjustment_verified']} "
                f"sha256={csv_hash}",
                flush=True,
            )
        except Exception as exc:
            manifest["errors"].append({
                "asset": asset,
                "error": type(exc).__name__,
                "message": str(exc)[:500],
            })
            print(f"CAPTURE_FAILED asset={asset} reason={type(exc).__name__}", flush=True)

    captured_assets = {item["asset"] for item in manifest["snapshots"]}
    manifest["assets_captured"] = len(captured_assets)
    manifest["assets_missing"] = [asset for asset in ASSET_ORDER if asset not in captured_assets]
    manifest["capture_status"] = (
        "COMPLETE"
        if len(captured_assets) == len(ASSET_ORDER)
        and not manifest["errors"]
        and all(item["coverage_status"] == "FIVE_YEAR_WINDOW_CAPTURED" for item in manifest["snapshots"])
        else "PARTIAL"
    )

    manifest_path = OUTPUT_DIR / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print(
        f"CAPTURE_SUMMARY status={manifest['capture_status']} "
        f"assets={len(captured_assets)}/{len(ASSET_ORDER)} "
        f"errors={len(manifest['errors'])}",
        flush=True,
    )
    # Partial captures are retained for diagnosis; the workflow status is
    # interpreted from manifest.json, not from an artificial green/red code.
    return 0


if __name__ == "__main__":
    sys.exit(main())
