
import os
import unittest
from datetime import datetime, timezone, date, timedelta, time as datetime_time
from unittest.mock import patch

import numpy as np
import pandas as pd
import requests

import data_engine as engine


# ---------------------------------------------------------------------
# RELOJES CONTROLADOS PARA PRUEBAS
# ---------------------------------------------------------------------

class FrozenDateTime(datetime):

    @classmethod
    def now(cls, tz=None):
        value = cls(
            2026, 11, 19, 13, 50,
            tzinfo=timezone.utc,
        )

        if tz is not None:
            return value.astimezone(tz)

        return value.replace(tzinfo=None)


class FrozenDateTimeBeforeOpen(datetime):

    @classmethod
    def now(cls, tz=None):
        value = cls(
            2026, 11, 19, 13, 0,
            tzinfo=timezone.utc,
        )

        if tz is not None:
            return value.astimezone(tz)

        return value.replace(tzinfo=None)


class FrozenDateTimeDuringSession(datetime):

    @classmethod
    def now(cls, tz=None):
        value = cls(
            2026, 11, 19, 15, 50,
            tzinfo=timezone.utc,
        )

        if tz is not None:
            return value.astimezone(tz)

        return value.replace(tzinfo=None)


class FrozenDateTimeAfterClose(datetime):

    @classmethod
    def now(cls, tz=None):
        value = cls(
            2026, 11, 19, 22, 0,
            tzinfo=timezone.utc,
        )

        if tz is not None:
            return value.astimezone(tz)

        return value.replace(tzinfo=None)


class FrozenDateTimeEarlyClose(datetime):

    @classmethod
    def now(cls, tz=None):
        value = cls(
            2026, 11, 27, 18, 30,
            tzinfo=timezone.utc,
        )

        if tz is not None:
            return value.astimezone(tz)

        return value.replace(tzinfo=None)


# ---------------------------------------------------------------------
# UTILIDADES DE PRUEBA
# ---------------------------------------------------------------------

def make_ohlcv(index):
    index = pd.DatetimeIndex(index)

    return pd.DataFrame(
        {
            "Open": np.full(len(index), 100.0),
            "High": np.full(len(index), 102.0),
            "Low": np.full(len(index), 99.0),
            "Close": np.full(len(index), 101.0),
            "Volume": np.full(len(index), 1000.0),
        },
        index=index,
    )


# ---------------------------------------------------------------------
# NORMALIZACION OHLCV
# ---------------------------------------------------------------------

class TestDataNormalisation(unittest.TestCase):

    def setUp(self):
        self.index = pd.to_datetime(
            [
                "2026-11-18T13:00:00Z",
                "2026-11-18T13:15:00Z",
                "2026-11-18T13:30:00Z",
            ]
        )

        self.df = pd.DataFrame(
            {
                "open": [100, 101, 102],
                "high": [103, 104, 105],
                "low": [99, 100, 101],
                "close": [102, 103, 104],
                "volume": [1000, 1100, 1200],
            },
            index=self.index,
        )

    def test_normalises_column_names(self):
        result = engine._normalise_dataframe(self.df)

        self.assertIsNotNone(result)

        self.assertEqual(
            list(result.columns),
            ["Open", "High", "Low", "Close", "Volume"],
        )

    def test_rejects_none(self):
        self.assertIsNone(
            engine._normalise_dataframe(None)
        )

    def test_rejects_non_dataframe(self):
        self.assertIsNone(
            engine._normalise_dataframe([1, 2, 3])
        )

    def test_rejects_empty_dataframe(self):
        self.assertIsNone(
            engine._normalise_dataframe(pd.DataFrame())
        )

    def test_rejects_infinite_prices(self):
        df = self.df.copy()
        df.loc[self.index[1], "close"] = np.inf

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_rejects_negative_infinite_prices(self):
        df = self.df.copy()
        df.loc[self.index[1], "close"] = -np.inf

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_rejects_missing_prices(self):
        df = self.df.copy()
        df.loc[self.index[1], "close"] = np.nan

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_rejects_non_numeric_prices(self):
        df = self.df.copy()
        df["close"] = [102, "invalid", 104]

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_rejects_zero_prices(self):
        df = self.df.copy()
        df.loc[self.index[1], "open"] = 0

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_rejects_negative_prices(self):
        df = self.df.copy()
        df.loc[self.index[1], "close"] = -10

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_rejects_inconsistent_ohlc_candles(self):
        df = self.df.copy()
        df.loc[self.index[1], "high"] = 99

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_rejects_low_above_open(self):
        df = self.df.copy()
        df.loc[self.index[1], "low"] = 102

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_replaces_missing_volume_with_zero_and_marks_provenance(self):
        df = self.df.drop(columns=["volume"])

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertIn("Volume", result.columns)
        self.assertTrue((result["Volume"] == 0).all())
        self.assertEqual(result.attrs["volume_quality"], "missing_column")
        self.assertFalse(result.attrs["volume_column_present"])
        self.assertEqual(
            result.attrs["volume_zero_count_before_normalization"],
            len(df),
        )

    def test_re_normalization_preserves_missing_volume_provenance(self):
        original = self.df.drop(columns=["volume"])

        first_pass = engine._normalise_dataframe(original)
        second_pass = engine._normalise_dataframe(first_pass)

        self.assertIsNotNone(second_pass)
        self.assertEqual(second_pass.attrs["volume_quality"], "missing_column")
        self.assertFalse(second_pass.attrs["volume_column_present"])
        self.assertEqual(
            second_pass.attrs["volume_zero_count_before_normalization"],
            len(original),
        )
        self.assertEqual(
            second_pass.attrs["volume_positive_count_before_normalization"],
            0,
        )

    def test_re_normalization_preserves_invalid_volume_provenance(self):
        original = self.df.copy()
        original.loc[self.index[1], "volume"] = np.inf

        first_pass = engine._normalise_dataframe(original)
        second_pass = engine._normalise_dataframe(first_pass)

        self.assertIsNotNone(second_pass)
        self.assertEqual(
            second_pass.attrs["volume_quality"],
            "invalid_or_missing_values",
        )
        self.assertEqual(
            second_pass.attrs["volume_invalid_count_before_normalization"],
            1,
        )

    def test_marks_all_zero_volume_as_unusable_for_volume_research(self):
        df = self.df.copy()
        df["volume"] = 0

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(result.attrs["volume_quality"], "all_zero")
        self.assertEqual(
            result.attrs["volume_positive_count_before_normalization"],
            0,
        )

    def test_marks_partial_zero_volume(self):
        df = self.df.copy()
        df.loc[self.index[0], "volume"] = 0

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(result.attrs["volume_quality"], "contains_zero_bars")
        self.assertEqual(
            result.attrs["volume_zero_count_before_normalization"],
            1,
        )

    def test_marks_invalid_volume_before_zero_fill(self):
        df = self.df.copy()
        df.loc[self.index[1], "volume"] = np.inf

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(
            result.attrs["volume_quality"],
            "invalid_or_missing_values",
        )
        self.assertEqual(
            result.attrs["volume_invalid_count_before_normalization"],
            1,
        )

    def test_marks_valid_positive_volume(self):
        result = engine._normalise_dataframe(self.df)

        self.assertIsNotNone(result)
        self.assertEqual(result.attrs["volume_quality"], "available")
        self.assertEqual(
            result.attrs["volume_positive_count_before_normalization"],
            len(self.df),
        )

    def test_replaces_infinite_volume_with_zero(self):
        df = self.df.copy()
        df.loc[self.index[1], "volume"] = np.inf

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(result.iloc[1]["Volume"], 0)

    def test_replaces_negative_infinite_volume_with_zero(self):
        df = self.df.copy()
        df.loc[self.index[1], "volume"] = -np.inf

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(result.iloc[1]["Volume"], 0)

    def test_replaces_negative_volume_with_zero(self):
        df = self.df.copy()
        df.loc[self.index[1], "volume"] = -100

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(result.iloc[1]["Volume"], 0)

    def test_replaces_nan_volume_with_zero(self):
        df = self.df.copy()
        df.loc[self.index[1], "volume"] = np.nan

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(result.iloc[1]["Volume"], 0)

    def test_removes_identical_duplicate_timestamps(self):
        df = pd.concat(
            [
                self.df,
                self.df.iloc[[1]].copy(),
            ]
        )

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 3)
        self.assertEqual(
            result.index.duplicated().sum(),
            0,
        )

    def test_rejects_conflicting_duplicate_timestamps(self):
        df = pd.concat(
            [
                self.df,
                self.df.iloc[[1]].assign(close=103.5),
            ]
        )

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_converts_timestamps_to_utc(self):
        df = self.df.copy()
        df.index = df.index.tz_convert("Europe/Madrid")

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(str(result.index.tz), "UTC")

    def test_localises_naive_timestamps_as_utc(self):
        df = self.df.copy()
        df.index = df.index.tz_localize(None)

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(str(result.index.tz), "UTC")

    def test_rejects_missing_ohlc_columns(self):
        df = self.df.drop(columns=["high"])

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_rejects_invalid_timestamp(self):
        df = self.df.copy()
        df.index = [
            "2026-11-18T13:00:00Z",
            "fecha_invalida",
            "2026-11-18T13:30:00Z",
        ]

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_sorts_timestamps_chronologically(self):
        df = self.df.iloc[::-1].copy()

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertTrue(result.index.is_monotonic_increasing)

    def test_rejects_duplicate_columns_after_normalisation(self):
        df = self.df.copy()
        df["OPEN"] = df["open"]

        result = engine._normalise_dataframe(df)

        self.assertIsNone(result)

    def test_normalises_multiindex_columns(self):
        columns = pd.MultiIndex.from_product(
            [
                ["Open", "High", "Low", "Close", "Volume"],
                ["TSLA"],
            ]
        )

        df = pd.DataFrame(
            [
                [100, 102, 99, 101, 1000],
                [101, 103, 100, 102, 1100],
                [102, 104, 101, 103, 1200],
            ],
            index=self.index,
            columns=columns,
        )

        result = engine._normalise_dataframe(df)

        self.assertIsNotNone(result)
        self.assertEqual(
            list(result.columns),
            ["Open", "High", "Low", "Close", "Volume"],
        )
        self.assertEqual(len(result), 3)


# ---------------------------------------------------------------------
# CONFIGURACION DE ACTIVOS
# ---------------------------------------------------------------------

class TestAssetConfiguration(unittest.TestCase):

    def test_enabled_asset_is_accepted(self):
        assets = {
            "TSLA": {
                "enabled": True,
                "currency": "USD",
            }
        }

        with patch.object(engine, "ASSETS", assets):
            result = engine._asset_config("TSLA")

        self.assertIsNotNone(result)
        self.assertEqual(result["currency"], "USD")

    def test_disabled_asset_is_rejected(self):
        assets = {
            "TSLA": {
                "enabled": False,
            }
        }

        with patch.object(engine, "ASSETS", assets):
            result = engine._asset_config("TSLA")

        self.assertIsNone(result)

    def test_asset_without_enabled_flag_is_rejected(self):
        assets = {
            "TSLA": {
                "currency": "USD",
            }
        }

        with patch.object(engine, "ASSETS", assets):
            result = engine._asset_config("TSLA")

        self.assertIsNone(result)

    def test_unknown_asset_is_rejected(self):
        with patch.object(engine, "ASSETS", {}):
            result = engine._asset_config("UNKNOWN")

        self.assertIsNone(result)

    def test_invalid_asset_configuration_is_rejected(self):
        assets = {
            "TSLA": "invalid",
        }

        with patch.object(engine, "ASSETS", assets):
            result = engine._asset_config("TSLA")

        self.assertIsNone(result)


# ---------------------------------------------------------------------
# VELAS INCOMPLETAS
# ---------------------------------------------------------------------

class TestIncompleteCandles(unittest.TestCase):

    def setUp(self):
        self.daily_df = make_ohlcv(
            pd.to_datetime(
                [
                    "2026-11-17T00:00:00Z",
                    "2026-11-18T00:00:00Z",
                    "2026-11-19T00:00:00Z",
                ]
            )
        )

    def test_removes_current_incomplete_daily_candle(self):
        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine._remove_incomplete_candle(
                self.daily_df,
                "1d",
                "TSLA",
            )

        self.assertEqual(len(result), 2)

        self.assertEqual(
            result.index[-1].date().isoformat(),
            "2026-11-18",
        )

    def test_removes_current_daily_candle_before_market_close(self):
        with patch.object(
            engine,
            "datetime",
            FrozenDateTimeDuringSession,
        ):
            result = engine._remove_incomplete_candle(
                self.daily_df,
                "1d",
                "TSLA",
            )

        self.assertEqual(len(result), 2)

    def test_keeps_completed_daily_candle_after_market_close(self):
        with patch.object(
            engine,
            "datetime",
            FrozenDateTimeAfterClose,
        ):
            result = engine._remove_incomplete_candle(
                self.daily_df,
                "1d",
                "TSLA",
            )

        self.assertEqual(len(result), 3)

    def test_empty_dataframe_is_returned_unchanged(self):
        df = pd.DataFrame()

        result = engine._remove_incomplete_candle(
            df,
            "15m",
            "BTC",
        )

        self.assertTrue(result.empty)

    def test_none_is_returned_unchanged(self):
        self.assertIsNone(
            engine._remove_incomplete_candle(
                None,
                "15m",
                "BTC",
            )
        )

    def test_removes_current_incomplete_crypto_candle(self):
        now = datetime(
            2026, 11, 19, 13, 50,
            tzinfo=timezone.utc,
        )

        current_start = now.replace(
            minute=45,
            second=0,
            microsecond=0,
        )

        index = pd.DatetimeIndex(
            [
                current_start - timedelta(minutes=30),
                current_start - timedelta(minutes=15),
                current_start,
            ]
        )

        df = make_ohlcv(index)

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine._remove_incomplete_candle(
                df,
                "15m",
                "BTC",
            )

        self.assertEqual(len(result), 2)


