import copy
import unittest
from datetime import datetime, timezone

from asset_economic_registry import load_registry
from paper_forward import (
    _open_risk,
    calculate_verified_cost_aware_quantity,
    new_paper_state,
    paper_summary,
    paper_portfolio_snapshot,
    process_signal_bar,
    new_bar_admission_context,
    prune_terminal_processed_bars,
    discard_equity_history_cache,
)


def signal(signal_id="s1", status="PENDING"):
    return {
        "signal_id": signal_id,
        "asset": "BTC",
        "timeframe": "15m",
        "status": status,
        "direction": "LONG",
        "data_timestamp": "2026-11-22T10:00:00+00:00",
        "generated_at": "2026-11-22T10:00:00+00:00",
        "expires_at": "2026-11-22T11:00:00+00:00",
        "monitoring_expires_at": "2026-11-22T18:00:00+00:00",
        "entry_reference": 100.0,
        "stop": 95.0,
        "target": 110.0,
    }


def bar(ts, opening, high, low, close):
    return {"timestamp": ts, "open": opening, "high": high, "low": low, "close": close}


class PaperForwardTests(unittest.TestCase):
    def setUp(self):
        self.state = new_paper_state()

    def test_paper_simulator_rejects_short_signals_until_supported(self):
        item = signal("short-not-supported")
        item["direction"] = "SHORT"

        process_signal_bar(
            self.state,
            item,
            bar("2026-11-22T10:15:00+00:00", 100, 101, 99.5, 100),
        )

        trade = self.state["trades"]["short-not-supported"]
        self.assertEqual(trade["status"], "REJECTED_UNSUPPORTED_DIRECTION")
        self.assertNotIn("entry_fill_price", trade)


    def test_paper_state_rejects_invalid_persisted_holding_counters(self):
        invalid_trades = [
            {"status": "OPEN", "max_hold_bars": 10, "bars_held": 11},
            {"status": "OPEN", "max_hold_bars": 10, "bars_held": 0},
            {"status": "OPEN", "max_hold_bars": True, "bars_held": 1},
        ]
        for trade in invalid_trades:
            with self.subTest(trade=trade):
                state = new_paper_state()
                state["trades"]["invalid-counter"] = trade
                with self.assertRaisesRegex(ValueError, "holding-bar counter|positive integer"):
                    paper_summary(state)


    def test_paper_trade_exits_after_configured_max_hold_bars(self):
        item = signal("max-hold-two-bars")
        item["max_hold_bars"] = 2
        process_signal_bar(
            self.state,
            item,
            bar("2026-11-22T10:15:00+00:00", 100, 101, 99.5, 100.5),
        )
        self.assertEqual(
            self.state["trades"]["max-hold-two-bars"]["status"], "OPEN"
        )
        self.assertEqual(
            self.state["trades"]["max-hold-two-bars"]["bars_held"], 1
        )

        process_signal_bar(
            self.state,
            item,
            bar("2026-11-22T10:30:00+00:00", 100.5, 101, 100, 100.8),
        )

        trade = self.state["trades"]["max-hold-two-bars"]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["exit_reason"], "MAX_HOLD")
        self.assertEqual(trade["bars_held"], 2)
        self.assertAlmostEqual(trade["exit_fill_price"], 100.8)


    def test_paper_entry_rejects_actual_execution_rr_below_strategy_minimum(self):
        item = signal("gap-rejected-rr")
        process_signal_bar(
            self.state,
            item,
            bar("2026-11-22T10:15:00+00:00", 100.5, 101.0, 100.2, 100.8),
        )

        trade = self.state["trades"]["gap-rejected-rr"]
        self.assertEqual(trade["status"], "REJECTED_EXECUTION_RR")
        self.assertAlmostEqual(trade["proposed_entry_price"], 100.5)
        self.assertLess(trade["actual_execution_rr"], 2.0)
        self.assertNotIn("entry_fill_price", trade)
        self.assertAlmostEqual(self.state["equity_usd"], 1000.0)
        self.assertAlmostEqual(self.state["open_risk_usd"], 0.0)

    def test_paper_entry_accepts_gap_when_actual_execution_rr_still_meets_minimum(self):
        item = signal("gap-accepted-rr")
        item["target"] = 115.0
        process_signal_bar(
            self.state,
            item,
            bar("2026-11-22T10:15:00+00:00", 101.0, 101.5, 100.5, 101.2),
        )

        trade = self.state["trades"]["gap-accepted-rr"]
        self.assertEqual(trade["status"], "OPEN")
        self.assertAlmostEqual(trade["entry_fill_price"], 101.0)
        self.assertGreaterEqual(trade["actual_execution_rr"], 2.0)

    def test_intraday_entry_on_final_session_bar_exits_at_that_bar_close(self):
        item = signal("last-session-bar-entry")
        item.update({
            "asset": "AAPL",
            "data_timestamp": "2026-12-04T20:30:00+00:00",
            "generated_at": "2026-12-04T20:30:00+00:00",
            "expires_at": "2026-12-04T21:30:00+00:00",
            "monitoring_expires_at": "2026-12-05T04:30:00+00:00",
        })

        process_signal_bar(
            self.state,
            item,
            bar("2026-12-04T20:45:00+00:00", 100, 100.5, 99.5, 100.5),
        )

        trade = self.state["trades"]["last-session-bar-entry"]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["exit_reason"], "SESSION_CLOSE")
        self.assertAlmostEqual(trade["entry_fill_price"], 100.0)
        self.assertAlmostEqual(trade["exit_fill_price"], 100.5)


    def test_equity_intraday_paper_trade_closes_at_session_close(self):
        item = signal("equity-session-close")
        item.update({
            "asset": "AAPL",
            "data_timestamp": "2026-12-04T20:15:00+00:00",
            "generated_at": "2026-12-04T20:15:00+00:00",
            "expires_at": "2026-12-04T21:15:00+00:00",
            "monitoring_expires_at": "2026-12-05T04:15:00+00:00",
        })

        process_signal_bar(
            self.state,
            item,
            bar("2026-12-04T20:30:00+00:00", 100, 100.5, 99.5, 100),
        )
        self.assertEqual(
            self.state["trades"]["equity-session-close"]["status"], "OPEN"
        )

        process_signal_bar(
            self.state,
            item,
            bar("2026-12-04T20:45:00+00:00", 100, 101, 99.5, 100.5),
        )

        trade = self.state["trades"]["equity-session-close"]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["exit_reason"], "SESSION_CLOSE")
        self.assertAlmostEqual(trade["exit_fill_price"], 100.5)


    def test_equity_drawdown_ignores_forged_equity_history_cache(self):
        state = new_paper_state()
        state["trades"] = {
            "loss": {
                "status": "CLOSED",
                "gross_pnl_usd": -50.0,
                "result_r": -1.0,
                "risk_budget_usd": 50.0,
                "cost_mode": "GROSS_DIAGNOSTIC",
                "exit_timestamp": "2026-11-22T10:30:00+00:00",
            },
            "gain": {
                "status": "CLOSED",
                "gross_pnl_usd": 60.0,
                "result_r": 1.2,
                "risk_budget_usd": 50.0,
                "cost_mode": "GROSS_DIAGNOSTIC",
                "exit_timestamp": "2026-11-22T11:00:00+00:00",
            },
        }
        state["realized_gross_pnl_usd"] = 10.0
        state["equity_usd"] = 1010.0
        state["equity_history"] = [
            {"timestamp": None, "equity_usd": 1000.0},
            {"timestamp": "2026-11-22T10:30:00+00:00", "equity_usd": 1500.0},
            {"timestamp": "2026-11-22T11:00:00+00:00", "equity_usd": 1400.0},
        ]

        summary = paper_summary(state)

        self.assertAlmostEqual(summary["max_drawdown_pct_equity"], 5.0)
        self.assertAlmostEqual(
            summary["max_drawdown_pct_equity_close_to_close"], 5.0
        )

        state["equity_history"] = [
            {"timestamp": None, "equity_usd": 1000.0},
            {"timestamp": "2026-11-22T10:30:00+00:00", "equity_usd": 1000.0},
            {"timestamp": "2026-11-22T11:00:00+00:00", "equity_usd": 1010.0},
        ]
        self.assertAlmostEqual(
            paper_summary(state)["max_drawdown_pct_equity"], 5.0
        )
        state.pop("equity_history")
        self.assertAlmostEqual(
            paper_summary(state)["max_drawdown_pct_equity"], 5.0
        )

    def test_equity_history_cache_is_removed_without_touching_ledger(self):
        self.state["equity_history"] = [
            {"timestamp": None, "equity_usd": 1000.0},
            {"timestamp": "2026-12-08T10:00:00+00:00", "equity_usd": 1200.0},
        ]
        original = copy.deepcopy(self.state["trades"])

        self.assertTrue(discard_equity_history_cache(self.state))
        self.assertNotIn("equity_history", self.state)
        self.assertEqual(self.state["trades"], original)
        self.assertFalse(discard_equity_history_cache(self.state))

    def test_new_paper_state_does_not_create_equity_history_cache(self):
        self.assertNotIn("equity_history", self.state)

    def test_prune_terminal_processed_bars_preserves_trade_ledger(self):
        self.state["trades"] = {
            "closed": {"status": "CLOSED", "gross_pnl_usd": 12.0},
            "rejected": {"status": "REJECTED_COSTS_UNVERIFIED"},
            "waiting": {"status": "WAITING"},
            "open": {"status": "OPEN"},
        }
        self.state["processed_bars"] = {
            "closed": "2026-12-08T10:00:00+00:00",
            "rejected": "2026-12-08T10:00:00+00:00",
            "waiting": "2026-12-08T10:00:00+00:00",
            "open": "2026-12-08T10:00:00+00:00",
            "orphan": "2026-12-08T10:00:00+00:00",
        }
        original_trades = copy.deepcopy(self.state["trades"])

        removed = prune_terminal_processed_bars(self.state, {"closed", "rejected"})

        self.assertEqual(removed, 2)
        self.assertEqual(
            self.state["processed_bars"],
            {
                "waiting": "2026-12-08T10:00:00+00:00",
                "open": "2026-12-08T10:00:00+00:00",
                "orphan": "2026-12-08T10:00:00+00:00",
            },
        )
        self.assertEqual(self.state["trades"], original_trades)
        self.assertEqual(prune_terminal_processed_bars(self.state, {"closed", "rejected"}), 0)

    def test_cost_status_does_not_claim_net_when_gross_trade_is_mixed_in(self):
        self.state["trades"] = {
            "gross": {
                "status": "CLOSED",
                "cost_mode": "GROSS_DIAGNOSTIC",
                "gross_pnl_usd": 5.0,
                "risk_budget_usd": 5.0,
                "result_r": 1.0,
            },
            "verified": {
                "status": "CLOSED",
                "cost_mode": "VERIFIED_REGISTRY",
                "gross_pnl_usd": 5.0,
                "risk_budget_usd": 5.0,
                "result_r": 1.0,
                "costs_usd": 1.0,
                "net_pnl_usd": 4.0,
                "result_r_net": 0.8,
            },
        }
        self.state.update({
            "realized_gross_pnl_usd": 10.0,
            "realized_costs_usd": 1.0,
            "realized_net_pnl_usd": 4.0,
            "equity_usd": 1009.0,
            "costs_status": "VERIFIED_NET_COSTS_INCLUDED",
        })

        snapshot = paper_portfolio_snapshot(self.state)

        self.assertEqual(self.state["costs_status"], "NOT_INCLUDED_UNVERIFIED")
        self.assertEqual(snapshot["portfolio_basis"], "PAPER_GROSS_CONSERVATIVE_CAPITAL")

    def test_closed_trade_with_unknown_cost_mode_fails_closed(self):
        self.state["trades"] = {
            "unknown-cost-mode": {
                "status": "CLOSED",
                "cost_mode": "UNRECOGNIZED",
                "gross_pnl_usd": 5.0,
                "result_r": 1.0,
            }
        }
        self.state.update({
            "realized_gross_pnl_usd": 5.0,
            "equity_usd": 1005.0,
        })

        with self.assertRaisesRegex(ValueError, "closed trade cost mode is invalid"):
            paper_summary(self.state)

    def test_unresolved_close_costs_cannot_be_overwritten_by_later_verified_close(self):
        self.state["trades"] = {
            "unresolved": {
                "status": "CLOSED",
                "cost_mode": "VERIFIED_REGISTRY",
                "gross_pnl_usd": -5.0,
                "risk_budget_usd": 5.0,
                "result_r": -1.0,
                "costs_usd": None,
                "net_pnl_usd": None,
            },
            "verified": {
                "status": "CLOSED",
                "cost_mode": "VERIFIED_REGISTRY",
                "gross_pnl_usd": 5.0,
                "risk_budget_usd": 5.0,
                "result_r": 1.0,
                "costs_usd": 1.0,
                "net_pnl_usd": 4.0,
                "result_r_net": 0.8,
            },
        }
        self.state.update({
            "realized_gross_pnl_usd": 0.0,
            "realized_costs_usd": 1.0,
            "realized_net_pnl_usd": 4.0,
            "equity_usd": 999.0,
            "costs_status": "VERIFIED_NET_COSTS_INCLUDED",
        })

        snapshot = paper_portfolio_snapshot(self.state)

        self.assertEqual(self.state["costs_status"], "UNRESOLVED_CLOSE_COSTS")
        self.assertEqual(snapshot["portfolio_basis"], "PAPER_GROSS_CONSERVATIVE_CAPITAL")


    def test_snapshot_rejects_realized_ledger_mismatch_before_admitting_capital(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:30:00+00:00", 110, 111, 109, 110
        ))
        self.state["realized_gross_pnl_usd"] += 1.0

        with self.assertRaisesRegex(ValueError, "realized_gross_pnl_usd"):
            paper_portfolio_snapshot(self.state)

    def test_initial_virtual_capital_is_separate_and_fixed(self):
        self.assertEqual(self.state["equity_usd"], 1000.0)
        self.assertEqual(self.state["execution_mode"], "PAPER_ONLY")

    def test_ignores_signal_creation_candle_and_fills_later_entry_touch(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:00:00+00:00", 99, 101, 98, 100
        ))
        self.assertEqual(self.state["trades"]["s1"]["status"], "WAITING")
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        trade = self.state["trades"]["s1"]
        self.assertEqual(trade["status"], "OPEN")
        self.assertAlmostEqual(trade["risk_budget_usd"], 2.5)
        self.assertAlmostEqual(trade["quantity"], 0.5)

    def test_entry_and_target_same_bar_from_below_entry_is_ambiguous_no_fill(self):
        # The bar opens below entry, then reaches both entry and target.
        # OHLC does not prove that entry happened before target.
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 111, 98, 109
        ))
        self.assertEqual(
            self.state["trades"]["s1"]["status"],
            "NO_FILL_AMBIGUOUS_ENTRY_TARGET",
        )
        self.assertEqual(self.state["open_risk_usd"], 0.0)

    def test_entry_at_bar_open_then_target_in_same_bar_is_valid_fill_and_exit(self):
        # Opening at entry establishes that the entry is available before
        # subsequent intrabar movement to the target.
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 100, 111, 99, 109
        ))
        trade = self.state["trades"]["s1"]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["exit_reason"], "TARGET")
        self.assertEqual(trade["entry_fill_price"], 100.0)
        self.assertEqual(trade["exit_fill_price"], 110.0)

    def test_trade_persists_signal_and_entry_exit_bar_provenance(self):
        item = signal("provenance")
        item.update({
            "data_provider": "synthetic-provider",
            "price_adjustment_policy": "RAW",
            "price_adjustment_verified": False,
            "price_adjustment_verification_status": "NOT_REQUIRED",
            "currency": "USD",
            "score": 82,
            "signal_bar_evidence": {
                "timestamp": "2026-11-22T10:00:00+00:00",
                "open": 99.0,
                "high": 101.0,
                "low": 98.0,
                "close": 100.0,
                "data_provider": "synthetic-provider",
            },
        })
        entry_bar = bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        )
        entry_bar.update({
            "data_provider": "synthetic-provider",
            "price_adjustment_policy": "RAW",
            "price_adjustment_verified": False,
            "price_adjustment_verification_status": "NOT_REQUIRED",
        })
        process_signal_bar(self.state, item, entry_bar)
        trade = self.state["trades"]["provenance"]
        self.assertEqual(
            trade["signal_evidence"]["data_provider"], "synthetic-provider"
        )
        self.assertEqual(
            trade["signal_evidence"]["price_adjustment_policy"], "RAW"
        )
        self.assertEqual(
            trade["signal_evidence"]["signal_bar_evidence"]["close"], 100.0
        )
        self.assertEqual(
            trade["entry_bar"]["timestamp"], "2026-11-22T10:15:00+00:00"
        )
        self.assertEqual(
            trade["entry_bar"]["price_adjustment_verification_status"],
            "NOT_REQUIRED",
        )

        exit_bar = bar(
            "2026-11-22T10:30:00+00:00", 95, 96, 94, 95
        )
        exit_bar.update({
            "data_provider": "synthetic-provider",
            "price_adjustment_policy": "RAW",
            "price_adjustment_verified": False,
            "price_adjustment_verification_status": "NOT_REQUIRED",
        })
        process_signal_bar(self.state, item, exit_bar)
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(
            trade["exit_bar"]["timestamp"], "2026-11-22T10:30:00+00:00"
        )
        self.assertEqual(
            trade["exit_bar"]["data_provider"], "synthetic-provider"
        )

    def test_open_above_entry_then_stop_and_target_touch_closes_at_stop(self):
        item = signal("open-gap-same-bar")
        item["target"] = 120.0

        process_signal_bar(
            self.state,
            item,
            bar("2026-11-22T10:15:00+00:00", 101, 121, 94, 100),
        )

        trade = self.state["trades"]["open-gap-same-bar"]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["exit_reason"], "STOP")
        self.assertAlmostEqual(trade["entry_fill_price"], 101.0)
        self.assertAlmostEqual(trade["exit_fill_price"], 95.0)
        self.assertAlmostEqual(trade["result_r"], -1.0)


    def test_same_bar_entry_and_stop_is_conservatively_not_filled(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 94, 99
        ))
        self.assertEqual(
            self.state["trades"]["s1"]["status"],
            "NO_FILL_AMBIGUOUS_ENTRY_STOP",
        )

    def test_stop_and_target_same_bar_closes_at_stop(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:30:00+00:00", 100, 111, 94, 100
        ))
        trade = self.state["trades"]["s1"]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["exit_reason"], "STOP")
        self.assertEqual(trade["exit_fill_price"], 95.0)
        self.assertAlmostEqual(trade["result_r"], -1.0)

    def test_stop_gap_fills_at_worse_open(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:30:00+00:00", 92, 94, 91, 93
        ))
        self.assertEqual(self.state["trades"]["s1"]["exit_fill_price"], 92.0)

    def test_target_gap_gets_opening_price(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:30:00+00:00", 112, 114, 111, 113
        ))
        self.assertEqual(self.state["trades"]["s1"]["exit_fill_price"], 112.0)

    def test_duplicate_and_out_of_order_bars_are_ignored(self):
        first = bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100)
        process_signal_bar(self.state, signal(), first)
        process_signal_bar(self.state, signal(), first)
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:10:00+00:00", 99, 101, 98, 100
        ))
        self.assertEqual(self.state["trades"]["s1"]["status"], "OPEN")


    def test_snapshot_rejects_open_notional_mismatch(self):
        process_signal_bar(
            self.state,
            signal("first"),
            bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100),
        )
        trade = self.state["trades"]["first"]
        trade["notional_usd"] *= 0.5

        with self.assertRaisesRegex(ValueError, "notional does not match"):
            paper_portfolio_snapshot(self.state)

    def test_new_entry_rejects_existing_open_notional_mismatch(self):
        process_signal_bar(
            self.state,
            signal("first"),
            bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100),
        )
        self.state["trades"]["first"]["notional_usd"] *= 0.5

        second = signal("second")
        second.update({
            "data_timestamp": "2026-11-22T10:15:00+00:00",
            "generated_at": "2026-11-22T10:15:00+00:00",
            "expires_at": "2026-11-22T11:15:00+00:00",
        })
        with self.assertRaisesRegex(ValueError, "notional does not match"):
            process_signal_bar(
                self.state,
                second,
                bar("2026-11-22T10:30:00+00:00", 99.5, 101, 99.5, 100),
            )

    def test_aggregate_open_risk_cap_blocks_additional_paper_trade(self):
        first = signal("first")
        second = signal("second")
        fill_bar = bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100)
        process_signal_bar(
            self.state, first, fill_bar, max_portfolio_risk=0.003
        )
        process_signal_bar(
            self.state, second, fill_bar, max_portfolio_risk=0.003
        )
        self.assertEqual(self.state["trades"]["first"]["status"], "OPEN")
        self.assertEqual(
            self.state["trades"]["second"]["status"],
            "REJECTED_PORTFOLIO_RISK",
        )
        self.assertAlmostEqual(self.state["open_risk_usd"], 2.5)

    def test_verified_open_risk_reconciles_quote_to_usd_conversion(self):
        state = new_paper_state()
        state["trades"]["fx-verified"] = {
            "status": "OPEN",
            "risk_reserved_usd": 10.0,
            "risk_budget_usd": 10.0,
            "entry_fill_price": 100.0,
            "stop": 95.0,
            "quantity": 2.0,
            "gross_stop_risk_usd": 9.0,
            "risk_conversion_rate_to_usd": 0.9,
            "cost_mode": "VERIFIED_REGISTRY",
            "estimated_stop_costs_usd": 1.0,
        }
        self.assertAlmostEqual(_open_risk(state, require_reconciled=True), 10.0)

    def test_verified_open_risk_requires_explicit_quote_to_usd_conversion(self):
        state = new_paper_state()
        state["trades"]["fx-missing"] = {
            "status": "OPEN",
            "risk_reserved_usd": 10.0,
            "risk_budget_usd": 10.0,
            "entry_fill_price": 100.0,
            "stop": 95.0,
            "quantity": 2.0,
            "gross_stop_risk_usd": 9.0,
            "cost_mode": "VERIFIED_REGISTRY",
            "estimated_stop_costs_usd": 1.0,
        }
        with self.assertRaisesRegex(ValueError, "risk_conversion_rate_to_usd"):
            _open_risk(state, require_reconciled=True)

    def test_understated_open_risk_reservation_blocks_new_entries(self):
        fill_bar = bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100)
        process_signal_bar(self.state, signal("first-open"), fill_bar)
        self.state["trades"]["first-open"]["risk_reserved_usd"] = 0.10

        with self.assertRaisesRegex(ValueError, "below its calculated stop-loss exposure"):
            process_signal_bar(self.state, signal("second-entry"), fill_bar)

    def test_gross_open_trade_cannot_smuggle_verified_cost_estimate(self):
        fill_bar = bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100)
        self.state["trades"]["mismatched-cost-mode"] = {
            "status": "OPEN",
            "risk_reserved_usd": 5.0,
            "risk_budget_usd": 5.0,
            "entry_fill_price": 100.0,
            "stop": 95.0,
            "quantity": 1.0,
            "cost_mode": "GROSS_DIAGNOSTIC",
            "estimated_stop_costs_usd": 2.0,
        }
        with self.assertRaisesRegex(ValueError, "estimated stop costs require VERIFIED_REGISTRY cost mode"):
            process_signal_bar(self.state, signal("new-entry"), fill_bar)

    def test_legacy_open_risk_is_reported_as_unverified(self):
        self.state["trades"]["legacy-open"] = {
            "status": "OPEN",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cash_reserved_usd": 100.0,
        }
        summary = paper_summary(self.state)
        self.assertEqual(summary["open_risk_validation_status"], "UNVERIFIED_LEGACY_OPEN_RECORDS")
        self.assertEqual(summary["unreconciled_open_risk_positions"], 1)

    def test_open_legacy_trade_without_stop_risk_evidence_blocks_new_entries(self):
        self.state["trades"]["legacy-open"] = {
            "status": "OPEN",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cash_reserved_usd": 100.0,
        }
        fill_bar = bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100)

        with self.assertRaisesRegex(ValueError, "missing entry, stop, quantity, or risk-budget evidence"):
            process_signal_bar(self.state, signal("new-entry"), fill_bar)

    def test_invalid_open_risk_in_paper_state_blocks_new_entries(self):
        invalid_risk_values = (-1.0, 0.0, float("nan"), float("inf"), True, None)
        fill_bar = bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100)

        for value in invalid_risk_values:
            with self.subTest(value=value):
                state = new_paper_state()
                state["trades"]["corrupt-open-position"] = {
                    "status": "OPEN",
                    "risk_reserved_usd": value,
                    "notional_usd": 100.0,
                    "cash_reserved_usd": 100.0,
                }

                with self.assertRaisesRegex(ValueError, "risk_reserved_usd"):
                    process_signal_bar(
                        state,
                        signal("new-entry"),
                        fill_bar,
                    )

    def test_aggregate_cash_reservation_prevents_implicit_leverage(self):
        fill_bar = bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100)
        for index in range(5):
            item = signal(f"cash-{index}")
            item["stop"] = 99.0
            item["target"] = 102.0
            process_signal_bar(self.state, item, fill_bar)
        statuses = [
            self.state["trades"][f"cash-{index}"]["status"]
            for index in range(5)
        ]
        self.assertEqual(statuses.count("OPEN"), 4)
        self.assertEqual(statuses.count("REJECTED_NO_LEVERAGE_CASH"), 1)
        self.assertLessEqual(
            sum(
                trade.get("notional_usd", 0.0)
                for trade in self.state["trades"].values()
                if trade["status"] == "OPEN"
            ),
            self.state["equity_usd"],
        )

    def test_open_trade_exits_at_monitoring_deadline(self):
        item = signal()
        item["monitoring_expires_at"] = "2026-11-22T10:30:00+00:00"
        process_signal_bar(self.state, item, bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, item, bar(
            "2026-11-22T10:30:00+00:00", 100, 101, 99.5, 101
        ))
        trade = self.state["trades"]["s1"]
        self.assertEqual(trade["status"], "CLOSED")
        self.assertEqual(trade["exit_reason"], "TIME_EXIT")
        self.assertEqual(trade["exit_fill_price"], 101.0)

    def test_stop_touch_before_entry_invalidates_waiting_trade(self):
        item = signal()
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 99.5, 99.8, 94.8, 95.2),
        )
        self.assertEqual(
            self.state["trades"]["s1"]["status"],
            "NO_FILL_STOP_TOUCHED",
        )
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:30:00+00:00", 99.8, 100.5, 95.5, 100.2),
        )
        self.assertEqual(
            self.state["trades"]["s1"]["status"],
            "NO_FILL_STOP_TOUCHED",
        )

    def test_zero_provisional_risk_never_creates_a_paper_fill(self):
        process_signal_bar(
            self.state, signal(),
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
            risk_fraction=0.0,
        )
        self.assertEqual(
            self.state["trades"]["s1"]["status"],
            "REJECTED_INVALID_RISK_POLICY",
        )
        self.assertEqual(self.state["open_risk_usd"], 0.0)

    def test_hard_per_trade_risk_cap_cannot_be_overridden(self):
        with self.assertRaises(ValueError):
            process_signal_bar(
                self.state, signal(),
                bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
                risk_fraction=0.011,
            )

    def test_signal_cannot_open_on_exact_expiry_bar(self):
        expiring = signal("exact-expiry")
        expiring["expires_at"] = "2026-11-22T10:15:00+00:00"

        process_signal_bar(
            self.state,
            expiring,
            bar("2026-11-22T10:15:00+00:00", 99.0, 101.0, 98.0, 100.0),
        )

        trade = self.state["trades"]["exact-expiry"]
        self.assertEqual(trade["status"], "NOT_FILLED_EXPIRED_OR_INVALID")
        self.assertNotIn("entry_fill_price", trade)
        self.assertEqual(self.state["open_risk_usd"], 0.0)

    def test_expired_signal_cannot_open(self):
        expired = signal()
        expired["expires_at"] = "2026-11-22T10:05:00+00:00"
        process_signal_bar(self.state, expired, bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        self.assertEqual(self.state["trades"]["s1"]["status"], "NOT_FILLED_EXPIRED_OR_INVALID")

    def test_paper_portfolio_snapshot_reports_virtual_cash_and_open_risk(self):
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertEqual(snapshot["portfolio_basis"], "PAPER_GROSS_CONSERVATIVE_CAPITAL")
        self.assertEqual(snapshot["capital_usd"], 1000.0)
        self.assertEqual(snapshot["available_capital_usd"], 1000.0)
        self.assertEqual(snapshot["open_positions"], [])
        self.assertTrue(snapshot["positions_confirmed"])
        self.state["costs_status"] = "COSTS_CONFIRMED"
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertEqual(snapshot["costs_status"], "NOT_INCLUDED_UNVERIFIED")

        process_signal_bar(
            self.state, signal(),
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
        )
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertEqual(len(snapshot["open_positions"]), 1)
        self.assertAlmostEqual(snapshot["open_positions"][0]["risk_usd"], 2.5)
        self.assertAlmostEqual(snapshot["open_positions"][0]["notional_usd"], 50.0)
        self.assertAlmostEqual(snapshot["invested_notional_usd"], 50.0)
        self.assertAlmostEqual(snapshot["available_capital_usd"], 950.0)

    def test_gross_profit_cannot_increase_conservative_paper_capital(self):
        process_signal_bar(
            self.state, signal(),
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
        )
        process_signal_bar(
            self.state, signal(),
            bar("2026-11-22T10:30:00+00:00", 110, 111, 109, 110),
        )
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertAlmostEqual(snapshot["equity_usd"], 1005.0)
        self.assertAlmostEqual(snapshot["capital_usd"], 1000.0)
        self.assertAlmostEqual(snapshot["available_capital_usd"], 1000.0)

    def test_realized_gross_loss_reduces_conservative_paper_capital(self):
        process_signal_bar(
            self.state, signal(),
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
        )
        process_signal_bar(
            self.state, signal(),
            bar("2026-11-22T10:30:00+00:00", 95, 95, 94, 94.5),
        )
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertAlmostEqual(snapshot["capital_usd"], 997.5)
        self.assertAlmostEqual(snapshot["available_capital_usd"], 997.5)

    def test_depleted_paper_equity_remains_reportable_and_blocks_new_entries(self):
        state = new_paper_state()
        state["trades"]["catastrophic-stop-gap"] = {
            "status": "CLOSED",
            "gross_pnl_usd": -1100.0,
            "result_r": -110.0,
            "risk_budget_usd": 10.0,
            "cost_mode": "GROSS_DIAGNOSTIC",
            "exit_timestamp": "2026-11-22T10:30:00+00:00",
        }
        state["trades"]["still-open-position"] = {
            "status": "OPEN",
            "asset": "BTC",
            "entry_fill_price": 100.0,
            "stop": 95.0,
            "target": 110.0,
            "quantity": 1.0,
            "risk_budget_usd": 5.0,
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cash_reserved_usd": 100.0,
            "cost_mode": "GROSS_DIAGNOSTIC",
        }
        state["realized_gross_pnl_usd"] = -1100.0
        state["equity_usd"] = -100.0

        summary = paper_summary(state)
        snapshot = paper_portfolio_snapshot(state)
        self.assertAlmostEqual(summary["equity_usd"], -100.0)
        self.assertAlmostEqual(summary["max_drawdown_pct_equity"], 110.0)
        self.assertAlmostEqual(snapshot["equity_usd"], -100.0)
        self.assertAlmostEqual(snapshot["capital_usd"], 0.0)
        self.assertAlmostEqual(snapshot["available_capital_usd"], 0.0)
        self.assertAlmostEqual(snapshot["cash_reserved_usd"], 100.0)
        self.assertAlmostEqual(snapshot["cash_reserve_shortfall_usd"], 100.0)

        item = signal("blocked-after-equity-depletion")
        process_signal_bar(
            state,
            item,
            bar("2026-11-22T10:45:00+00:00", 99, 101, 98, 100),
        )
        trade = state["trades"]["blocked-after-equity-depletion"]
        self.assertEqual(trade["status"], "REJECTED_NO_LEVERAGE_CASH")
        self.assertEqual(trade["rejection_reason"], "paper_equity_depleted")
        self.assertNotIn("entry_fill_price", trade)
        self.assertEqual(state["open_risk_usd"], 5.0)

    def test_gross_profit_does_not_increase_paper_risk_or_cash_limit(self):
        first = signal("profit-first")
        process_signal_bar(
            self.state, first,
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
        )
        process_signal_bar(
            self.state, first,
            bar("2026-11-22T10:30:00+00:00", 110, 111, 109, 110),
        )
        self.assertAlmostEqual(self.state["equity_usd"], 1005.0)

        second = signal("cash-cap-after-gross-profit")
        second.update({
            "data_timestamp": "2026-11-22T10:30:00+00:00",
            "generated_at": "2026-11-22T10:30:00+00:00",
            "expires_at": "2026-11-22T11:30:00+00:00",
            "stop": 99.75,
        })
        process_signal_bar(
            self.state, second,
            bar("2026-11-22T10:45:00+00:00", 100, 100.5, 99.9, 100.2),
        )
        trade = self.state["trades"]["cash-cap-after-gross-profit"]
        self.assertEqual(trade["status"], "OPEN")
        self.assertAlmostEqual(trade["risk_budget_usd"], 2.5)
        self.assertAlmostEqual(trade["risk_capital_base_usd"], 1000.0)
        self.assertAlmostEqual(trade["notional_usd"], 1000.0)

    def test_state_rejects_unknown_trade_status(self):
        self.state["trades"]["corrupt"] = {"status": "MAYBE_OPEN"}
        with self.assertRaisesRegex(ValueError, "paper trade status is invalid"):
            paper_portfolio_snapshot(self.state)

    def test_state_rejects_malformed_processed_bar_timestamp(self):
        self.state["processed_bars"]["s1"] = "not-a-timestamp"
        with self.assertRaises(ValueError):
            paper_portfolio_snapshot(self.state)

    def test_invalid_paper_state_or_missing_open_notional_is_rejected(self):
        process_signal_bar(
            self.state, signal(),
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
        )
        del self.state["trades"]["s1"]["notional_usd"]
        with self.assertRaises(ValueError):
            paper_portfolio_snapshot(self.state)

        with self.assertRaises(ValueError):
            paper_portfolio_snapshot(
                new_paper_state(900),
                expected_initial_capital_usd=1000,
            )

    def test_drawdown_is_independent_of_order_for_same_timestamp_closes(self):
        timestamp = "2026-11-22T10:30:00+00:00"
        outcomes = [
            {
                "status": "CLOSED",
                "gross_pnl_usd": -50.0,
                "result_r": -1.0,
                "exit_timestamp": timestamp,
                "cost_mode": "GROSS_DIAGNOSTIC",
            },
            {
                "status": "CLOSED",
                "gross_pnl_usd": 60.0,
                "result_r": 1.2,
                "exit_timestamp": timestamp,
                "cost_mode": "GROSS_DIAGNOSTIC",
            },
        ]

        summaries = []
        for ordered in (outcomes, list(reversed(outcomes))):
            state = new_paper_state()
            state["trades"] = {
                f"trade-{index}": copy.deepcopy(trade)
                for index, trade in enumerate(ordered)
            }
            state["realized_gross_pnl_usd"] = 10.0
            state["equity_usd"] = 1010.0
            state["equity_history"] = [
                {"timestamp": None, "equity_usd": 1000.0},
                {"timestamp": timestamp, "equity_usd": 950.0},
                {"timestamp": timestamp, "equity_usd": 1010.0},
            ]
            summaries.append(paper_summary(state))

        self.assertEqual(
            summaries[0]["max_drawdown_pct_gross"],
            summaries[1]["max_drawdown_pct_gross"],
        )
        self.assertAlmostEqual(
            summaries[0]["max_drawdown_pct_gross"], 5.0
        )
        self.assertAlmostEqual(
            summaries[0]["max_drawdown_pct_gross_close_to_close"], 0.0
        )
        self.assertAlmostEqual(
            summaries[0]["max_drawdown_pct_equity_close_to_close"], 0.0
        )

    def test_net_performance_metrics_expose_gross_positive_but_net_negative_results(self):
        timestamp = "2026-11-22T10:30:00+00:00"
        state = new_paper_state()
        state["trades"] = {
            "net-loss": {
                "status": "CLOSED",
                "gross_pnl_usd": -50.0,
                "result_r": -1.0,
                "cost_mode": "VERIFIED_REGISTRY",
                "costs_usd": 5.0,
                "net_pnl_usd": -55.0,
                "result_r_net": -1.1,
                "risk_budget_usd": 50.0,
                "exit_timestamp": timestamp,
            },
            "net-win": {
                "status": "CLOSED",
                "gross_pnl_usd": 60.0,
                "result_r": 1.2,
                "cost_mode": "VERIFIED_REGISTRY",
                "costs_usd": 10.0,
                "net_pnl_usd": 50.0,
                "result_r_net": 1.0,
                "risk_budget_usd": 50.0,
                "exit_timestamp": timestamp,
            },
        }
        state["realized_gross_pnl_usd"] = 10.0
        state["realized_costs_usd"] = 15.0
        state["realized_net_pnl_usd"] = -5.0
        state["equity_usd"] = 995.0
        state["equity_history"] = [
            {"timestamp": None, "equity_usd": 1000.0},
            {"timestamp": timestamp, "equity_usd": 995.0},
        ]

        summary = paper_summary(state)
        self.assertTrue(summary["costs_included"])
        self.assertEqual(summary["net_closed_trades"], 2)
        self.assertAlmostEqual(summary["return_pct_gross"], 1.0)
        self.assertAlmostEqual(summary["return_pct_net"], -0.5)
        self.assertAlmostEqual(summary["win_rate_pct_net"], 50.0)
        self.assertAlmostEqual(summary["profit_factor_net"], 50.0 / 55.0)
        self.assertAlmostEqual(summary["expectancy_r_net"], -0.05)
        self.assertFalse(summary["net_performance_validated"])

    def test_summary_separates_m15_and_daily_performance(self):
        state = new_paper_state()
        state["trades"] = {
            "intraday": {
                "status": "CLOSED",
                "timeframe": "15m",
                "gross_pnl_usd": 12.0,
                "result_r": 0.6,
                "cost_mode": "GROSS_DIAGNOSTIC",
                "exit_timestamp": "2026-11-22T10:30:00+00:00",
            },
            "daily": {
                "status": "CLOSED",
                "timeframe": "1d",
                "gross_pnl_usd": -8.0,
                "result_r": -0.4,
                "cost_mode": "GROSS_DIAGNOSTIC",
                "exit_timestamp": "2026-11-23T16:00:00+00:00",
            },
        }
        state["realized_gross_pnl_usd"] = 4.0
        state["equity_usd"] = 1004.0
        summary = paper_summary(state)

        self.assertEqual(set(summary["by_timeframe"]), {"15m", "1d"})
        self.assertEqual(summary["by_timeframe"]["15m"]["closed_trades"], 1)
        self.assertEqual(summary["by_timeframe"]["1d"]["closed_trades"], 1)
        self.assertAlmostEqual(
            summary["by_timeframe"]["15m"]["gross_pnl_usd"], 12.0
        )
        self.assertAlmostEqual(
            summary["by_timeframe"]["1d"]["gross_pnl_usd"], -8.0
        )
        self.assertIsNone(
            summary["by_timeframe"]["15m"]["net_pnl_usd"]
        )
        self.assertEqual(
            summary["by_timeframe"]["15m"]["performance_status"],
            "DESCRIPTIVE_ONLY_NOT_VALIDATED",
        )



    def test_summary_rejects_gross_r_multiple_mismatch(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:30:00+00:00", 110, 111, 109, 110
        ))
        self.state["trades"]["s1"]["result_r"] += 1.0

        with self.assertRaisesRegex(ValueError, "result_r does not reconcile"):
            paper_summary(self.state)

    def test_summary_rejects_realized_gross_total_mismatch(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:30:00+00:00", 110, 111, 109, 110
        ))
        self.state["realized_gross_pnl_usd"] += 1.0

        with self.assertRaisesRegex(ValueError, "realized_gross_pnl_usd"):
            paper_summary(self.state)

    def test_summary_rejects_equity_that_does_not_reconcile_to_closed_ledger(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:30:00+00:00", 110, 111, 109, 110
        ))
        self.state["equity_usd"] += 2.0

        with self.assertRaisesRegex(ValueError, "paper equity does not reconcile"):
            paper_summary(self.state)

    def test_summary_reports_gross_only_and_never_claims_net_validation(self):
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:15:00+00:00", 99, 101, 98, 100
        ))
        process_signal_bar(self.state, signal(), bar(
            "2026-11-22T10:30:00+00:00", 110, 111, 109, 110
        ))
        summary = paper_summary(self.state)
        self.assertEqual(summary["closed_trades"], 1)
        self.assertFalse(summary["costs_included"])
        self.assertFalse(summary["net_performance_validated"])
        self.assertEqual(summary["drawdown_scope"], "REALIZED_CLOSED_TRADES_ONLY")
        self.assertFalse(summary["open_trade_unrealized_pnl_included"])
        self.assertIn("unrealized", summary["drawdown_scope_note"])
        self.assertAlmostEqual(summary["realized_gross_pnl_usd"], 5.0)



