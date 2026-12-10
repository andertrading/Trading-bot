import unittest

import pandas as pd

from research.weekly_trend_pullback import weekly_calendar_control, weekly_trend_pullback


class TestWeeklyTrendPullback(unittest.TestCase):
    def test_decision_is_prefix_invariant_and_occurs_once_per_week(self):
        history = pd.DataFrame({
            "Close": [110, 108, 107, 106, 105, 106, 107],
            "EMA50": [104] * 7,
            "EMA200": [100] * 7,
            "ATR": [2] * 7,
            "ATR_PERCENT": [2] * 7,
        }, index=pd.bdate_range("2022-01-03", periods=7, tz="UTC"))

        signal = weekly_trend_pullback(history, "AAPL", "1d", 5)
        self.assertEqual(signal["action"], "BUY CANDIDATE")
        self.assertEqual(signal["entry_reference"], 106.0)
        self.assertEqual(weekly_trend_pullback(history.iloc[:6], "AAPL", "1d", 5), signal)
        self.assertEqual(weekly_trend_pullback(history, "AAPL", "1d", 6)["action"], "NO TRADE")

        no_trend = history.assign(EMA50=99)
        self.assertEqual(weekly_trend_pullback(no_trend, "AAPL", "1d", 5)["action"], "NO TRADE")
        control = weekly_calendar_control(no_trend, "AAPL", "1d", 5)
        self.assertEqual(control["action"], "BUY CANDIDATE")
        for field in ("entry_reference", "stop", "target", "score"):
            self.assertEqual(control[field], signal[field])
        self.assertEqual(weekly_calendar_control(no_trend, "AAPL", "1d", 6)["action"], "NO TRADE")
        too_volatile = no_trend.assign(ATR_PERCENT=6)
        self.assertEqual(weekly_calendar_control(too_volatile, "AAPL", "1d", 5)["action"], "NO TRADE")
