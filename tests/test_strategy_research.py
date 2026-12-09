import unittest

import pandas as pd

import backtest_v3 as bt

from strategy_research import (
    _chronological_period_bounds,
    _out_of_sample_trades,
    _research_window_trades,
    _truncate_history_to_validation,
    _minimum_research_bars,
    _walk_forward_rows,
    _snapshot_coverage,
    _broker_cost_sensitivity_rows,
    _history_calendar_coverage,
    _synchronized_oos_trades,
    _portfolio_allocated_cost_trades,
    _net_portfolio_cost_scenarios,
    mtf_daily_price_confirmed_pullback,
    daily_swing_trend_pullback,
    daily_swing_ema_reclaim,
    daily_swing_donchian_breakout,
    daily_swing_volume_confirmed_breakout,
    mtf_daily_volume_confirmed_breakout,
    _asset_class_universes,
    _net_rr_trade_diagnostic_rows,
    _synchronized_validation_entry_candidates,
    _synchronized_development_entry_candidates,
)


class TestAssetClassUniverseIsolation(unittest.TestCase):

    def test_separates_stocks_and_crypto_without_mixing_etfs(self):
        groups = _asset_class_universes(
            ["AAPL", "BTC", "CSPX", "ETH", "MSFT"],
            assets_config={
                "AAPL": {"type": "STOCK"},
                "BTC": {"type": "CRYPTO"},
                "CSPX": {"type": "ETF"},
                "ETH": {"type": "CRYPTO"},
                "MSFT": {"type": "STOCK"},
            },
        )
        self.assertEqual(groups, {
            "US_STOCKS": ["AAPL", "MSFT"],
            "CRYPTO": ["BTC", "ETH"],
        })


class TestDailyPriceConfirmedMtfStrategy(unittest.TestCase):

    def test_daily_price_filter_blocks_when_completed_daily_close_is_below_ema200(self):
        data = pd.DataFrame([{
            "DAILY_TREND_UP": True,
            "DAILY_PRICE_ABOVE_EMA200": False,
        }])
        result = mtf_daily_price_confirmed_pullback(data, "AAPL", "15m")
        self.assertEqual(result["action"], "NO TRADE")

    def test_daily_price_filter_blocks_non_intraday_timeframe(self):
        data = pd.DataFrame([{
            "DAILY_TREND_UP": True,
            "DAILY_PRICE_ABOVE_EMA200": True,
        }])
        result = mtf_daily_price_confirmed_pullback(data, "AAPL", "1d")
        self.assertEqual(result["action"], "NO TRADE")


class TestDailySwingTrendPullback(unittest.TestCase):

    def test_daily_swing_accepts_completed_daily_pullback_reclaim(self):
        data = pd.DataFrame([
            {
                "Close": 99.0, "Low": 98.5, "EMA20": 100.0,
                "EMA50": 95.0, "EMA200": 90.0, "RSI": 48.0,
                "MACD": 0.2, "MACD_SIGNAL": 0.3,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            },
            {
                "Close": 102.0, "Low": 100.0, "EMA20": 101.0,
                "EMA50": 96.0, "EMA200": 90.5, "RSI": 54.0,
                "MACD": 0.5, "MACD_SIGNAL": 0.4,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            },
        ])
        result = daily_swing_trend_pullback(data, "AAPL", "1d", index=1)
        self.assertEqual(result["action"], "BUY CANDIDATE")
        self.assertEqual(result["timeframe"], "1d")
        self.assertFalse(result["tradable"])
        self.assertFalse(result["validated"])

    def test_daily_swing_rejects_intraday_and_weak_trend(self):
        data = pd.DataFrame([
            {
                "Close": 99.0, "Low": 98.5, "EMA20": 100.0,
                "EMA50": 95.0, "EMA200": 90.0, "RSI": 48.0,
                "MACD": 0.2, "MACD_SIGNAL": 0.3,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            },
            {
                "Close": 102.0, "Low": 100.0, "EMA20": 101.0,
                "EMA50": 89.0, "EMA200": 90.5, "RSI": 54.0,
                "MACD": 0.5, "MACD_SIGNAL": 0.4,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            },
        ])
        self.assertEqual(
            daily_swing_trend_pullback(data, "AAPL", "15m", index=1)["action"],
            "NO TRADE",
        )
        self.assertEqual(
            daily_swing_trend_pullback(data, "AAPL", "1d", index=1)["action"],
            "NO TRADE",
        )


class TestDailySwingEmaReclaim(unittest.TestCase):

    def test_daily_price_reclaim_does_not_require_rsi_or_macd(self):
        data = pd.DataFrame([
            {
                "Close": 99.0, "Low": 98.5, "EMA20": 100.0,
                "EMA50": 95.0, "EMA200": 90.0,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            },
            {
                "Close": 102.0, "Low": 100.0, "EMA20": 101.0,
                "EMA50": 96.0, "EMA200": 90.5,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            },
        ])
        result = daily_swing_ema_reclaim(data, "AAPL", "1d", index=1)
        self.assertEqual(result["action"], "BUY CANDIDATE")
        self.assertFalse(result["tradable"])
        self.assertFalse(result["validated"])

    def test_daily_price_reclaim_rejects_wrong_timeframe_or_trend(self):
        data = pd.DataFrame([
            {
                "Close": 99.0, "Low": 98.5, "EMA20": 100.0,
                "EMA50": 95.0, "EMA200": 90.0,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            },
            {
                "Close": 102.0, "Low": 100.0, "EMA20": 101.0,
                "EMA50": 89.0, "EMA200": 90.5,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            },
        ])
        self.assertEqual(
            daily_swing_ema_reclaim(data, "AAPL", "15m", index=1)["action"],
            "NO TRADE",
        )
        self.assertEqual(
            daily_swing_ema_reclaim(data, "AAPL", "1d", index=1)["action"],
            "NO TRADE",
        )


