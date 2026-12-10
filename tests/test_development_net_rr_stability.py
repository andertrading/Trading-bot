import unittest

import pandas as pd

from research.development_net_rr_stability import paired_bootstrap


class TestDevelopmentNetRRStability(unittest.TestCase):
    def test_paired_draws_equal_zero_when_filters_keep_every_trade(self):
        weekly = pd.DataFrame({
            "all_pnl": [-20, 10, 0, 40],
            "all_n": [2, 1, 0, 4],
            "filtered_pnl": [-20, 10, 0, 40],
            "filtered_n": [2, 1, 0, 4],
        })
        result = paired_bootstrap(weekly, length=2, replicates=100)
        self.assertEqual(result["valid_draws"], 100)
        self.assertEqual(result["paired_delta_usd_interval"], [0.0, 0.0])
        self.assertLess(result["filtered_mean_usd_interval"][0], 0)
        self.assertGreater(result["filtered_mean_usd_interval"][1], 0)

    def test_empty_filtered_draws_are_excluded(self):
        weekly = pd.DataFrame({
            "all_pnl": [1], "all_n": [1], "filtered_pnl": [0], "filtered_n": [0],
        })
        result = paired_bootstrap(weekly, length=1, replicates=10)
        self.assertEqual(result["valid_draws"], 0)
        self.assertIsNone(result["filtered_mean_usd_interval"])