# ---------------------------------------------------------------------
# FRESCURA DE DATOS DIARIOS
# ---------------------------------------------------------------------

class TestNextExpectedCompletedBars(unittest.TestCase):

    def test_next_expected_completed_crypto_bar_timestamp(self):
        expected = engine.next_expected_completed_bar_timestamp(
            "BTC", "15m", "2026-12-08T10:00:00+00:00"
        )
        self.assertEqual(expected.isoformat(), "2026-12-08T10:15:00+00:00")

        daily = engine.next_expected_completed_bar_timestamp(
            "BTC", "1d", "2026-12-07T00:00:00+00:00"
        )
        self.assertEqual(daily.isoformat(), "2026-12-08T00:00:00+00:00")

    def test_next_expected_completed_equity_bar_respects_exchange_sessions(self):
        intraday = engine.next_expected_completed_bar_timestamp(
            "AAPL", "15m", "2026-12-04T20:45:00+00:00"
        )
        self.assertEqual(intraday.isoformat(), "2026-12-07T14:30:00+00:00")

        daily = engine.next_expected_completed_bar_timestamp(
            "AAPL", "1d", "2026-12-04T00:00:00+00:00"
        )
        self.assertEqual(daily.isoformat(), "2026-12-07T00:00:00+00:00")

        london_early_close = engine.next_expected_completed_bar_timestamp(
            "CNDX", "15m", "2026-07-03T15:15:00+00:00"
        )
        self.assertEqual(
            london_early_close.isoformat(), "2026-07-06T07:00:00+00:00"
        )

        ny_early_close = engine.next_expected_completed_bar_timestamp(
            "AAPL", "15m", "2026-11-27T17:45:00+00:00"
        )
        self.assertEqual(
            ny_early_close.isoformat(), "2026-11-30T14:30:00+00:00"
        )

    def test_last_intraday_session_bar_uses_exchange_close_and_excludes_crypto(self):
        self.assertTrue(
            engine.is_last_intraday_session_bar(
                "AAPL", "2026-12-04T20:45:00+00:00"
            )
        )
        self.assertFalse(
            engine.is_last_intraday_session_bar(
                "AAPL", "2026-12-04T20:30:00+00:00"
            )
        )
        self.assertTrue(
            engine.is_last_intraday_session_bar(
                "CNDX", "2026-07-03T15:15:00+00:00"
            )
        )
        self.assertFalse(
            engine.is_last_intraday_session_bar(
                "BTC", "2026-12-08T23:45:00+00:00"
            )
        )
        self.assertFalse(
            engine.is_last_intraday_session_bar(
                "AAPL", "2026-11-22T10:15:00+00:00"
            )
        )

    def test_next_expected_completed_bar_rejects_naive_cursor(self):
        with self.assertRaisesRegex(ValueError, "timezone"):
            engine.next_expected_completed_bar_timestamp(
                "BTC", "15m", "2026-12-08T10:00:00"
            )


class TestDailyDataFreshness(unittest.TestCase):

    def setUp(self):
        self._asset_config_patch = patch.dict(engine.ASSETS, {symbol: {**engine.ASSETS[symbol], "enabled": True} for symbol in ("CSPX", "CNDX")})
        self._asset_config_patch.start()
        self.addCleanup(self._asset_config_patch.stop)
        self.df = make_ohlcv(
            pd.to_datetime(
                [
                    "2026-11-17T00:00:00Z",
                    "2026-11-18T00:00:00Z",
                    "2026-11-19T00:00:00Z",
                ]
            )
        )

    def test_us_daily_candle_is_fresh_before_current_session(self):
        df = self.df.iloc[:2].copy()

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                asset="TSLA",
                interval="1d",
            )

        self.assertTrue(result)

    def test_london_daily_candle_is_fresh_before_current_session(self):
        df = self.df.iloc[:2].copy()

        df.index = pd.to_datetime(
            [
                "2026-11-17T08:00:00Z",
                "2026-11-18T08:00:00Z",
            ]
        )

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                asset="CSPX",
                interval="1d",
            )

        self.assertTrue(result)

    def test_daily_data_rejects_old_session(self):
        df = self.df.iloc[:1].copy()

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                asset="TSLA",
                interval="1d",
            )

        self.assertFalse(result)

    def test_daily_data_is_fresh_after_us_market_close(self):
        df = self.df.iloc[2:].copy()

        with patch.object(
            engine,
            "datetime",
            FrozenDateTimeAfterClose,
        ):
            result = engine.is_data_fresh(
                df,
                asset="TSLA",
                interval="1d",
            )

        self.assertTrue(result)

    def test_daily_data_rejects_future_timestamp(self):
        df = self.df.iloc[:1].copy()
        df.index = pd.to_datetime(
            ["2026-11-20T00:00:00Z"]
        )

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                asset="TSLA",
                interval="1d",
            )

        self.assertFalse(result)

    def test_daily_data_rejects_missing_asset(self):
        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                self.df,
                interval="1d",
            )

        self.assertFalse(result)

    def test_daily_data_rejects_unknown_interval(self):
        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                self.df,
                asset="TSLA",
                interval="5m",
            )

        self.assertFalse(result)


# ---------------------------------------------------------------------
# FRESCURA DE DATOS INTRADIA
# ---------------------------------------------------------------------

class TestIntradayDataFreshness(unittest.TestCase):

    def test_rejects_future_timestamp(self):
        df = make_ohlcv(
            pd.to_datetime(
                ["2026-11-19T14:00:00Z"]
            )
        )

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                asset="BTC",
                interval="15m",
            )

        self.assertFalse(result)

    def test_rejects_stale_crypto_data(self):
        df = make_ohlcv(
            pd.to_datetime(
                ["2026-11-19T12:55:00Z"]
            )
        )

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                asset="BTC",
                interval="15m",
            )

        self.assertFalse(result)

    def test_accepts_fresh_crypto_data(self):
        df = make_ohlcv(
            pd.to_datetime(
                ["2026-11-19T13:45:00Z"]
            )
        )

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                asset="BTC",
                interval="15m",
            )

        self.assertTrue(result)

    def test_rejects_missing_asset(self):
        df = make_ohlcv(
            pd.to_datetime(
                ["2026-11-19T13:45:00Z"]
            )
        )

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                interval="15m",
            )

        self.assertFalse(result)

    def test_rejects_unknown_asset(self):
        df = make_ohlcv(
            pd.to_datetime(
                ["2026-11-19T13:45:00Z"]
            )
        )

        with patch.object(
            engine,
            "ASSETS",
            {},
        ):
            result = engine.is_data_fresh(
                df,
                asset="UNKNOWN",
                interval="15m",
            )

        self.assertFalse(result)

    def test_rejects_unknown_interval(self):
        df = make_ohlcv(
            pd.to_datetime(
                ["2026-11-19T13:45:00Z"]
            )
        )

        with patch.object(engine, "datetime", FrozenDateTime):
            result = engine.is_data_fresh(
                df,
                asset="BTC",
                interval="5m",
            )

        self.assertFalse(result)

    def test_accepts_expected_us_intraday_timestamp(self):
        df = make_ohlcv(
            pd.to_datetime(
                ["2026-11-19T15:45:00Z"]
            )
        )

        with patch.object(
            engine,
            "datetime",
            FrozenDateTimeDuringSession,
        ):
            result = engine.is_data_fresh(
                df,
                asset="TSLA",
                interval="15m",
            )

        self.assertTrue(result)

    def test_rejects_old_us_intraday_timestamp(self):
        df = make_ohlcv(
            pd.to_datetime(
                ["2026-11-19T14:30:00Z"]
            )
        )

        with patch.object(
            engine,
            "datetime",
            FrozenDateTimeDuringSession,
        ):
            result = engine.is_data_fresh(
                df,
                asset="TSLA",
                interval="15m",
            )

        self.assertFalse(result)


# ---------------------------------------------------------------------
# HUECOS INTRADIA
# ---------------------------------------------------------------------

class TestIntradayGaps(unittest.TestCase):

    def test_accepts_continuous_crypto_data(self):
        index = pd.date_range(
            "2026-11-19T12:00:00Z",
            periods=10,
            freq="15min",
        )

        df = make_ohlcv(index)

        self.assertFalse(
            engine._has_intraday_gaps(df, "BTC")
        )

    def test_rejects_missing_crypto_candle(self):
        index = pd.date_range(
            "2026-11-19T12:00:00Z",
            periods=10,
            freq="15min",
        ).delete(5)

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "BTC")
        )

    def test_rejects_empty_dataframe(self):
        self.assertTrue(
            engine._has_intraday_gaps(
                pd.DataFrame(),
                "BTC",
            )
        )

    def test_rejects_none_dataframe(self):
        self.assertTrue(
            engine._has_intraday_gaps(
                None,
                "BTC",
            )
        )

    def test_accepts_continuous_us_session(self):
        index = pd.date_range(
            "2026-11-18T14:30:00Z",
            periods=26,
            freq="15min",
        )

        df = make_ohlcv(index)

        self.assertFalse(
            engine._has_intraday_gaps(df, "TSLA")
        )

    def test_rejects_missing_us_session_candle(self):
        index = pd.date_range(
            "2026-11-18T14:30:00Z",
            periods=26,
            freq="15min",
        ).delete(5)

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "TSLA")
        )

    def test_rejects_missing_first_us_session_candle(self):
        index = pd.date_range(
            "2026-11-18T14:30:00Z",
            periods=26,
            freq="15min",
        ).delete(0)

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "TSLA")
        )

    def test_rejects_missing_last_us_session_candle(self):
        index = pd.date_range(
            "2026-11-18T14:30:00Z",
            periods=26,
            freq="15min",
        ).delete(-1)

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "TSLA")
        )

    def test_accepts_continuous_london_session(self):
        index = pd.date_range(
            "2026-11-18T08:00:00Z",
            periods=34,
            freq="15min",
        )

        df = make_ohlcv(index)

        self.assertFalse(
            engine._has_intraday_gaps(df, "CSPX")
        )

    def test_rejects_missing_london_session_candle(self):
        index = pd.date_range(
            "2026-11-18T08:00:00Z",
            periods=34,
            freq="15min",
        ).delete(10)

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "CSPX")
        )

    def test_rejects_us_candle_before_market_open(self):
        index = pd.date_range(
            "2026-11-18T14:15:00Z",
            periods=10,
            freq="15min",
        )

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "TSLA")
        )

    def test_rejects_us_candle_after_market_close(self):
        index = pd.date_range(
            "2026-11-18T21:00:00Z",
            periods=2,
            freq="15min",
        )

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "TSLA")
        )

    def test_rejects_crypto_gap_of_thirty_minutes(self):
        index = pd.to_datetime(
            [
                "2026-11-19T12:00:00Z",
                "2026-11-19T12:15:00Z",
                "2026-11-19T12:45:00Z",
            ]
        )

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "BTC")
        )

    def test_rejects_weekend_us_candles(self):
        index = pd.date_range(
            "2026-11-21T14:30:00Z",
            periods=4,
            freq="15min",
        )

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "TSLA")
        )

    # REGRESIONES NUEVAS

    def test_rejects_single_candle_us_session(self):
        index = pd.to_datetime(
            ["2026-11-18T14:30:00Z"]
        )

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "TSLA")
        )

    def test_rejects_single_candle_london_session(self):
        index = pd.to_datetime(
            ["2026-11-18T08:00:00Z"]
        )

        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "CSPX")
        )

    def test_rejects_missing_entire_us_session(self):
        first_session = pd.date_range(
            "2026-11-17T14:30:00Z",
            periods=26,
            freq="15min",
        )

        third_session = pd.date_range(
            "2026-11-19T14:30:00Z",
            periods=26,
            freq="15min",
        )

        index = first_session.append(third_session)
        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "TSLA")
        )

    def test_rejects_missing_entire_london_session(self):
        first_session = pd.date_range(
            "2026-11-17T08:00:00Z",
            periods=34,
            freq="15min",
        )

        third_session = pd.date_range(
            "2026-11-19T08:00:00Z",
            periods=34,
            freq="15min",
        )

        index = first_session.append(third_session)
        df = make_ohlcv(index)

        self.assertTrue(
            engine._has_intraday_gaps(df, "CSPX")
        )


