import unittest

import pandas as pd

from research.development_net_rr_replay import replay, summarize


class TestDevelopmentNetRRReplay(unittest.TestCase):
    def test_strict_development_boundary_and_realized_exit_cost(self):
        diagnostic = {
            "strategy": "baseline",
            "asset": "AAPL",
            "timeframe": "1d",
            "entry_time": "2024-01-01",
            "entry": 100.0,
            "stop": 95.0,
            "target": 115.0,
            "broker_scenario": "ETORO_REAL_STOCK_1USD_CRYPTO_1PCT",
            "spread_bps_scenario": 20,
            "evaluation_period": "DEVELOPMENT_ONLY",
            "diagnostic_status": "HYPOTHETICAL_ENTRY_TIME_DIAGNOSTIC",
            "quantity": 2.0,
            "net_rr": 1.5,
            "entry_cost_usd": 1.2,
            "net_risk_usd": 12.39,
        }
        later = {**diagnostic, "entry_time": "2024-01-02", "net_rr": 0.9}
        diagnostics = pd.DataFrame([
            diagnostic, later,
            {**diagnostic, "entry_time": "2024-01-03"},
            {**diagnostic, "entry_time": "2024-01-04", "evaluation_period": "VALIDATION_ONLY"},
            {**diagnostic, "entry_time": "2024-01-05", "evaluation_period": "HOLDOUT"},
        ])
        trades = pd.DataFrame([
            {**{k: row[k] for k in ("strategy", "asset", "timeframe", "entry_time",
                                   "entry", "stop", "target")}, "exit_time": date, "exit": price}
            for row, date, price in (
                (diagnostic, "2024-01-02", 110.0),
                (later, "2024-01-03", 90.0),
                (diagnostics.iloc[2], "2024-01-04", None),
            )
        ])
        calendar = pd.DataFrame([{
            "strategy": "baseline", "timeframe": "1d", "validation_start_utc": "2024-01-04"
        }])

        replayed = replay(diagnostics, trades, calendar)
        self.assertEqual(len(replayed), 2)
        self.assertAlmostEqual(replayed.iloc[0]["net_pnl_usd"], 17.58)
        self.assertAlmostEqual(replayed.iloc[1]["net_pnl_usd"], -22.38)
        result = summarize(replayed)
        pooled = result[result["scope"].eq("POOLED")]
        self.assertAlmostEqual(pooled.loc[pooled["minimum_net_rr"].isna(),
                                          "net_expectancy_usd"].item(), -2.40)
        self.assertAlmostEqual(pooled.loc[pooled["minimum_net_rr"].eq(1.5),
                                          "net_expectancy_usd"].item(), 17.58)
        self.assertEqual(pooled.loc[pooled["minimum_net_rr"].eq(2.0),
                                    "selected_trades"].item(), 0)
