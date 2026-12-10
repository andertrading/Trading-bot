import unittest

from research.development_volume_portfolio import net_stop_exposure, net_target_diagnostics


class TestDevelopmentVolumePortfolio(unittest.TestCase):
    def test_round_trip_costs_count_and_same_timestamp_entries_precede_exits(self):
        trade = {
            "asset": "AAPL", "entry": 100.0, "stop": 95.0,
            "quantity": 1.0, "entry_cost_usd": 2.0,
            "entry_time": "2024-01-02T14:30:00Z", "exit_time": "2024-01-03T14:30:00Z",
        }
        next_trade = {
            **trade, "entry_time": "2024-01-03T14:30:00Z",
            "exit_time": "2024-01-04T14:30:00Z",
        }
        model = {"stock_fee_per_side_usd": 2.0, "spread_bps": 0.0}
        self.assertEqual(net_stop_exposure([trade, next_trade], model), {
            "largest_net_stop_usd_diagnostic": 9.0,
            "peak_net_stop_exposure_usd_diagnostic": 18.0,
        })

    def test_target_diagnostic_uses_target_price_and_excludes_break_even(self):
        trade = {
            "asset": "AAPL", "entry": 100.0, "quantity": 1.0,
            "target": 104.0, "entry_cost_usd": 2.0, "realized_pnl_usd": 1.0,
        }
        model = {"stock_fee_per_side_usd": 2.0, "spread_bps": 0.0}
        self.assertEqual(net_target_diagnostics([
            trade, {**trade, "target": 105.0, "realized_pnl_usd": -3.0},
        ], model), {
            "positive_net_target_trades": 1,
            "non_positive_net_target_trades": 1,
            "positive_net_target_subset_pnl_usd_no_reallocation": -3.0,
        })