class TestPriceAdjustmentMetadata(unittest.TestCase):

    def test_twelvedata_daily_split_adjustment_is_not_marked_verified(self):
        frame = make_ohlcv(
            pd.date_range("2026-01-01T00:00:00Z", periods=5, freq="D")
        )
        config = dict(engine.ASSETS["TSLA"])
        config.pop("twelvedata_daily_adjustment_verification", None)
        with patch.dict(engine.ASSETS, {"TSLA": config}):
            result = engine._attach_market_data_metadata(frame, "TSLA", "1d")
        self.assertEqual(result.attrs["data_provider"], "twelvedata")
        self.assertFalse(result.attrs["price_adjustment_verified"])
        self.assertEqual(
            result.attrs["price_adjustment_verification_status"],
            "REQUESTED_NOT_INDEPENDENTLY_VERIFIED",
        )

    def test_audited_stock_config_contains_verified_daily_evidence(self):
        for asset in ("AAPL", "MSFT", "NVDA", "TSLA", "TTWO"):
            with self.subTest(asset=asset):
                self.assertTrue(engine.is_twelvedata_daily_adjustment_verified(asset))
                self.assertEqual(engine.ASSETS[asset]["twelvedata_daily_adjustment_verification"]["source"],
                                 "https://github.com/andertrading/Trading-bot/actions/runs/48431743841")
        for asset in ("CSPX", "CNDX", "BTC", "ETH", "SOL", "XLM", "XRP"):
            self.assertFalse(engine.is_twelvedata_daily_adjustment_verified(asset))

    def test_twelvedata_daily_can_be_marked_verified_only_by_explicit_asset_evidence(self):
        frame = make_ohlcv(
            pd.date_range("2026-01-01T00:00:00Z", periods=5, freq="D")
        )
        config = {
            **engine.ASSETS["TSLA"],
            "twelvedata_daily_adjustment_verification": {
                "status": "INDEPENDENTLY_VERIFIED",
                "source": "https://example.org/split-adjustment-audit.json",
                "verified_at": "2026-11-22T00:00:00Z",
            },
        }
        with patch.dict(engine.ASSETS, {"TSLA": config}):
            result = engine._attach_market_data_metadata(frame, "TSLA", "1d")
        self.assertTrue(result.attrs["price_adjustment_verified"])
        self.assertEqual(
            result.attrs["price_adjustment_verification_status"],
            "INDEPENDENTLY_VERIFIED",
        )
        self.assertEqual(
            result.attrs["price_adjustment_verification_source"],
            "https://example.org/split-adjustment-audit.json",
        )
        self.assertEqual(
            result.attrs["price_adjustment_verified_at"],
            "2026-11-22T00:00:00Z",
        )

    def test_boolean_without_sourced_evidence_does_not_unlock_daily_data(self):
        frame = make_ohlcv(
            pd.date_range("2026-01-01T00:00:00Z", periods=5, freq="D")
        )
        config = {
            **engine.ASSETS["TSLA"],
            "twelvedata_daily_adjustment_independently_verified": True,
        }
        config.pop("twelvedata_daily_adjustment_verification", None)
        with patch.dict(engine.ASSETS, {"TSLA": config}):
            result = engine._attach_market_data_metadata(frame, "TSLA", "1d")
        self.assertFalse(result.attrs["price_adjustment_verified"])
        self.assertEqual(
            result.attrs["price_adjustment_verification_status"],
            "REQUESTED_NOT_INDEPENDENTLY_VERIFIED",
        )

    def test_crypto_daily_twelvedata_uses_raw_spot_policy_without_split_evidence(self):
        frame = make_ohlcv(
            pd.date_range("2026-01-01T00:00:00Z", periods=5, freq="D")
        )
        result = engine._attach_market_data_metadata(frame, "BTC", "1d")
        self.assertEqual(result.attrs["data_provider"], "twelvedata")
        self.assertEqual(
            result.attrs["price_adjustment_policy"],
            "raw_unadjusted_crypto_spot",
        )
        self.assertTrue(result.attrs["price_adjustment_verified"])
        self.assertEqual(
            result.attrs["price_adjustment_verification_status"],
            "NOT_APPLICABLE_CRYPTO_SPOT",
        )
        self.assertIsNone(result.attrs["price_adjustment_verification_source"])

    def test_twelvedata_intraday_raw_mode_remains_documented(self):
        frame = make_ohlcv(
            pd.date_range("2026-11-18T14:30:00Z", periods=5, freq="15min")
        )
        result = engine._attach_market_data_metadata(frame, "TSLA", "15m")
        self.assertTrue(result.attrs["price_adjustment_verified"])
        self.assertEqual(
            result.attrs["price_adjustment_verification_status"],
            "DOCUMENTED_RAW_MODE",
        )


class TestTwelveDataInstrumentMetadata(unittest.TestCase):

    def test_accepts_crypto_identity_without_mic_code(self):
        meta = {
            "exchange": "Test Crypto Exchange",
            "type": "Digital Currency",
        }
        self.assertTrue(
            engine._validate_twelvedata_instrument_metadata(
                "BTC", engine.ASSETS["BTC"], meta
            )
        )

    def test_accepts_equity_identity_with_expected_timezone_and_mic(self):
        meta = {
            "exchange": "NASDAQ",
            "mic_code": "XNAS",
            "type": "Common Stock",
            "exchange_timezone": "America/New_York",
        }
        self.assertTrue(
            engine._validate_twelvedata_instrument_metadata(
                "TSLA", engine.ASSETS["TSLA"], meta
            )
        )

    def test_accepts_nasdaq_global_select_stock_segment(self):
        meta = {"exchange": "NASDAQ", "mic_code": "XNGS",
                "type": "Common Stock", "exchange_timezone": "America/New_York"}
        self.assertTrue(engine._validate_twelvedata_instrument_metadata(
            "AAPL", engine.ASSETS["AAPL"], meta))
        for wrong in ("XNDQ", "XNYS"):
            self.assertFalse(engine._validate_twelvedata_instrument_metadata(
                "AAPL", engine.ASSETS["AAPL"], {**meta, "mic_code": wrong}))
        self.assertFalse(engine._validate_twelvedata_instrument_metadata(
            "AAPL", engine.ASSETS["AAPL"], {**meta, "exchange": "NYSE"}))

    def test_rejects_missing_security_mic_code(self):
        meta = {
            "exchange": "NASDAQ",
            "type": "Common Stock",
            "exchange_timezone": "America/New_York",
        }
        self.assertFalse(
            engine._validate_twelvedata_instrument_metadata(
                "TSLA", engine.ASSETS["TSLA"], meta
            )
        )

    def test_rejects_wrong_asset_type(self):
        meta = {
            "exchange": "Test Crypto Exchange",
            "type": "Common Stock",
        }
        self.assertFalse(
            engine._validate_twelvedata_instrument_metadata(
                "BTC", engine.ASSETS["BTC"], meta
            )
        )

    def test_enforces_configured_exact_exchange_and_mic(self):
        config = dict(engine.ASSETS["TSLA"])
        config["twelvedata_exchange"] = "NASDAQ"
        config["twelvedata_mic_code"] = "XNAS"
        meta = {
            "exchange": "NASDAQ",
            "mic_code": "XNAS",
            "type": "Common Stock",
            "exchange_timezone": "America/New_York",
        }
        self.assertTrue(
            engine._validate_twelvedata_instrument_metadata(
                "TSLA", config, meta
            )
        )

    def test_rejects_exchange_or_mic_mismatch_when_expected(self):
        config = dict(engine.ASSETS["TSLA"])
        config["twelvedata_exchange"] = "NASDAQ"
        config["twelvedata_mic_code"] = "XNAS"
        for field, wrong in (("exchange", "NYSE"), ("mic_code", "XNYS")):
            with self.subTest(field=field):
                meta = {
                    "exchange": "NASDAQ",
                    "mic_code": "XNAS",
                    "type": "Common Stock",
                    "exchange_timezone": "America/New_York",
                }
                meta[field] = wrong
                self.assertFalse(
                    engine._validate_twelvedata_instrument_metadata(
                        "TSLA", config, meta
                    )
                )

    def test_rejects_wrong_equity_timezone(self):
        meta = {
            "exchange": "NASDAQ",
            "mic_code": "XNAS",
            "type": "Common Stock",
            "exchange_timezone": "Europe/London",
        }
        self.assertFalse(
            engine._validate_twelvedata_instrument_metadata(
                "TSLA", engine.ASSETS["TSLA"], meta
            )
        )


class TestTwelveDataAdjustmentMode(unittest.TestCase):

    def test_accepts_and_pins_london_etf_listing_identity(self):
        class Response:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        meta = {
            "exchange": "London Stock Exchange",
            "mic_code": "XLON",
            "type": "ETF",
            "exchange_timezone": "Europe/London",
        }
        self.assertTrue(
            engine._validate_twelvedata_instrument_metadata(
                "CSPX", engine.ASSETS["CSPX"], meta
            )
        )

        index = pd.date_range(
            "2026-01-01T00:00:00Z",
            periods=220,
            freq="D",
        )
        values = [
            {
                "datetime": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                "open": "100",
                "high": "102",
                "low": "99",
                "close": "101",
                "volume": "1000",
            }
            for timestamp in index
        ]
        payload = {
            "meta": {
                "symbol": "CSPX",
                "currency": "USD",
                **meta,
            },
            "values": values,
        }
        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "test"}),
            patch.object(
                engine,
                "_twelvedata_request",
                return_value=Response(payload),
            ) as request,
            patch.object(
                engine,
                "_remove_incomplete_candle",
                side_effect=lambda frame, timeframe, asset: frame,
            ),
            patch.object(engine, "_has_daily_gaps", return_value=False),
        ):
            result = engine._download_twelvedata(
                "CSPX",
                engine.ASSETS["CSPX"],
                "1d",
            )
        self.assertIsNotNone(result)
        self.assertEqual(
            request.call_args.args[0]["exchange"],
            "London Stock Exchange",
        )
        self.assertEqual(request.call_args.args[0]["mic_code"], "XLON")

    def test_rejects_wrong_london_etf_mic(self):
        meta = {
            "exchange": "London Stock Exchange",
            "mic_code": "XSWX",
            "type": "ETF",
            "exchange_timezone": "Europe/London",
        }
        self.assertFalse(
            engine._validate_twelvedata_instrument_metadata(
                "CSPX", engine.ASSETS["CSPX"], meta
            )
        )

    def test_daily_symbol_only_request_still_validates_nasdaq_listing(self):
        class Response:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        index = pd.date_range(
            "2026-01-01T00:00:00Z",
            periods=220,
            freq="D",
        )
        values = [
            {
                "datetime": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                "open": "100",
                "high": "102",
                "low": "99",
                "close": "101",
                "volume": "1000",
            }
            for timestamp in index
        ]
        payload = {
            "meta": {
                "symbol": "TSLA",
                "currency": "USD",
                "exchange": "NASDAQ",
                "mic_code": "XNGS",
                "type": "Common Stock",
                "exchange_timezone": "America/New_York",
            },
            "values": values,
        }

        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "test"}),
            patch.object(
                engine,
                "_twelvedata_request",
                return_value=Response(payload),
            ) as request,
            patch.object(
                engine,
                "_remove_incomplete_candle",
                side_effect=lambda frame, timeframe, asset: frame,
            ),
            patch.object(engine, "_has_daily_gaps", return_value=False),
        ):
            result = engine._download_twelvedata(
                "TSLA",
                engine.ASSETS["TSLA"],
                "1d",
            )
            request.assert_called_once()
            params = request.call_args.args[0]
            self.assertNotIn("exchange", params)
            self.assertNotIn("mic_code", params)
            self.assertEqual(params["adjust"], "splits")
            payload["meta"]["mic_code"] = "XNDQ"
            rejected = engine._download_twelvedata("TSLA", engine.ASSETS["TSLA"], "1d")

        self.assertIsNotNone(result)
        self.assertIsNone(rejected)

    def test_crypto_requests_raw_adjustment_for_daily_and_intraday(self):
        class Response:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        for interval, expected_adjust in (("1d", "none"), ("15m", "none")):
            with self.subTest(interval=interval):
                if interval == "1d":
                    index = pd.date_range(
                        "2026-01-01T00:00:00Z",
                        periods=220,
                        freq="D",
                    )
                else:
                    index = pd.date_range(
                        "2026-11-18T00:00:00Z",
                        periods=220,
                        freq="15min",
                    )

                values = [
                    {
                        "datetime": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                        "open": "100",
                        "high": "102",
                        "low": "99",
                        "close": "101",
                        "volume": "1000",
                    }
                    for timestamp in index
                ]
                payload = {
                    "meta": {
                        "symbol": "BTC/USD",
                        "currency_quote": "USD",
                        "exchange": "Test Crypto Exchange",
                        "type": "Digital Currency",
                    },
                    "values": values,
                }

                with (
                    patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "test"}),
                    patch.object(
                        engine,
                        "_twelvedata_request",
                        return_value=Response(payload),
                    ) as request,
                    patch.object(
                        engine,
                        "_remove_incomplete_candle",
                        side_effect=lambda frame, timeframe, asset: frame,
                    ),
                    patch.object(engine, "_has_daily_gaps", return_value=False),
                    patch.object(engine, "_has_intraday_gaps", return_value=False),
                ):
                    result = engine._download_twelvedata(
                        "BTC",
                        engine.ASSETS["BTC"],
                        interval,
                    )

                self.assertIsNotNone(result)
                self.assertEqual(
                    request.call_args.args[0]["adjust"],
                    expected_adjust,
                )

    def test_stock_symbol_404_retries_without_listing_filters_and_revalidates_metadata(self):
        class ErrorResponse:
            status_code = 404
            reason = "Not Found"

            @staticmethod
            def json():
                return {
                    "code": 404,
                    "message": "symbol or figi parameter is missing or invalid",
                }

        class SuccessResponse:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        error = requests.HTTPError("404 Client Error")
        error.response = ErrorResponse()
        index = pd.date_range(
            "2026-01-01T00:00:00Z",
            periods=220,
            freq="D",
        )
        values = [
            {
                "datetime": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                "open": "100",
                "high": "102",
                "low": "99",
                "close": "101",
                "volume": "1000",
            }
            for timestamp in index
        ]
        payload = {
            "meta": {
                "symbol": "TSLA",
                "currency": "USD",
                "exchange": "NASDAQ",
                "mic_code": "XNAS",
                "type": "Common Stock",
                "exchange_timezone": "America/New_York",
            },
            "values": values,
        }

        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "test"}),
            patch.object(
                engine,
                "_twelvedata_request",
                side_effect=[error, SuccessResponse(payload)],
            ) as request,
            patch.object(
                engine,
                "_remove_incomplete_candle",
                side_effect=lambda frame, timeframe, asset: frame,
            ),
            patch.object(engine, "_has_daily_gaps", return_value=False),
        ):
            result = engine._download_twelvedata(
                "TSLA",
                engine.ASSETS["TSLA"],
                "1d",
                start_date="2026-01-01",
                end_date="2026-08-08",
            )

        self.assertIsNotNone(result)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args_list[0].args[0]["exchange"], "NASDAQ")
        self.assertEqual(request.call_args_list[0].args[0]["mic_code"], "XNAS")
        self.assertNotIn("exchange", request.call_args_list[1].args[0])
        self.assertNotIn("mic_code", request.call_args_list[1].args[0])

    def test_http_failure_logs_status_without_exposing_api_key(self):
        class Response:
            status_code = 401
            reason = "Unauthorized"

        error = requests.HTTPError("401 Client Error")
        error.response = Response()

        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "secret-test-key"}),
            patch.object(
                engine,
                "_twelvedata_request",
                side_effect=error,
            ),
            self.assertLogs(level="ERROR") as captured,
        ):
            result = engine._download_twelvedata(
                "TSLA",
                engine.ASSETS["TSLA"],
                "1d",
            )

        self.assertIsNone(result)
        output = "\n".join(captured.output)
        self.assertIn("exception=HTTPError", output)
        self.assertIn("status=401", output)
        self.assertIn("reason=Unauthorized", output)
        self.assertNotIn("secret-test-key", output)

    def test_transport_failure_logs_exception_class_without_request_url(self):
        error = requests.ConnectionError(
            "connection failed for https://api.twelvedata.com/time_series?apikey=secret"
        )

        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "secret"}),
            patch.object(
                engine,
                "_twelvedata_request",
                side_effect=error,
            ),
            self.assertLogs(level="ERROR") as captured,
        ):
            result = engine._download_twelvedata(
                "TSLA",
                engine.ASSETS["TSLA"],
                "1d",
            )

        self.assertIsNone(result)
        output = "\\n".join(captured.output)
        self.assertIn("exception=ConnectionError", output)
        self.assertIn("status=sin respuesta HTTP", output)
        self.assertNotIn("secret", output)

    def test_http_404_logs_sanitized_provider_error_message(self):
        class Response:
            status_code = 404
            reason = "Not Found"

            @staticmethod
            def json():
                return {
                    "code": 404,
                    "message": "Symbol not found; credential secret-test-key",
                }

        error = requests.HTTPError("404 Client Error")
        error.response = Response()

        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "secret-test-key"}),
            patch.object(
                engine,
                "_twelvedata_request",
                side_effect=error,
            ),
            self.assertLogs(level="ERROR") as captured,
        ):
            result = engine._download_twelvedata(
                "TSLA",
                engine.ASSETS["TSLA"],
                "1d",
            )

        self.assertIsNone(result)
        output = "\\n".join(captured.output)
        self.assertIn("status=404", output)
        self.assertIn("api_code=404", output)
        self.assertIn("Symbol not found", output)
        self.assertIn("[REDACTED]", output)
        self.assertNotIn("secret-test-key", output)


    def test_http_diagnostics_redact_reason_and_code(self):
        class Response:
            status_code = 400
            reason = "Invalid secret-test-key\nheader"

            @staticmethod
            def json():
                return {"code": "secret-test-key", "message": "Bad request"}

        error = requests.HTTPError("bad request")
        error.response = Response()
        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "secret-test-key"}),
            patch.object(engine, "_twelvedata_request", side_effect=error),
            self.assertLogs(level="ERROR") as captured,
        ):
            result = engine._download_twelvedata(
                "TSLA", engine.ASSETS["TSLA"], "1d"
            )
        self.assertIsNone(result)
        output = "\n".join(captured.output)
        self.assertIn("reason=Invalid [REDACTED] header", output)
        self.assertIn("api_code=[REDACTED]", output)
        self.assertNotIn("secret-test-key", output)

    def test_rate_limit_logs_http_429_without_retrying_or_leaking_key(self):
        class Response:
            status_code = 429
            reason = "Too Many Requests"

        error = requests.HTTPError("429 Client Error")
        error.response = Response()

        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "secret"}),
            patch.object(
                engine,
                "_twelvedata_request",
                side_effect=error,
            ) as request,
            self.assertLogs(level="ERROR") as captured,
        ):
            result = engine._download_twelvedata(
                "TSLA",
                engine.ASSETS["TSLA"],
                "1d",
            )

        self.assertIsNone(result)
        request.assert_called_once()
        output = "\\n".join(captured.output)
        self.assertIn("status=429", output)
        self.assertIn("reason=Too Many Requests", output)
        self.assertNotIn("secret", output)


