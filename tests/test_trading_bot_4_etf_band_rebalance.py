import unittest

import pandas as pd

from trading_bot_4.etf_band_rebalance import execute_targets, replay


class EtfBandRebalanceTests(unittest.TestCase):
    def test_month_end_breach_trades_at_next_open(self):
        dates = pd.to_datetime(["2020-01-02", "2020-01-31", "2020-02-03", "2020-02-28"])
        quotes = {
            "IUSQ": pd.DataFrame(
                {"reported_open": [50, 50, 100, 100], "reported_close": [50, 100, 100, 100]}, index=dates,
            ),
            "EUNA": pd.DataFrame({"reported_open": 5, "reported_close": 5}, index=dates),
        }

        band = replay(quotes, dates[0], pd.Timestamp("2020-03-01"), rebalance=True)
        passive = replay(quotes, dates[0], pd.Timestamp("2020-03-01"), rebalance=False)

        self.assertEqual(band["initial_holdings"], passive["initial_holdings"])
        self.assertEqual(band["rebalance_dates"], ["2020-02-03"])
        self.assertEqual(band["orders"], passive["orders"] + 2)
        self.assertLess(band["ending_eur"], passive["ending_eur"])

    def test_sale_funds_whole_share_buy_without_overdraft(self):
        holdings = {"IUSQ": 4, "EUNA": 1}
        cash, fills, _ = execute_targets(
            holdings, 0.0, {"IUSQ": 50, "EUNA": 10}, {"IUSQ": 2, "EUNA": 11}, ("EUNA", "IUSQ"),
        )

        self.assertEqual(fills, 2)
        self.assertEqual(holdings, {"IUSQ": 2, "EUNA": 10})
        self.assertGreaterEqual(cash, 0)
        self.assertLess(cash, 10)