def verified_test_registry(*, fractional=True, minimum_notional=10.0):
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
        "minimum_notional": minimum_notional,
        "fractional_allowed": fractional,
        "confirmed": True,
        "source": "synthetic unit-test evidence only",
        "observed_at": now,
    })
    return registry


class PaperForwardVerifiedCostTests(unittest.TestCase):
    def setUp(self):
        self.state = new_paper_state()
        self.registry = verified_test_registry()

    def test_verified_cost_sizing_includes_fixed_and_variable_round_trip_costs(self):
        result = calculate_verified_cost_aware_quantity(
            "AAPL", 100.0, 95.0, 10.0, registry=self.registry
        )
        self.assertTrue(result["valid"])
        self.assertTrue(result["complete"])
        self.assertAlmostEqual(result["reserved_stop_risk_usd"], 10.0)
        self.assertLessEqual(result["reserved_stop_risk_usd"], 10.0 + 1e-8)
        self.assertGreater(result["estimated_round_trip_costs_usd"], 2.0)

    def test_missing_live_registry_evidence_blocks_cost_aware_entry(self):
        item = signal("blocked-costs")
        item["asset"] = "AAPL"
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
            risk_fraction=0.01,
            require_verified_costs=True,
        )
        trade = self.state["trades"]["blocked-costs"]
        self.assertEqual(trade["status"], "REJECTED_COSTS_UNVERIFIED")
        self.assertIsNone(trade.get("quantity"))
        self.assertEqual(self.state["open_risk_usd"], 0.0)

    def test_unresolved_verified_close_costs_block_later_verified_entries(self):
        self.state["trades"]["unresolved-prior-close"] = {
            "status": "CLOSED",
            "cost_mode": "VERIFIED_REGISTRY",
            "gross_pnl_usd": -5.0,
            "costs_usd": None,
            "net_pnl_usd": None,
        }
        item = signal("blocked-after-unresolved-close")
        item["asset"] = "AAPL"

        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )

        trade = self.state["trades"]["blocked-after-unresolved-close"]
        self.assertEqual(trade["status"], "REJECTED_COSTS_UNVERIFIED")
        self.assertEqual(
            trade["costs_blockers"],
            ["unresolved_prior_verified_close_costs"],
        )
        self.assertNotIn("entry_fill_price", trade)
        self.assertEqual(self.state["open_risk_usd"], 0.0)

    def test_verified_cost_entry_reserves_cash_for_round_trip_costs(self):
        item = signal("verified-cost-cash")
        item["asset"] = "AAPL"
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        trade = self.state["trades"]["verified-cost-cash"]
        self.assertEqual(trade["status"], "OPEN")
        self.assertEqual(trade["cost_mode"], "VERIFIED_REGISTRY")
        self.assertGreater(trade["cash_reserved_usd"], trade["notional_usd"])
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertAlmostEqual(snapshot["cash_reserved_usd"], trade["cash_reserved_usd"])
        self.assertAlmostEqual(
            snapshot["estimated_cost_reserve_usd"],
            trade["estimated_stop_costs_usd"],
        )
        self.assertAlmostEqual(
            snapshot["available_capital_usd"],
            1000.0 - trade["cash_reserved_usd"],
        )

    def test_verified_round_trip_cost_reserve_cannot_bypass_cash_cap(self):
        item = signal("verified-cost-cash-cap")
        item["asset"] = "AAPL"
        item["stop"] = 99.9
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 100, 101, 99.95, 100),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        trade = self.state["trades"]["verified-cost-cash-cap"]
        self.assertEqual(trade["status"], "REJECTED_NO_LEVERAGE_CASH")
        self.assertGreater(trade["cash_reservation_required_usd"], 1000.0)
        self.assertGreater(
            trade["notional_usd"] + trade["estimated_stop_costs_usd"],
            1000.0,
        )
        self.assertEqual(trade["available_cash_before_entry_usd"], 1000.0)
        self.assertEqual(self.state["open_risk_usd"], 0.0)

    def test_legacy_verified_open_trade_backfills_cost_cash_reserve(self):
        self.state["trades"]["legacy-verified"] = {
            "status": "OPEN",
            "asset": "AAPL",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cost_mode": "VERIFIED_REGISTRY",
            "estimated_stop_costs_usd": 2.0,
        }
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertAlmostEqual(snapshot["cash_reserved_usd"], 102.0)
        self.assertAlmostEqual(snapshot["estimated_cost_reserve_usd"], 2.0)
        self.assertAlmostEqual(snapshot["available_capital_usd"], 898.0)

    def test_legacy_verified_open_trade_without_cost_reserve_fails_closed(self):
        self.state["trades"]["legacy-verified"] = {
            "status": "OPEN",
            "asset": "AAPL",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cost_mode": "VERIFIED_REGISTRY",
        }
        with self.assertRaisesRegex(ValueError, "missing its estimated cost reserve"):
            paper_portfolio_snapshot(self.state)



    def test_summary_rejects_verified_net_r_multiple_mismatch(self):
        item = signal("verified-cost-r-mismatch")
        item["asset"] = "AAPL"
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:30:00+00:00", 95, 96, 94, 95),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        self.state["trades"]["verified-cost-r-mismatch"]["result_r_net"] += 0.5

        with self.assertRaisesRegex(ValueError, "result_r_net does not reconcile"):
            paper_summary(self.state)

    def test_summary_rejects_realized_net_counter_mismatch(self):
        item = signal("verified-cost-summary-mismatch")
        item["asset"] = "AAPL"
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:30:00+00:00", 95, 96, 94, 95),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        self.state["realized_net_pnl_usd"] += 0.5

        with self.assertRaisesRegex(ValueError, "realized_net_pnl_usd"):
            paper_summary(self.state)

    def test_verified_cost_stop_close_books_net_pnl_once(self):
        item = signal("verified-cost-stop")
        item["asset"] = "AAPL"
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        trade = self.state["trades"]["verified-cost-stop"]
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:30:00+00:00", 95, 96, 94, 95),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        self.assertEqual(trade["status"], "CLOSED")
        self.assertAlmostEqual(trade["gross_pnl_usd"], -trade["gross_stop_risk_usd"])
        self.assertAlmostEqual(
            trade["gross_stop_risk_usd"] + trade["estimated_stop_costs_usd"],
            10.0,
        )
        self.assertEqual(trade["risk_reserved_usd"], 0.0)
        self.assertAlmostEqual(
            trade["net_pnl_usd"],
            trade["gross_pnl_usd"] - trade["costs_usd"],
        )
        self.assertAlmostEqual(
            self.state["equity_usd"],
            1000.0 + trade["net_pnl_usd"],
        )
        self.assertEqual(self.state["costs_status"], "VERIFIED_NET_COSTS_INCLUDED")
        summary = paper_summary(self.state)
        self.assertTrue(summary["costs_included"])
        self.assertIsNotNone(summary["max_drawdown_pct_net"])
        self.assertGreater(
            summary["max_drawdown_pct_net"],
            summary["max_drawdown_pct_gross"],
        )
        self.assertAlmostEqual(
            summary["max_drawdown_pct_equity"],
            summary["max_drawdown_pct_net"],
        )
        self.assertFalse(summary["net_performance_validated"])



    def test_verified_cost_close_converts_quote_pnl_to_usd(self):
        item = signal("verified-cost-fx-stop")
        item["asset"] = "AAPL"
        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:15:00+00:00", 99, 101, 98, 100),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )
        trade = self.state["trades"]["verified-cost-fx-stop"]
        self.assertEqual(trade["status"], "OPEN")
        # Simulate a verified quote currency worth 0.90 USD per quote unit.
        trade["risk_conversion_rate_to_usd"] = 0.9
        trade["gross_stop_risk_usd"] = (
            (trade["entry_fill_price"] - trade["stop"])
            * trade["quantity"]
            * 0.9
        )
        trade["risk_reserved_usd"] = (
            trade["gross_stop_risk_usd"] + trade["estimated_stop_costs_usd"]
        )

        process_signal_bar(
            self.state, item,
            bar("2026-11-22T10:30:00+00:00", 95, 96, 94, 95),
            risk_fraction=0.01,
            require_verified_costs=True,
            economic_registry=self.registry,
        )

        self.assertEqual(trade["status"], "CLOSED")
        self.assertAlmostEqual(
            trade["gross_pnl_usd"],
            -trade["gross_stop_risk_usd"],
        )
        self.assertAlmostEqual(
            trade["net_pnl_usd"],
            trade["gross_pnl_usd"] - trade["costs_usd"],
        )
        self.assertAlmostEqual(
            self.state["equity_usd"],
            1000.0 + trade["net_pnl_usd"],
        )
        summary = paper_summary(self.state)
        self.assertAlmostEqual(summary["realized_gross_pnl_usd"], trade["gross_pnl_usd"])



    def test_summary_rejects_gross_pnl_that_does_not_match_recorded_fills(self):
        item = signal("gross-fill-mismatch")
        entry_bar = bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100)
        process_signal_bar(self.state, item, entry_bar)
        exit_bar = bar("2026-11-22T10:30:00+00:00", 110, 111, 100, 110)
        process_signal_bar(self.state, item, exit_bar)

        trade = self.state["trades"]["gross-fill-mismatch"]
        self.assertEqual(trade["status"], "CLOSED")
        trade["gross_pnl_usd"] += 1.0
        trade["result_r"] = trade["gross_pnl_usd"] / trade["risk_budget_usd"]
        self.state["realized_gross_pnl_usd"] += 1.0
        self.state["equity_usd"] += 1.0

        with self.assertRaisesRegex(
            ValueError,
            "gross PnL does not reconcile to entry and exit fills",
        ):
            paper_summary(self.state)



    def test_verified_cash_reserve_cannot_understate_notional_plus_costs(self):
        self.state["trades"]["understated-cash"] = {
            "status": "OPEN",
            "asset": "AAPL",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cost_mode": "VERIFIED_REGISTRY",
            "estimated_stop_costs_usd": 2.0,
            "cash_reserved_usd": 100.0,
        }
        with self.assertRaisesRegex(
            ValueError,
            "cash reserve is below notional plus estimated costs",
        ):
            paper_portfolio_snapshot(self.state)

    def test_verified_cash_reserve_accepts_a_buffer_above_required_costs(self):
        self.state["trades"]["cash-buffer"] = {
            "status": "OPEN",
            "asset": "AAPL",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cost_mode": "VERIFIED_REGISTRY",
            "estimated_stop_costs_usd": 2.0,
            "cash_reserved_usd": 103.0,
        }
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertAlmostEqual(snapshot["cash_reserved_usd"], 103.0)
        self.assertAlmostEqual(snapshot["available_capital_usd"], 897.0)

    def test_verified_cash_reserve_accepts_explicit_zero_costs(self):
        self.state["trades"]["zero-cost"] = {
            "status": "OPEN",
            "asset": "AAPL",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cost_mode": "VERIFIED_REGISTRY",
            "estimated_stop_costs_usd": 0.0,
            "cash_reserved_usd": 100.0,
        }
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertAlmostEqual(snapshot["cash_reserved_usd"], 100.0)
        self.assertAlmostEqual(snapshot["available_capital_usd"], 900.0)

    def test_non_verified_trade_cannot_carry_verified_cost_estimate(self):
        self.state["trades"]["mismatched-cost-mode"] = {
            "status": "OPEN",
            "asset": "AAPL",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cost_mode": "GROSS_DIAGNOSTIC",
            "estimated_stop_costs_usd": 2.0,
            "cash_reserved_usd": 100.0,
        }
        with self.assertRaisesRegex(
            ValueError,
            "estimated stop costs require VERIFIED_REGISTRY cost mode",
        ):
            paper_portfolio_snapshot(self.state)

    def test_verified_cash_notional_reconciles_using_quote_to_usd_fx(self):
        self.state["trades"]["fx-cash"] = {
            "status": "OPEN",
            "asset": "AAPL",
            "risk_reserved_usd": 5.0,
            "entry_fill_price": 100.0,
            "quantity": 2.0,
            "risk_conversion_rate_to_usd": 0.9,
            "notional_usd": 180.0,
            "cost_mode": "VERIFIED_REGISTRY",
            "estimated_stop_costs_usd": 2.0,
            "cash_reserved_usd": 182.0,
        }
        snapshot = paper_portfolio_snapshot(self.state)
        self.assertAlmostEqual(snapshot["cash_reserved_usd"], 182.0)
        self.assertAlmostEqual(snapshot["available_capital_usd"], 818.0)

    def test_verified_cash_notional_requires_fx_evidence(self):
        self.state["trades"]["fx-cash-missing"] = {
            "status": "OPEN",
            "asset": "AAPL",
            "risk_reserved_usd": 5.0,
            "entry_fill_price": 100.0,
            "quantity": 2.0,
            "notional_usd": 180.0,
            "cost_mode": "VERIFIED_REGISTRY",
            "estimated_stop_costs_usd": 2.0,
            "cash_reserved_usd": 182.0,
        }
        with self.assertRaisesRegex(ValueError, "risk_conversion_rate_to_usd"):
            paper_portfolio_snapshot(self.state)



    def test_same_bar_exit_cannot_release_cash_for_another_same_bar_entry(self):
        existing = signal("existing-open")
        existing["stop"] = 99.0
        existing["target"] = 102.0
        process_signal_bar(
            self.state,
            existing,
            bar("2026-11-22T10:15:00+00:00", 100, 100.5, 99.5, 100),
            risk_fraction=0.01,
        )
        self.assertEqual(self.state["trades"]["existing-open"]["status"], "OPEN")
        self.assertAlmostEqual(self.state["trades"]["existing-open"]["cash_reserved_usd"], 1000.0)

        same_bar = bar("2026-11-22T10:30:00+00:00", 100, 102.5, 99.5, 102)
        context = new_bar_admission_context(
            self.state, same_bar["timestamp"]
        )
        process_signal_bar(
            self.state,
            existing,
            same_bar,
            risk_fraction=0.01,
            admission_context=context,
        )
        self.assertEqual(self.state["trades"]["existing-open"]["status"], "CLOSED")

        newcomer = signal("same-candle-new-entry")
        newcomer["stop"] = 99.0
        newcomer["target"] = 102.0
        process_signal_bar(
            self.state,
            newcomer,
            same_bar,
            risk_fraction=0.01,
            admission_context=context,
        )
        self.assertEqual(
            self.state["trades"]["same-candle-new-entry"]["status"],
            "REJECTED_NO_LEVERAGE_CASH",
        )
        self.assertEqual(context["new_entry_cash_reserved_usd"], 0.0)



    def test_bar_admission_context_rejects_a_different_bar_timestamp(self):
        context = new_bar_admission_context(
            self.state, "2026-11-22T10:30:00+00:00"
        )
        with self.assertRaisesRegex(ValueError, "timestamp does not match"):
            process_signal_bar(
                self.state,
                signal("wrong-context-bar"),
                bar("2026-11-22T10:15:00+00:00", 99.5, 101, 99.5, 100),
                admission_context=context,
            )

    def test_bar_admission_context_keeps_legacy_open_risk_blocking_entries(self):
        self.state["trades"]["legacy-open"] = {
            "status": "OPEN",
            "risk_reserved_usd": 5.0,
            "notional_usd": 100.0,
            "cash_reserved_usd": 100.0,
        }
        timestamp = "2026-11-22T10:15:00+00:00"
        context = new_bar_admission_context(self.state, timestamp)
        with self.assertRaisesRegex(ValueError, "unreconciled legacy open risk"):
            process_signal_bar(
                self.state,
                signal("new-entry-with-legacy-open"),
                bar(timestamp, 99.5, 101, 99.5, 100),
                admission_context=context,
            )



    def test_bar_admission_context_cannot_understate_existing_open_cash(self):
        existing = signal("existing-cash")
        existing["stop"] = 99.0
        process_signal_bar(
            self.state,
            existing,
            bar("2026-11-22T10:15:00+00:00", 100, 100.5, 99.5, 100),
            risk_fraction=0.01,
        )
        context = new_bar_admission_context(
            self.state, "2026-11-22T10:30:00+00:00"
        )
        context["initial_cash_reserved_usd"] = 0.0

        with self.assertRaisesRegex(
            ValueError, "understates current paper cash reserves"
        ):
            process_signal_bar(
                self.state,
                signal("forged-context-entry"),
                bar("2026-11-22T10:30:00+00:00", 100, 101, 99.5, 100),
                admission_context=context,
            )


if __name__ == "__main__":
    unittest.main()