# ---------------------------------------------------------------------
# HUECOS EN HISTÓRICOS DIARIOS
# ---------------------------------------------------------------------

class TestDailyGaps(unittest.TestCase):

    def make_daily(self, dates):
        return make_ohlcv(
            pd.to_datetime([f"{day}T00:00:00Z" for day in dates])
        )

    def test_accepts_consecutive_crypto_daily_candles(self):
        df = self.make_daily([
            "2026-11-16",
            "2026-11-17",
            "2026-11-18",
        ])
        self.assertFalse(engine._has_daily_gaps(df, "BTC"))

    def test_rejects_missing_crypto_daily_candle(self):
        df = self.make_daily([
            "2026-11-16",
            "2026-11-18",
        ])
        with self.assertLogs("data_engine", level="ERROR") as captured:
            self.assertTrue(engine._has_daily_gaps(df, "BTC"))
        message = "\\n".join(captured.output)
        self.assertIn("anterior=2026-11-16T00:00:00+00:00", message)
        self.assertIn("siguiente=2026-11-18T00:00:00+00:00", message)
        self.assertIn("días_transcurridos=2.0", message)

    def test_ignores_crypto_daily_gap_outside_two_year_lookback(self):
        df = self.make_daily([
            "2020-11-12",
            "2020-11-15",
            "2026-11-19",
            "2026-11-20",
        ])
        self.assertFalse(engine._has_daily_gaps(df, "ETH"))

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "true"})
    def test_extended_history_still_ignores_crypto_gap_outside_retained_lookback(self):
        df = self.make_daily([
            "2020-11-12",
            "2020-11-15",
            "2026-11-19",
            "2026-11-20",
        ])
        self.assertFalse(engine._has_daily_gaps(df, "ETH"))

    @patch.dict(os.environ, {
        "BACKTEST_EXTENDED_DAILY_HISTORY": "true",
        "BACKTEST_DAILY_LOOKBACK_DAYS": "730",
    })
    def test_extended_history_still_rejects_crypto_gap_inside_retained_lookback(self):
        df = self.make_daily([
            "2026-11-16",
            "2026-11-18",
            "2026-11-19",
            "2026-11-20",
        ])
        with self.assertLogs("data_engine", level="ERROR") as captured:
            self.assertTrue(engine._has_daily_gaps(df, "ETH"))
        self.assertIn("anterior=2026-11-16T00:00:00+00:00", "\\n".join(captured.output))


    def test_accepts_us_weekend_gap(self):
        df = self.make_daily([
            "2026-11-20",
            "2026-11-23",
        ])
        self.assertFalse(engine._has_daily_gaps(df, "TSLA"))

    def test_rejects_daily_candle_on_us_market_holiday(self):
        df = self.make_daily([
            "2025-12-24",
            "2025-12-25",
            "2025-12-26",
        ])
        with self.assertLogs("data_engine", level="ERROR") as captured:
            self.assertTrue(engine._has_daily_gaps(df, "TTWO"))
        self.assertIn("DÍA NO OPERATIVO", "\\n".join(captured.output))
        self.assertIn("2025-12-25", "\\n".join(captured.output))

    def test_rejects_missing_us_trading_session(self):
        df = self.make_daily([
            "2026-11-18",
            "2026-11-20",
        ])
        self.assertTrue(engine._has_daily_gaps(df, "TSLA"))

    def test_accepts_us_carter_state_funeral_closure(self):
        df = self.make_daily([
            "2025-01-08",
            "2025-01-10",
        ])
        self.assertFalse(engine._has_daily_gaps(df, "TSLA"))


    def test_accepts_london_weekend_gap(self):
        df = self.make_daily([
            "2026-11-20",
            "2026-11-23",
        ])
        self.assertFalse(engine._has_daily_gaps(df, "CSPX"))

    def test_rejects_missing_london_trading_session(self):
        df = self.make_daily([
            "2026-11-18",
            "2026-11-20",
        ])
        self.assertTrue(engine._has_daily_gaps(df, "CSPX"))

    def test_accepts_uk_christmas_substitute_holidays(self):
        df = self.make_daily([
            "2026-12-24",
            "2026-12-29",
        ])
        self.assertFalse(engine._has_daily_gaps(df, "CNDX"))

    def test_rejects_duplicate_daily_timestamps(self):
        df = self.make_daily([
            "2026-11-18",
            "2026-11-19",
        ])
        df = pd.concat([df, df.iloc[[-1]]])
        self.assertTrue(engine._has_daily_gaps(df, "CSPX"))

    def test_rejects_empty_daily_history(self):
        self.assertTrue(
            engine._has_daily_gaps(pd.DataFrame(), "CSPX")
        )


# ---------------------------------------------------------------------
# CALENDARIOS DE MERCADO
# ---------------------------------------------------------------------

class TestMarketCalendars(unittest.TestCase):

    def test_us_thanksgiving_is_not_trading_day(self):
        self.assertFalse(
            engine._is_trading_day(
                date(2026, 11, 26),
                "TSLA",
            )
        )

    def test_us_friday_after_thanksgiving_is_trading_day(self):
        self.assertTrue(
            engine._is_trading_day(
                date(2026, 11, 27),
                "TSLA",
            )
        )

    def test_previous_us_trading_day_before_friday_after_thanksgiving(self):
        result = engine._previous_trading_day(
            date(2026, 11, 27),
            "TSLA",
        )

        self.assertEqual(
            result,
            date(2026, 11, 25),
        )

    def test_uk_christmas_substitute_holiday(self):
        result = engine._previous_trading_day(
            date(2026, 12, 29),
            "CSPX",
        )

        self.assertEqual(
            result,
            date(2026, 12, 24),
        )

    def test_uk_boxing_day_substitute_is_holiday(self):
        self.assertFalse(
            engine._is_trading_day(
                date(2026, 12, 28),
                "CSPX",
            )
        )

    def test_uk_new_year_sunday_substitute_is_monday(self):
        self.assertFalse(
            engine._is_trading_day(
                date(2017, 1, 2),
                "CSPX",
            )
        )
        self.assertTrue(
            engine._is_trading_day(
                date(2017, 1, 3),
                "CSPX",
            )
        )

    def test_uk_platinum_jubilee_market_closures_2022(self):
        for closed_day in (
            date(2022, 6, 2),
            date(2022, 6, 3),
            date(2022, 9, 19),
        ):
            with self.subTest(day=closed_day):
                self.assertFalse(
                    engine._is_trading_day(closed_day, "CSPX")
                )

    def test_uk_spring_bank_holiday_was_moved_in_2022(self):
        self.assertTrue(
            engine._is_trading_day(date(2022, 5, 30), "CSPX")
        )

    def test_uk_coronation_market_closure_2023(self):
        self.assertFalse(
            engine._is_trading_day(date(2023, 5, 8), "CNDX")
        )

    def test_crypto_does_not_use_weekend_calendar(self):
        result = engine._previous_trading_day(
            date(2026, 11, 22),
            "BTC",
        )

        self.assertEqual(
            result,
            date(2026, 11, 21),
        )

    def test_crypto_trades_on_sunday(self):
        self.assertTrue(
            engine._is_trading_day(
                date(2026, 11, 22),
                "BTC",
            )
        )

    def test_us_good_friday_is_holiday(self):
        self.assertFalse(
            engine._is_trading_day(
                date(2026, 4, 3),
                "TSLA",
            )
        )

    def test_uk_good_friday_is_holiday(self):
        self.assertFalse(
            engine._is_trading_day(
                date(2026, 4, 3),
                "CSPX",
            )
        )

    def test_uk_easter_monday_is_holiday(self):
        self.assertFalse(
            engine._is_trading_day(
                date(2026, 4, 6),
                "CSPX",
            )
        )


# ---------------------------------------------------------------------
# ZONAS HORARIAS Y CAMBIOS DST
# ---------------------------------------------------------------------

class TestMarketTimezones(unittest.TestCase):

    def test_us_market_uses_new_york_timezone(self):
        tz, opening, closing = engine._session_for_asset("TSLA")

        self.assertEqual(
            tz.key,
            "America/New_York",
        )

        self.assertEqual(
            opening.isoformat(),
            "09:30:00",
        )

        self.assertEqual(
            closing.isoformat(),
            "16:00:00",
        )

    def test_london_market_uses_london_timezone(self):
        tz, opening, closing = engine._session_for_asset("CSPX")

        self.assertEqual(
            tz.key,
            "Europe/London",
        )

        self.assertEqual(
            opening.isoformat(),
            "08:00:00",
        )

        self.assertEqual(
            closing.isoformat(),
            "16:30:00",
        )

    def test_us_open_after_spring_dst_change(self):
        tz, opening, _ = engine._session_for_asset("TSLA")

        local_open = datetime.combine(
            date(2026, 3, 9),
            opening,
            tzinfo=tz,
        )

        self.assertEqual(
            local_open.astimezone(timezone.utc),
            datetime(
                2026, 3, 9, 13, 30,
                tzinfo=timezone.utc,
            ),
        )

    def test_us_open_after_autumn_dst_change(self):
        tz, opening, _ = engine._session_for_asset("TSLA")

        local_open = datetime.combine(
            date(2026, 11, 2),
            opening,
            tzinfo=tz,
        )

        self.assertEqual(
            local_open.astimezone(timezone.utc),
            datetime(
                2026, 11, 2, 14, 30,
                tzinfo=timezone.utc,
            ),
        )

    def test_london_open_after_spring_dst_change(self):
        tz, opening, _ = engine._session_for_asset("CSPX")

        local_open = datetime.combine(
            date(2026, 3, 30),
            opening,
            tzinfo=tz,
        )

        self.assertEqual(
            local_open.astimezone(timezone.utc),
            datetime(
                2026, 3, 30, 7, 0,
                tzinfo=timezone.utc,
            ),
        )

    def test_london_open_after_autumn_dst_change(self):
        tz, opening, _ = engine._session_for_asset("CSPX")

        local_open = datetime.combine(
            date(2026, 10, 26),
            opening,
            tzinfo=tz,
        )

        self.assertEqual(
            local_open.astimezone(timezone.utc),
            datetime(
                2026, 10, 26, 8, 0,
                tzinfo=timezone.utc,
            ),
        )


