import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from config import ASSETS
from research.twelvedata_split_adjustment_audit import (
    AUDIT_ASSETS,
    _diagnose_twelvedata_access,
    _max_ohlc_deviation_pct,
    _parse_twelvedata_payload,
    _safe_json_request,
    _parse_yahoo_payload,
    _validate_split_boundaries,
    _validate_yahoo_split_event,
    _validate_yahoo_split_events,
)


class TestTwelveDataSplitAdjustmentAudit(unittest.TestCase):

    @patch("research.twelvedata_split_adjustment_audit.requests.get")
    def test_http_error_reports_status_and_provider_message_without_request_url(self, get):
        response = Mock()
        response.status_code = 401
        response.json.return_value = {
            "code": 401,
            "status": "error",
            "message": "Invalid API key",
        }
        error = requests.HTTPError(response=response)
        get.return_value.raise_for_status.side_effect = error
        with self.assertRaisesRegex(RuntimeError, "status=401") as raised:
            _safe_json_request(
                "https://api.twelvedata.com/time_series",
                {"apikey": "secret-token"},
                "Twelve Data AAPL",
            )
        self.assertIn("Invalid API key", str(raised.exception))
        self.assertNotIn("secret-token", str(raised.exception))
        self.assertNotIn("apikey", str(raised.exception))

    @patch("research.twelvedata_split_adjustment_audit.requests.get")
    def test_http_error_redacts_api_key_and_provider_urls(self, get):
        response = Mock()
        response.status_code = 403
        response.json.return_value = {"code": 403, "message": "Denied for key secret-token; see https://provider.example/debug?token=secret-token"}
        get.return_value.raise_for_status.side_effect = requests.HTTPError(response=response)
        with self.assertRaises(RuntimeError) as raised:
            _safe_json_request("https://api.twelvedata.com/time_series", {"apikey": "secret-token"}, "Twelve Data AAPL")
        message = str(raised.exception)
        self.assertNotIn("secret-token", message)
        self.assertNotIn("https://", message)
        self.assertIn("[redacted-url]", message)

    @patch("research.twelvedata_split_adjustment_audit.requests.get")
    def test_http_200_provider_error_is_sanitised(self, get):
        get.return_value.raise_for_status.return_value = None
        get.return_value.json.return_value = {"status": "error", "code": "secret-token https://provider.example/code", "message": "Invalid key secret-token; docs https://provider.example/error"}
        with self.assertRaises(RuntimeError) as raised:
            _safe_json_request("https://api.twelvedata.com/time_series", {"apikey": "secret-token"}, "Twelve Data AAPL")
        message = str(raised.exception)
        self.assertNotIn("secret-token", message)
        self.assertNotIn("https://", message)
        self.assertIn("[redacted-url]", message)

    @patch("research.twelvedata_split_adjustment_audit.requests.get")
    def test_http_error_without_json_body_still_reports_status(self, get):
        response = Mock()
        response.status_code = 429
        response.json.side_effect = ValueError("not json")
        get.return_value.raise_for_status.side_effect = requests.HTTPError(response=response)
        with self.assertRaisesRegex(RuntimeError, "status=429"):
            _safe_json_request("https://api.twelvedata.com/time_series", {}, "Twelve Data MSFT")

    @patch("research.twelvedata_split_adjustment_audit.requests.get")
    def test_single_symbol_diagnostic_is_explicitly_not_validation(self, get):
        get.return_value.raise_for_status.return_value = None
        get.return_value.json.return_value = {
            "meta": {"symbol": "AAPL", "exchange": "NASDAQ", "mic_code": "XNAS", "type": "Common Stock", "currency": "USD"},
            "values": [
                {"datetime": "2026-12-08", "open": "100", "high": "101", "low": "99", "close": "100.5"},
                {"datetime": "2026-12-07", "open": "98", "high": "100", "low": "97", "close": "99"},
            ],
        }
        result = _diagnose_twelvedata_access("AAPL", "secret-token", "2016-12-09", "2026-12-08")
        self.assertEqual(result["status"], "DIAGNOSTIC_ONLY")
        self.assertEqual(result["bars_returned"], 2)
        self.assertEqual(result["first_bar_date"], "2026-12-07")
        self.assertEqual(result["last_bar_date"], "2026-12-08")
        self.assertIn("not split-adjustment", result["note"])
        self.assertEqual(get.call_count, 1)
        params = get.call_args.kwargs["params"]
        self.assertEqual(params["apikey"], "secret-token")
        self.assertEqual(params["symbol"], "AAPL")
        self.assertEqual(params["adjust"], "splits")
        self.assertNotIn("exchange", params)
        self.assertNotIn("mic_code", params)

    def test_parses_twelvedata_metadata_and_daily_ohlc(self):
        payload = {
            "meta": {
                "symbol": "TSLA",
                "exchange": "NASDAQ",
                "mic_code": "XNAS",
                "type": "Common Stock",
                "currency": "USD",
            },
            "values": [{
                "datetime": "2022-08-24",
                "open": "295",
                "high": "300",
                "low": "290",
                "close": "297",
            }],
        }
        bars, metadata = _parse_twelvedata_payload(payload, "TSLA")
        self.assertEqual(bars["2022-08-24"]["close"], 297.0)
        self.assertEqual(metadata["mic_code"], "XNAS")
        payload["meta"]["mic_code"] = "XNGS"
        _, metadata = _parse_twelvedata_payload(payload, "TSLA")
        self.assertEqual(metadata["mic_code"], "XNGS")
        payload["meta"]["mic_code"] = "XNDQ"
        with self.assertRaisesRegex(ValueError, "mic_code"):
            _parse_twelvedata_payload(payload, "TSLA")

    def test_rejects_wrong_twelvedata_mic(self):
        payload = {
            "meta": {
                "symbol": "TSLA",
                "exchange": "NASDAQ",
                "mic_code": "XNYS",
                "type": "Common Stock",
                "currency": "USD",
            },
            "values": [{
                "datetime": "2022-08-24",
                "open": "295",
                "high": "300",
                "low": "290",
                "close": "297",
            }],
        }
        with self.assertRaisesRegex(ValueError, "mic_code; observed_mic=XNYS"):
            _parse_twelvedata_payload(payload, "TSLA")

    def test_parses_yahoo_ohlc_and_split_event(self):
        payload = {
            "chart": {
                "error": None,
                "result": [{
                    "timestamp": [1661347800],
                    "indicators": {
                        "quote": [{
                            "open": [295.0],
                            "high": [300.0],
                            "low": [290.0],
                            "close": [297.0],
                        }]
                    },
                    "events": {
                        "splits": {
                            "1661385600": {
                                "date": 1661385600,
                                "numerator": 3,
                                "denominator": 1,
                                "splitRatio": "3:1",
                            }
                        }
                    },
                }],
            }
        }
        bars, events = _parse_yahoo_payload(payload)
        self.assertEqual(len(bars), 1)
        self.assertEqual(events[0]["ratio"], 3.0)
        self.assertEqual(events[0]["date"], "2022-08-25")

    def test_validates_expected_split_date_and_ratio(self):
        events = [{"date": "2022-08-25", "ratio": 3.0}]
        self.assertEqual(
            _validate_yahoo_split_event(events, "2022-08-25", 3.0),
            events[0],
        )
        with self.assertRaisesRegex(ValueError, "split event mismatch"):
            _validate_yahoo_split_event(events, "2022-08-25", 10.0)

    def test_audit_covers_every_enabled_us_stock(self):
        enabled_us_stocks = {
            symbol for symbol, config in ASSETS.items()
            if config.get("enabled") is True
            and config.get("type") == "STOCK"
        }
        self.assertEqual(set(AUDIT_ASSETS), enabled_us_stocks)

    def test_full_lookback_split_events_match_expected_issuer_events(self):
        observed_by_symbol = {
            "AAPL": [{"date": "2020-08-31", "ratio": 4.0}],
            "TSLA": [
                {"date": "2020-08-31", "ratio": 5.0},
                {"date": "2022-08-25", "ratio": 3.0},
            ],
            "NVDA": [{"date": "2021-07-20", "ratio": 4.0}, {"date": "2024-06-10", "ratio": 10.0}],
            "MSFT": [],
            "TTWO": [],
        }
        for symbol, expected_observed in observed_by_symbol.items():
            expected = AUDIT_ASSETS[symbol]["expected_splits"]
            selected = _validate_yahoo_split_events(
                expected_observed,
                expected,
                "2016-12-01",
                "2026-12-08",
            )
            self.assertEqual(len(selected), len(expected))

    def test_rejects_missing_or_unexpected_split_events(self):
        with self.assertRaisesRegex(ValueError, "count mismatch"):
            _validate_yahoo_split_events(
                [], AUDIT_ASSETS["AAPL"]["expected_splits"],
                "2016-12-01", "2026-12-08",
            )
        with self.assertRaisesRegex(ValueError, "count mismatch"):
            _validate_yahoo_split_events(
                [{"date": "2020-08-31", "ratio": 4.0}],
                AUDIT_ASSETS["MSFT"]["expected_splits"],
                "2016-12-01", "2026-12-08",
            )

    def test_split_event_outside_requested_lookback_is_not_required(self):
        self.assertEqual(
            _validate_yahoo_split_events(
                [{"date": "2020-08-31", "ratio": 4.0}],
                AUDIT_ASSETS["AAPL"]["expected_splits"],
                "2021-01-01",
                "2026-12-08",
            ),
            [],
        )

    def test_split_boundary_requires_continuous_adjusted_prices(self):
        bars = {
            "2020-08-28": {"open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0},
            "2020-08-31": {"open": 101.0, "high": 103.0, "low": 100.0, "close": 102.0},
        }
        result = _validate_split_boundaries(
            bars, list(bars),
            [{"date": "2020-08-31", "ratio": 4.0}],
        )
        self.assertEqual(len(result), 1)
        unadjusted = dict(bars)
        unadjusted["2020-08-31"] = {
            "open": 25.0, "high": 26.0, "low": 24.0, "close": 25.5
        }
        with self.assertRaisesRegex(ValueError, "discontinuity"):
            _validate_split_boundaries(
                unadjusted, list(unadjusted),
                [{"date": "2020-08-31", "ratio": 4.0}],
            )

    def test_manual_workflow_confirmation_is_a_valid_unescaped_expression(self):
        workflow = (
            Path(__file__).resolve().parents[1]
            / ".github"
            / "workflows"
            / "twelvedata_split_adjustment_audit.yml"
        ).read_text(encoding="utf-8")
        expression_start = "$" + "{{"
        self.assertIn("if: " + expression_start + " inputs.confirm_api_usage != true }}", workflow)
        self.assertIn("if: " + expression_start + " inputs.confirm_api_usage == true }}", workflow)
        self.assertNotIn(chr(92) + expression_start, workflow)
        self.assertIn("five Twelve Data daily requests", workflow)
        self.assertIn("--lookback-days 3650", workflow)
        self.assertIn("default: false", workflow)

    def test_compares_all_ohlc_fields(self):
        td = {
            "2022-08-24": {
                "open": 295.0, "high": 300.0, "low": 290.0, "close": 297.0
            },
            "2022-08-25": {
                "open": 296.0, "high": 301.0, "low": 291.0, "close": 298.0
            },
            "2022-08-26": {
                "open": 297.0, "high": 302.0, "low": 292.0, "close": 299.0
            },
            "2022-08-29": {
                "open": 298.0, "high": 303.0, "low": 293.0, "close": 300.0
            },
        }
        yahoo = {day: dict(values) for day, values in td.items()}
        deviation, common, comparisons = _max_ohlc_deviation_pct(td, yahoo)
        self.assertEqual(deviation, 0.0)
        self.assertEqual(len(common), 4)
        self.assertEqual(comparisons, 16)

    def test_rejects_ohlc_mismatch_even_if_close_matches(self):
        td = {
            f"2022-08-{day}": {
                "open": 295.0, "high": 300.0, "low": 290.0, "close": 297.0
            }
            for day in ("22", "23", "24", "25")
        }
        yahoo = {day: dict(values) for day, values in td.items()}
        yahoo["2022-08-24"]["low"] = 280.0
        with self.assertRaisesRegex(ValueError, "OHLC cross-source deviation"):
            _max_ohlc_deviation_pct(td, yahoo)
