#!/usr/bin/env python3
"""Manual, low-volume, full-lookback audit of Twelve Data split-adjusted OHLC.

The full audit makes one Twelve Data time_series request per active US stock
(AAPL, MSFT, NVDA, TSLA, TTWO), plus public Yahoo chart requests. A separate
single-symbol diagnostic makes one request only and never validates config.
Neither mode calls Twelve Data's /splits endpoint or writes config.py.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests


TWELVE_DATA_URL = "https://api.twelvedata.com/time_series"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
OHLC_FIELDS = ("open", "high", "low", "close")
MAX_OHLC_DEVIATION_PCT = 0.75
MAX_SPLIT_BOUNDARY_CLOSE_RATIO = 1.5
MIN_COMMON_SESSIONS = 4
MIN_AUDIT_COMMON_SESSIONS = 500
MIN_COMMON_COVERAGE_PCT = 95.0
DEFAULT_LOOKBACK_DAYS = 3650
NEW_YORK = ZoneInfo("America/New_York")

# Dates are the first split-adjusted trading session. Empty expected_splits
# means the issuer's latest split predates the 10-year audit window.
AUDIT_ASSETS = {
    "AAPL": {
        "expected_splits": [
            {"date": "2020-08-31", "ratio": 4.0},
        ],
        "official_sources": [
            (
                "https://www.sec.gov/Archives/edgar/data/320193/"
                "000032019320000060/a8-kexhibit991q3202062.htm"
            ),
        ],
    },
    "MSFT": {
        "expected_splits": [],
        "official_sources": ["https://www.microsoft.com/en-us/investor/faq"],
    },
    "NVDA": {
        "expected_splits": [
            {"date": "2021-07-20", "ratio": 4.0},
            {"date": "2024-06-10", "ratio": 10.0},
        ],
        "official_sources": [
            (
                "https://nvidianews.nvidia.com/news/nvidia-announces-four-for-one-stock-split-pending-stockholder-approval-at-annual-meeting-set-for-june-3"
            ),
            "https://nvidianews.nvidia.com/news/nvidia-announces-financial-results-for-second-quarter-fiscal-2022",
            (
                "https://investor.nvidia.com/files/doc_downloads/2024/05/"
                "NVIDIA-2024-Stock-Split-FAQ.pdf"
            ),
        ],
    },
    "TSLA": {
        "expected_splits": [
            {"date": "2020-08-31", "ratio": 5.0},
            {"date": "2022-08-25", "ratio": 3.0},
        ],
        "official_sources": [
            "https://ir.tesla.com/press-release/tesla-announces-five-one-stock-split",
            "https://ir.tesla.com/press-release/tesla-announces-three-one-stock-split",
        ],
    },
    "TTWO": {
        "expected_splits": [],
        "official_sources": [
            (
                "https://www.sec.gov/Archives/edgar/data/946581/"
                "000112528206000471/b411065-10k.htm"
            ),
        ],
    },
}


def _safe_provider_detail(value, api_key=None):
    """Sanitise provider-controlled text before placing it in a public CI artifact."""
    detail = str(value).strip()
    if api_key:
        detail = detail.replace(str(api_key), "[redacted]")
    detail = re.sub(r"https?://[^\s\"'<>]+", "[redacted-url]", detail, flags=re.IGNORECASE)
    detail = re.sub(r"(?i)\b(?:api[_-]?key|token|access[_-]?token)\s*[:=]\s*[^\s,;]+", "[credential]=[redacted]", detail)
    return re.sub(r"[\r\n\t]+", " ", detail)[:160]

def _safe_json_request(url, params, label):
    try:
        response = requests.get(
            url,
            params=params,
            timeout=45,
            headers={"User-Agent": "TradingBot3-SplitAdjustmentAudit/1.0"},
        )
        response.raise_for_status()
        payload = response.json()
    except requests.HTTPError as exc:
        # Keep diagnostics useful without ever exposing the request URL/API key.
        response = exc.response
        status_code = response.status_code if response is not None else None
        provider_detail = ""
        if response is not None:
            try:
                error_payload = response.json()
            except Exception:
                error_payload = {}
            if isinstance(error_payload, dict):
                provider_code = error_payload.get("code")
                provider_message = error_payload.get("message")
                provider_status = error_payload.get("status")
                api_key = params.get("apikey") if isinstance(params, dict) else None
                details = [
                    _safe_provider_detail(value, api_key)
                    for value in (provider_code, provider_status, provider_message)
                    if value is not None and str(value).strip()
                ]
                provider_detail = "; ".join(details)[:240]
        suffix = f"; provider: {provider_detail}" if provider_detail else ""
        raise RuntimeError(
            f"{label} HTTP request failed (status={status_code}){suffix}"
        ) from None
    except Exception as exc:
        # Never expose request URLs: the Twelve Data URL contains the API key.
        raise RuntimeError(f"{label} request failed ({type(exc).__name__})") from None
    if not isinstance(payload, dict):
        raise RuntimeError(f"{label} returned an invalid JSON object")
    if str(payload.get("status", "")).casefold() == "error":
        provider_code = payload.get("code")
        api_key = params.get("apikey") if isinstance(params, dict) else None
        provider_message = _safe_provider_detail(payload.get("message", "provider returned an error"), api_key)
        safe_code = _safe_provider_detail(provider_code, api_key) if provider_code is not None else ""
        code_detail = f" code={safe_code}" if safe_code else ""
        raise RuntimeError(f"{label} API error{code_detail}: {provider_message}")
    return payload


def _normalise_currency(value):
    value = str(value or "").strip().upper()
    if value in {"US DOLLAR", "UNITED STATES DOLLAR"}:
        return "USD"
    return value


def _parse_twelvedata_payload(payload, symbol):
    if "values" not in payload or not isinstance(payload.get("meta"), dict):
        raise ValueError("Twelve Data response lacks metadata or values")
    meta = payload["meta"]
    checks = {
        "symbol": str(meta.get("symbol", "")).upper().replace(" ", "") == symbol,
        "exchange": str(meta.get("exchange", "")).strip().upper() == "NASDAQ",
        "mic_code": str(meta.get("mic_code", "")).strip().upper() in {"XNAS", "XNGS"},
        "type": str(meta.get("type", "")).strip().casefold() == "common stock",
        "currency": _normalise_currency(meta.get("currency")) == "USD",
    }
    if not all(checks.values()):
        failed = [key for key, passed in checks.items() if not passed]
        mic = meta.get("mic_code")
        # Only expose a syntactically valid MIC, never arbitrary provider text.
        observed_mic = mic if isinstance(mic, str) and len(mic) == 4 and mic.isascii() and mic.isalnum() else ("MISSING" if mic is None or mic == "" else "INVALID_FORMAT")
        detail = f"; observed_mic={observed_mic}" if "mic_code" in failed else ""
        raise ValueError("Twelve Data instrument metadata mismatch: " + ", ".join(failed) + detail)

    bars = {}
    for item in payload["values"]:
        day = str(item.get("datetime", ""))[:10]
        try:
            values = {field: float(item[field]) for field in OHLC_FIELDS}
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(value) and value > 0 for value in values.values()):
            continue
        if day in bars and bars[day] != values:
            raise ValueError(f"Twelve Data returned conflicting duplicate OHLC for {day}")
        bars[day] = values
    if not bars:
        raise ValueError("Twelve Data returned no usable OHLC bars")
    return bars, {
        key: meta.get(key)
        for key in ("symbol", "exchange", "mic_code", "type", "currency")
    }


def _parse_yahoo_payload(payload):
    chart = payload.get("chart", {})
    if chart.get("error") is not None:
        raise ValueError("Yahoo Finance returned a chart error")
    results = chart.get("result")
    if not isinstance(results, list) or not results:
        raise ValueError("Yahoo Finance returned no chart data")
    result = results[0]
    timestamps = result.get("timestamp") or []
    quote_list = result.get("indicators", {}).get("quote") or []
    if not quote_list:
        raise ValueError("Yahoo Finance returned no OHLC quote")
    quote = quote_list[0]
    bars = {}
    for index, timestamp in enumerate(timestamps):
        try:
            local_day = datetime.fromtimestamp(
                int(timestamp), timezone.utc
            ).astimezone(NEW_YORK).date().isoformat()
            values = {
                field: float(quote[field][index])
                for field in OHLC_FIELDS
            }
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if not all(math.isfinite(value) and value > 0 for value in values.values()):
            continue
        if local_day in bars and bars[local_day] != values:
            raise ValueError(f"Yahoo Finance returned conflicting duplicate OHLC for {local_day}")
        bars[local_day] = values

    split_events = []
    for event in (result.get("events", {}).get("splits") or {}).values():
        try:
            event_day = datetime.fromtimestamp(
                int(event["date"]), timezone.utc
            ).date().isoformat()
            numerator = float(event["numerator"])
            denominator = float(event["denominator"])
            if denominator <= 0 or numerator <= 0:
                continue
            split_events.append({
                "date": event_day,
                "ratio": numerator / denominator,
                "split_ratio": event.get("splitRatio"),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return bars, sorted(split_events, key=lambda event: event["date"])


def _yahoo_period_timestamp(day):
    value = datetime.combine(date.fromisoformat(day), time.min, tzinfo=timezone.utc)
    return int(value.timestamp())


def _max_ohlc_deviation_pct(twelvedata_bars, yahoo_bars):
    common = sorted(set(twelvedata_bars) & set(yahoo_bars))
    if len(common) < MIN_COMMON_SESSIONS:
        raise ValueError(
            f"Only {len(common)} common sessions; need at least {MIN_COMMON_SESSIONS}"
        )
    maximum = 0.0
    comparisons = 0
    for day in common:
        for field in OHLC_FIELDS:
            reference = yahoo_bars[day][field]
            observed = twelvedata_bars[day][field]
            deviation = abs(observed - reference) / abs(reference) * 100.0
            maximum = max(maximum, deviation)
            comparisons += 1
    if maximum > MAX_OHLC_DEVIATION_PCT:
        raise ValueError(
            f"OHLC cross-source deviation {maximum:.4f}% exceeds "
            f"{MAX_OHLC_DEVIATION_PCT:.2f}%"
        )
    return maximum, common, comparisons


def _validate_yahoo_split_event(split_events, expected_date, expected_ratio):
    for event in split_events:
        if (
            event["date"] == expected_date
            and math.isclose(event["ratio"], expected_ratio, rel_tol=0, abs_tol=1e-9)
        ):
            return event
    raise ValueError(
        f"Yahoo split event mismatch: expected {expected_ratio:g}:1 on {expected_date}"
    )


def _validate_yahoo_split_events(split_events, expected_events, start_date, end_date):
    observed = [
        event for event in split_events
        if start_date <= event["date"] <= end_date
    ]
    expected = sorted(
        (
            {"date": item["date"], "ratio": float(item["ratio"])}
            for item in expected_events
            if start_date <= item["date"] <= end_date
        ),
        key=lambda item: item["date"],
    )
    observed_pairs = [(item["date"], float(item["ratio"])) for item in observed]
    expected_pairs = [(item["date"], float(item["ratio"])) for item in expected]
    if len(observed_pairs) != len(expected_pairs):
        raise ValueError(
            f"Yahoo split-event count mismatch: expected {expected_pairs}, observed {observed_pairs}"
        )
    for observed_item, expected_item in zip(observed_pairs, expected_pairs):
        if (
            observed_item[0] != expected_item[0]
            or not math.isclose(observed_item[1], expected_item[1], rel_tol=0, abs_tol=1e-9)
        ):
            raise ValueError(
                f"Yahoo split-event mismatch: expected {expected_pairs}, observed {observed_pairs}"
            )
    return observed


def _validate_split_boundaries(twelvedata_bars, common_days, expected_events):
    boundaries = []
    for event in expected_events:
        effective = event["date"]
        pre_days = [day for day in common_days if day < effective]
        post_days = [day for day in common_days if day >= effective]
        if not pre_days or not post_days:
            raise ValueError(f"Split boundary {effective} is not covered by common sessions")
        pre_day = pre_days[-1]
        post_day = post_days[0]
        pre_close = twelvedata_bars[pre_day]["close"]
        post_close = twelvedata_bars[post_day]["close"]
        boundary_ratio = max(pre_close, post_close) / min(pre_close, post_close)
        if boundary_ratio > MAX_SPLIT_BOUNDARY_CLOSE_RATIO:
            raise ValueError(
                f"Split boundary {effective} still shows a discontinuity "
                f"({boundary_ratio:.4f}x)"
            )
        boundaries.append({
            "effective_date": effective,
            "pre_split_session": pre_day,
            "post_split_session": post_day,
            "pre_split_adjusted_close": pre_close,
            "post_split_adjusted_close": post_close,
            "split_boundary_close_ratio": round(boundary_ratio, 6),
        })
    return boundaries


def _diagnose_twelvedata_access(symbol, api_key, start_date, end_date):
    """Make one provider request to expose access errors without validating an asset."""
    # The live adapter already handles listing-filter HTTP 404 responses.
    # Request by symbol only to preserve the one-request budget; the parser
    # still requires exact symbol, NASDAQ, XNAS, USD and common-stock metadata.
    params = {
        "symbol": symbol,
        "interval": "1day", "timezone": "UTC", "adjust": "splits",
        "start_date": start_date, "end_date": end_date, "apikey": api_key,
    }
    payload = _safe_json_request(TWELVE_DATA_URL, params, f"Twelve Data {symbol}")
    bars, metadata = _parse_twelvedata_payload(payload, symbol)
    dates = sorted(bars)
    return {
        "status": "DIAGNOSTIC_ONLY", "symbol": symbol,
        "provider_metadata": metadata, "adjust_parameter": "splits",
        "bars_returned": len(bars), "first_bar_date": dates[0],
        "last_bar_date": dates[-1],
        "note": "Access diagnostic only; not split-adjustment or strategy validation.",
    }

def _audit_asset(symbol, case, api_key, start_date, end_date):
    td_params = {
        "symbol": symbol,
        "interval": "1day",
        "timezone": "UTC",
        "adjust": "splits",
        "start_date": start_date,
        "end_date": end_date,
        "apikey": api_key,
    }
    td_payload = _safe_json_request(
        TWELVE_DATA_URL, td_params, f"Twelve Data {symbol}"
    )
    td_bars, provider_metadata = _parse_twelvedata_payload(td_payload, symbol)

    yahoo_params = {
        "period1": _yahoo_period_timestamp(start_date),
        "period2": _yahoo_period_timestamp(
            (date.fromisoformat(end_date) + timedelta(days=1)).isoformat()
        ),
        "interval": "1d",
        "events": "splits",
        "includeAdjustedClose": "true",
    }
    yahoo_payload = _safe_json_request(
        YAHOO_CHART_URL.format(symbol=symbol),
        yahoo_params,
        f"Yahoo Finance {symbol}",
    )
    yahoo_bars, split_events = _parse_yahoo_payload(yahoo_payload)
    observed_events = _validate_yahoo_split_events(
        split_events,
        case["expected_splits"],
        start_date,
        end_date,
    )

    max_deviation, common_days, comparisons = _max_ohlc_deviation_pct(
        td_bars, yahoo_bars
    )
    coverage_pct = len(common_days) / max(len(td_bars), len(yahoo_bars)) * 100.0
    if len(common_days) < MIN_AUDIT_COMMON_SESSIONS:
        raise ValueError(
            f"Only {len(common_days)} common sessions; need at least "
            f"{MIN_AUDIT_COMMON_SESSIONS} for full-lookback verification"
        )
    if coverage_pct < MIN_COMMON_COVERAGE_PCT:
        raise ValueError(
            f"OHLC common-session coverage {coverage_pct:.2f}% is below "
            f"{MIN_COMMON_COVERAGE_PCT:.2f}%"
        )

    boundaries = _validate_split_boundaries(
        td_bars,
        common_days,
        observed_events,
    )
    return {
        "status": "PASS",
        "symbol": symbol,
        "lookback_start": start_date,
        "lookback_end": end_date,
        "expected_split_events": case["expected_splits"],
        "observed_split_events": observed_events,
        "official_corporate_action_sources": case["official_sources"],
        "provider_metadata": provider_metadata,
        "adjust_parameter": "splits",
        "twelvedata_bars": len(td_bars),
        "yahoo_bars": len(yahoo_bars),
        "common_sessions": len(common_days),
        "common_session_coverage_pct": round(coverage_pct, 4),
        "ohlc_comparisons": comparisons,
        "max_ohlc_deviation_pct": round(max_deviation, 6),
        "split_boundaries": boundaries,
        "twelvedata_endpoint": TWELVE_DATA_URL,
        "yahoo_endpoint": YAHOO_CHART_URL.format(symbol=symbol),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lookback-days", type=int, default=DEFAULT_LOOKBACK_DAYS)
    parser.add_argument("--diagnostic-symbol", choices=tuple(AUDIT_ASSETS))
    args = parser.parse_args()
    if not 365 <= args.lookback_days <= 3650:
        parser.error("--lookback-days must be between 365 and 3650")

    api_key = os.getenv("TWELVE_DATA_API_KEY")
    report_path = Path("twelvedata_split_adjustment_audit.json")
    run_url = None
    repository = os.getenv("GITHUB_REPOSITORY")
    run_id = os.getenv("GITHUB_RUN_ID")
    if repository and run_id:
        run_url = f"https://github.com/{repository}/actions/runs/{run_id}"

    end_day = datetime.now(timezone.utc).date() - timedelta(days=1)
    start_day = end_day - timedelta(days=args.lookback_days)
    start_date = start_day.isoformat()
    end_date = end_day.isoformat()

    report = {
        "status": "FAIL",
        "verification_status": "NOT_VERIFIED",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "evidence_source": run_url,
        "lookback_days": args.lookback_days,
        "lookback_start": start_date,
        "lookback_end": end_date,
        "twelvedata_time_series_requests_planned": 1 if args.diagnostic_symbol else len(AUDIT_ASSETS),
        "twelvedata_splits_endpoint_requests": 0,
        "scope": (
            f"Single-symbol Twelve Data access diagnostic for {args.diagnostic_symbol}; no validation or config evidence is produced."
            if args.diagnostic_symbol else
            "Full-lookback split-adjusted OHLC reconciliation for every active US stock "
            "(AAPL, MSFT, NVDA, TSLA, TTWO), including exact Yahoo split-event coverage, "
            "all OHLC fields, common-session coverage, and continuity at each split."
        ),
        "assets": {},
    }

    if not api_key:
        report["error"] = "TWELVE_DATA_API_KEY is not configured"
    elif args.diagnostic_symbol:
        try:
            report["assets"][args.diagnostic_symbol] = _diagnose_twelvedata_access(
                args.diagnostic_symbol, api_key, start_date, end_date
            )
            report["status"] = "DIAGNOSTIC_ONLY"
        except Exception as exc:
            report["assets"][args.diagnostic_symbol] = {
                "status": "DIAGNOSTIC_FAILED", "error": str(exc),
            }
    else:
        for symbol, case in AUDIT_ASSETS.items():
            try:
                report["assets"][symbol] = _audit_asset(
                    symbol, case, api_key, start_date, end_date
                )
            except Exception as exc:
                report["assets"][symbol] = {
                    "status": "FAIL",
                    "error": str(exc),
                }

        if report["assets"] and all(
            result.get("status") == "PASS"
            for result in report["assets"].values()
        ) and run_url:
            report["status"] = "PASS"
            report["verification_status"] = "INDEPENDENTLY_VERIFIED"
            report["suggested_config_evidence"] = {
                symbol: {
                    "status": "INDEPENDENTLY_VERIFIED",
                    "source": run_url,
                    "verified_at": report["verified_at"],
                    "method": (
                        f"{args.lookback_days}-day Twelve Data adjust=splits OHLC "
                        "reconciled against Yahoo split-adjusted OHLC and issuer "
                        "corporate-action history; all split events and boundaries "
                        "validated."
                    ),
                }
                for symbol in report["assets"]
            }
        elif report["assets"] and all(
            result.get("status") == "PASS"
            for result in report["assets"].values()
        ):
            report["error"] = (
                "A GitHub Actions run URL is required to create durable evidence"
            )

    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] in {"PASS", "DIAGNOSTIC_ONLY"} else 1


if __name__ == "__main__":
    sys.exit(main())
