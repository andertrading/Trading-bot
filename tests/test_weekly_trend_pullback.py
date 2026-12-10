import unittest

import pandas as pd

from research.weekly_trend_pullback import weekly_trend_pullback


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
