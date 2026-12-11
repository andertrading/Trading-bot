import copy
import unittest
from datetime import datetime, timezone

from asset_economic_registry import load_registry
from portfolio_backtest import estimate_candidate_net_rr, simulate_portfolio


class TestPortfolioBacktest(unittest.TestCase):

    def make_trade(
        self,
        asset="AAPL",
        timeframe="15m",
        entry_time="2026-01-01T10:00:00Z",
        exit_time="2026-01-01T11:00:00Z",
        entry=100.0,
        stop=90.0,
        score=80,
        result_R=1.0,
        exit_price=None,
    ):
        trade = {
            "asset": asset,
            "timeframe": timeframe,
            "entry_time": entry_time,
            "exit_time": exit_time,
            "entry": entry,
            "stop": stop,
            "score": score,
            "result_R": result_R,
        }
        if exit_price is not None:
            trade["exit"] = exit_price
        return trade

    def verified_test_registry(self):
        registry = copy.deepcopy(load_registry())
        now = datetime.now(timezone.utc).isoformat()
        item = registry["assets"]["AAPL"]
        item["fees"] = {
            "confirmed": True,
            "source": "synthetic unit-test evidence only",
            "observed_at": now,
            "entry": {"model": "FIXED", "value": 1.0, "unit": "USD"},
            "exit": {"model": "FIXED", "value": 1.0, "unit": "USD"},
        }
        item["spread"].update({
            "bid_ask_bps": 10.0,
            "treatment": "SEPARATE_FROM_PRICES",
            "evidence_scope": "HISTORICAL_CONSERVATIVE_MODEL",
            "confirmed": True,
            "source": "synthetic unit-test evidence only",
            "observed_at": now,
        })
        item["price_basis"] = {
            "historical_basis": "synthetic raw OHLC test basis",
            "execution_basis": "synthetic bid/ask test basis",
            "mapping_rule": "synthetic explicit test mapping",
            "confirmed": True,
            "source": "synthetic unit-test evidence only",
            "observed_at": now,
        }
        item["minimum_order"].update({
            "minimum_notional": 10.0,
            "fractional_allowed": True,
            "confirmed": True,
            "source": "synthetic unit-test evidence only",
            "observed_at": now,
        })
        return registry

    def test_simultaneous_entries_share_portfolio_risk_proportionally(self):
        trades = [
            self.make_trade(asset=asset)
            for asset in ("AAPL", "MSFT", "NVDA", "TSLA", "TTWO", "BTC", "ETH")
        ]
        result = simulate_portfolio(trades, capital_usd=1000.0)

        self.assertEqual(result["summary"]["trades_accepted"], 7)
        total_risk = sum(
            trade["allocated_risk_usd"]
            for trade in result["trades"]
        )
        self.assertAlmostEqual(total_risk, 30.0, places=7)
        self.assertLessEqual(
            result["summary"]["peak_open_risk_usd"],
            30.0 + 1e-8,
        )
        self.assertTrue(
            all(trade["allocation_factor"] < 1 for trade in result["trades"])
        )

    def test_risk_is_released_after_position_closes(self):
        first = self.make_trade(
            asset="AAPL",
            entry_time="2026-01-01T10:00:00Z",
            exit_time="2026-01-01T11:00:00Z",
        )
        second = self.make_trade(
            asset="MSFT",
            entry_time="2026-01-01T12:00:00Z",
            exit_time="2026-01-01T13:00:00Z",
        )
        result = simulate_portfolio([first, second], capital_usd=1000.0)

        self.assertEqual(result["summary"]["trades_accepted"], 2)
        self.assertAlmostEqual(
            result["trades"][0]["allocated_risk_usd"],
            5.0,
        )
        self.assertAlmostEqual(
            result["trades"][1]["allocated_risk_usd"],
            5.025,
        )

    def test_same_timestamp_exit_does_not_release_cash_before_entry(self):
        first = self.make_trade(
            asset="AAPL",
            entry_time="2026-01-01T10:00:00Z",
            exit_time="2026-01-01T11:00:00Z",
            entry=100.0,
            stop=100.0 - (7.5 / 900.0 * 100.0),
            score=90,
        )
        second = self.make_trade(
            asset="MSFT",
            entry_time="2026-01-01T11:00:00Z",
            exit_time="2026-01-01T12:00:00Z",
            entry=100.0,
            stop=100.0 - (2.5 / 900.0 * 100.0),
            score=90,
        )
        result = simulate_portfolio([first, second], capital_usd=1000.0)

        self.assertEqual(result["summary"]["trades_accepted"], 2)
        self.assertLess(
            result["trades"][1]["allocation_factor"],
            1.0,
        )

    def test_rejects_unknown_asset_and_invalid_long_levels(self):
        unknown = self.make_trade(asset="NOT_CONFIGURED")
        invalid = self.make_trade(asset="AAPL", stop=101.0)
        result = simulate_portfolio([unknown, invalid], capital_usd=1000.0)

        self.assertEqual(result["summary"]["trades_accepted"], 0)
        self.assertEqual(result["summary"]["trades_rejected"], 2)
        self.assertIn(
            "activo_no_configurado",
            [row["reason"] for row in result["rejections"]],
        )

    def test_trade_result_is_scaled_by_allocated_risk(self):
        trade = self.make_trade(result_R=2.0)
        result = simulate_portfolio([trade], capital_usd=1000.0)

        self.assertEqual(result["summary"]["trades_accepted"], 1)
        self.assertAlmostEqual(result["trades"][0]["allocated_risk_usd"], 5.0)
        self.assertAlmostEqual(result["trades"][0]["realized_pnl_usd"], 10.0)
        self.assertAlmostEqual(result["summary"]["ending_equity_usd"], 1010.0)
        self.assertAlmostEqual(result["summary"]["gross_pnl_usd"], 10.0)
        self.assertIsNone(result["summary"]["net_pnl_usd"])
        self.assertFalse(result["summary"]["net_performance_validated"])
        self.assertEqual(result["summary"]["return_basis"], "gross_before_costs")
        self.assertFalse(result["summary"]["costs_included"])

    def test_simultaneous_exits_are_aggregated_for_drawdown(self):
        winning = self.make_trade(
            asset="AAPL",
            result_R=1.0,
        )
        losing = self.make_trade(
            asset="MSFT",
            result_R=-1.0,
        )
        result = simulate_portfolio(
            [winning, losing],
            capital_usd=1000.0,
        )

        self.assertEqual(result["summary"]["trades_accepted"], 2)
        self.assertAlmostEqual(result["summary"]["ending_equity_usd"], 1000.0)
        self.assertAlmostEqual(result["summary"]["max_drawdown_usd"], 0.0)

    def test_drawdown_summary_discloses_realized_only_basis(self):
        result = simulate_portfolio(
            [self.make_trade(result_R=-1.0)],
            capital_usd=1000.0,
        )

        summary = result["summary"]
        self.assertEqual(
            summary["drawdown_basis"],
            "realized_exit_events_only",
        )
        self.assertFalse(summary["intratrade_drawdown_included"])
        self.assertFalse(summary["unrealized_pnl_included"])

    def test_drawdown_percentage_uses_equity_peak(self):
        winning = self.make_trade(
            asset="AAPL",
            entry_time="2026-01-01T10:00:00Z",
            exit_time="2026-01-01T11:00:00Z",
            score=90,
            result_R=2.0,
        )
        losing = self.make_trade(
            asset="MSFT",
            entry_time="2026-01-01T12:00:00Z",
            exit_time="2026-01-01T13:00:00Z",
            score=90,
            result_R=-1.0,
        )
        result = simulate_portfolio(
            [winning, losing],
            capital_usd=1000.0,
        )

        self.assertAlmostEqual(
            result["summary"]["max_drawdown_usd"],
            7.6125,
        )
        self.assertAlmostEqual(
            result["summary"]["max_drawdown_pct"],
            0.75,
        )

    def test_open_risk_percentage_tracks_realized_loss_and_blocks_new_risk(self):
        trades = [
            self.make_trade(
                asset=asset,
                entry_time="2026-01-01T10:00:00Z",
                exit_time=(
                    "2026-01-01T11:00:00Z"
                    if asset == "AAPL"
                    else "2026-01-01T14:00:00Z"
                ),
                result_R=-50.0 if asset == "AAPL" else 0.0,
            )
            for asset in ("AAPL", "MSFT", "NVDA", "TSLA", "TTWO", "BTC")
        ]
        later = self.make_trade(
            asset="ETH",
            entry_time="2026-01-01T12:00:00Z",
            exit_time="2026-01-01T13:00:00Z",
        )
        result = simulate_portfolio(
            trades + [later],
            capital_usd=1000.0,
        )

        summary = result["summary"]
        self.assertGreater(
            summary["peak_open_risk_pct_of_equity"],
            summary["portfolio_risk_limit_pct"],
        )
        self.assertGreaterEqual(summary["risk_limit_breach_events"], 1)
        later_rejection = [
            row for row in result["rejections"]
            if row["source_index"] == len(trades)
        ]
        self.assertEqual(len(later_rejection), 1)
        self.assertEqual(
            later_rejection[0]["reason"],
            "limite_de_riesgo_o_capital_disponible",
        )

    def test_reports_realized_loss_beyond_planned_gross_stop_risk(self):
        trade = self.make_trade(result_R=-1.5)
        trade["exit_reason"] = "STOP_GAP"
        result = simulate_portfolio([trade], capital_usd=1000.0)
        row = result["trades"][0]
        summary = result["summary"]

        self.assertAlmostEqual(row["planned_gross_stop_risk_usd"], 5.0)
        self.assertAlmostEqual(row["realized_pnl_usd"], -7.5)
        self.assertTrue(row["exceeded_planned_gross_stop_risk"])
        self.assertAlmostEqual(
            row["loss_beyond_planned_gross_stop_risk_usd"], 2.5
        )
        self.assertEqual(summary["trades_exceeding_planned_gross_stop_risk"], 1)
        self.assertAlmostEqual(
            summary["total_loss_beyond_planned_gross_stop_risk_usd"], 2.5
        )
        self.assertAlmostEqual(
            summary["max_loss_beyond_planned_gross_stop_risk_usd"], 2.5
        )
        self.assertEqual(summary["stop_gap_trades"], 1)
        self.assertAlmostEqual(summary["stop_gap_trade_pct"], 100.0)
        self.assertAlmostEqual(summary["stop_gap_worst_result_R"], -1.5)
        self.assertAlmostEqual(summary["stop_gap_total_loss_R"], 1.5)
        self.assertAlmostEqual(summary["stop_gap_realized_loss_usd"], 7.5)
        self.assertEqual(row["exit_reason"], "STOP_GAP")

    def test_loss_at_exact_planned_stop_does_not_count_as_excess(self):
        result = simulate_portfolio(
            [self.make_trade(result_R=-1.0)], capital_usd=1000.0
        )
        row = result["trades"][0]
        self.assertFalse(row["exceeded_planned_gross_stop_risk"])
        self.assertEqual(
            row["loss_beyond_planned_gross_stop_risk_usd"], 0.0
        )
        self.assertEqual(
            result["summary"]["trades_exceeding_planned_gross_stop_risk"], 0
        )

    def test_reports_verified_costs_at_actual_portfolio_allocated_quantity(self):
        trade = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0, score=80,
            result_R=1.0, exit_price=110.0,
        )
        result = simulate_portfolio(
            [trade], capital_usd=1000.0,
            economic_registry=self.verified_test_registry(),
        )
        row = result["trades"][0]
        self.assertAlmostEqual(row["quantity"], 0.5)
        self.assertAlmostEqual(row["verified_costs_total_usd"], 2.0525)
        self.assertAlmostEqual(row["verified_net_pnl_on_gross_allocation_usd"], 2.9475)
        self.assertAlmostEqual(result["summary"]["verified_net_pnl_on_gross_allocations_usd"], 2.9475)
        self.assertIsNone(result["summary"]["net_pnl_usd"])
        self.assertFalse(result["summary"]["verified_net_costs_included_in_allocation"])
        self.assertFalse(result["summary"]["verified_net_performance_validated"])
        self.assertAlmostEqual(result["summary"]["ending_equity_usd"], 1005.0)

    def test_missing_registry_evidence_keeps_verified_portfolio_net_unpriced(self):
        trade = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0, score=80,
            result_R=1.0, exit_price=110.0,
        )
        result = simulate_portfolio([trade], capital_usd=1000.0)
        row = result["trades"][0]
        self.assertEqual(row["verified_costs_status"], "COSTS_UNVERIFIED")
        self.assertIsNone(row["verified_net_pnl_on_gross_allocation_usd"])
        self.assertIsNone(result["summary"]["verified_net_pnl_on_gross_allocations_usd"])
        self.assertFalse(result["summary"]["costs_included"])

    def test_exit_price_must_match_backtest_result_r_for_cost_diagnostics(self):
        trade = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0, score=80,
            result_R=1.0, exit_price=120.0,
        )
        result = simulate_portfolio(
            [trade], capital_usd=1000.0,
            economic_registry=self.verified_test_registry(),
        )
        row = result["trades"][0]
        self.assertEqual(row["verified_costs_status"], "EXIT_PRICE_RESULT_R_MISMATCH")
        self.assertIsNone(row["verified_costs_total_usd"])
        self.assertIsNone(result["summary"]["verified_net_pnl_on_gross_allocations_usd"])

    def test_empty_portfolio_does_not_claim_net_performance(self):
        result = simulate_portfolio([], capital_usd=1000.0)
        summary = result["summary"]
        self.assertEqual(summary["gross_pnl_usd"], 0.0)
        self.assertIsNone(summary["net_pnl_usd"])
        self.assertIsNone(summary["net_return_pct"])
        self.assertFalse(summary["net_performance_validated"])

    def test_invalid_capital_fails_closed(self):
        with self.assertRaises(ValueError):
            simulate_portfolio([], capital_usd=0)


    def test_net_allocator_reconsiders_all_valid_candidates_not_gross_rejections(self):
        assets = ("AAPL", "MSFT", "NVDA", "TSLA", "TTWO", "BTC")
        trades = [
            self.make_trade(
                asset=asset,
                entry_time="2026-01-01T10:00:00Z",
                exit_time="2026-01-01T13:00:00Z",
                score=80,
                result_R=1.0,
                exit_price=110.0,
            )
            for asset in assets
        ]
        trades.append(self.make_trade(
            asset="CNDX",
            timeframe="1d",
            entry_time="2026-01-01T11:00:00Z",
            exit_time="2026-01-01T12:00:00Z",
            score=80,
            result_R=1.0,
            exit_price=110.0,
        ))
        execution_costs = {
            "venue": "ETORO_REAL",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
            "spread_bps": 0,
        }
        high_risk = simulate_portfolio(
            trades,
            capital_usd=1000.0,
            max_portfolio_risk_pct=0.03,
            max_risk_per_trade_pct=0.0075,
            execution_costs=execution_costs,
        )
        low_risk = simulate_portfolio(
            trades,
            capital_usd=1000.0,
            max_portfolio_risk_pct=0.03,
            max_risk_per_trade_pct=0.0025,
            execution_costs=execution_costs,
        )
        high = high_risk["summary"]
        low = low_risk["summary"]
        self.assertEqual(high["trades_considered"], 7)
        self.assertEqual(high["net_candidates_validated"], 7)
        self.assertEqual(high["gross_trades_accepted"], 6)
        self.assertEqual(high["gross_trades_rejected"], 1)
        self.assertEqual(high["trades_accepted"], 6)
        self.assertEqual(low["net_candidates_validated"], 7)
        self.assertEqual(low["gross_trades_accepted"], 7)
        self.assertEqual(low["trades_accepted"], 7)
        self.assertEqual(
            {row["source_index"] for row in low_risk["trades"]},
            set(range(7)),
        )

    def test_net_scenario_deducts_fixed_stock_commission_once_per_side(self):
        trade = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0, result_R=1.0,
            exit_price=110.0,
        )
        result = simulate_portfolio(
            [trade],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        row = result["trades"][0]
        summary = result["summary"]
        self.assertAlmostEqual(row["gross_realized_pnl_usd"], 5.0)
        self.assertAlmostEqual(row["entry_cost_usd"], 1.0)
        self.assertAlmostEqual(row["exit_cost_usd"], 1.0)
        self.assertAlmostEqual(row["total_cost_usd"], 2.0)
        self.assertAlmostEqual(row["realized_pnl_usd"], 3.0)
        self.assertAlmostEqual(summary["ending_equity_usd"], 1003.0)
        self.assertAlmostEqual(summary["net_pnl_usd"], 3.0)
        self.assertTrue(summary["costs_included"])
        self.assertFalse(summary["net_performance_validated"])

    def test_optional_net_stop_risk_reserves_fees_inside_the_trade_budget(self):
        trade = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0, result_R=-1.1,
            exit_price=89.0,
        )
        result = simulate_portfolio(
            [trade], capital_usd=1000.0, reserve_net_stop_risk=True,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        row = result["trades"][0]
        self.assertAlmostEqual(row["quantity"], 0.3)
        self.assertAlmostEqual(row["gross_stop_risk_usd"], 3.0)
        self.assertAlmostEqual(row["allocated_risk_usd"], 5.0)
        self.assertAlmostEqual(row["loss_beyond_planned_gross_stop_risk_usd"], 0.3)
        self.assertEqual(result["summary"]["allocation_stop_risk_basis"],
                         "NET_INCLUDING_MODELED_COSTS")
        self.assertFalse(result["summary"]["net_performance_validated"])

    def test_optional_net_stop_risk_caps_overlapping_admissions(self):
        trades = [
            self.make_trade(asset=asset, entry=100.0, stop=90.0,
                            result_R=1.0, exit_price=110.0)
            for asset in ("AAPL", "NVDA")
        ]
        result = simulate_portfolio(
            trades, capital_usd=1000.0, max_portfolio_risk_pct=0.008,
            reserve_net_stop_risk=True,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        self.assertEqual(len(result["trades"]), 2)
        self.assertAlmostEqual(result["summary"]["peak_open_risk_usd"], 998.0 * 0.008)
        self.assertEqual(result["summary"]["risk_limit_breach_events"], 0)
        self.assertAlmostEqual(
            sum(row["allocated_risk_usd"] for row in result["trades"]), 998.0 * 0.008
        )

    def test_net_stop_risk_reports_breach_after_gap_reduces_equity(self):
        gap = self.make_trade(
            entry=100.0, stop=99.0, result_R=-99.0, exit_price=1.0,
        )
        gap["exit_reason"] = "STOP_GAP"
        later = [
            self.make_trade(
                asset=asset, stop=50.0, exit_price=150.0, exit_time="2026-01-01T12:00:00Z",
            )
            for asset in ("NVDA", "MSFT", "TTWO", "TSLA", "BTC")
        ]
        result = simulate_portfolio(
            [gap, *later], capital_usd=1000.0, reserve_net_stop_risk=True,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 0.0,
                "crypto_rate_per_side": 0.0,
                "spread_bps": 0,
            },
        )
        self.assertEqual(len(result["trades"]), 6)
        self.assertGreater(result["summary"]["peak_open_risk_pct_of_equity"], 3.0)
        self.assertGreater(result["summary"]["risk_limit_breach_events"], 0)

    def test_net_scenario_does_not_charge_fees_for_orders_below_minimum(self):
        trade = self.make_trade(exit_price=110.0)
        costs = {
            "venue": "ETORO_REAL",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
            "spread_bps": 0,
        }
        baseline = simulate_portfolio([trade], execution_costs=costs)
        rejected = simulate_portfolio(
            [trade], execution_costs={**costs, "minimum_order_usd": 1000.0},
        )
        self.assertEqual(len(baseline["trades"]), 1)
        self.assertEqual(rejected["trades"], [])
        self.assertEqual(rejected["rejections"][0]["reason"], "below_minimum_order_usd")
        self.assertEqual(rejected["summary"]["net_costs_total_usd"], 0)

    def test_cost_screen_rejects_before_fees_using_allocated_order_size(self):
        costs = {
            "venue": "ETORO_REAL",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
            "spread_bps": 0,
            "max_flat_cost_fraction_of_stop_risk": 0.25,
        }
        for exit_price in (90.0, 110.0):
            with self.subTest(exit_price=exit_price):
                trade = self.make_trade(score=85, exit_price=exit_price, result_R=(exit_price - 100) / 10)
                result = simulate_portfolio(
                    [trade], capital_usd=1000.0, execution_costs=costs,
                    reserve_net_stop_risk=True,
                )
                self.assertEqual(result["trades"], [])
                self.assertEqual(
                    result["rejections"][0]["reason"], "flat_cost_exceeds_stop_risk_fraction",
                )
                self.assertEqual(result["summary"]["net_costs_total_usd"], 0)

    def test_net_scenario_reports_gross_stop_gap_overruns(self):
        # Stop-gap excess is measured on gross execution loss, before fees.
        trade = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0, result_R=-1.5,
            exit_price=85.0,
        )
        trade["exit_reason"] = "STOP_GAP"
        result = simulate_portfolio(
            [trade],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        row = result["trades"][0]
        summary = result["summary"]
        self.assertTrue(row["exceeded_planned_gross_stop_risk"])
        self.assertAlmostEqual(
            row["loss_beyond_planned_gross_stop_risk_usd"], 2.5
        )
        self.assertEqual(
            summary["trades_exceeding_planned_gross_stop_risk"], 1
        )
        self.assertAlmostEqual(
            summary["total_loss_beyond_planned_gross_stop_risk_usd"], 2.5
        )
        self.assertAlmostEqual(
            summary["max_loss_beyond_planned_gross_stop_risk_usd"], 2.5
        )

    def test_gross_portfolio_reports_stop_gap_frequency_and_loss(self):
        trade = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0, result_R=-1.5,
            exit_price=85.0,
        )
        trade["exit_reason"] = "STOP_GAP"
        result = simulate_portfolio([trade], capital_usd=1000.0)
        row = result["trades"][0]
        summary = result["summary"]
        self.assertEqual(row["exit_reason"], "STOP_GAP")
        self.assertEqual(summary["stop_gap_trades"], 1)
        self.assertAlmostEqual(summary["stop_gap_trade_pct"], 100.0)
        self.assertAlmostEqual(summary["stop_gap_worst_result_R"], -1.5)
        self.assertAlmostEqual(summary["stop_gap_total_loss_R"], 1.5)
        self.assertAlmostEqual(summary["stop_gap_realized_loss_usd"], 7.5)

    def test_net_scenario_charges_spread_once_across_both_execution_sides(self):
        trade = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0, result_R=1.0,
            exit_price=110.0,
        )
        result = simulate_portfolio(
            [trade],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 10,
            },
        )
        row = result["trades"][0]
        self.assertAlmostEqual(row["entry_cost_usd"], 1.025)
        self.assertAlmostEqual(row["exit_cost_usd"], 1.0275)
        self.assertAlmostEqual(row["total_cost_usd"], 2.0525)
        self.assertAlmostEqual(row["realized_pnl_usd"], 2.9475)

    def test_net_equity_reduces_the_risk_budget_for_later_trades(self):
        first = self.make_trade(
            asset="AAPL", entry_time="2026-01-01T10:00:00Z",
            exit_time="2026-01-01T11:00:00Z", result_R=1.0,
            exit_price=110.0,
        )
        second = self.make_trade(
            asset="MSFT", entry_time="2026-01-01T12:00:00Z",
            exit_time="2026-01-01T13:00:00Z", result_R=1.0,
            exit_price=110.0,
        )
        result = simulate_portfolio(
            [first, second],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        self.assertAlmostEqual(result["trades"][0]["allocated_risk_usd"], 5.0)
        self.assertAlmostEqual(result["trades"][1]["allocated_risk_usd"], 5.015)
        self.assertAlmostEqual(result["summary"]["net_pnl_usd"], 6.015)

    def test_net_crypto_fee_uses_asset_specific_rate_and_excludes_unpriced_asset(self):
        btc = self.make_trade(
            asset="BTC", entry=100.0, stop=90.0, result_R=1.0,
            exit_price=110.0,
        )
        xlm = self.make_trade(
            asset="XLM", entry_time="2026-01-02T10:00:00Z",
            exit_time="2026-01-02T11:00:00Z", entry=100.0, stop=90.0,
            result_R=1.0, exit_price=110.0,
        )
        result = simulate_portfolio(
            [btc, xlm],
            capital_usd=1000.0,
            execution_costs={
                "venue": "HYBRID_ETORO_BITVAVO_USDC",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "crypto_rate_by_asset": {"BTC": 0.0005},
                "spread_bps": 0,
            },
        )
        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["trades"][0]["asset"], "BTC")
        self.assertAlmostEqual(result["trades"][0]["entry_cost_usd"], 0.025)
        self.assertAlmostEqual(result["trades"][0]["exit_cost_usd"], 0.0275)
        self.assertIn(
            "asset_not_in_scenario_crypto_fee_schedule",
            [row["reason"] for row in result["rejections"]],
        )
        self.assertEqual(result["summary"]["trades_rejected"], 1)

    def test_net_scenario_accepts_four_decimal_result_r_rounding(self):
        # The backtest stores result_R to four decimals; a small exact-price
        # difference inside half a unit of that precision is not corruption.
        rounded = self.make_trade(
            asset="AAPL", entry=100.0, stop=90.0,
            result_R=1.0, exit_price=110.0004,
        )
        result = simulate_portfolio(
            [rounded],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        self.assertEqual(result["summary"]["trades_accepted"], 1)
        row = result["trades"][0]
        self.assertEqual(row["asset"], "AAPL")
        # Accounting must use the exact serialized execution prices, not
        # the rounded four-decimal result_R used for reporting.
        self.assertAlmostEqual(row["gross_realized_pnl_usd"], 5.0002)
        self.assertAlmostEqual(row["realized_pnl_usd"], 3.0002)
        self.assertAlmostEqual(result["summary"]["net_pnl_usd"], 3.0002)

    def test_net_scenario_allows_six_decimal_price_quantization_for_low_price_asset(self):
        # Entry/stop/exit are serialized to six decimals. For a low-priced
        # instrument, that price quantization can exceed 0.00005 R.
        rounded = self.make_trade(
            asset="AAPL", entry=0.1, stop=0.0995,
            result_R=0.0003, exit_price=0.1,
        )
        result = simulate_portfolio(
            [rounded],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 1.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        self.assertEqual(result["summary"]["trades_accepted"], 1)

    def test_net_scenario_fails_closed_when_exit_price_is_missing_or_inconsistent(self):
        missing = self.make_trade(asset="AAPL")
        with self.assertRaisesRegex(ValueError, "NET_SCENARIO_BLOCKED"):
            simulate_portfolio(
                [missing],
                capital_usd=1000.0,
                execution_costs={
                    "venue": "ETORO_REAL",
                    "stock_fee_per_side_usd": 1.0,
                    "crypto_rate_per_side": 0.01,
                    "spread_bps": 0,
                },
            )
        inconsistent = self.make_trade(
            asset="AAPL", result_R=1.0, exit_price=120.0,
        )
        with self.assertRaisesRegex(ValueError, "NET_SCENARIO_BLOCKED"):
            simulate_portfolio(
                [inconsistent],
                capital_usd=1000.0,
                execution_costs={
                    "venue": "ETORO_REAL",
                    "stock_fee_per_side_usd": 1.0,
                    "crypto_rate_per_side": 0.01,
                    "spread_bps": 0,
                },
            )


    def test_net_summary_preserves_gross_reference_when_costs_reject_trade(self):
        trade = self.make_trade(
            asset="AAPL", entry=1000.0, stop=990.0, result_R=1.0,
            exit_price=1010.0,
        )
        result = simulate_portfolio(
            [trade],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 501.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        summary = result["summary"]
        self.assertEqual(result["trades"], [])
        self.assertEqual(summary["trades_accepted"], 0)
        self.assertEqual(summary["trades_rejected"], 1)
        self.assertAlmostEqual(summary["gross_pnl_usd"], 5.0)
        self.assertAlmostEqual(summary["gross_ending_equity_usd"], 1005.0)
        self.assertAlmostEqual(
            summary["gross_pnl_on_net_accepted_trades_usd"], 0.0
        )
        self.assertAlmostEqual(
            summary["gross_ending_equity_on_net_accepted_trades_usd"], 1000.0
        )
        self.assertAlmostEqual(summary["net_pnl_usd"], 0.0)
        self.assertFalse(summary["net_performance_validated"])

    def test_net_scenario_reserves_entry_and_exit_costs_against_available_cash(self):
        trade = self.make_trade(
            asset="AAPL", entry=1000.0, stop=990.0, result_R=1.0,
            exit_price=1010.0,
        )
        result = simulate_portfolio(
            [trade],
            capital_usd=1000.0,
            execution_costs={
                "venue": "ETORO_REAL",
                "stock_fee_per_side_usd": 300.0,
                "crypto_rate_per_side": 0.01,
                "spread_bps": 0,
            },
        )
        row = result["trades"][0]
        self.assertAlmostEqual(row["allocated_risk_usd"], 4.0)
        self.assertAlmostEqual(row["notional_usd"], 400.0)
        self.assertAlmostEqual(row["entry_cost_usd"], 300.0)
        self.assertAlmostEqual(row["exit_cost_usd"], 300.0)
        self.assertAlmostEqual(result["summary"]["ending_equity_usd"], 404.0)


    def test_exit_cost_reserve_uses_planned_target_not_future_exit(self):
        execution_costs = {
            "venue": "ETORO_REAL",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
            "spread_bps": 10000.0,
        }
        trade = self.make_trade(
            asset="BTC", entry=100.0, stop=99.99,
            result_R=2000.0, exit_price=120.0,
        )
        trade["target"] = 120.0
        target_result = simulate_portfolio(
            [trade], capital_usd=1000.0, execution_costs=execution_costs,
        )
        legacy_trade = dict(trade)
        legacy_trade.pop("target")
        legacy_result = simulate_portfolio(
            [legacy_trade], capital_usd=1000.0, execution_costs=execution_costs,
        )
        row = target_result["trades"][0]
        legacy_row = legacy_result["trades"][0]
        self.assertLess(row["allocation_factor"], legacy_row["allocation_factor"])
        expected_exit_cost = (
            row["quantity"] * 120.0 * (0.01 + 10000.0 / 20000.0)
        )
        self.assertAlmostEqual(
            row["exit_cost_usd"], expected_exit_cost, places=8,
        )

    def test_future_exit_price_never_changes_entry_allocation(self):
        """Entry sizing is invariant to outcomes only known at exit."""
        execution_costs = {
            "venue": "ETORO_REAL",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
            "spread_bps": 0,
        }
        # The very narrow stop makes cash, not the risk cap, constrain size.
        # Both outcomes are internally consistent with their own result_R.
        down = self.make_trade(
            asset="BTC", entry=100.0, stop=99.99,
            result_R=-1000.0, exit_price=90.0,
        )
        up = self.make_trade(
            asset="BTC", entry=100.0, stop=99.99,
            result_R=90000.0, exit_price=1000.0,
        )
        down_result = simulate_portfolio(
            [down], capital_usd=1000.0, execution_costs=execution_costs,
        )
        up_result = simulate_portfolio(
            [up], capital_usd=1000.0, execution_costs=execution_costs,
        )

        down_row = down_result["trades"][0]
        up_row = up_result["trades"][0]
        self.assertAlmostEqual(
            down_row["allocation_factor"], up_row["allocation_factor"], places=10,
        )
        self.assertAlmostEqual(
            down_row["quantity"], up_row["quantity"], places=10,
        )
        self.assertAlmostEqual(
            down_row["entry_cost_usd"], up_row["entry_cost_usd"], places=10,
        )
        # The actual exit charge is still calculated from the realized exit.
        self.assertNotAlmostEqual(
            down_row["exit_cost_usd"], up_row["exit_cost_usd"], places=6,
        )


    def test_candidate_net_rr_uses_entry_stop_target_and_both_cost_sides(self):
        execution_costs = {
            "venue": "ETORO_REAL",
            "stock_fee_per_side_usd": 1.0,
            "crypto_rate_per_side": 0.01,
            "spread_bps": 0,
        }
        result = estimate_candidate_net_rr(
            asset="AAPL",
            entry=100.0,
            stop=90.0,
            target=130.0,
            score=80,
            execution_costs=execution_costs,
            capital_usd=1000.0,
        )

        self.assertAlmostEqual(result["gross_rr"], 3.0)
        self.assertAlmostEqual(result["entry_cost_usd"], 1.0)
        self.assertAlmostEqual(result["target_exit_cost_usd"], 1.0)
        self.assertAlmostEqual(result["stop_exit_cost_usd"], 1.0)
        self.assertLess(result["net_rr"], result["gross_rr"])
        self.assertGreater(result["net_risk_usd"], result["gross_risk_usd"])
        self.assertLess(result["net_reward_usd"], result["gross_reward_usd"])
        self.assertFalse(result["costs_verified"])
        self.assertTrue(result["diagnostic_only"])


if __name__ == "__main__":
    unittest.main()
