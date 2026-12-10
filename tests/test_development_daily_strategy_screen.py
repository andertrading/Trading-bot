import unittest

import pandas as pd

from research.development_daily_strategy_screen import ETORO_SCENARIOS, SPREADS, screen


class TestDevelopmentDailyStrategyScreen(unittest.TestCase):
    def test_requires_full_cost_grid_and_positive_both_halves_after_asset_removal(self):
        calendar = pd.DataFrame([{
            "strategy": "baseline", "timeframe": "1d",
            "common_start_utc": "2024-01-01T00:00:00Z",
            "validation_start_utc": "2024-05-01T00:00:00Z",
        }])
        trades = pd.DataFrame([
            {
                "strategy": "baseline", "timeframe": "1d",
                "broker_scenario": scenario, "spread_bps_scenario": spread,
                "entry_time": date, "asset": asset, "net_pnl_usd": 1.0,
            }
            for scenario in ETORO_SCENARIOS
            for spread in SPREADS
            for date in ("2024-02-01", "2024-04-01")
            for asset in ("AAPL", "NVDA")
            for _ in range(25)
        ])

        report = screen(trades, calendar)
        self.assertTrue(report["passes_all_scenarios"].all())

        missing_spread = screen(trades.loc[trades["spread_bps_scenario"].ne(20)], calendar)
        self.assertFalse(missing_spread["complete_scenario_grid"].any())
        self.assertFalse(missing_spread["passes_all_scenarios"].any())

        dependent = trades.assign(net_pnl_usd=trades["asset"].map({"AAPL": 3.0, "NVDA": -1.0}))
        report = screen(dependent, calendar)
        self.assertTrue(report["first_half_net_mean_usd"].gt(0).all())
        self.assertTrue(report["second_half_net_mean_usd"].gt(0).all())
        self.assertTrue(report["worst_leave_one_asset_out_net_mean_usd"].eq(-1).all())
        self.assertFalse(report["passes_all_scenarios"].any())
