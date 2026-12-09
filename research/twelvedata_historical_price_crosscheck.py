#!/usr/bin/env python3
"""Cross-check immutable Twelve Data daily equity OHLC against Yahoo split-adjusted snapshots.

Research-only: this does not promote production adjustment verification, alter config,
or certify volume provenance. It consumes only two already-captured GitHub artifacts.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from datetime import datetime
from pathlib import Path

ASSETS = ("AAPL", "MSFT", "NVDA", "TSLA", "TTWO")
OHLC = ("Open", "High", "Low", "Close")
EXPECTED_TD_RUN = "47912308814"
EXPECTED_YAHOO_RUN = "48180062966"
MAX_OHLC_DEVIATION_PCT = 0.01
SPLITS = {
    "TSLA": {
        "date": "2022-08-25",
        "ratio": 3.0,
        "official_source": "https://ir.tesla.com/press-release/tesla-announces-three-one-stock-split",
    },
    "NVDA": {
        "date": "2024-06-10",
        "ratio": 10.0,
        "official_source": "https://investor.nvidia.com/files/doc_downloads/2024/05/NVIDIA-2024-Stock-Split-FAQ.pdf",
    },
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_bars(path: Path, timestamp_column: str) -> dict[str, dict[str, float]]:
    bars: dict[str, dict[str, float]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {timestamp_column, *OHLC, "Volume"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError(f"{path.name}: missing columns {sorted(required - set(reader.fieldnames or []))}")
        for row in reader:
            raw_timestamp = str(row[timestamp_column]).strip()
            parsed = datetime.fromisoformat(raw_timestamp.replace("Z", "+00:00"))
            day = parsed.date().isoformat()
            if day in bars:
                raise ValueError(f"{path.name}: duplicate daily date {day}")
            values = {field: float(row[field]) for field in (*OHLC, "Volume")}
            if not all(math.isfinite(value) for value in values.values()):
                raise ValueError(f"{path.name}: non-finite OHLCV at {day}")
            if any(values[field] <= 0 for field in OHLC) or values["Volume"] < 0:
                raise ValueError(f"{path.name}: invalid OHLCV at {day}")
            if values["High"] < max(values["Open"], values["Close"], values["Low"]):
                raise ValueError(f"{path.name}: incoherent high at {day}")
            if values["Low"] > min(values["Open"], values["Close"], values["High"]):
                raise ValueError(f"{path.name}: incoherent low at {day}")
            bars[day] = values
    if not bars:
        raise ValueError(f"{path.name}: empty daily history")
    if list(bars) != sorted(bars):
        raise ValueError(f"{path.name}: dates are not strictly increasing")
    return bars


def max_ohlc_deviation_pct(td_bars, yahoo_bars):
    common = sorted(set(td_bars) & set(yahoo_bars))
    if not common:
        raise ValueError("No common daily sessions")
    maximum = 0.0
    comparisons = 0
    per_field = {field: 0.0 for field in OHLC}
    for day in common:
        for field in OHLC:
            reference = yahoo_bars[day][field]
            observed = td_bars[day][field]
            deviation = abs(observed - reference) / abs(reference) * 100.0
            maximum = max(maximum, deviation)
            per_field[field] = max(per_field[field], deviation)
            comparisons += 1
    return maximum, per_field, common, comparisons


def session_alignment(td_bars, yahoo_bars):
    """Return unmatched dates inside the Twelve Data capture window."""
    td_only = sorted(set(td_bars) - set(yahoo_bars))
    td_start, td_end = min(td_bars), max(td_bars)
    yahoo_only = sorted(
        day for day in set(yahoo_bars) - set(td_bars)
        if td_start <= day <= td_end
    )
    return td_only, yahoo_only


def relative_volume_threshold_summary(td_bars, yahoo_bars, common_days):
    """Compare the exact 20-session relative-volume >=1.2 bonus gate."""
    td_bonus_days = 0
    yahoo_bonus_days = 0
    td_only_bonus_days = 0
    yahoo_only_bonus_days = 0
    max_difference = 0.0
    valid_sessions = 0
    td_only_dates = []
    yahoo_only_dates = []
    flip_dates = []
    for index in range(19, len(common_days)):
        window = common_days[index - 19:index + 1]
        td_volumes = [td_bars[day]["Volume"] for day in window]
        yahoo_volumes = [yahoo_bars[day]["Volume"] for day in window]
        td_average = sum(td_volumes) / 20.0
        yahoo_average = sum(yahoo_volumes) / 20.0
        if td_average <= 0 or yahoo_average <= 0:
            continue
        td_relative = td_volumes[-1] / td_average
        yahoo_relative = yahoo_volumes[-1] / yahoo_average
        td_bonus = td_relative >= 1.2
        yahoo_bonus = yahoo_relative >= 1.2
        valid_sessions += 1
        td_bonus_days += td_bonus
        yahoo_bonus_days += yahoo_bonus
        td_only_bonus_days += td_bonus and not yahoo_bonus
        yahoo_only_bonus_days += yahoo_bonus and not td_bonus
        if td_bonus and not yahoo_bonus:
            td_only_dates.append(common_days[index])
        elif yahoo_bonus and not td_bonus:
            yahoo_only_dates.append(common_days[index])
        if td_bonus != yahoo_bonus:
            flip_dates.append(common_days[index])
        max_difference = max(max_difference, abs(td_relative - yahoo_relative))
    return {
        "rule": "current_volume / 20-session SMA including current >= 1.2",
        "valid_sessions": valid_sessions,
        "twelvedata_bonus_days": td_bonus_days,
        "yahoo_bonus_days": yahoo_bonus_days,
        "threshold_flips": td_only_bonus_days + yahoo_only_bonus_days,
        "twelvedata_only_bonus_days": td_only_bonus_days,
        "yahoo_only_bonus_days": yahoo_only_bonus_days,
        "threshold_flip_dates": flip_dates,
        "twelvedata_only_bonus_dates": td_only_dates,
        "yahoo_only_bonus_dates": yahoo_only_dates,
        "max_relative_volume_absolute_difference": round(max_difference, 8),
        "volume_verification": "NOT_ESTABLISHED",
    }


def split_boundary_report(bars, split):
    event_date = split["date"]
    before = [day for day in bars if day < event_date]
    after = [day for day in bars if day >= event_date]
    if not before or not after:
        raise ValueError(f"Split boundary {event_date} is not covered")
    pre_day, post_day = before[-1], after[0]
    pre_close = bars[pre_day]["Close"]
    post_close = bars[post_day]["Close"]
    ratio = max(pre_close, post_close) / min(pre_close, post_close)
    if ratio > 1.25:
        raise ValueError(f"Split boundary discontinuity {ratio:.4f}x on {event_date}")
    return {
        "effective_date": event_date,
        "split_ratio": split["ratio"],
        "official_source": split["official_source"],
        "last_pre_split_session": pre_day,
        "first_split_adjusted_session": post_day,
        "pre_split_adjusted_close": pre_close,
        "post_split_adjusted_close": post_close,
        "boundary_close_ratio": round(ratio, 8),
        "status": "CONTINUOUS",
    }


def audit_asset(asset, td_root, yahoo_root, td_manifest, yahoo_manifest):
    td_item = next((item for item in td_manifest["snapshots"] if item.get("asset") == asset and item.get("timeframe") == "1d"), None)
    yahoo_item = next((item for item in yahoo_manifest if item.get("asset") == asset and item.get("timeframe") == "1d"), None)
    if td_item is None or yahoo_item is None:
        raise ValueError(f"{asset}: missing source manifest entry")
    if td_item.get("provider") != "twelvedata":
        raise ValueError(f"{asset}: source is not Twelve Data")
    if td_item.get("price_adjustment_policy") != "split_adjusted_ohlc_no_dividend_adjustment":
        raise ValueError(f"{asset}: unexpected Twelve Data adjustment policy")
    if td_item.get("price_adjustment_verified") is not False:
        raise ValueError(f"{asset}: expected original capture to remain unverified")
    if td_item.get("approved_for_backtest") is not False:
        raise ValueError(f"{asset}: original capture approval state changed")
    if yahoo_item.get("provider") != "yahoo":
        raise ValueError(f"{asset}: comparison source is not Yahoo")

    td_path = td_root / td_item["csv_file"]
    yahoo_path = yahoo_root / "historicos_backtest_v3" / f"{asset}__1d.csv"
    if not td_path.is_file() or not yahoo_path.is_file():
        raise FileNotFoundError(f"{asset}: source CSV missing")
    td_hash, yahoo_hash = sha256(td_path), sha256(yahoo_path)
    if td_hash != td_item.get("sha256") or yahoo_hash != yahoo_item.get("sha256"):
        raise ValueError(f"{asset}: source CSV SHA-256 mismatch")

    td_bars = read_bars(td_path, "datetime")
    yahoo_bars = read_bars(yahoo_path, "timestamp")
    maximum, per_field, common, comparisons = max_ohlc_deviation_pct(td_bars, yahoo_bars)
    if maximum > MAX_OHLC_DEVIATION_PCT:
        raise ValueError(f"{asset}: OHLC deviation {maximum:.8f}% exceeds limit")
    td_only_sessions, yahoo_only_sessions = session_alignment(td_bars, yahoo_bars)
    calendar_alignment_pass = not td_only_sessions and not yahoo_only_sessions

    relative_volume_summary = relative_volume_threshold_summary(
        td_bars, yahoo_bars, common
    )
    volume_differences = 0
    volume_over_one_pct = 0
    max_volume_deviation = 0.0
    for day in common:
        td_volume = td_bars[day]["Volume"]
        yahoo_volume = yahoo_bars[day]["Volume"]
        if td_volume != yahoo_volume:
            volume_differences += 1
        if yahoo_volume > 0:
            deviation = abs(td_volume - yahoo_volume) / yahoo_volume * 100.0
            max_volume_deviation = max(max_volume_deviation, deviation)
            volume_over_one_pct += deviation > 1.0

    result = {
        "status": "PASS" if calendar_alignment_pass else "FAIL",
        "asset": asset,
        "calendar_alignment_status": "PASS" if calendar_alignment_pass else "FAIL",
        "twelvedata_only_sessions": td_only_sessions,
        "yahoo_only_sessions_within_twelvedata_window": yahoo_only_sessions,
        "twelvedata_rows": len(td_bars),
        "yahoo_rows": len(yahoo_bars),
        "common_sessions": len(common),
        "first_common_session": common[0],
        "last_common_session": common[-1],
        "ohlc_comparisons": comparisons,
        "max_ohlc_deviation_pct": round(maximum, 10),
        "max_ohlc_deviation_by_field_pct": {key: round(value, 10) for key, value in per_field.items()},
        "twelvedata_csv_sha256": td_hash,
        "yahoo_csv_sha256": yahoo_hash,
        "volume_different_sessions": volume_differences,
        "volume_sessions_over_1pct_deviation": volume_over_one_pct,
        "max_volume_deviation_pct": round(max_volume_deviation, 6),
        "relative_volume_threshold_agreement": relative_volume_summary,
        "volume_verification": "NOT_ESTABLISHED",
    }
    if asset in SPLITS:
        result["known_split_boundary"] = split_boundary_report(td_bars, SPLITS[asset])
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--twelvedata-root", required=True, type=Path)
    parser.add_argument("--yahoo-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    td_manifest_path = args.twelvedata_root / "manifest.json"
    yahoo_manifest_path = args.yahoo_root / "historicos_backtest_v3" / "manifest.json"
    td_manifest = json.loads(td_manifest_path.read_text(encoding="utf-8"))
    yahoo_manifest = json.loads(yahoo_manifest_path.read_text(encoding="utf-8"))
    if td_manifest.get("capture_status") != "COMPLETE":
        raise ValueError("Twelve Data five-year capture is not COMPLETE")
    if td_manifest.get("assets_expected") != list(ASSETS):
        if set(td_manifest.get("assets_expected", [])) != set(ASSETS):
            raise ValueError("Twelve Data manifest asset universe mismatch")
    if not isinstance(yahoo_manifest, list):
        raise ValueError("Yahoo snapshot manifest must be a list")

    report = {
        "schema_version": 1,
        "mode": "RESEARCH_ONLY_HISTORICAL_OHLC_CROSS_SOURCE_CORROBORATION",
        "status": "PASS",
        "verification_status": "CROSS_SOURCE_CORROBORATION_ONLY",
        "production_config_changed": False,
        "backtest_approval_granted": False,
        "volume_verification": "NOT_ESTABLISHED",
        "twelvedata_capture_run_id": EXPECTED_TD_RUN,
        "yahoo_capture_run_id": EXPECTED_YAHOO_RUN,
        "twelvedata_capture_timestamp": td_manifest.get("captured_at_utc"),
        "twelvedata_capture_lookback_days": td_manifest.get("requested_lookback_days"),
        "scope": (
            "Five-year Twelve Data daily OHLC snapshots are compared with overlapping "
            "Yahoo daily OHLC snapshots. Known TSLA and NVDA split boundaries are checked "
            "against issuer notices. This is cross-source corroboration, not a production "
            "verification grant or a complete corporate-actions audit."
        ),
        "thresholds": {
            "max_ohlc_deviation_pct": MAX_OHLC_DEVIATION_PCT,
            "max_split_boundary_close_ratio": 1.25,
        },
        "assets": {},
    }
    for asset in ASSETS:
        report["assets"][asset] = audit_asset(
            asset, args.twelvedata_root, args.yahoo_root, td_manifest, yahoo_manifest
        )
    report["status"] = (
        "PASS"
        if all(item.get("status") == "PASS" for item in report["assets"].values())
        else "PARTIAL_FAIL"
    )
    report["source_manifest_sha256"] = {
        "twelvedata": sha256(td_manifest_path),
        "yahoo": sha256(yahoo_manifest_path),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({
        "status": report["status"],
        "failing_assets": [
            asset for asset, item in report["assets"].items()
            if item.get("status") != "PASS"
        ],
        "verification_status": report["verification_status"],
        "assets": len(report["assets"]),
        "max_ohlc_deviation_pct": max(
            item["max_ohlc_deviation_pct"] for item in report["assets"].values()
        ),
        "production_config_changed": False,
        "volume_verification": "NOT_ESTABLISHED",
    }, indent=2))


if __name__ == "__main__":
    main()