# ---------------------------------------------------------------------
# SESIONES REDUCIDAS
# ---------------------------------------------------------------------

class TestEarlyMarketClose(unittest.TestCase):

    def test_us_early_close_calendar_includes_christmas_eve_and_july_third(self):
        self.assertEqual(
            engine._market_close_time("TSLA", date(2024, 12, 24)),
            engine.datetime_time(13, 0),
        )
        self.assertEqual(
            engine._market_close_time("TSLA", date(2025, 7, 3)),
            engine.datetime_time(13, 0),
        )

    def test_us_early_close_calendar_does_not_mark_observed_holiday_as_session(self):
        self.assertNotIn(date(2026, 7, 3), engine._us_early_close_dates(2026))

    def test_christmas_eve_short_session_is_not_rejected_as_missing_final_candle(self):
        index = pd.date_range(
            "2024-12-24T14:30:00Z",
            periods=14,
            freq="15min",
        )
        frame = make_ohlcv(index)
        self.assertFalse(engine._has_intraday_gaps(frame, "TSLA"))

    def test_out_of_session_bars_are_removed_on_early_close(self):
        regular = pd.date_range(
            "2024-12-24T14:30:00Z",
            periods=14,
            freq="15min",
        )
        provider_extras = pd.DatetimeIndex([
            "2024-12-24T18:00:00Z",
            "2024-12-24T20:45:00Z",
        ])
        frame = make_ohlcv(regular.append(provider_extras).sort_values())

        filtered = engine._filter_out_of_session_intraday(frame, "TSLA")

        self.assertEqual(len(filtered), 14)
        self.assertEqual(
            filtered.index[-1].tz_convert("America/New_York").time(),
            engine.datetime_time(12, 45),
        )
        self.assertFalse(engine._has_intraday_gaps(filtered, "TSLA"))

    def test_genuine_gap_inside_session_is_not_hidden_by_filter(self):
        regular = pd.date_range(
            "2024-12-24T14:30:00Z",
            periods=14,
            freq="15min",
        ).delete(5)
        provider_extras = pd.DatetimeIndex([
            "2024-12-24T18:00:00Z",
        ])
        frame = make_ohlcv(regular.append(provider_extras).sort_values())

        filtered = engine._filter_out_of_session_intraday(frame, "TSLA")

        self.assertEqual(len(filtered), 13)
        self.assertTrue(engine._has_intraday_gaps(filtered, "TSLA"))

    def test_bars_on_market_holidays_are_not_silently_removed(self):
        frame = make_ohlcv(pd.DatetimeIndex(["2024-12-25T14:30:00Z"]))

        filtered = engine._filter_out_of_session_intraday(frame, "TSLA")

        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered.index[0].date(), date(2024, 12, 25))

    def test_friday_after_thanksgiving_has_early_close(self):
        with patch.object(
            engine,
            "datetime",
            FrozenDateTimeEarlyClose,
        ):
            result = engine._last_expected_intraday_timestamp(
                "TSLA",
                datetime(
                    2026, 11, 27, 18, 30,
                    tzinfo=timezone.utc,
                ),
            )

        expected = datetime(
            2026, 11, 27, 17, 45,
            tzinfo=timezone.utc,
        )

        self.assertEqual(
            result.astimezone(timezone.utc),
            expected,
        )


# ---------------------------------------------------------------------
# CACHÉ
# ---------------------------------------------------------------------

class TestDataCache(unittest.TestCase):

    def setUp(self):
        self.index = pd.date_range(
            "2026-11-19T12:00:00Z",
            periods=3,
            freq="15min",
        )

        self.df = make_ohlcv(self.index)

    def test_save_and_retrieve_cached_data(self):
        with patch.object(
            engine,
            "_data_cache",
            {},
        ):
            engine._save_cached_data(
                "BTC",
                "15m",
                self.df,
            )

            result = engine._get_cached_data(
                "BTC",
                "15m",
            )

        self.assertIsNotNone(result)
        pd.testing.assert_frame_equal(result, self.df)

    def test_cached_data_is_returned_as_copy(self):
        with patch.object(
            engine,
            "_data_cache",
            {},
        ):
            engine._save_cached_data(
                "BTC",
                "15m",
                self.df,
            )

            result = engine._get_cached_data(
                "BTC",
                "15m",
            )

            result.iloc[0, 0] = 9999

            cached_again = engine._get_cached_data(
                "BTC",
                "15m",
            )

        self.assertNotEqual(
            cached_again.iloc[0, 0],
            9999,
        )

    def test_expired_cache_is_rejected(self):
        key = ("BTC", "15m")

        expired_at = (
            engine.time.monotonic()
            - engine.CACHE_TTL["15m"]
            - 1
        )

        with patch.object(
            engine,
            "_data_cache",
            {
                key: (self.df.copy(), expired_at),
            },
        ):
            result = engine._get_cached_data(
                "BTC",
                "15m",
            )

        self.assertIsNone(result)

    def test_missing_cache_returns_none(self):
        with patch.object(
            engine,
            "_data_cache",
            {},
        ):
            result = engine._get_cached_data(
                "BTC",
                "15m",
            )

        self.assertIsNone(result)

    def test_cache_is_separated_by_asset_and_interval(self):
        with patch.object(
            engine,
            "_data_cache",
            {},
        ):
            engine._save_cached_data(
                "BTC",
                "15m",
                self.df,
            )

            result = engine._get_cached_data(
                "BTC",
                "1d",
            )

        self.assertIsNone(result)

    def test_download_uses_cached_data_when_valid(self):
        with patch.object(
            engine,
            "_get_cached_data",
            return_value=self.df.copy(),
        ), patch.object(
            engine,
            "_download_twelvedata",
        ) as downloader, patch.object(
            engine,
            "PROVIDER_MAP",
            {"BTC": "twelvedata"},
        ), patch.object(
            engine,
            "ASSETS",
            {
                "BTC": {
                    "enabled": True,
                    "currency": "USD",
                }
            },
        ):

            result = engine.download_data(
                "BTC",
                "15m",
            )

        downloader.assert_not_called()
        self.assertIsNotNone(result)


# ---------------------------------------------------------------------
# DESCARGA YAHOO: VELAS INCOMPLETAS
# ---------------------------------------------------------------------

class TestYahooDownload(unittest.TestCase):

    def test_retries_intraday_http_422_with_shorter_window(self):
        index = pd.date_range(
            "2026-10-01T13:30:00Z",
            periods=220,
            freq="15min",
        )
        payload = {
            "chart": {
                "error": None,
                "result": [{
                    "meta": {
                        "currency": "USD",
                        "fullExchangeName": "London Stock Exchange",
                        "exchangeTimezoneName": "Europe/London",
                    },
                    "timestamp": [int(value.timestamp()) for value in index],
                    "indicators": {
                        "quote": [{
                            "open": [100.0] * len(index),
                            "high": [102.0] * len(index),
                            "low": [99.0] * len(index),
                            "close": [101.0] * len(index),
                            "volume": [1000] * len(index),
                        }],
                    },
                }],
            },
        }

        class Response422:
            status_code = 422

        class ResponseOK:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return payload

        with (
            patch.object(engine, "datetime", FrozenDateTime),
            patch.object(
                engine.requests,
                "get",
                side_effect=[Response422(), ResponseOK()],
            ) as request,
            patch.object(
                engine,
                "_remove_incomplete_candle",
                side_effect=lambda frame, interval, asset: frame,
            ),
            patch.object(engine, "_has_intraday_gaps", return_value=False),
        ):
            result = engine._download_yahoo(
                "CNDX",
                {"yahoo": "CNDX.L", "currency": "USD"},
                "15m",
            )

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 220)
        self.assertEqual(request.call_count, 2)
        first_period = request.call_args_list[0].kwargs["params"]["period1"]
        second_period = request.call_args_list[1].kwargs["params"]["period1"]
        self.assertGreater(second_period, first_period)

    def test_discards_incomplete_daily_candle_before_ohlc_validation(self):
        # Build actual London exchange sessions, not weekdays: weekday-only
        # fixtures include holidays that the daily validator now correctly rejects.
        candidates = pd.bdate_range(
            end="2026-11-19",
            periods=400,
            tz="UTC",
        )
        index = pd.DatetimeIndex([
            timestamp
            for timestamp in candidates
            if engine._is_trading_day(timestamp.date(), "CSPX")
        ][-221:])
        self.assertEqual(len(index), 221)
        values = {
            "open": [100.0] * len(index),
            "high": [102.0] * len(index),
            "low": [99.0] * len(index),
            "close": [101.0] * len(index),
            "volume": [1000] * len(index),
        }

        # La última vela corresponde al día actual y aún no está cerrada.
        # Yahoo puede devolver OHLC nulo en esa fila.
        for field in ("open", "high", "low", "close"):
            values[field][-1] = None

        payload = {
            "chart": {
                "error": None,
                "result": [{
                    "meta": {
                        "currency": "USD",
                        "fullExchangeName": "London Stock Exchange",
                        "exchangeTimezoneName": "Europe/London",
                    },
                    "timestamp": [int(value.timestamp()) for value in index],
                    "indicators": {
                        "quote": [values],
                    },
                }],
            },
        }

        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return payload

        with (
            patch.object(engine, "datetime", FrozenDateTime),
            patch.object(engine.requests, "get", return_value=FakeResponse()),
        ):
            result = engine._download_yahoo(
                "CSPX",
                {"yahoo": "CSPX.L", "currency": "USD"},
                "1d",
            )

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 220)
        self.assertTrue(np.isfinite(result[["Open", "High", "Low", "Close"]]).all().all())
        self.assertNotIn(index[-1], result.index)


# ---------------------------------------------------------------------
# DESCARGA PRINCIPAL Y VALIDACIONES BASICAS
# ---------------------------------------------------------------------

class TestDownloadData(unittest.TestCase):

    def test_rejects_unsupported_interval(self):
        result = engine.download_data(
            "BTC",
            "5m",
        )

        self.assertIsNone(result)

    def test_rejects_unknown_asset(self):
        with patch.object(
            engine,
            "ASSETS",
            {},
        ):
            result = engine.download_data(
                "UNKNOWN",
                "15m",
            )

        self.assertIsNone(result)

    def test_rejects_disabled_asset(self):
        with patch.object(
            engine,
            "ASSETS",
            {
                "BTC": {
                    "enabled": False,
                }
            },
        ):
            result = engine.download_data(
                "BTC",
                "15m",
            )

        self.assertIsNone(result)

    def test_rejects_asset_without_provider(self):
        with patch.object(
            engine,
            "ASSETS",
            {
                "UNKNOWN": {
                    "enabled": True,
                    "currency": "USD",
                }
            },
        ), patch.object(
            engine,
            "PROVIDER_MAP",
            {},
        ), patch.object(
            engine,
            "_get_cached_data",
            return_value=None,
        ):

            result = engine.download_data(
                "UNKNOWN",
                "15m",
            )

        self.assertIsNone(result)

    def test_dispatches_crypto_to_twelvedata(self):
        expected = make_ohlcv(
            pd.date_range(
                "2026-11-19T12:00:00Z",
                periods=3,
                freq="15min",
            )
        )

        with patch.object(
            engine,
            "ASSETS",
            {
                "BTC": {
                    "enabled": True,
                    "currency": "USD",
                }
            },
        ), patch.object(
            engine,
            "_get_cached_data",
            return_value=None,
        ), patch.object(
            engine,
            "_download_twelvedata",
            return_value=expected,
        ) as downloader, patch.object(
            engine,
            "_save_cached_data",
        ):

            result = engine.download_data(
                "BTC",
                "15m",
            )

        downloader.assert_called_once()
        self.assertIsNotNone(result)

    def test_dispatches_etf_to_yahoo(self):
        expected = make_ohlcv(
            pd.date_range(
                "2026-11-18T14:30:00Z",
                periods=3,
                freq="15min",
            )
        )

        with patch.object(
            engine,
            "ASSETS",
            {
                "CSPX": {
                    "enabled": True,
                    "currency": "USD",
                    "yahoo": "CSPX.L",
                }
            },
        ), patch.object(
            engine,
            "_get_cached_data",
            return_value=None,
        ), patch.object(
            engine,
            "_download_yahoo",
            return_value=expected,
        ) as downloader, patch.object(
            engine,
            "_save_cached_data",
        ):

            result = engine.download_data(
                "CSPX",
                "15m",
            )

        downloader.assert_called_once()
        self.assertIsNotNone(result)

    def test_does_not_cache_failed_download(self):
        with patch.object(
            engine,
            "ASSETS",
            {
                "BTC": {
                    "enabled": True,
                    "currency": "USD",
                }
            },
        ), patch.object(
            engine,
            "_get_cached_data",
            return_value=None,
        ), patch.object(
            engine,
            "_download_twelvedata",
            return_value=None,
        ), patch.object(
            engine,
            "_save_cached_data",
        ) as save_cache:

            result = engine.download_data(
                "BTC",
                "15m",
            )

        self.assertIsNone(result)
        save_cache.assert_not_called()


# ---------------------------------------------------------------------
# TIMESTAMP DE DATOS
# ---------------------------------------------------------------------

class TestDataTimestamp(unittest.TestCase):

    def test_returns_none_for_none(self):
        self.assertIsNone(
            engine.get_data_timestamp(None)
        )

    def test_returns_none_for_empty_dataframe(self):
        self.assertIsNone(
            engine.get_data_timestamp(pd.DataFrame())
        )

    def test_returns_last_timestamp_in_utc(self):
        index = pd.date_range(
            "2026-11-19T12:00:00Z",
            periods=3,
            freq="15min",
        )

        df = make_ohlcv(index)

        result = engine.get_data_timestamp(df)

        self.assertEqual(
            result,
            index[-1],
        )

        self.assertEqual(
            str(result.tz),
            "UTC",
        )

    def test_converts_local_timestamp_to_utc(self):
        index = pd.date_range(
            "2026-11-19T13:00:00",
            periods=3,
            freq="15min",
        ).tz_localize("Europe/Madrid")

        df = make_ohlcv(index)

        result = engine.get_data_timestamp(df)

        self.assertEqual(
            str(result.tz),
            "UTC",
        )


