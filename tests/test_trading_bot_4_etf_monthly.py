import unittest

import pandas as pd

from trading_bot_4.etf_monthly import monthly_states


class EtfMonthlyTests(unittest.TestCase):
    def test_october_close_can_only_change_november_exposure(self):
        dates = pd.date_range("2020-01-25", periods=12, freq=pd.DateOffset(months=1))
        closes = pd.Series([100] * 9 + [110, 90, 100], index=dates)

        states = monthly_states(closes)

        self.assertFalse(states.loc[pd.Period("2020-10")])
        self.assertTrue(states.loc[pd.Period("2020-11")])
        self.assertFalse(states.loc[pd.Period("2020-12")])