class TestDailySwingDonchianBreakout(unittest.TestCase):

    def _history(self, close=110.0, ema50=104.0, ema200=100.0):
        rows = [
            {
                "High": 105.0, "Close": 103.0,
                "EMA50": 102.0, "EMA200": 100.0,
                "ATR": 2.0, "ATR_PERCENT": 2.0,
            }
            for _ in range(20)
        ]
        rows.append({
            "High": 120.0, "Close": close,
            "EMA50": ema50, "EMA200": ema200,
            "ATR": 2.0, "ATR_PERCENT": 2.0,
        })
        return pd.DataFrame(rows)

    def test_daily_breakout_uses_only_prior_twenty_completed_highs(self):
        result = daily_swing_donchian_breakout(
            self._history(), "AAPL", "1d", index=20
        )
        self.assertEqual(result["action"], "BUY CANDIDATE")
        self.assertEqual(result["timeframe"], "1d")
        self.assertFalse(result["tradable"])
        self.assertFalse(result["validated"])

    def test_current_candle_high_cannot_create_its_own_breakout(self):
        data = self._history(close=104.0)
        self.assertGreater(data.iloc[20]["High"], 105.0)
        result = daily_swing_donchian_breakout(
            data, "AAPL", "1d", index=20
        )
        self.assertEqual(result["action"], "NO TRADE")

    def test_daily_breakout_rejects_wrong_timeframe_and_weak_trend(self):
        data = self._history()
        self.assertEqual(
            daily_swing_donchian_breakout(data, "AAPL", "15m", index=20)["action"],
            "NO TRADE",
        )
        weak = self._history(ema50=99.0, ema200=100.0)
        self.assertEqual(
            daily_swing_donchian_breakout(weak, "AAPL", "1d", index=20)["action"],
            "NO TRADE",
        )

    def test_daily_breakout_requires_twenty_valid_prior_bars(self):
        short = self._history().iloc[:20]
        self.assertEqual(
            daily_swing_donchian_breakout(short, "AAPL", "1d", index=19)["action"],
            "NO TRADE",
        )


def _daily_volume_candidate_frame():
    rows = [
        {
            "Close": 103.0, "EMA50": 102.0, "EMA200": 100.0,
            "ATR": 2.0, "ATR_PERCENT": 2.0, "HIGH20": 105.0,
            "RELATIVE_VOLUME": 1.8,
        }
        for _ in range(20)
    ]
    rows.append({
        "Close": 110.0, "EMA50": 104.0, "EMA200": 100.0,
        "ATR": 2.0, "ATR_PERCENT": 2.0, "HIGH20": 105.0,
        "RELATIVE_VOLUME": 1.8,
    })
    data = pd.DataFrame(rows)
    data["Volume"] = 100.0
    data.attrs.update({
        "volume_quality": "available",
        "volume_column_present": True,
        "volume_zero_count_before_normalization": 0,
        "volume_positive_count_before_normalization": len(data),
        "volume_invalid_count_before_normalization": 0,
    })
    return data


def _mtf_volume_candidate_frame():
    data = pd.DataFrame([{
        "DAILY_TREND_UP": True,
        "DAILY_PRICE_ABOVE_EMA200": True,
        "Close": 110.0, "EMA20": 108.0, "EMA50": 105.0,
        "RSI": 60.0, "MACD": 2.0, "MACD_SIGNAL": 1.0,
        "ATR": 2.0, "ATR_PERCENT": 2.0, "HIGH20": 107.0,
        "RELATIVE_VOLUME": 1.8, "Volume": 100.0,
    }])
    data.attrs.update({
        "volume_quality": "available",
        "volume_column_present": True,
        "volume_zero_count_before_normalization": 0,
        "volume_positive_count_before_normalization": 1,
        "volume_invalid_count_before_normalization": 0,
    })
    return data