class TestAutomatedScanSchedulingHelpers(unittest.TestCase):

    def setUp(self):
        self._asset_config_patch = patch.dict(engine.ASSETS, {symbol: {**engine.ASSETS[symbol], "enabled": True} for symbol in ("CSPX", "CNDX")})
        self._asset_config_patch.start()
        self.addCleanup(self._asset_config_patch.stop)

    def test_market_sessions_use_configured_exchange_calendar_holidays(self):
        self.assertFalse(engine._is_trading_day(date(2026, 11, 26), "AAPL"))
        self.assertFalse(engine._is_trading_day(date(2026, 12, 25), "CSPX"))

    def test_us_early_close_comes_from_exchange_calendar(self):
        self.assertEqual(
            engine._market_close_time("AAPL", date(2026, 11, 27)),
            datetime_time(13, 0),
        )

    def test_london_early_close_comes_from_exchange_calendar(self):
        self.assertEqual(
            engine._market_close_time("CSPX", date(2026, 12, 24)),
            datetime_time(12, 30),
        )

    def test_unknown_market_calendar_fails_closed(self):
        with patch.dict(
            engine.ASSETS,
            {"UNKNOWN_CALENDAR": {"enabled": True, "market_calendar": "UNKNOWN"}},
        ):
            self.assertFalse(
                engine.is_intraday_market_open(
                    "UNKNOWN_CALENDAR",
                    now=datetime(2026, 11, 19, 15, 0, tzinfo=timezone.utc),
                )
            )

    def test_intraday_scan_skips_before_us_open(self):
        with patch.object(engine, "datetime", FrozenDateTimeBeforeOpen):
            self.assertFalse(engine.is_intraday_market_open("AAPL"))

    def test_intraday_scan_runs_during_us_session(self):
        with patch.object(engine, "datetime", FrozenDateTimeDuringSession):
            self.assertTrue(engine.is_intraday_market_open("AAPL"))


    def test_intraday_scan_allows_brief_post_close_data_publication_window(self):
        now = datetime(2026, 11, 19, 21, 3, tzinfo=timezone.utc)
        self.assertTrue(engine.is_intraday_market_open("AAPL", now=now))

    def test_intraday_scan_skips_after_us_close(self):
        with patch.object(engine, "datetime", FrozenDateTimeAfterClose):
            self.assertFalse(engine.is_intraday_market_open("AAPL"))

    def test_intraday_scan_skips_after_early_us_close(self):
        with patch.object(engine, "datetime", FrozenDateTimeEarlyClose):
            self.assertFalse(engine.is_intraday_market_open("AAPL"))

    def test_intraday_scan_uses_london_session(self):
        now = datetime(2026, 11, 19, 15, 50, tzinfo=timezone.utc)
        self.assertTrue(engine.is_intraday_market_open("CSPX", now=now))

    def test_crypto_intraday_scan_runs_on_sunday(self):
        sunday = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(engine.is_intraday_market_open("BTC", now=sunday))

    def test_intraday_expiry_uses_completed_candle_and_two_future_bars(self):
        expiry = engine.signal_expiry_at(
            "BTC",
            "15m",
            generated_at="2026-11-21T12:03:00Z",
            data_timestamp="2026-11-21T11:45:00Z",
            validity_bars=2,
        )
        self.assertEqual(expiry, datetime(2026, 11, 21, 12, 30, tzinfo=timezone.utc))

    def test_equity_intraday_expiry_counts_only_session_bars(self):
        expiry = engine.signal_expiry_at(
            "AAPL", "15m",
            generated_at="2026-11-20T16:50:00Z",
            data_timestamp="2026-11-20T16:45:00Z",
            validity_bars=2,
        )
        self.assertEqual(expiry, datetime(2026, 11, 20, 17, 30, tzinfo=timezone.utc))

    def test_equity_intraday_expiry_skips_weekend_after_market_close(self):
        expiry = engine.signal_expiry_at(
            "AAPL", "15m",
            generated_at="2026-11-20T20:50:00Z",
            data_timestamp="2026-11-20T20:45:00Z",
            validity_bars=2,
        )
        self.assertEqual(expiry, datetime(2026, 11, 23, 15, 0, tzinfo=timezone.utc))

    def test_equity_intraday_expiry_skips_exchange_holiday(self):
        expiry = engine.signal_expiry_at(
            "AAPL", "15m",
            generated_at="2026-11-25T20:50:00Z",
            data_timestamp="2026-11-25T20:45:00Z",
            validity_bars=2,
        )
        self.assertEqual(expiry, datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc))

    def test_equity_intraday_expiry_respects_early_close(self):
        # Friday after Thanksgiving closes at 13:00 ET; the next bars are Monday.
        expiry = engine.signal_expiry_at(
            "AAPL", "15m",
            generated_at="2026-11-27T17:50:00Z",
            data_timestamp="2026-11-27T17:45:00Z",
            validity_bars=2,
        )
        self.assertEqual(expiry, datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc))

    def test_london_intraday_expiry_respects_christmas_eve_early_close(self):
        expiry = engine.signal_expiry_at(
            "CSPX", "15m",
            generated_at="2026-12-24T12:20:00Z",
            data_timestamp="2026-12-24T12:15:00Z",
            validity_bars=2,
        )
        self.assertEqual(expiry, datetime(2026, 12, 29, 8, 30, tzinfo=timezone.utc))

    def test_london_intraday_expiry_respects_new_years_eve_early_close(self):
        expiry = engine.signal_expiry_at(
            "CNDX", "15m",
            generated_at="2026-12-31T12:20:00Z",
            data_timestamp="2026-12-31T12:15:00Z",
            validity_bars=2,
        )
        self.assertEqual(expiry, datetime(2027, 1, 4, 8, 30, tzinfo=timezone.utc))

    def test_crypto_daily_expiry_uses_utc_day_boundaries(self):
        expiry = engine.signal_expiry_at(
            "BTC",
            "1d",
            generated_at=datetime(2026, 11, 21, 0, 30, tzinfo=timezone.utc),
            validity_bars=2,
        )
        self.assertEqual(expiry, datetime(2026, 11, 23, 0, 0, tzinfo=timezone.utc))

    def test_us_daily_expiry_uses_next_two_sessions(self):
        generated = datetime(2026, 11, 19, 15, 50, tzinfo=timezone.utc)
        expiry = engine.signal_expiry_at(
            "AAPL", "1d", generated_at=generated, validity_bars=2
        )
        self.assertEqual(expiry, datetime(2026, 11, 20, 21, 30, tzinfo=timezone.utc))

    def test_us_daily_expiry_skips_weekend(self):
        generated = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)
        expiry = engine.signal_expiry_at(
            "AAPL", "1d", generated_at=generated, validity_bars=2
        )
        self.assertEqual(expiry, datetime(2026, 11, 24, 21, 30, tzinfo=timezone.utc))

    def test_expiry_rejects_unknown_timeframe(self):
        with self.assertRaises(ValueError):
            engine.signal_expiry_at("AAPL", "5m")





class TestYahooDailyHistoryDownload(unittest.TestCase):
    @patch.object(engine.yf, "Ticker")
    def test_daily_history_disables_yfinance_repair_heuristics_and_normalizes_dates(self, ticker):
        index = pd.DatetimeIndex(
            ["2025-01-02 00:00:00", "2025-01-03 00:00:00"],
            tz="Europe/London",
        )
        frame = make_ohlcv(index)
        ticker.return_value.history.return_value = frame

        result = engine._download_yahoo_daily_history(
            "CSPX.L",
            datetime(2025, 1, 1, tzinfo=timezone.utc),
            datetime(2025, 1, 5, tzinfo=timezone.utc),
        )

        ticker.return_value.history.assert_called_once()
        self.assertFalse(
            ticker.return_value.history.call_args.kwargs["repair"]
        )
        self.assertEqual(str(result.index.tz), "UTC")
        self.assertEqual(
            result.index[0],
            pd.Timestamp("2025-01-02 00:00:00", tz="UTC"),
        )
        self.assertEqual(
            list(result.columns),
            ["Open", "High", "Low", "Close", "Volume"],
        )


class TestExtendedDailyYahooLookback(unittest.TestCase):
    def test_extended_daily_yahoo_uses_requested_lookback(self):
        now = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)
        with patch.dict(
            os.environ,
            {
                "BACKTEST_EXTENDED_DAILY_HISTORY": "true",
                "BACKTEST_DAILY_LOOKBACK_DAYS": "1825",
            },
        ):
            start = engine._extended_daily_yahoo_start(now)
        self.assertEqual(start, now - timedelta(days=1825))

    def test_extended_daily_yahoo_rejects_invalid_lookback(self):
        for value in ("abc", "100", "5000"):
            with self.subTest(value=value), patch.dict(
                os.environ,
                {
                    "BACKTEST_EXTENDED_DAILY_HISTORY": "true",
                    "BACKTEST_DAILY_LOOKBACK_DAYS": value,
                },
            ):
                with self.assertRaises(ValueError):
                    engine._extended_daily_yahoo_start(
                        datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)
                    )


class TestExtendedDailyYahooCleaning(unittest.TestCase):
    def setUp(self):
        self.frame = make_ohlcv(
            pd.bdate_range("2025-01-01", periods=260, tz="UTC")
        )

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "true"})
    def test_extended_daily_drops_rows_with_nonfinite_ohlc(self):
        frame = self.frame.copy()
        frame.iloc[10, frame.columns.get_loc("Open")] = np.nan

        cleaned = engine._drop_invalid_ohlc_rows(frame, "CSPX", "1d")

        self.assertEqual(len(cleaned), len(frame) - 1)
        self.assertTrue(
            np.isfinite(cleaned[["Open", "High", "Low", "Close"]].to_numpy()).all()
        )

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "false"})
    def test_live_daily_keeps_strict_missing_ohlc_behavior(self):
        frame = self.frame.copy()
        frame.iloc[10, frame.columns.get_loc("Open")] = np.nan

        unchanged = engine._drop_invalid_ohlc_rows(frame, "CSPX", "1d")

        self.assertEqual(len(unchanged), len(frame))
        self.assertTrue(pd.isna(unchanged["Open"].iloc[10]))

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "true"})
    def test_intraday_is_not_cleaned_by_daily_backtest_filter(self):
        frame = self.frame.copy()
        frame.iloc[10, frame.columns.get_loc("Open")] = np.nan

        unchanged = engine._drop_invalid_ohlc_rows(frame, "CSPX", "15m")

        self.assertEqual(len(unchanged), len(frame))


class TestExtendedDailyHistoryIsBacktestOnly(unittest.TestCase):
    def setUp(self):
        self._asset_config_patch = patch.dict(engine.ASSETS, {symbol: {**engine.ASSETS[symbol], "enabled": True} for symbol in ("CSPX", "CNDX")})
        self._asset_config_patch.start()
        self.addCleanup(self._asset_config_patch.stop)
        engine._data_cache.clear()

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "true"})
    @patch.object(engine, "_get_cached_data")
    @patch.object(engine, "_download_yahoo")
    @patch.object(engine, "download_eodhd_daily")
    @patch.object(engine, "_save_cached_data")
    def test_london_extended_daily_uses_yahoo_and_bypasses_cache(
        self, save_cache, eodhd, yahoo, get_cache
    ):
        frame = make_ohlcv(pd.bdate_range("2025-01-01", periods=260, tz="UTC"))
        yahoo.return_value = frame

        with patch.object(engine, "_remove_incomplete_candle", side_effect=lambda frame, interval: frame), patch.object(engine, "_has_daily_gaps", return_value=None):
            result = engine.download_data("CSPX", "1d")

        get_cache.assert_not_called()
        yahoo.assert_called_once()
        eodhd.assert_not_called()
        self.assertEqual(result.attrs["data_provider"], "yahoo")
        self.assertTrue(result.attrs["price_adjustment_verified"])

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "false", "BACKTEST_DAILY_YAHOO_FALLBACK": "true"})
    @patch.object(engine, "_get_cached_data", return_value=None)
    @patch.object(engine, "_download_yahoo")
    @patch.object(engine, "download_eodhd_daily")
    @patch.object(engine, "_save_cached_data")
    def test_london_daily_keeps_eodhd_when_yahoo_fallback_is_enabled(
        self, save_cache, eodhd, yahoo, get_cache
    ):
        frame = make_ohlcv(pd.bdate_range("2025-01-01", periods=260, tz="UTC"))
        eodhd.return_value = frame

        with patch.object(engine, "_remove_incomplete_candle", side_effect=lambda frame, interval: frame), patch.object(engine, "_has_daily_gaps", return_value=None):
            result = engine.download_data("CSPX", "1d")

        eodhd.assert_called_once()
        yahoo.assert_not_called()
        self.assertEqual(result.attrs["data_provider"], "eodhd")

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "true"})
    @patch.object(engine, "_get_cached_data")
    @patch.object(engine, "_download_twelvedata")
    @patch.object(engine, "_save_cached_data")
    def test_extended_daily_twelvedata_bypasses_cache(
        self, save_cache, twelvedata, get_cache
    ):
        frame = make_ohlcv(pd.bdate_range("2025-01-01", periods=260, tz="UTC"))
        twelvedata.return_value = frame

        with patch.object(engine, "_remove_incomplete_candle", side_effect=lambda frame, interval: frame), patch.object(engine, "_has_daily_gaps", return_value=None):
            result = engine.download_data("BTC", "1d")

        get_cache.assert_not_called()
        twelvedata.assert_called_once()
        self.assertEqual(result.attrs["data_provider"], "twelvedata")

