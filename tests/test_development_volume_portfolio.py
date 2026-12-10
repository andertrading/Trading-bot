import unittest

from research.development_volume_portfolio import net_stop_exposure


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