class TestVolumeConfirmedBreakouts(unittest.TestCase):

    def test_daily_volume_breakout_accepts_valid_truncated_source_frame(self):
        data = _daily_volume_candidate_frame()
        # The persisted provenance describes the full 30-row source, while
        # this research frame has been truncated to 21 rows before holdout.
        data.attrs["volume_source_row_count"] = 30
        data.attrs["volume_positive_count_before_normalization"] = 30
        result = daily_swing_volume_confirmed_breakout(
            data, "AAPL", "1d", index=20
        )
        self.assertEqual(result["action"], "BUY CANDIDATE")

    def test_daily_volume_breakout_requires_trend_breakout_and_volume(self):
        data = _daily_volume_candidate_frame()
        result = daily_swing_volume_confirmed_breakout(
            data, "AAPL", "1d", index=20
        )
        self.assertEqual(result["action"], "BUY CANDIDATE")
        self.assertFalse(result["tradable"])
        self.assertFalse(result["validated"])

        data.loc[20, "RELATIVE_VOLUME"] = 1.49
        blocked = daily_swing_volume_confirmed_breakout(
            data, "AAPL", "1d", index=20
        )
        self.assertEqual(blocked["action"], "NO TRADE")

    def test_daily_volume_breakout_rejects_wrong_timeframe_and_weak_trend(self):
        rows = [
            {
                "Close": 103.0, "EMA50": 102.0, "EMA200": 100.0,
                "ATR": 2.0, "ATR_PERCENT": 2.0, "HIGH20": 105.0,
                "RELATIVE_VOLUME": 1.8,
            }
            for _ in range(20)
        ]
        rows.append({
            "Close": 110.0, "EMA50": 99.0, "EMA200": 100.0,
            "ATR": 2.0, "ATR_PERCENT": 2.0, "HIGH20": 105.0,
            "RELATIVE_VOLUME": 1.8,
        })
        data = pd.DataFrame(rows)
        self.assertEqual(
            daily_swing_volume_confirmed_breakout(
                data, "AAPL", "15m", index=20
            )["action"],
            "NO TRADE",
        )
        self.assertEqual(
            daily_swing_volume_confirmed_breakout(
                data, "AAPL", "1d", index=20
            )["action"],
            "NO TRADE",
        )

    def test_mtf_volume_breakout_requires_daily_context_and_volume(self):
        data = _mtf_volume_candidate_frame()
        result = mtf_daily_volume_confirmed_breakout(
            data, "AAPL", "15m", index=0
        )
        self.assertEqual(result["action"], "BUY CANDIDATE")
        self.assertFalse(result["tradable"])
        self.assertFalse(result["validated"])

        data.loc[0, "DAILY_PRICE_ABOVE_EMA200"] = False
        blocked = mtf_daily_volume_confirmed_breakout(
            data, "AAPL", "15m", index=0
        )
        self.assertEqual(blocked["action"], "NO TRADE")

        data.loc[0, "DAILY_PRICE_ABOVE_EMA200"] = True
        data.loc[0, "RELATIVE_VOLUME"] = 1.0
        blocked = mtf_daily_volume_confirmed_breakout(
            data, "AAPL", "15m", index=0
        )
        self.assertEqual(blocked["action"], "NO TRADE")

    def test_mtf_volume_breakout_rejects_daily_timeframe(self):
        data = pd.DataFrame([{
            "DAILY_TREND_UP": True,
            "DAILY_PRICE_ABOVE_EMA200": True,
        }])
        self.assertEqual(
            mtf_daily_volume_confirmed_breakout(
                data, "AAPL", "1d", index=0
            )["action"],
            "NO TRADE",
        )


    def test_volume_breakouts_reject_untrusted_or_inconsistent_provenance(self):
        invalid_cases = (
            ({}, [100.0] * 21),
            ({
                "volume_quality": "all_zero",
                "volume_column_present": True,
                "volume_zero_count_before_normalization": 21,
                "volume_positive_count_before_normalization": 0,
                "volume_invalid_count_before_normalization": 0,
            }, [0.0] * 21),
            ({
                "volume_quality": "missing_column",
                "volume_column_present": False,
                "volume_zero_count_before_normalization": 0,
                "volume_positive_count_before_normalization": 21,
                "volume_invalid_count_before_normalization": 0,
            }, [100.0] * 21),
            ({
                "volume_quality": "invalid_or_missing_values",
                "volume_column_present": True,
                "volume_zero_count_before_normalization": 0,
                "volume_positive_count_before_normalization": 20,
                "volume_invalid_count_before_normalization": 1,
            }, [100.0] * 21),
            ({
                "volume_quality": "not_recorded",
                "volume_column_present": True,
                "volume_zero_count_before_normalization": 0,
                "volume_positive_count_before_normalization": 21,
                "volume_invalid_count_before_normalization": 0,
            }, [100.0] * 21),
            ({
                "volume_quality": "available",
                "volume_column_present": True,
                "volume_zero_count_before_normalization": 0,
                "volume_positive_count_before_normalization": 20,
                "volume_invalid_count_before_normalization": 0,
            }, [0.0] + [100.0] * 20),
        )

        for metadata, volumes in invalid_cases:
            with self.subTest(metadata=metadata):
                daily = _daily_volume_candidate_frame()
                daily["Volume"] = volumes
                daily.attrs.clear()
                daily.attrs.update(metadata)
                daily_result = daily_swing_volume_confirmed_breakout(
                    daily, "AAPL", "1d", index=20
                )
                self.assertEqual(daily_result["action"], "NO TRADE")

                mtf = _mtf_volume_candidate_frame()
                mtf_volume = float(volumes[-1])
                mtf["Volume"] = [mtf_volume]
                mtf_metadata = dict(metadata)
                if metadata.get("volume_quality") == "all_zero":
                    mtf_metadata["volume_zero_count_before_normalization"] = 1
                    mtf_metadata["volume_positive_count_before_normalization"] = 0
                elif (
                    metadata.get("volume_quality") == "invalid_or_missing_values"
                    or (
                        metadata.get("volume_positive_count_before_normalization") is not None
                        and metadata.get("volume_positive_count_before_normalization")
                        + metadata.get("volume_zero_count_before_normalization", 0) != 21
                    )
                ):
                    mtf_metadata["volume_zero_count_before_normalization"] = 0
                    mtf_metadata["volume_positive_count_before_normalization"] = 0
                elif metadata.get("volume_positive_count_before_normalization") is not None:
                    mtf_metadata["volume_zero_count_before_normalization"] = int(mtf_volume == 0)
                    mtf_metadata["volume_positive_count_before_normalization"] = int(mtf_volume > 0)
                mtf.attrs.clear()
                mtf.attrs.update(mtf_metadata)
                mtf_result = mtf_daily_volume_confirmed_breakout(
                    mtf, "AAPL", "15m", index=0
                )
                self.assertEqual(mtf_result["action"], "NO TRADE")

    def test_volume_breakouts_positive_volume_control_is_accepted(self):
        daily = _daily_volume_candidate_frame()
        self.assertEqual(
            daily_swing_volume_confirmed_breakout(
                daily, "AAPL", "1d", index=20
            )["action"],
            "BUY CANDIDATE",
        )
        mtf = _mtf_volume_candidate_frame()
        self.assertEqual(
            mtf_daily_volume_confirmed_breakout(
                mtf, "AAPL", "15m", index=0
            )["action"],
            "BUY CANDIDATE",
        )