class TestExtendedHistoryIsBacktestOnly(unittest.TestCase):

    def setUp(self):
        self.frame = make_ohlcv(
            pd.date_range(
                "2026-11-18T00:00:00Z",
                periods=220,
                freq="15min",
            )
        )

    def test_extended_backfill_requires_explicit_backtest_flag(self):
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(engine, "_get_cached_data", return_value=None),
            patch.object(engine, "_download_twelvedata", return_value=self.frame) as normal,
            patch.object(engine, "_download_twelvedata_extended") as extended,
            patch.object(engine, "_save_cached_data"),
        ):
            result = engine.download_data("BTC", "15m")

        self.assertIsNotNone(result)
        normal.assert_called_once()
        extended.assert_not_called()


    def test_extended_backfill_bypasses_normal_five_thousand_bar_cache(self):
        with (
            patch.dict(
                "os.environ",
                {
                    "BACKTEST_EXTENDED_INTRADAY_HISTORY": "true",
                },
            ),
            patch.object(engine, "_get_cached_data", return_value=self.frame) as cache,
            patch.object(
                engine, "_download_twelvedata_extended", return_value=self.frame
            ) as extended,
            patch.object(engine, "_save_cached_data"),
        ):
            result = engine.download_data("BTC", "15m")

        self.assertIsNotNone(result)
        cache.assert_not_called()
        extended.assert_called_once()

    def test_extended_backfill_is_used_only_when_flag_is_true(self):
        with (
            patch.dict(
                "os.environ",
                {
                    "BACKTEST_EXTENDED_INTRADAY_HISTORY": "true",
                },
            ),
            patch.object(engine, "_get_cached_data", return_value=None),
            patch.object(engine, "_download_twelvedata") as normal,
            patch.object(
                engine, "_download_twelvedata_extended", return_value=self.frame
            ) as extended,
            patch.object(engine, "_save_cached_data"),
        ):
            result = engine.download_data("BTC", "15m")

        self.assertIsNotNone(result)
        extended.assert_called_once()
        normal.assert_not_called()

class TestTwelveDataHistoricalWindows(unittest.TestCase):

    def test_crypto_history_is_chunked_below_five_thousand_bars(self):
        end = datetime(2026, 11, 21, 3, 23, tzinfo=timezone.utc)
        windows = engine.twelvedata_history_windows(
            "BTC", end=end, lookback_days=700
        )
        self.assertEqual(len(windows), 14)
        self.assertEqual(windows[-1][1], datetime(2026, 11, 21, 3, 15, tzinfo=timezone.utc))
        for start, finish in windows:
            self.assertEqual(finish - start, timedelta(days=50))

    def test_equity_history_uses_larger_contiguous_windows(self):
        end = datetime(2026, 11, 21, 3, 23, tzinfo=timezone.utc)
        windows = engine.twelvedata_history_windows(
            "AAPL", end=end, lookback_days=700
        )
        self.assertEqual(len(windows), 4)
        self.assertEqual(windows[0][0], windows[0][1] - timedelta(days=180))
        self.assertTrue(all(
            timedelta(0) < finish - start <= timedelta(days=180)
            for start, finish in windows
        ))
        for previous, current in zip(windows, windows[1:]):
            self.assertEqual(previous[1], current[0])

    def test_historical_windows_reject_invalid_lookback(self):
        for days in (0, -1, True, 1.5):
            with self.subTest(days=days):
                with self.assertRaises(ValueError):
                    engine.twelvedata_history_windows(
                        "BTC",
                        end=datetime(2026, 11, 21, tzinfo=timezone.utc),
                        lookback_days=days,
                    )

    def test_historical_windows_require_timezone_aware_end(self):
        with self.assertRaises(ValueError):
            engine.twelvedata_history_windows(
                "BTC",
                end=datetime(2026, 11, 21),
                lookback_days=50,
            )



class TestTwelveDataDateRangeFormatting(unittest.TestCase):

    def test_extended_backfill_uses_documented_space_separated_datetimes(self):
        start = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)
        end = datetime(2026, 11, 21, 0, 0, tzinfo=timezone.utc)
        frame = make_ohlcv(
            pd.date_range(
                "2026-11-18T00:00:00Z",
                periods=220,
                freq="15min",
            )
        )
        with (
            patch.object(
                engine, "twelvedata_history_windows", return_value=[(start, end)]
            ),
            patch.object(
                engine, "_download_twelvedata", return_value=frame
            ) as download,
            patch.object(engine, "_normalise_dataframe", return_value=frame),
            patch.object(engine, "_has_intraday_gaps", return_value=False),
        ):
            result = engine._download_twelvedata_extended(
                "BTC", {"symbol": "BTC/USD"}, "15m"
            )

        self.assertIsNotNone(result)
        self.assertEqual(
            download.call_args.kwargs["start_date"],
            "2026-11-20 00:00:00",
        )
        self.assertEqual(
            download.call_args.kwargs["end_date"],
            "2026-11-21 00:00:00",
        )




    @patch.dict(os.environ, {"BACKTEST_DAILY_YAHOO_FALLBACK": "true"})
    @patch.object(engine, "_get_cached_data", return_value=None)
    @patch.object(engine, "_save_cached_data")
    @patch.object(engine, "_download_yahoo")
    def test_opt_in_daily_backtest_uses_yahoo_for_equities_without_changing_live_provider(
        self, download_yahoo, save_cache, get_cache
    ):
        index = pd.date_range("2025-01-01", periods=230, freq="D", tz="UTC")
        frame = pd.DataFrame(
            {
                "Open": np.full(len(index), 100.0),
                "High": np.full(len(index), 102.0),
                "Low": np.full(len(index), 99.0),
                "Close": np.full(len(index), 101.0),
                "Volume": np.full(len(index), 1000.0),
            },
            index=index,
        )
        download_yahoo.return_value = frame

        with patch.object(engine, "_has_daily_gaps", return_value=False):
            result = engine.download_data("AAPL", "1d")

        self.assertIsNotNone(result)
        self.assertEqual(result.attrs["data_provider"], "yahoo")
        self.assertTrue(result.attrs["price_adjustment_verified"])
        download_yahoo.assert_called_once_with("AAPL", engine._asset_config("AAPL"), "1d")
        save_cache.assert_called_once()

    @patch.dict(os.environ, {"BACKTEST_DAILY_YAHOO_FALLBACK": "true"})
    @patch.object(engine, "_get_cached_data", return_value=None)
    @patch.object(engine, "_save_cached_data")
    @patch.object(engine, "_download_twelvedata")
    @patch.object(engine, "_download_yahoo")
    def test_opt_in_yahoo_fallback_does_not_override_crypto_daily_provider(
        self, download_yahoo, download_twelvedata, save_cache, get_cache
    ):
        index = pd.date_range("2025-01-01", periods=230, freq="D", tz="UTC")
        frame = make_ohlcv(index)
        download_twelvedata.return_value = frame

        result = engine.download_data("BTC", "1d")

        self.assertIsNotNone(result)
        self.assertEqual(result.attrs["data_provider"], "twelvedata")
        self.assertEqual(
            result.attrs["price_adjustment_policy"],
            "raw_unadjusted_crypto_spot",
        )
        download_twelvedata.assert_called_once_with(
            "BTC", engine._asset_config("BTC"), "1d"
        )
        download_yahoo.assert_not_called()

    @patch.dict(os.environ, {}, clear=True)
    @patch.object(engine, "_get_cached_data", return_value=None)
    @patch.object(engine, "_save_cached_data")
    @patch.object(engine, "_download_twelvedata")
    def test_daily_live_provider_remains_twelvedata_when_backtest_fallback_is_off(
        self, download_twelvedata, save_cache, get_cache
    ):
        index = pd.date_range("2025-01-01", periods=230, freq="D", tz="UTC")
        frame = pd.DataFrame(
            {
                "Open": np.full(len(index), 100.0),
                "High": np.full(len(index), 102.0),
                "Low": np.full(len(index), 99.0),
                "Close": np.full(len(index), 101.0),
                "Volume": np.full(len(index), 1000.0),
            },
            index=index,
        )
        download_twelvedata.return_value = frame

        result = engine.download_data("BTC", "1d")

        self.assertIsNotNone(result)
        self.assertEqual(result.attrs["data_provider"], "twelvedata")
        self.assertTrue(result.attrs["price_adjustment_verified"])
        self.assertEqual(
            result.attrs["price_adjustment_policy"],
            "raw_unadjusted_crypto_spot",
        )
        self.assertEqual(
            result.attrs["price_adjustment_verification_status"],
            "NOT_APPLICABLE_CRYPTO_SPOT",
        )
        download_twelvedata.assert_called_once_with("BTC", engine._asset_config("BTC"), "1d")
        save_cache.assert_called_once()

if __name__ == "__main__":
    unittest.main()


