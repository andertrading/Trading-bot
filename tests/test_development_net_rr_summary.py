import unittest

import pandas as pd

from research.development_net_rr_summary import summarize


class TestDevelopmentNetRRSummary(unittest.TestCase):
    def test_excludes_other_periods_and_preserves_unavailable_scenarios(self):
        diagnostic = {
            "strategy": "baseline",
            "asset": "AAPL",
            "timeframe": "1d",
            "broker_scenario": "hypothetical",
            "spread_bps_scenario": 5,
            "evaluation_period": "DEVELOPMENT_ONLY",
            "diagnostic_status": "HYPOTHETICAL_ENTRY_TIME_DIAGNOSTIC",
            "net_rr": "1.5",
            "net_reward_positive": "True",
            "binary_break_even_win_rate": "0.4",
        }
        data = pd.DataFrame([
            diagnostic,
            {**diagnostic, "diagnostic_status": "ASSET_NOT_IN_SCENARIO", "net_rr": ""},
            {**diagnostic, "evaluation_period": "VALIDATION_ONLY", "net_rr": "ignored"},
            {**diagnostic, "evaluation_period": "HOLDOUT", "net_rr": "ignored"},
        ])

        summary = summarize(data)
        self.assertEqual(len(summary), 1)
        row = summary.iloc[0]
        self.assertEqual(row["candidate_rows"], 2)
        self.assertEqual(row["diagnostic_rows"], 1)
        self.assertEqual(row["asset_outside_scenario_rows"], 1)
        self.assertEqual(row["positive_net_reward_rows"], 1)
        self.assertEqual(row["binary_break_even_rows"], 1)
        self.assertEqual(row["median_net_rr"], 1.5)
        self.assertEqual(row["median_binary_break_even_win_rate"], 0.4)
        self.assertFalse(row["costs_verified"])

        with self.assertRaisesRegex(ValueError, "no DEVELOPMENT_ONLY"):
            summarize(data.iloc[2:])