class TestCommonCalendarOutOfSampleSplit(unittest.TestCase):



    def test_synchronized_oos_trades_excludes_trade_exit_after_window(self):
        trades = [
            {"timeframe": "15m", "entry_time": "2025-01-20T00:00:00Z",
             "exit_time": "2025-01-25T00:00:00Z"},
            {"timeframe": "15m", "entry_time": "2025-01-20T00:00:00Z",
             "exit_time": "2025-02-02T00:00:00Z"},
        ]
        selected = _synchronized_oos_trades(
            trades, "15m", "2025-01-01T00:00:00Z", "2025-01-31T00:00:00Z"
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["exit_time"], "2025-01-25T00:00:00Z")

    def test_portfolio_allocated_cost_trades_use_actual_scaled_quantity(self):
        source = [{
            "asset": "BTC", "timeframe": "15m",
            "entry_time": "2025-01-20T00:00:00Z",
            "exit_time": "2025-01-21T00:00:00Z",
            "entry": 100000.0, "exit": 101000.0,
            "hypothetical_quantity": 0.01,
            "hypothetical_risk_budget_usd": 10.0,
            "hypothetical_gross_pnl_usd": 10.0,
        }]
        accepted = [{
            "asset": "BTC", "timeframe": "15m",
            "entry_time": "2025-01-20T00:00:00+00:00",
            "exit_time": "2025-01-21T00:00:00+00:00",
            "quantity": 0.002, "allocated_risk_usd": 2.0,
            "realized_pnl_usd": 2.0, "notional_usd": 200.0,
            "allocation_factor": 0.2,
        }]
        scaled = _portfolio_allocated_cost_trades(source, accepted)
        self.assertEqual(len(scaled), 1)
        self.assertAlmostEqual(scaled[0]["hypothetical_quantity"], 0.002)
        self.assertAlmostEqual(scaled[0]["hypothetical_risk_budget_usd"], 2.0)
        self.assertAlmostEqual(scaled[0]["hypothetical_gross_pnl_usd"], 2.0)
        self.assertAlmostEqual(scaled[0]["portfolio_allocated_notional_usd"], 200.0)
        cost_rows = _broker_cost_sensitivity_rows(
            scaled,
            assets_config={"BTC": {"type": "CRYPTO", "currency": "USD"}},
            spread_bps_values=(0,),
        )
        etoro = next(
            row for row in cost_rows
            if row["venue"] == "ETORO_REAL"
            and row["fee_mode"] == "published_fee_scenario"
        )
        self.assertAlmostEqual(etoro["commission_scenario_usd"], 4.02)

    def test_synchronized_oos_trades_uses_shared_timeframe_midpoint_and_bounds(self):
        trades = [
            {"timeframe": "15m", "entry_time": "2025-01-05T00:00:00Z",
             "exit_time": "2025-01-06T00:00:00Z", "result_R": 1.0},
            {"timeframe": "15m", "entry_time": "2025-01-20T00:00:00Z",
             "exit_time": "2025-01-21T00:00:00Z", "result_R": 2.0},
            {"timeframe": "15m", "entry_time": "2025-01-28T00:00:00Z",
             "exit_time": "2025-01-29T00:00:00Z", "result_R": 99.0},
            {"timeframe": "1d", "entry_time": "2025-01-20T00:00:00Z",
             "exit_time": "2025-01-22T00:00:00Z", "result_R": 3.0},
            {"timeframe": "15m", "entry_time": "2025-02-01T00:00:00Z",
             "exit_time": "2025-02-02T00:00:00Z", "result_R": 4.0},
        ]
        selected = _synchronized_oos_trades(
            trades, "15m", "2025-01-01T00:00:00Z", "2025-01-31T00:00:00Z"
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["result_R"], 2.0)

    def test_history_calendar_coverage_detects_non_overlapping_series(self):
        assets = [("BTC", "BTC"), ("CSPX", "CSPX")]
        _, summary = _history_calendar_coverage(
            {
                ("BTC", "15m"): ("2025-01-01T00:00:00Z", "2025-12-31T00:00:00Z"),
                ("CSPX", "15m"): ("2026-01-01T00:00:00Z", "2026-10-01T00:00:00Z"),
                ("BTC", "1d"): ("2025-01-01T00:00:00Z", "2025-12-31T00:00:00Z"),
                ("CSPX", "1d"): ("2025-01-01T00:00:00Z", "2025-12-31T00:00:00Z"),
            },
            assets, ("15m", "1d"),
        )
        self.assertFalse(summary["by_timeframe"]["15m"]["common_window_exists"])
        self.assertTrue(summary["by_timeframe"]["1d"]["common_window_exists"])
        self.assertEqual(summary["all_timeframes"]["status"], "NO_COMMON_CALENDAR_WINDOW")

    def test_history_calendar_coverage_reports_shared_window_and_missing_pair(self):
        rows, summary = _history_calendar_coverage(
            {
                ("BTC", "15m"): ("2025-01-01T00:00:00Z", "2025-12-31T00:00:00Z"),
                ("CSPX", "15m"): ("2025-03-01T00:00:00Z", "2025-10-01T00:00:00Z"),
            },
            [("BTC", "BTC"), ("CSPX", "CSPX"), ("SOL", "SOL")],
            ("15m",),
        )
        result = summary["all_timeframes"]
        self.assertEqual(result["status"], "PARTIAL_UNIVERSE")
        self.assertEqual(result["common_start_utc"], "2025-03-01T00:00:00+00:00")
        self.assertEqual(result["common_end_utc"], "2025-10-01T00:00:00+00:00")
        self.assertEqual(result["missing_history_bounds"], [
            {"asset": "SOL", "timeframe": "15m"}
        ])
        self.assertEqual(len(rows), 3)

    def test_snapshot_coverage_explicitly_reports_missing_universe_pair(self):
        assets = [(name, name) for name in ("BTC", "SOL")]
        rows, summary = _snapshot_coverage(
            assets,
            ("15m", "1d"),
            [
                {"asset": "BTC", "timeframe": "15m"},
                {"asset": "BTC", "timeframe": "1d"},
                {"asset": "SOL", "timeframe": "1d"},
            ],
        )
        self.assertEqual(summary["status"], "PARTIAL")
        self.assertEqual(summary["expected_combinations"], 4)
        self.assertEqual(summary["available_combinations"], 3)
        self.assertEqual(
            summary["missing_combinations"],
            [{"asset": "SOL", "timeframe": "15m"}],
        )
        missing = [row for row in rows if row["status"] == "MISSING"]
        self.assertEqual(
            missing,
            [{"asset": "SOL", "timeframe": "15m", "status": "MISSING"}],
        )

    def test_snapshot_coverage_rejects_duplicate_manifest_entries(self):
        with self.assertRaisesRegex(ValueError, "Duplicate snapshot"):
            _snapshot_coverage(
                [("BTC", "BTC")],
                ("15m",),
                [
                    {"asset": "BTC", "timeframe": "15m"},
                    {"asset": "BTC", "timeframe": "15m"},
                ],
            )

    def test_net_portfolio_hybrid_uses_single_usdc_fee_proxy(self):
        scenarios = {
            name: (model, note)
            for name, model, note in _net_portfolio_cost_scenarios()
        }

        self.assertEqual(
            set(scenarios),
            {
                "ETORO_REAL_STOCK_1USD_CRYPTO_1PCT",
                "ETORO_REAL_STOCK_2USD_CRYPTO_1PCT",
                "ETORO_STOCKS_BITVAVO_USDC_0P05PCT_STOCK_1USD",
                "ETORO_STOCKS_BITVAVO_USDC_0P05PCT_STOCK_2USD",
            },
        )
        low_stock, low_note = scenarios["ETORO_REAL_STOCK_1USD_CRYPTO_1PCT"]
        high_stock, high_note = scenarios["ETORO_REAL_STOCK_2USD_CRYPTO_1PCT"]
        hybrid, hybrid_note = scenarios[
            "ETORO_STOCKS_BITVAVO_USDC_0P05PCT_STOCK_1USD"
        ]
        hybrid_high, hybrid_high_note = scenarios[
            "ETORO_STOCKS_BITVAVO_USDC_0P05PCT_STOCK_2USD"
        ]

        self.assertEqual(low_stock["stock_fee_per_side_usd"], 1.0)
        self.assertEqual(high_stock["stock_fee_per_side_usd"], 2.0)
        self.assertEqual(hybrid["stock_fee_per_side_usd"], 1.0)
        self.assertEqual(hybrid["venue"], "HYBRID_ETORO_BITVAVO_USDC")
        self.assertEqual(hybrid_high["venue"], "HYBRID_ETORO_BITVAVO_USDC")
        self.assertEqual(hybrid_high["stock_fee_per_side_usd"], 2.0)
        self.assertIn("lower-fee", low_note)
        self.assertIn("upper-fee", high_note)
        self.assertEqual(
            hybrid["crypto_rate_by_asset"],
            {"BTC": 0.0005, "ETH": 0.0005, "SOL": 0.0005, "XRP": 0.0005},
        )
        self.assertEqual(
            hybrid_high["crypto_rate_by_asset"],
            hybrid["crypto_rate_by_asset"],
        )
        self.assertIn("not a maker/taker comparison", hybrid_note)
        self.assertIn("not a maker/taker comparison", hybrid_high_note)
        self.assertNotIn("XLM", hybrid["crypto_rate_by_asset"])
        self.assertNotIn("EUR", " ".join(scenarios))
        for _, note in scenarios.values():
            self.assertNotIn("EUR", note)


    def test_broker_cost_sensitivity_models_published_fee_scenarios(self):
        assets = {
            "AAPL": {"type": "STOCK", "currency": "USD"},
            "BTC": {"type": "CRYPTO", "currency": "USD"},
        }
        stock = {
            "strategy": "mtf",
            "asset": "AAPL",
            "timeframe": "15m",
            "entry_time": "2026-01-01T10:00:00Z",
            "exit_time": "2026-01-01T11:00:00Z",
            "entry": 100.0,
            "exit": 110.0,
            "hypothetical_quantity": 1.0,
            "hypothetical_risk_budget_usd": 5.0,
            "hypothetical_gross_pnl_usd": 10.0,
        }
        crypto = {
            **stock,
            "asset": "BTC",
            "entry": 100.0,
            "exit": 110.0,
        }
        rows = _broker_cost_sensitivity_rows(
            [stock, crypto], assets_config=assets, spread_bps_values=(0,)
        )
        lookup = {(row["asset"], row["venue"], row["fee_mode"]): row for row in rows}
        self.assertEqual(lookup[("AAPL", "ETORO_REAL", "published_fee_scenario")]["commission_scenario_usd"], 2.0)
        self.assertEqual(lookup[("AAPL", "ETORO_REAL", "published_fee_scenario_upper_bound")]["commission_scenario_usd"], 4.0)
        self.assertEqual(lookup[("AAPL", "XTB_OMI", "zero_commission_conditional")]["commission_scenario_usd"], 0.0)
        self.assertEqual(lookup[("AAPL", "XTB_OMI", "zero_commission_conditional")]["broker_symbol"], "AAPL.US")
        self.assertEqual(lookup[("BTC", "ETORO_REAL", "published_fee_scenario")]["commission_scenario_usd"], 2.1)
        self.assertTrue(all(row["venue"] != "BITVAVO_SPOT" for row in rows))
        self.assertTrue(all("/EUR" not in str(row["broker_symbol"]) for row in rows))

    def test_broker_cost_sensitivity_spread_is_separate_and_xtb_threshold_fails_closed(self):
        assets = {"AAPL": {"type": "STOCK", "currency": "USD"}}
        trade = {
            "strategy": "baseline",
            "asset": "AAPL",
            "timeframe": "15m",
            "entry_time": "2026-01-01T10:00:00Z",
            "exit_time": "2026-01-01T11:00:00Z",
            "entry": 100.0,
            "exit": 110.0,
            "hypothetical_quantity": 1.0,
            "hypothetical_risk_budget_usd": 5.0,
            "hypothetical_gross_pnl_usd": 10.0,
        }
        rows = _broker_cost_sensitivity_rows(
            [trade], assets_config=assets, spread_bps_values=(10,)
        )
        xtb = next(row for row in rows if row["venue"] == "XTB_OMI")
        self.assertAlmostEqual(xtb["spread_scenario_usd"], 0.105)
        self.assertFalse(xtb["historical_spread_verified"])

        large = dict(trade, hypothetical_quantity=1000.0)
        blocked = _broker_cost_sensitivity_rows(
            [large], assets_config=assets, spread_bps_values=(0,)
        )
        xtb_blocked = next(row for row in blocked if row["venue"] == "XTB_OMI")
        self.assertEqual(
            xtb_blocked["scenario_status"],
            "NOT_PRICED_XTB_ZERO_COMMISSION_CONDITION_NOT_MET",
        )
        self.assertIsNone(xtb_blocked["scenario_net_total_R"])

    def test_naive_history_bounds_are_interpreted_as_utc(self):
        bounds = _chronological_period_bounds(
            "2025-01-01 00:00:00",
            "2026-01-01 00:00:00",
        )
        self.assertIsNotNone(bounds)
        start, development_end, end, folds = bounds
        validation_end = folds[-1][1]
        self.assertEqual(str(start.tz), "UTC")
        self.assertEqual(str(end.tz), "UTC")
        self.assertEqual(len(folds), 3)
        self.assertEqual(development_end, start + (end - start) * 0.5)
        self.assertEqual(validation_end, start + (end - start) * 0.85)
        self.assertLess(validation_end, end)

    def test_research_window_requires_indicator_warmup_and_forward_bars(self):
        self.assertEqual(_minimum_research_bars("15m"), 252)
        self.assertEqual(_minimum_research_bars("1d"), 280)
        with self.assertRaisesRegex(ValueError, "Unsupported research timeframe"):
            _minimum_research_bars("5m")

    def test_history_dataframe_is_truncated_before_locked_holdout(self):
        index = pd.date_range(
            "2025-01-01T00:00:00Z", periods=100, freq="D"
        )
        frame = pd.DataFrame({"Close": range(100)}, index=index)

        truncated, source_bounds, validation_end = (
            _truncate_history_to_validation(frame)
        )

        self.assertEqual(source_bounds, (index[0], index[-1]))
        self.assertEqual(validation_end, index[0] + (index[-1] - index[0]) * 0.85)
        self.assertGreater(len(truncated), 0)
        self.assertLess(len(truncated), len(frame))
        self.assertLess(truncated.index[-1], validation_end)
        self.assertEqual(truncated.index[0], index[0])

    def test_oos_cutoff_uses_full_history_not_first_or_last_trade(self):
        bounds = _chronological_period_bounds(
            "2025-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        )
        _, development_end, _, folds = bounds
        validation_end = folds[-1][1]
        trades = [
            {"entry_time": "2025-01-02T00:00:00Z",
             "exit_time": "2025-01-03T00:00:00Z", "result_R": 1.0},
            {"entry_time": "2025-10-30T00:00:00Z",
             "exit_time": "2025-10-31T00:00:00Z", "result_R": 2.0},
            {"entry_time": "2025-12-30T00:00:00Z",
             "exit_time": "2025-12-31T00:00:00Z", "result_R": -1.0},
        ]
        selected = _out_of_sample_trades(
            trades, "2025-01-01T00:00:00Z", "2026-01-01T00:00:00Z"
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["entry_time"], "2025-10-30T00:00:00Z")
        self.assertGreater(pd.Timestamp(selected[0]["entry_time"]), development_end)
        self.assertLess(pd.Timestamp(selected[0]["exit_time"]), validation_end)


    def test_oos_selector_excludes_trades_that_exit_after_validation_boundary(self):
        trades = [
            {"entry_time": "2025-08-01T00:00:00Z",
             "exit_time": "2025-10-20T00:00:00Z", "result_R": 1.0},
            {"entry_time": "2025-08-01T00:00:00Z",
             "exit_time": "2025-12-20T00:00:00Z", "result_R": 2.0},
            {"entry_time": "2025-08-01T00:00:00Z",
             "exit_time": "2026-01-02T00:00:00Z", "result_R": 9.0},
            {"entry_time": "2025-07-01T00:00:00Z",
             "exit_time": "2025-08-01T00:00:00Z", "result_R": 8.0},
        ]
        selected = _out_of_sample_trades(
            trades, "2025-01-01T00:00:00Z", "2025-12-31T00:00:00Z"
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["result_R"], 1.0)

    def test_research_window_discards_locked_holdout_and_cross_boundary_trades(self):
        trades = [
            {"entry_time": "2025-01-02T00:00:00Z",
             "exit_time": "2025-01-03T00:00:00Z", "result_R": 1.0},
            {"entry_time": "2025-10-30T00:00:00Z",
             "exit_time": "2025-10-31T00:00:00Z", "result_R": 2.0},
            {"entry_time": "2025-10-30T00:00:00Z",
             "exit_time": "2025-11-20T00:00:00Z", "result_R": 99.0},
            {"entry_time": "2025-12-30T00:00:00Z",
             "exit_time": "2025-12-31T00:00:00Z", "result_R": 100.0},
        ]
        selected = _research_window_trades(
            trades, "2025-01-01T00:00:00Z", "2026-01-01T00:00:00Z"
        )
        self.assertEqual([trade["result_R"] for trade in selected], [1.0, 2.0])

    def test_walk_forward_excludes_trades_resolving_after_each_fold(self):
        start = "2025-01-01T00:00:00Z"
        end = "2026-01-01T00:00:00Z"
        bounds = _chronological_period_bounds(start, end)
        _, development_end, _, folds = bounds
        fold1_start, fold1_end = folds[0]
        fold2_start, fold2_end = folds[1]
        validation_end = folds[-1][1]
        trades = [
            {"entry_time": (development_end + pd.Timedelta(days=1)).isoformat(),
             "exit_time": (fold1_end - pd.Timedelta(days=1)).isoformat(),
             "result_R": 1.0, "duration_bars": 2},
            {"entry_time": (fold1_end - pd.Timedelta(days=2)).isoformat(),
             "exit_time": (fold2_start + pd.Timedelta(days=2)).isoformat(),
             "result_R": 50.0, "duration_bars": 8},
            {"entry_time": (fold2_start + pd.Timedelta(days=1)).isoformat(),
             "exit_time": (fold2_end - pd.Timedelta(days=1)).isoformat(),
             "result_R": -1.0, "duration_bars": 2},
            {"entry_time": (validation_end + pd.Timedelta(days=1)).isoformat(),
             "exit_time": (validation_end + pd.Timedelta(days=2)).isoformat(),
             "result_R": 999.0, "duration_bars": 2},
        ]
        rows = _walk_forward_rows(
            "test", trades, "AAPL", "1d", start, end
        )
        fold1 = next(row for row in rows if row["period"] == "OUT_OF_SAMPLE_FOLD_1")
        fold2 = next(row for row in rows if row["period"] == "OUT_OF_SAMPLE_FOLD_2")
        self.assertEqual(fold1["trades"], 1)
        self.assertEqual(fold1["total_R"], 1.0)
        self.assertEqual(fold2["trades"], 1)
        self.assertEqual(fold2["total_R"], -1.0)
        fold3 = next(
            row for row in rows if row["period"] == "OUT_OF_SAMPLE_FOLD_3"
        )
        self.assertEqual(fold3["trades"], 0)
        locked = next(
            row for row in rows
            if row["period"] == "FINAL_HOLDOUT_LOCKED_NOT_EVALUATED"
        )
        self.assertEqual(locked["evaluation_status"], "LOCKED_NOT_EVALUATED")
        self.assertTrue(locked["holdout_locked"])
        self.assertNotIn("trades", locked)

    def test_invalid_or_missing_history_bounds_fail_closed(self):
        self.assertIsNone(_chronological_period_bounds(None, None))
        self.assertIsNone(_chronological_period_bounds(
            "2026-01-01T00:00:00Z",
            "2025-01-01T00:00:00Z",
        ))
        self.assertEqual(
            _out_of_sample_trades(
                [{"entry_time": "2025-06-01T00:00:00Z"}], None, None
            ),
            [],
        )


class TestResearchNetPortfolioIntegration(unittest.TestCase):

    def test_backtest_v3_export_executes_execution_costs_path(self):
        trade = {
            "asset": "AAPL",
            "timeframe": "15m",
            "entry_time": "2026-01-01T10:00:00Z",
            "exit_time": "2026-01-01T11:00:00Z",
            "entry": 100.0,
            "stop": 90.0,
            "score": 80,
            "result_R": 1.0,
            "exit": 110.0,
        }
        result = bt.simulate_portfolio(
            [trade],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        self.assertAlmostEqual(result["summary"]["net_pnl_usd"], 3.0)
        self.assertTrue(result["summary"]["costs_included"])
        self.assertFalse(result["summary"]["net_performance_validated"])


    def test_net_allocator_respects_requested_per_trade_sizing_cap(self):
        trade = {
            "asset": "AAPL",
            "timeframe": "1d",
            "entry_time": "2026-01-01T00:00:00Z",
            "exit_time": "2026-01-02T00:00:00Z",
            "entry": 100.0,
            "stop": 90.0,
            "score": 85,
            "result_R": 1.0,
            "exit": 110.0,
        }
        costs = {
            "venue": "ETORO_REAL",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
            "spread_bps": 5,
        }
        low = bt.simulate_portfolio(
            [trade], capital_usd=1000.0,
            max_portfolio_risk_pct=0.03,
            max_risk_per_trade_pct=0.0025,
            execution_costs=costs,
        )
        high = bt.simulate_portfolio(
            [trade], capital_usd=1000.0,
            max_portfolio_risk_pct=0.03,
            max_risk_per_trade_pct=0.005,
            execution_costs=costs,
        )
        low_trade = low["trades"][0]
        high_trade = high["trades"][0]
        self.assertLessEqual(low_trade["allocated_risk_usd"], 2.5 + 1e-9)
        self.assertLessEqual(high_trade["allocated_risk_usd"], 5.0 + 1e-9)
        self.assertGreater(
            high_trade["allocated_risk_usd"],
            low_trade["allocated_risk_usd"],
        )
        self.assertTrue(low["summary"]["costs_included"])
        self.assertTrue(high["summary"]["costs_included"])
        self.assertFalse(low["summary"]["net_performance_validated"])
        self.assertFalse(high["summary"]["net_performance_validated"])


if __name__ == "__main__":
    unittest.main()



class TestEntryTimeNetRewardRiskDiagnostics(unittest.TestCase):

    def test_net_rr_is_independent_of_realized_exit_outcome(self):
        base_trade = {
            "asset": "AAPL",
            "timeframe": "1d",
            "entry_time": "2026-01-05T00:00:00Z",
            "entry": 100.0,
            "stop": 90.0,
            "target": 130.0,
            "score": 85,
        }
        costs = {
            "venue": "ETORO_REAL",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
        }
        first = {
            **base_trade,
            "exit": 130.0,
            "result_R": 3.0,
        }
        second = {
            **base_trade,
            "exit": 91.0,
            "result_R": 0.1,
        }
        rows = _net_rr_trade_diagnostic_rows(
            [first, second],
            "daily_swing_donchian_breakout",
            "1d",
            "ETORO_REAL_STOCK_1USD_CRYPTO_1PCT",
            5,
            costs,
            capital_usd=1000.0,
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["net_rr"], rows[1]["net_rr"])
        self.assertEqual(rows[0]["net_reward_usd"], rows[1]["net_reward_usd"])
        self.assertEqual(rows[0]["net_risk_usd"], rows[1]["net_risk_usd"])
        self.assertNotIn("exit", rows[0])
        self.assertNotIn("result_R", rows[0])
        self.assertEqual(
            rows[0]["diagnostic_status"],
            "HYPOTHETICAL_ENTRY_TIME_DIAGNOSTIC",
        )
        self.assertFalse(rows[0]["costs_verified"])

    def test_hybrid_net_rr_explicitly_excludes_crypto_without_fee_rate(self):
        trade = {
            "asset": "XLM",
            "timeframe": "1d",
            "entry_time": "2026-01-05T00:00:00Z",
            "entry": 0.25,
            "stop": 0.23,
            "target": 0.31,
            "score": 85,
        }
        costs = {
            "venue": "HYBRID_ETORO_BITVAVO_USDC",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
            "crypto_rate_by_asset": {
                "BTC": 0.0005,
                "ETH": 0.0005,
                "SOL": 0.0005,
                "XRP": 0.0005,
            },
        }
        rows = _net_rr_trade_diagnostic_rows(
            [trade],
            "daily_swing_donchian_breakout",
            "1d",
            "ETORO_STOCKS_BITVAVO_USDC_0P05PCT_STOCK_1USD",
            5,
            costs,
            capital_usd=1000.0,
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["diagnostic_status"], "ASSET_NOT_IN_SCENARIO")
        self.assertEqual(
            rows[0]["diagnostic_error"],
            "asset_not_in_scenario_crypto_fee_schedule",
        )
        self.assertNotIn("net_rr", rows[0])
        self.assertFalse(rows[0]["costs_verified"])



class TestValidationEntryCandidateSelection(unittest.TestCase):

    def test_entry_candidates_do_not_require_known_exit_within_validation(self):
        start = pd.Timestamp("2020-01-01T00:00:00Z")
        end = pd.Timestamp("2021-01-01T00:00:00Z")
        bounds = _chronological_period_bounds(start, end)
        _, development_end, _, folds = bounds
        validation_end = folds[-1][1]
        entry_time = development_end + pd.Timedelta(days=1)
        trade = {
            "asset": "AAPL",
            "timeframe": "1d",
            "entry_time": entry_time.isoformat(),
            # This outcome falls beyond the validation window and must not
            # determine whether the entry-time diagnostic includes the trade.
            "exit_time": (validation_end + pd.Timedelta(days=30)).isoformat(),
            "entry": 100.0,
            "stop": 90.0,
            "target": 130.0,
            "score": 85,
        }
        selected = _synchronized_validation_entry_candidates(
            [trade], "1d", start, end
        )
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["entry_time"], trade["entry_time"])



class TestDevelopmentNetRR(unittest.TestCase):
    def test_development_boundaries_and_break_even(self):
        start = pd.Timestamp("2020-01-01", tz="UTC")
        end = pd.Timestamp("2021-01-01", tz="UTC")
        _, boundary, _, folds = _chronological_period_bounds(start, end)
        base = {"asset": "AAPL", "timeframe": "1d", "entry": 100, "stop": 90, "target": 130, "score": 85}
        trades = [{**base, "entry_time": date.isoformat()} for date in (start, boundary, boundary + pd.Timedelta(seconds=1), folds[-1][1])]
        selected = _synchronized_development_entry_candidates(trades, "1d", start, end)
        self.assertEqual(len(selected), 2)
        costs = {"venue": "ETORO_REAL", "stock_fee_per_side_usd": 1.0, "crypto_rate_per_side": 0.01}
        rows = _net_rr_trade_diagnostic_rows(selected, "test", "1d", "test", 0, costs, evaluation_period="DEVELOPMENT_ONLY")
        for row in rows:
            self.assertEqual(row["evaluation_period"], "DEVELOPMENT_ONLY")
            self.assertAlmostEqual(row["binary_break_even_win_rate"], 1 / (1 + row["net_rr"]))
            self.assertFalse(row["costs_verified"])
        with self.assertRaises(ValueError):
            _net_rr_trade_diagnostic_rows(selected, "test", "1d", "test", 0, costs, evaluation_period="HOLDOUT")