class TestYahooAlternateDailyOhlcRepair(unittest.TestCase):
    def setUp(self):
        self.index = pd.bdate_range(
            "2025-01-01", "2026-11-18", tz="UTC"
        )
        self.primary = make_ohlcv(self.index)
        self.alternate = make_ohlcv(self.index)
        self.bad_date = pd.Timestamp("2026-03-02", tz="UTC")
        self.assert_date_present = self.bad_date in self.index

    def test_only_structurally_invalid_primary_field_is_excluded_from_comparison(self):
        row = self.primary.loc[self.bad_date].copy()
        row["Low"] = 101.5
        trusted = engine._trusted_primary_ohlc_columns(row)
        self.assertNotIn("Low", trusted)
        self.assertTrue({"Open", "High", "Close"}.issubset(trusted))

    def test_repairs_structurally_invalid_lse_bar_from_same_date_six_bar(self):
        self.assertTrue(self.assert_date_present)
        self.primary.loc[self.bad_date, "Low"] = 101.5

        repaired, metadata = engine._patch_incoherent_daily_ohlc_from_alternate(
            self.primary, self.alternate, "CSPX", "CSSPX.SW"
        )

        self.assertIsNotNone(repaired)
        self.assertEqual(repaired.loc[self.bad_date, "Low"], 99.0)
        self.assertEqual(metadata["ohlc_repair_count"], 1)
        self.assertEqual(metadata["ohlc_repair_source_ticker"], "CSSPX.SW")
        self.assertFalse(engine._invalid_ohlc_mask(repaired).any())

    def test_uses_open_anchor_when_close_deviation_exceeds_limit(self):
        self.primary.loc[self.bad_date, "Low"] = 101.5
        self.alternate.loc[self.bad_date, "Close"] = 102.5

        repaired, metadata = engine._patch_incoherent_daily_ohlc_from_alternate(
            self.primary, self.alternate, "CSPX", "CSSPX.SW"
        )

        self.assertIsNotNone(repaired)
        self.assertEqual(repaired.loc[self.bad_date, "Low"], 99.0)
        self.assertEqual(metadata["ohlc_repair_count"], 1)
        self.assertIn("Open fallback", metadata["ohlc_repair_comparison_policy"])

    def test_uses_open_anchor_when_alternate_close_is_missing(self):
        self.primary.loc[self.bad_date, "Low"] = 101.5
        self.alternate.loc[self.bad_date, "Close"] = np.nan

        repaired, metadata = engine._patch_incoherent_daily_ohlc_from_alternate(
            self.primary, self.alternate, "CSPX", "CSSPX.SW"
        )

        self.assertIsNotNone(repaired)
        self.assertEqual(repaired.loc[self.bad_date, "Low"], 99.0)
        self.assertIsNone(metadata["ohlc_repair_max_close_deviation_pct"])

    def test_rejects_repair_when_no_common_close_or_open_anchor_matches(self):
        self.primary.loc[self.bad_date, "Low"] = 101.5
        self.alternate.loc[self.bad_date, "Open"] = 103.0
        self.alternate.loc[self.bad_date, "Close"] = 103.0

        repaired, metadata = engine._patch_incoherent_daily_ohlc_from_alternate(
            self.primary, self.alternate, "CSPX", "CSSPX.SW"
        )

        self.assertIsNone(repaired)
        self.assertIsNone(metadata)

    def test_ignores_cross_venue_high_difference_and_retains_trusted_lse_field(self):
        self.primary.loc[self.bad_date, "Low"] = 101.5
        self.alternate.loc[self.bad_date, "High"] = 104.0

        repaired, metadata = engine._patch_incoherent_daily_ohlc_from_alternate(
            self.primary, self.alternate, "CSPX", "CSSPX.SW"
        )

        self.assertIsNotNone(repaired)
        self.assertEqual(repaired.loc[self.bad_date, "Low"], 99.0)
        self.assertEqual(repaired.loc[self.bad_date, "High"], 102.0)
        self.assertEqual(metadata["ohlc_repair_count"], 1)
        self.assertFalse(engine._invalid_ohlc_mask(repaired).any())

    def test_repairs_eight_percent_of_rows_when_each_close_is_corroborated(self):
        index = pd.bdate_range("2016-01-01", periods=2511, tz="UTC")
        primary = make_ohlcv(index)
        alternate = make_ohlcv(index)
        bad_rows = index[:210]
        primary.loc[bad_rows, "Low"] = 101.5

        repaired, metadata = engine._patch_incoherent_daily_ohlc_from_alternate(
            primary, alternate, "CNDX", "CSNDX.SW"
        )

        self.assertIsNotNone(repaired)
        self.assertEqual(metadata["ohlc_repair_count"], 210)
        self.assertEqual(metadata["ohlc_repair_source_ticker"], "CSNDX.SW")
        self.assertFalse(engine._invalid_ohlc_mask(repaired).any())

    def test_repairs_from_trusted_alternate_field_when_an_unrelated_field_is_bad(self):
        self.primary.loc[self.bad_date, "Low"] = 101.5
        # The alternate Open is outside its own High/Low range, but its Low
        # and Close remain structurally trustworthy for this targeted repair.
        self.alternate.loc[self.bad_date, "Open"] = 103.0

        repaired, metadata = engine._patch_incoherent_daily_ohlc_from_alternate(
            self.primary, self.alternate, "CSPX", "CSSPX.SW"
        )

        self.assertIsNotNone(repaired)
        self.assertEqual(repaired.loc[self.bad_date, "Low"], 99.0)
        self.assertEqual(repaired.loc[self.bad_date, "Open"], 100.0)
        self.assertEqual(metadata["ohlc_repair_count"], 1)
        self.assertFalse(engine._invalid_ohlc_mask(repaired).any())

    def test_rejects_repair_when_alternate_bar_is_structurally_invalid(self):
        self.primary.loc[self.bad_date, "Low"] = 101.5
        self.alternate.loc[self.bad_date, "Low"] = 101.5

        repaired, metadata = engine._patch_incoherent_daily_ohlc_from_alternate(
            self.primary, self.alternate, "CSPX", "CSSPX.SW"
        )

        self.assertIsNone(repaired)
        self.assertIsNone(metadata)

    def test_chart_daily_builder_normalizes_exchange_local_dates(self):
        timestamps = [
            int(pd.Timestamp("2026-03-02T14:30:00Z").timestamp()),
            int(pd.Timestamp("2026-03-03T14:30:00Z").timestamp()),
        ]
        quote = {
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [1000, 1100],
        }

        result = engine._yahoo_chart_daily_history(
            timestamps, quote, "Europe/London"
        )

        self.assertIsNotNone(result)
        self.assertTrue(
            result.index.equals(
                pd.DatetimeIndex([
                    "2026-03-02T00:00:00Z",
                    "2026-03-03T00:00:00Z",
                ])
            )
        )
        self.assertEqual(list(result.columns), engine.COLUMNS)

    @patch.object(engine, "_download_yahoo_daily_history")
    @patch.object(engine.requests, "get")
    def test_alternate_download_validates_six_metadata_then_uses_daily_history(
        self, request_get, download_history
    ):
        alternate = make_ohlcv(self.index)
        download_history.return_value = alternate
        payload = {
            "chart": {
                "error": None,
                "result": [{
                    "meta": {
                        "currency": "USD",
                        "fullExchangeName": "Swiss Exchange",
                        "exchangeTimezoneName": "Europe/Zurich",
                    },
                }],
            },
        }
        response = type("Response", (), {
            "status_code": 200,
            "raise_for_status": lambda self: None,
            "json": lambda self: payload,
        })()
        request_get.return_value = response

        start = datetime(2025, 1, 1, tzinfo=timezone.utc)
        end = datetime(2026, 11, 19, tzinfo=timezone.utc)
        result = engine._download_yahoo_alternate_daily(
            "CSPX", start, end, "USD"
        )

        self.assertIsNotNone(result)
        self.assertEqual(result[1], "CSSPX.SW")
        self.assertEqual(len(result[0]), len(self.index))
        download_history.assert_called_once_with("CSSPX.SW", start, end)

    @patch.dict(os.environ, {
        "BACKTEST_EXTENDED_DAILY_HISTORY": "true",
        "BACKTEST_DAILY_LOOKBACK_DAYS": "1825",
    })
    @patch.object(engine, "_has_daily_gaps", return_value=False)
    @patch.object(engine, "_remove_incomplete_candle", side_effect=lambda frame, interval, asset: frame)
    @patch.object(engine, "_download_yahoo_alternate_daily")
    @patch.object(engine, "_download_yahoo_daily_history")
    @patch.object(engine.requests, "get")
    @patch.object(engine, "datetime", FrozenDateTime)
    def test_extended_yahoo_download_returns_repaired_history(
        self, request_get, download_history, download_alternate,
        remove_incomplete, has_gaps
    ):
        primary = make_ohlcv(self.index)
        primary.loc[self.bad_date, "Low"] = 101.5
        alternate = make_ohlcv(self.index)
        download_history.side_effect = [primary, alternate]
        download_alternate.return_value = (alternate, "CSSPX.SW")

        timestamps = [int(value.timestamp()) for value in self.index]
        payload = {
            "chart": {
                "error": None,
                "result": [{
                    "meta": {
                        "currency": "USD",
                        "fullExchangeName": "London Stock Exchange",
                        "exchangeTimezoneName": "Europe/London",
                    },
                    "timestamp": timestamps,
                    "indicators": {
                        "quote": [{
                            "open": [100.0] * len(timestamps),
                            "high": [102.0] * len(timestamps),
                            "low": [99.0] * len(timestamps),
                            "close": [101.0] * len(timestamps),
                            "volume": [1000] * len(timestamps),
                        }],
                    },
                }],
            },
        }
        response = type("Response", (), {
            "status_code": 200,
            "raise_for_status": lambda self: None,
            "json": lambda self: payload,
        })()
        request_get.return_value = response

        result = engine._download_yahoo(
            "CSPX", {"yahoo": "CSPX.L", "currency": "USD"}, "1d"
        )

        self.assertIsNotNone(result)
        self.assertFalse(engine._invalid_ohlc_mask(result).any())
        self.assertEqual(result.loc[self.bad_date, "Low"], 99.0)
        self.assertEqual(result.attrs["ohlc_repair_count"], 1)
        self.assertEqual(result.attrs["ohlc_repair_source_ticker"], "CSPX.L")
        self.assertIn(
            "same-ticker Yahoo chart endpoint",
            result.attrs["price_source_detail"],
        )
        self.assertEqual(download_history.call_count, 1)
        download_alternate.assert_not_called()

    @patch.dict(os.environ, {
        "BACKTEST_EXTENDED_DAILY_HISTORY": "true",
        "BACKTEST_DAILY_LOOKBACK_DAYS": "1825",
    })
    @patch.object(engine, "_has_daily_gaps", return_value=False)
    @patch.object(engine, "_remove_incomplete_candle", side_effect=lambda frame, interval, asset: frame)
    @patch.object(engine, "_download_twelvedata")
    @patch.object(engine, "_download_yahoo_alternate_daily", return_value=None)
    @patch.object(engine, "_download_yahoo_daily_history")
    @patch.object(engine.requests, "get")
    @patch.object(engine, "datetime", FrozenDateTime)
    def test_extended_yahoo_uses_verified_twelvedata_listing_as_last_repair_source(
        self,
        request_get,
        download_history,
        download_alternate,
        download_twelvedata,
        remove_incomplete,
        has_gaps,
    ):
        primary = make_ohlcv(self.index)
        primary.loc[self.bad_date, "Low"] = 101.5
        twelve_data = make_ohlcv(self.index)
        download_history.return_value = primary
        download_twelvedata.return_value = twelve_data

        timestamps = [int(value.timestamp()) for value in self.index]
        lows = [99.0] * len(timestamps)
        lows[self.index.get_loc(self.bad_date)] = 101.5
        payload = {
            "chart": {
                "error": None,
                "result": [{
                    "meta": {
                        "currency": "USD",
                        "fullExchangeName": "London Stock Exchange",
                        "exchangeTimezoneName": "Europe/London",
                    },
                    "timestamp": timestamps,
                    "indicators": {
                        "quote": [{
                            "open": [100.0] * len(timestamps),
                            "high": [102.0] * len(timestamps),
                            "low": lows,
                            "close": [101.0] * len(timestamps),
                            "volume": [1000] * len(timestamps),
                        }],
                    },
                }],
            },
        }
        response = type("Response", (), {
            "status_code": 200,
            "raise_for_status": lambda self: None,
            "json": lambda self: payload,
        })()
        request_get.return_value = response

        config = {
            "yahoo": "CSPX.L",
            "currency": "USD",
            "type": "ETF",
            "twelvedata_exchange": "London Stock Exchange",
            "twelvedata_mic_code": "XLON",
        }
        result = engine._download_yahoo("CSPX", config, "1d")

        self.assertIsNotNone(result)
        self.assertFalse(engine._invalid_ohlc_mask(result).any())
        self.assertEqual(result.loc[self.bad_date, "Low"], 99.0)
        self.assertEqual(result.attrs["ohlc_repair_source_ticker"], "Twelve Data:CSPX")
        self.assertIn(
            "same-listing Twelve Data",
            result.attrs["price_source_detail"],
        )
        download_twelvedata.assert_called_once_with("CSPX", config, "1d", repair_only=True)
        download_alternate.assert_called_once()

class TestYahooExtendedRepairScope(unittest.TestCase):
    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "true"})
    def test_same_isin_six_repair_is_limited_to_london_etfs(self):
        self.assertTrue(engine._yahoo_repair_enabled("1d", "CSPX"))
        self.assertTrue(engine._yahoo_repair_enabled("1d", "CNDX"))
        for asset in ("BTC", "ETH", "SOL", "XLM", "XRP", "TSLA", "AAPL"):
            with self.subTest(asset=asset):
                self.assertFalse(engine._yahoo_repair_enabled("1d", asset))

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "true"})
    def test_same_isin_repair_is_not_used_for_intraday(self):
        self.assertFalse(engine._yahoo_repair_enabled("15m", "CSPX"))
        self.assertFalse(engine._yahoo_repair_enabled("15m", "BTC"))

    @patch.dict(os.environ, {"BACKTEST_EXTENDED_DAILY_HISTORY": "false"})
    def test_same_isin_repair_remains_disabled_without_backtest_opt_in(self):
        self.assertFalse(engine._yahoo_repair_enabled("1d", "CSPX"))



class TestCryptoDailyResearchSourceOverride(unittest.TestCase):

    @patch.dict(os.environ, {
        "BACKTEST_EXTENDED_DAILY_HISTORY": "true",
        "BACKTEST_CRYPTO_YAHOO_ASSETS": "ETH",
    })
    def test_eth_daily_uses_explicit_yahoo_source_only_in_research(self):
        index = pd.date_range(
            "2025-01-01T00:00:00Z",
            periods=220,
            freq="D",
        )
        expected = make_ohlcv(index)

        with (
            patch.object(
                engine,
                "ASSETS",
                {"ETH": {"enabled": True, "currency": "USD", "yahoo": "ETH-USD"}},
            ),
            patch.object(engine, "CRYPTO_ASSETS", {"ETH"}),
            patch.object(engine, "PROVIDER_MAP", {"ETH": "twelvedata"}),
            patch.object(engine, "_get_cached_data", return_value=None),
            patch.object(engine, "_download_yahoo", return_value=expected) as yahoo,
            patch.object(engine, "_save_cached_data"),
        ):
            result = engine.download_data("ETH", "1d")

        yahoo.assert_called_once_with(
            "ETH",
            {"enabled": True, "currency": "USD", "yahoo": "ETH-USD"},
            "1d",
        )
        self.assertIsNotNone(result)
        self.assertEqual(result.attrs["data_provider"], "yahoo")
        self.assertEqual(
            result.attrs["price_adjustment_policy"],
            "raw_unadjusted_crypto_spot",
        )



class TestTwelveDataSparseRepairQuotes(unittest.TestCase):
    def test_sparse_valid_quotes_are_accepted_without_full_history_or_continuity(self):
        index = pd.to_datetime([
            "2026-01-05T00:00:00Z",
            "2026-01-07T00:00:00Z",
            "2026-01-08T00:00:00Z",
        ])
        frame = make_ohlcv(index)
        frame.loc[index[1], "Low"] = 103.0  # Invalid quote is excluded, not repaired.
        result = engine._normalise_twelvedata_repair_quotes(frame, "CSPX")

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 2)
        self.assertEqual(list(result.index), [index[0], index[2]])
        self.assertFalse(engine._invalid_ohlc_mask(result).any())

    def test_sparse_repair_quotes_reject_conflicting_duplicate_dates(self):
        index = pd.to_datetime([
            "2026-01-05T00:00:00Z",
            "2026-01-05T12:00:00Z",
        ])
        frame = make_ohlcv(index)
        frame.iloc[1, frame.columns.get_loc("High")] = 111.0
        frame.iloc[1, frame.columns.get_loc("Close")] = 110.0

        result = engine._normalise_twelvedata_repair_quotes(frame, "CSPX")

        self.assertIsNone(result)

    def test_sparse_repair_quotes_reject_when_no_valid_bar_exists(self):
        index = pd.date_range("2026-01-05", periods=2, freq="D", tz="UTC")
        frame = make_ohlcv(index)
        frame["High"] = 98.0

        self.assertIsNone(
            engine._normalise_twelvedata_repair_quotes(frame, "CSPX")
        )


    def test_repair_only_adapter_accepts_sparse_verified_listing_quotes(self):
        class Response:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                return None

            def json(self):
                return self.payload

        values = [
            {"datetime": "2026-01-05", "open": "100", "high": "102", "low": "99", "close": "101", "volume": "1000"},
            {"datetime": "2026-01-07", "open": "100", "high": "98", "low": "99", "close": "101", "volume": "1000"},
            {"datetime": "2026-01-08", "open": "100", "high": "103", "low": "99", "close": "102", "volume": "1000"},
        ]
        payload = {
            "meta": {
                "symbol": "CSPX",
                "currency": "USD",
                "exchange": "London Stock Exchange",
                "mic_code": "XLON",
                "type": "ETF",
                "exchange_timezone": "Europe/London",
            },
            "values": values,
        }
        with (
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "test"}),
            patch.object(engine, "_twelvedata_request", return_value=Response(payload)) as request,
            patch.object(
                engine,
                "_remove_incomplete_candle",
                side_effect=lambda frame, interval, asset: frame,
            ),
            patch.object(engine, "_has_daily_gaps", side_effect=AssertionError("repair-only must not require continuity")),
        ):
            result = engine._download_twelvedata(
                "CSPX",
                engine.ASSETS["CSPX"],
                "1d",
                repair_only=True,
            )

        self.assertIsNotNone(result)
        self.assertEqual(len(result), 2)
        self.assertFalse(engine._invalid_ohlc_mask(result).any())
        self.assertEqual(request.call_args.args[0]["adjust"], "splits")
        self.assertEqual(request.call_args.args[0]["exchange"], "London Stock Exchange")
        self.assertEqual(request.call_args.args[0]["mic_code"], "XLON")
