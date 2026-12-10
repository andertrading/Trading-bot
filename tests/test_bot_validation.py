
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd

import Bot
from paper_forward import new_paper_state, process_signal_bar


class TestBotValidation(unittest.TestCase):

    def setUp(self):
        self.candidate = {
            "action": "BUY CANDIDATE",
            "asset": "AAPL",
            "timeframe": "1d",
            "score": 85,
            "status": "PENDING_VALIDATION",
        }

    def test_candidate_is_blocked_with_unknown_portfolio(self):
        result = Bot.apply_validation_gate(
            self.candidate,
            {"status": "UNKNOWN"},
        )

        self.assertEqual(
            result["status"],
            "BLOCKED_VALIDATION",
        )
        self.assertEqual(
            result["validation_status"],
            "BLOCKED",
        )
        self.assertFalse(result["validated"])
        self.assertFalse(result["tradable"])
        self.assertTrue(result["validation_reasons"])

    def test_active_asset_universe_is_usd_only(self):
        self.assertTrue(Bot.ASSETS)
        self.assertEqual(
            {str(config.get("currency", "")).upper() for config in Bot.ASSETS.values()},
            {"USD"},
        )

    def test_strategy_validation_label_comes_only_from_global_gate(self):
        candidate = {**self.candidate, "strategy_validated": True}
        with patch.object(Bot, "STRATEGY_VALIDATED", False):
            unvalidated = Bot.apply_validation_gate(
                candidate, {"status": "UNKNOWN"}
            )
        self.assertFalse(unvalidated["strategy_validated"])

        candidate["strategy_validated"] = False
        with patch.object(Bot, "STRATEGY_VALIDATED", True):
            validated = Bot.apply_validation_gate(
                candidate, {"status": "UNKNOWN"}
            )
        self.assertTrue(validated["strategy_validated"])

    def test_candidate_is_blocked_with_invalid_portfolio(self):
        result = Bot.apply_validation_gate(
            self.candidate,
            None,
        )

        self.assertEqual(
            result["validation_status"],
            "BLOCKED",
        )
        self.assertIn(
            "Estado de cartera no disponible",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_candidate_never_approved_without_full_validation(self):
        with patch.object(Bot, "ALLOW_POSITION_SIZING", True), \
             patch.object(Bot, "CLOSE_FEES_CONFIRMED", True), \
             patch.object(Bot, "SPREADS_CONFIRMED", True), \
             patch.object(Bot, "FX_CONVERSION_CONFIRMED", True):

            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )

        self.assertEqual(
            result["validation_status"],
            "BLOCKED",
        )
        self.assertIn(
            "Validación integral y cálculo de posición pendientes",
            result["validation_reasons"],
        )
        self.assertIn(
            "No existe un resultado completo de cálculo de tamaño para esta candidata",
            result["validation_reasons"],
        )
        self.assertFalse(result["validated"])
        self.assertFalse(result["tradable"])

    def test_risk_manager_error_blocks_candidate(self):
        with patch.object(
            Bot,
            "risk_pct_for_score",
            side_effect=RuntimeError("Risk error"),
        ):
            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )

        self.assertEqual(
            result["validation_status"],
            "BLOCKED",
        )
        self.assertIn(
            "Nivel de riesgo provisional no válido",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_excessive_risk_blocks_candidate(self):
        with patch.object(
            Bot,
            "risk_pct_for_score",
            return_value=0.02,
        ):
            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )

        self.assertIn(
            "Nivel de riesgo provisional no válido",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_zero_risk_blocks_candidate(self):
        with patch.object(
            Bot,
            "risk_pct_for_score",
            return_value=0,
        ):
            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )

        self.assertIn(
            "Nivel de riesgo provisional no válido",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_non_finite_risk_blocks_candidate(self):
        for value in (
            float("nan"),
            float("inf"),
            float("-inf"),
        ):
            with self.subTest(value=value):
                with patch.object(
                    Bot,
                    "risk_pct_for_score",
                    return_value=value,
                ):
                    result = Bot.apply_validation_gate(
                        self.candidate,
                        {"status": "OK"},
                    )

                self.assertIn(
                    "Nivel de riesgo provisional no válido",
                    result["validation_reasons"],
                )
                self.assertFalse(result["tradable"])

    def test_non_usd_account_currency_blocks_candidate(self):
        with patch.object(
            Bot,
            "ACCOUNT_CURRENCY",
            "EUR",
        ):
            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )

        self.assertIn(
            "La divisa de la cuenta no está configurada en USD",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_position_sizing_disabled_blocks_candidate(self):
        with patch.object(
            Bot,
            "ALLOW_POSITION_SIZING",
            False,
        ):
            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )

        self.assertIn(
            "Cálculo de tamaño de posición desactivado",
            result["validation_reasons"],
        )

    def test_unconfirmed_costs_block_candidate(self):
        with patch.object(
            Bot,
            "CLOSE_FEES_CONFIRMED",
            False,
        ), patch.object(
            Bot,
            "SPREADS_CONFIRMED",
            False,
        ):
            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )

        self.assertIn(
            "Comisiones de cierre pendientes de confirmar",
            result["validation_reasons"],
        )
        self.assertIn(
            "Spreads pendientes de confirmar",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_unverified_etoro_execution_price_basis_blocks_candidate(self):
        with patch.object(
            Bot, "ETORO_EXECUTION_PRICE_BASIS_CONFIRMED", False
        ):
            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )
        self.assertIn(
            "Correspondencia entre OHLC históricos y precios bid/ask ejecutables de eToro no verificada",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_unconfirmed_etoro_execution_and_fee_details_block_candidate(self):
        with patch.object(
            Bot, "ETORO_EXECUTION_TYPES_CONFIRMED", False
        ), patch.object(
            Bot, "ETORO_FEE_SCHEDULE_CONFIRMED", False
        ), patch.object(
            Bot, "ETORO_ACCOUNT_CURRENCY_CONFIRMED", False
        ):
            result = Bot.apply_validation_gate(
                self.candidate,
                {"status": "OK"},
            )
        self.assertIn(
            "Tipo de ejecución REAL/CFD pendiente de verificar en cada instrumento de eToro",
            result["validation_reasons"],
        )
        self.assertIn(
            "Nivel Club y comisiones personales de eToro pendientes de confirmar",
            result["validation_reasons"],
        )
        self.assertIn(
            "Divisa real de la cuenta eToro pendiente de confirmar",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_unconfirmed_fx_does_not_block_same_currency_asset(self):
        with patch.object(Bot, "FX_CONVERSION_CONFIRMED", False):
            blockers = Bot.get_validation_blockers(
                {"status": "OK"},
                asset="AAPL",
            )

        self.assertNotIn(
            "Conversión de divisa pendiente de confirmar",
            blockers,
        )

    def test_unconfirmed_fx_blocks_different_currency_asset(self):
        eur_config = dict(Bot.ASSETS["AAPL"])
        eur_config["currency"] = "EUR"
        with patch.object(Bot, "FX_CONVERSION_CONFIRMED", False):
            with patch.dict(Bot.ASSETS, {"AAPL": eur_config}):
                blockers = Bot.get_validation_blockers(
                    {"status": "OK"},
                    asset="AAPL",
                )

        self.assertIn(
            "Conversión de divisa pendiente de confirmar",
            blockers,
        )

    def test_no_trade_remains_non_tradable(self):
        result = Bot.apply_validation_gate(
            {
                "action": "NO TRADE",
                "asset": "AAPL",
                "timeframe": "1d",
            },
            {"status": "OK"},
        )

        self.assertEqual(
            result["action"],
            "NO TRADE",
        )
        self.assertFalse(result["tradable"])
        self.assertFalse(result["validated"])

    def test_portfolio_error_does_not_abort_scan(self):
        with patch.object(
            Bot,
            "get_portfolio_status",
            side_effect=RuntimeError("Portfolio error"),
        ), patch.object(
            Bot,
            "ASSETS",
            {},
        ):
            result = Bot.run_scan()

        self.assertEqual(
            result["portfolio_status"]["status"],
            "UNKNOWN",
        )
        self.assertEqual(
            result["analyses_completed"],
            0,
        )
        self.assertFalse(result["automatic_execution"])
        self.assertFalse(result["real_trading_authorized"])



    def test_scan_can_select_only_one_supported_timeframe(self):
        with patch.object(Bot, "ASSETS", {
            "AAPL": {"enabled": True},
        }), patch.object(
            Bot, "get_portfolio_status", return_value={"status": "UNKNOWN"}
        ), patch.object(
            Bot, "is_intraday_market_open", return_value=False
        ):
            result = Bot.run_scan(timeframes=["15m"])

        self.assertEqual(result["timeframes"], ["15m"])
        self.assertEqual(result["analyses_completed"], 1)
        self.assertTrue(result["results"][0]["market_closed"])
        self.assertFalse(result["results"][0]["data_valid"])

    def test_scan_rejects_unsupported_timeframe(self):
        with self.assertRaises(ValueError):
            Bot.run_scan(timeframes=["5m"])

    def test_daily_only_scan_does_not_call_intraday_market_check(self):
        with patch.object(Bot, "ASSETS", {
            "AAPL": {"enabled": True},
        }), patch.object(
            Bot, "get_portfolio_status", return_value={"status": "UNKNOWN"}
        ), patch.object(
            Bot, "analyze_asset", return_value={
                "action": "NO TRADE",
                "asset": "AAPL",
                "timeframe": "1d",
                "data_valid": True,
            }
        ) as analyze, patch.object(
            Bot, "is_intraday_market_open"
        ) as market_open:
            result = Bot.run_scan(timeframes=["1d"])

        analyze.assert_called_once_with("AAPL", "1d")
        market_open.assert_not_called()
        self.assertEqual(result["timeframes"], ["1d"])

    def test_cost_readiness_reports_missing_execution_inputs(self):
        candidate = {
            "asset": "AAPL",
            "entry": 100.0,
            "target": 110.0,
        }
        with patch.object(
            Bot,
            "estimate_verified_registry_trade_costs",
            return_value={
                "valid": True,
                "complete": False,
                "unpriced_costs": [
                    "execution_type_evidence_missing",
                    "observed_bid_ask_spread_evidence_missing",
                ],
            },
        ) as estimate:
            lines = Bot._format_cost_readiness(candidate)

        estimate.assert_called_once_with("AAPL", 100.0, 110.0, 1.0)
        report = "\n".join(lines)
        self.assertIn("INCOMPLETO", report)
        self.assertIn("Tipo de ejecución REAL/CFD pendiente", report)
        self.assertIn("Spread bid/ask observado y fechado no disponible", report)
        self.assertIn("rentabilidad neta no calculable", report)

    def test_cost_readiness_does_not_estimate_without_valid_levels(self):
        candidate = {
            "asset": "AAPL",
            "entry": 0,
            "target": 110.0,
        }
        with patch.object(Bot, "estimate_verified_registry_trade_costs") as estimate:
            lines = Bot._format_cost_readiness(candidate)

        estimate.assert_not_called()
        self.assertIn("INCOMPLETO", "\n".join(lines))
        self.assertIn("niveles de entrada u objetivo válidos", "\n".join(lines))

    def test_cost_readiness_never_claims_net_return_from_unit_estimate(self):
        candidate = {
            "asset": "AAPL",
            "entry": 100.0,
            "target": 110.0,
        }
        with patch.object(
            Bot,
            "estimate_verified_registry_trade_costs",
            return_value={
                "valid": True,
                "complete": True,
                "registry_status": "ELIGIBLE",
                "unpriced_costs": [],
            },
        ):
            lines = Bot._format_cost_readiness(candidate)

        report = "\n".join(lines)
        self.assertIn("unidad de referencia", report)
        self.assertIn("No se calcula beneficio neto", report)



    def test_caller_supplied_sizing_is_ignored_without_verified_unit_costs(self):
        fake_sizing = {
            "status": "SIMULACION_NO_VALIDADA",
            "validated": False,
            "risk_amount_usd": 5.0,
            "position_risk_usd": 4.0,
            "fixed_costs_usd": 1.0,
            "position_size": 1.0,
            "entry_price_quote": 100.0,
            "quote_to_usd": 1.0,
            "position_notional_usd": 100.0,
            "minimum_order_notional_usd": 1.0,
            "fractional_allowed": True,
            "cash_required_usd": 101.0,
            "costs_per_unit_quote": 0.0,
            "available_capital_usd": 1000.0,
            "total_reserved_risk_usd": 5.0,
        }
        portfolio = {
            "status": "OK",
            "capital_usd": 1000.0,
            "available_capital_usd": 1000.0,
            "current_portfolio_risk_usd": 0.0,
            "open_positions": [],
            "positions_confirmed": True,
        }
        candidate = {
            **self.candidate,
            "sizing_result": fake_sizing,
            "entry_reference": 100.0,
            "stop": 96.0,
            "target": 110.0,
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 1.0,
        }

        with (
            patch.object(Bot, "ALLOW_POSITION_SIZING", True),
            patch.object(Bot, "CLOSE_FEES_CONFIRMED", True),
            patch.object(Bot, "SPREADS_CONFIRMED", True),
            patch.object(Bot, "FX_CONVERSION_CONFIRMED", True),
            patch.object(Bot, "ETORO_EXECUTION_TYPES_CONFIRMED", True),
            patch.object(Bot, "ETORO_FEE_SCHEDULE_CONFIRMED", True),
            patch.object(Bot, "ETORO_ACCOUNT_CURRENCY_CONFIRMED", True),
            patch.object(Bot, "ETORO_EXECUTION_PRICE_BASIS_CONFIRMED", True),
            patch.object(Bot, "STRATEGY_VALIDATED", True),
            patch.object(Bot, "classify_asset_economic", return_value={"status": "ELIGIBLE", "blockers": []}),
            patch.object(Bot, "estimate_verified_registry_unit_costs", return_value={
                "valid": True,
                "complete": False,
                "unpriced_costs": ["historical_spread_model_not_validated"],
            }),
            patch.object(Bot, "calculate_position_size") as calculate,
        ):
            result = Bot.apply_validation_gate(candidate, portfolio)

        self.assertEqual(result["validation_status"], "BLOCKED")
        self.assertFalse(result["tradable"])
        self.assertNotIn("sizing_result", result)
        self.assertIn(
            "Bloqueo de coste unitario: historical_spread_model_not_validated",
            result["validation_reasons"],
        )
        calculate.assert_not_called()

    def test_unverified_twelvedata_daily_split_adjustment_blocks_candidate(self):
        candidate = {
            **self.candidate,
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 1.0,
            "data_provider": "twelvedata",
            "price_adjustment_verified": False,
            "price_adjustment_verification_status": (
                "REQUESTED_NOT_INDEPENDENTLY_VERIFIED"
            ),
        }
        result = Bot.apply_validation_gate(candidate, {"status": "UNKNOWN"})
        self.assertIn(
            "Ajuste diario por splits de Twelve Data solicitado, pero no verificado independientemente",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_daily_crypto_scan_reaches_data_provider_without_stock_split_audit(self):
        now = pd.Timestamp.now(tz="UTC")
        frame = pd.DataFrame(
            {
                "Open": [100.0],
                "High": [101.0],
                "Low": [99.0],
                "Close": [100.5],
                "Volume": [1000.0],
            },
            index=pd.DatetimeIndex([now]),
        )
        frame.attrs.update({
            "data_provider": "twelvedata",
            "price_adjustment_policy": "raw_unadjusted_crypto_spot",
            "price_adjustment_verified": True,
            "price_adjustment_verification_status": "NOT_APPLICABLE_CRYPTO_SPOT",
        })
        with (
            patch.object(Bot, "download_data", return_value=frame) as download,
            patch.object(Bot, "is_data_fresh", return_value=True),
            patch.object(Bot, "evaluate_signal", return_value={"action": "NO TRADE"}),
            patch.object(Bot, "is_twelvedata_daily_adjustment_verified") as stock_split_check,
        ):
            result = Bot.analyze_asset("BTC", "1d")
        download.assert_called_once_with("BTC", "1d")
        stock_split_check.assert_not_called()
        self.assertEqual(result["data_provider"], "twelvedata")
        self.assertTrue(result["price_adjustment_verified"])
        self.assertEqual(
            result["price_adjustment_verification_status"],
            "NOT_APPLICABLE_CRYPTO_SPOT",
        )

    def test_daily_stock_scan_stays_blocked_before_provider_without_split_evidence(self):
        with (
            patch.object(Bot, "is_twelvedata_daily_adjustment_verified", return_value=False),
            patch.object(Bot, "download_data") as download,
        ):
            result = Bot.analyze_asset("AAPL", "1d")
        download.assert_not_called()
        self.assertEqual(result["action"], "NO TRADE")
        self.assertIn("Escaneo diario omitido", result["reason"])

    def test_twelvedata_daily_crypto_spot_accepts_not_applicable_adjustment_status(self):
        candidate = {
            **self.candidate,
            "asset": "BTC",
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 1.0,
            "data_provider": "twelvedata",
            "price_adjustment_verified": True,
            "price_adjustment_verification_status": "NOT_APPLICABLE_CRYPTO_SPOT",
        }
        with patch.object(Bot, "is_twelvedata_daily_adjustment_verified") as stock_split_check:
            result = Bot.apply_validation_gate(candidate, {"status": "UNKNOWN"})
        self.assertNotIn(
            "Ajuste diario por splits de Twelve Data solicitado, pero no verificado independientemente",
            result["validation_reasons"],
        )
        stock_split_check.assert_not_called()

    def test_stock_cannot_bypass_split_audit_with_crypto_not_applicable_status(self):
        candidate = {
            **self.candidate,
            "asset": "AAPL",
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 1.0,
            "data_provider": "twelvedata",
            "price_adjustment_verified": True,
            "price_adjustment_verification_status": "NOT_APPLICABLE_CRYPTO_SPOT",
        }
        result = Bot.apply_validation_gate(candidate, {"status": "UNKNOWN"})
        self.assertIn(
            "Ajuste diario por splits de Twelve Data solicitado, pero no verificado independientemente",
            result["validation_reasons"],
        )

    def test_twelvedata_daily_crypto_spot_requires_explicit_not_applicable_status(self):
        candidate = {
            **self.candidate,
            "asset": "BTC",
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 1.0,
            "data_provider": "twelvedata",
            "price_adjustment_verified": False,
            "price_adjustment_verification_status": "REQUESTED_NOT_INDEPENDENTLY_VERIFIED",
        }
        result = Bot.apply_validation_gate(candidate, {"status": "UNKNOWN"})
        self.assertIn(
            "La serie cripto diaria no acredita el estado NOT_APPLICABLE_CRYPTO_SPOT",
            result["validation_reasons"],
        )

    @patch("Bot.is_twelvedata_daily_adjustment_verified", return_value=False)
    def test_twelvedata_daily_claim_without_config_evidence_is_blocked(self, mock_verified):
        candidate = {
            **self.candidate,
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 1.0,
            "data_provider": "twelvedata",
            "price_adjustment_verified": True,
            "price_adjustment_verification_status": "INDEPENDENTLY_VERIFIED",
            "price_adjustment_verification_source": None,
            "price_adjustment_verified_at": None,
        }
        result = Bot.apply_validation_gate(candidate, {"status": "UNKNOWN"})
        self.assertIn(
            "Ajuste diario por splits de Twelve Data solicitado, pero no verificado independientemente",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_twelvedata_daily_cannot_pass_with_legacy_true_flag_only(self):
        candidate = {
            **self.candidate,
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 1.0,
            "data_provider": "twelvedata",
            "price_adjustment_verified": True,
            "price_adjustment_verification_status": (
                "REQUESTED_NOT_INDEPENDENTLY_VERIFIED"
            ),
        }
        result = Bot.apply_validation_gate(candidate, {"status": "UNKNOWN"})
        self.assertIn(
            "Ajuste diario por splits de Twelve Data solicitado, pero no verificado independientemente",
            result["validation_reasons"],
        )
        self.assertFalse(result["tradable"])

    def test_global_flags_cannot_bypass_unverified_instrument_registry(self):
        sizing_result = {
            "status": "SIMULACION_NO_VALIDADA",
            "validated": False,
            "risk_amount_usd": 5.0,
            "position_risk_usd": 4.0,
            "fixed_costs_usd": 1.0,
            "position_size": 1.0,
            "entry_price_quote": 100.0,
            "quote_to_usd": 1.0,
            "position_notional_usd": 100.0,
            "minimum_order_notional_usd": 1.0,
            "fractional_allowed": True,
            "cash_required_usd": 101.0,
            "costs_per_unit_quote": 0.0,
            "available_capital_usd": 1000.0,
            "total_reserved_risk_usd": 5.0,
        }
        portfolio = {
            "status": "OK",
            "open_positions": [],
            "positions_confirmed": True,
        }
        candidate = {**self.candidate, "sizing_result": sizing_result}
        with patch.object(Bot, "ALLOW_POSITION_SIZING", True), \
             patch.object(Bot, "CLOSE_FEES_CONFIRMED", True), \
             patch.object(Bot, "SPREADS_CONFIRMED", True), \
             patch.object(Bot, "FX_CONVERSION_CONFIRMED", True), \
             patch.object(Bot, "ETORO_EXECUTION_TYPES_CONFIRMED", True), \
             patch.object(Bot, "ETORO_FEE_SCHEDULE_CONFIRMED", True), \
             patch.object(Bot, "ETORO_ACCOUNT_CURRENCY_CONFIRMED", True), \
             patch.object(Bot, "ETORO_EXECUTION_PRICE_BASIS_CONFIRMED", True), \
             patch.object(Bot, "STRATEGY_VALIDATED", True), \
             patch.object(Bot, "classify_asset_economic", return_value={
                 "status": "COSTS_UNVERIFIED",
                 "blockers": ["round_trip_fee_evidence_missing"],
             }):
            result = Bot.apply_validation_gate(candidate, portfolio)
        self.assertEqual(result["validation_status"], "BLOCKED")
        self.assertFalse(result["tradable"])
        self.assertIn(
            "Elegibilidad económica del instrumento: COSTS_UNVERIFIED.",
            result["validation_reasons"],
        )
        self.assertTrue(any(
            "round_trip_fee_evidence_missing" in reason
            for reason in result["validation_reasons"]
        ))

    def test_global_flags_and_registry_cannot_bypass_missing_market_data_validation(self):
        sizing_result = {
            "status": "SIMULACION_NO_VALIDADA",
            "validated": False,
            "risk_amount_usd": 5.0,
            "position_risk_usd": 4.0,
            "fixed_costs_usd": 1.0,
            "position_size": 1.0,
            "entry_price_quote": 100.0,
            "quote_to_usd": 1.0,
            "position_notional_usd": 100.0,
            "minimum_order_notional_usd": 1.0,
            "fractional_allowed": True,
            "cash_required_usd": 101.0,
            "costs_per_unit_quote": 0.0,
            "available_capital_usd": 1000.0,
            "total_reserved_risk_usd": 5.0,
        }
        portfolio = {
            "status": "OK",
            "open_positions": [],
            "positions_confirmed": True,
        }
        candidate = {**self.candidate, "sizing_result": sizing_result}
        with patch.object(Bot, "ALLOW_POSITION_SIZING", True), \
             patch.object(Bot, "CLOSE_FEES_CONFIRMED", True), \
             patch.object(Bot, "SPREADS_CONFIRMED", True), \
             patch.object(Bot, "FX_CONVERSION_CONFIRMED", True), \
             patch.object(Bot, "ETORO_EXECUTION_TYPES_CONFIRMED", True), \
             patch.object(Bot, "ETORO_FEE_SCHEDULE_CONFIRMED", True), \
             patch.object(Bot, "ETORO_ACCOUNT_CURRENCY_CONFIRMED", True), \
             patch.object(Bot, "ETORO_EXECUTION_PRICE_BASIS_CONFIRMED", True), \
             patch.object(Bot, "STRATEGY_VALIDATED", True), \
             patch.object(Bot, "classify_asset_economic", return_value={
                 "status": "ELIGIBLE", "blockers": []
             }):
            result = Bot.apply_validation_gate(candidate, portfolio)
        self.assertEqual(result["validation_status"], "BLOCKED")
        self.assertFalse(result["tradable"])
        self.assertEqual(result["data_validation_status"], "INVALID")
        self.assertIn(
            "Datos de mercado no validados o timestamp de datos no verificable",
            result["validation_reasons"],
        )

    def test_unconfirmed_open_positions_block_sizing_before_calculation(self):
        candidate = {
            **self.candidate,
            "sizing_result": {"status": "SIMULACION_NO_VALIDADA", "validated": False},
        }
        portfolio = {
            "status": "OK",
            "open_positions": None,
            "positions_confirmed": False,
        }

        with (
            patch.object(Bot, "ALLOW_POSITION_SIZING", True),
            patch.object(Bot, "CLOSE_FEES_CONFIRMED", True),
            patch.object(Bot, "SPREADS_CONFIRMED", True),
            patch.object(Bot, "FX_CONVERSION_CONFIRMED", True),
            patch.object(Bot, "ETORO_EXECUTION_TYPES_CONFIRMED", True),
            patch.object(Bot, "ETORO_FEE_SCHEDULE_CONFIRMED", True),
            patch.object(Bot, "ETORO_ACCOUNT_CURRENCY_CONFIRMED", True),
            patch.object(Bot, "ETORO_EXECUTION_PRICE_BASIS_CONFIRMED", True),
            patch.object(Bot, "STRATEGY_VALIDATED", True),
            patch.object(Bot, "calculate_position_size") as calculate,
        ):
            result = Bot.apply_validation_gate(candidate, portfolio)

        self.assertEqual(result["validation_status"], "BLOCKED")
        self.assertFalse(result["tradable"])
        self.assertNotIn("sizing_result", result)
        self.assertIn(
            "Las posiciones abiertas de la cartera virtual no están confirmadas",
            result["validation_reasons"],
        )
        calculate.assert_not_called()


    def test_approved_candidate_is_included_in_telegram_report(self):
        candidate = {
            "action": "BUY CANDIDATE",
            "validation_status": "APPROVED",
            "asset": "AAPL",
            "timeframe": "1d",
            "score": 90,
            "entry": 100.0,
            "stop": 95.0,
            "target": 110.0,
            "provisional_risk_pct": 0.005,
            "generated_at": "2026-11-21T10:00:00+00:00",
            "expires_at": "2026-11-21T12:00:00+00:00",
            "strategy_validated": True,
            "data_timestamp": "2026-11-21T10:00:00+00:00",
            "data_age_minutes": 1,
            "data_provider": "test",
            "price_adjustment_policy": "none",
            "reasons": ["test reason"],
            "validation_reasons": [],
        }
        scan = {
            "timestamp": "2026-11-21T10:00:00+00:00",
            "analyses_completed": 1,
            "technical_candidates_found": 1,
            "candidates_blocked": 0,
            "validated_candidates": 1,
            "no_trade_count": 0,
            "portfolio_status": {"status": "OK"},
            "results": [candidate],
        }
        with patch.object(
            Bot,
            "estimate_verified_registry_trade_costs",
            return_value={
                "valid": True,
                "complete": False,
                "unpriced_costs": ["live_market_bid_ask_spread_missing"],
            },
        ), patch.object(Bot, "STRATEGY_VALIDATED", True):
            messages = Bot.build_telegram_messages(scan)

        self.assertEqual(len(messages), 2)
        self.assertIn("SEÑAL TÉCNICA", messages[1])
        self.assertIn("CONFIRMA COSTES", messages[1])
        self.assertIn("Probabilidad histórica: <b>NO VALIDADA</b>", messages[1])



    def test_scan_portfolio_status_uses_isolated_paper_ledger(self):
        paper_state = new_paper_state()
        status = Bot.build_scan_portfolio_status(paper_state)

        self.assertEqual(status["status"], "OK")
        self.assertEqual(status["portfolio_source"], "PAPER_FORWARD_ONLY")
        self.assertEqual(status["portfolio_basis"], "PAPER_GROSS_CONSERVATIVE_CAPITAL")
        self.assertTrue(status["positions_confirmed"])
        self.assertEqual(status["open_positions"], [])
        self.assertAlmostEqual(status["capital_usd"], 1000.0)
        self.assertAlmostEqual(status["available_capital_usd"], 1000.0)
        self.assertIn(
            "La cartera virtual prospectiva aún solo contiene resultados brutos; costes netos no confirmados",
            Bot.get_validation_blockers(status, asset="AAPL"),
        )

    def test_scan_portfolio_status_reserves_open_paper_position_cash_and_risk(self):
        paper_state = new_paper_state()
        signal = {
            "signal_id": "paper-open",
            "asset": "AAPL",
            "timeframe": "1d",
            "status": "PENDING",
            "direction": "LONG",
            "data_timestamp": "2026-11-22T10:00:00+00:00",
            "generated_at": "2026-11-22T10:00:00+00:00",
            "expires_at": "2026-11-23T10:00:00+00:00",
            "entry_reference": 100.0,
            "stop": 95.0,
            "target": 110.0,
        }
        bar = {
            "timestamp": "2026-11-22T10:15:00+00:00",
            "open": 99.0,
            "high": 101.0,
            "low": 98.0,
            "close": 100.0,
        }
        process_signal_bar(paper_state, signal, bar)

        status = Bot.build_scan_portfolio_status(paper_state)
        self.assertEqual(status["status"], "OK")
        self.assertEqual(len(status["open_positions"]), 1)
        self.assertAlmostEqual(status["current_portfolio_risk_usd"], 2.5)
        self.assertAlmostEqual(status["invested_notional_usd"], 50.0)
        self.assertAlmostEqual(status["available_capital_usd"], 950.0)

    def test_scan_portfolio_status_does_not_fall_back_to_real_or_unknown_positions(self):
        status = Bot.build_scan_portfolio_status()
        self.assertEqual(status["status"], "UNKNOWN")
        self.assertFalse(status["positions_confirmed"])
        self.assertEqual(status["open_positions"], None)

    def test_invalid_paper_ledger_blocks_scan_portfolio_status(self):
        invalid_state = new_paper_state()
        invalid_state["execution_mode"] = "REAL"
        status = Bot.build_scan_portfolio_status(invalid_state)

        self.assertEqual(status["status"], "BLOCKED")
        self.assertFalse(status["positions_confirmed"])
        self.assertEqual(status["portfolio_source"], "PAPER_FORWARD_ONLY")

    def test_verified_cost_sizing_pipeline_is_wired_to_paper_cash(self):
        candidate = {
            "action": "BUY CANDIDATE",
            "asset": "AAPL",
            "timeframe": "1d",
            "score": 85,
            "status": "PENDING_VALIDATION",
            "entry_reference": 100.0,
            "stop": 95.0,
            "target": 110.0,
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 0.0,
            "data_provider": "yahoo",
        }
        portfolio = {
            "status": "OK",
            "capital_usd": 1000.0,
            "available_capital_usd": 1000.0,
            "current_portfolio_risk_usd": 0.0,
            "open_positions": [],
            "positions_confirmed": True,
            "portfolio_source": "PAPER_FORWARD_ONLY",
            "costs_status": "COSTS_CONFIRMED",
        }
        unit_costs = {
            "valid": True,
            "complete": True,
            "costs_per_unit_quote": 0.2,
            "fixed_costs_quote": 1.0,
            "quote_to_usd": 1.0,
            "minimum_order_notional_usd": 1.0,
            "fractional_allowed": True,
            "unpriced_costs": [],
        }
        sizing = {
            "status": "SIMULACION_NO_VALIDADA",
            "validated": False,
            "risk_amount_usd": 7.5,
            "position_risk_usd": 6.5,
            "fixed_costs_usd": 1.0,
            "total_reserved_risk_usd": 7.5,
            "position_size": 1.25,
            "entry_price_quote": 100.0,
            "quote_to_usd": 1.0,
            "position_notional_usd": 125.0,
            "minimum_order_notional_usd": 1.0,
            "fractional_allowed": True,
            "cash_required_usd": 126.25,
            "costs_per_unit_quote": 0.2,
            "available_capital_usd": 1000.0,
            "capital_usd": 1000.0,
        }
        with (
            patch.object(Bot, "ALLOW_POSITION_SIZING", True),
            patch.object(Bot, "CLOSE_FEES_CONFIRMED", True),
            patch.object(Bot, "SPREADS_CONFIRMED", True),
            patch.object(Bot, "ETORO_EXECUTION_PRICE_BASIS_CONFIRMED", True),
            patch.object(Bot, "ETORO_EXECUTION_TYPES_CONFIRMED", True),
            patch.object(Bot, "ETORO_FEE_SCHEDULE_CONFIRMED", True),
            patch.object(Bot, "ETORO_ACCOUNT_CURRENCY_CONFIRMED", True),
            patch.object(Bot, "FX_CONVERSION_CONFIRMED", True),
            patch.object(Bot, "STRATEGY_VALIDATED", True),
            patch.object(Bot, "classify_asset_economic", return_value={
                "status": "ELIGIBLE", "blockers": [],
            }),
            patch.object(Bot, "estimate_verified_registry_unit_costs", return_value=unit_costs) as estimate,
            patch.object(Bot, "calculate_position_size", return_value=sizing) as calculate,
            patch.object(Bot, "estimate_verified_net_target_usd", side_effect=[10.0, -0.5]) as net_target,
        ):
            result = Bot.apply_validation_gate(candidate, portfolio)
            invalid_target = Bot.apply_validation_gate({**candidate, "target": None}, portfolio)
            unprofitable = Bot.apply_validation_gate(candidate, portfolio)

        self.assertEqual(unprofitable["validation_status"], "BLOCKED")
        self.assertIn("El resultado neto estimado al objetivo no es positivo",
                      unprofitable["validation_reasons"])
        self.assertEqual(net_target.call_count, 2)
        net_target.assert_called_with("AAPL", 100.0, 110.0, 1.25, 1.0)
        self.assertEqual(invalid_target["validation_status"], "BLOCKED")
        self.assertIn("El objetivo debe ser un precio válido y superior a la entrada",
                      invalid_target["validation_reasons"])
        self.assertEqual(result["validation_status"], "APPROVED")
        self.assertTrue(result["tradable"])
        self.assertEqual(result["sizing_result"], sizing)
        self.assertTrue(result["portfolio_admission"]["allowed"])
        self.assertEqual(estimate.call_count, 2)
        self.assertEqual(calculate.call_count, 2)
        estimate.assert_called_with("AAPL", 100.0, 95.0)
        calculate.assert_called_with(
            entry=100.0,
            stop=95.0,
            score=85,
            capital_usd=1000.0,
            available_capital_usd=1000.0,
            quote_to_usd=1.0,
            portfolio_risk_usd=0.0,
            costs_per_unit_quote=0.2,
            fixed_costs_quote=1.0,
            minimum_order_notional_usd=1.0,
            fractional_allowed=True,
        )

    def test_incomplete_verified_unit_costs_prevent_sizing(self):
        candidate = {
            "action": "BUY CANDIDATE",
            "asset": "AAPL",
            "timeframe": "1d",
            "score": 85,
            "entry_reference": 100.0,
            "stop": 95.0,
            "target": 110.0,
            "data_valid": True,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
            "data_age_minutes": 0.0,
            "data_provider": "yahoo",
        }
        portfolio = {
            "status": "OK",
            "capital_usd": 1000.0,
            "available_capital_usd": 1000.0,
            "current_portfolio_risk_usd": 0.0,
            "open_positions": [],
            "positions_confirmed": True,
        }
        with (
            patch.object(Bot, "ALLOW_POSITION_SIZING", True),
            patch.object(Bot, "CLOSE_FEES_CONFIRMED", True),
            patch.object(Bot, "SPREADS_CONFIRMED", True),
            patch.object(Bot, "ETORO_EXECUTION_PRICE_BASIS_CONFIRMED", True),
            patch.object(Bot, "ETORO_EXECUTION_TYPES_CONFIRMED", True),
            patch.object(Bot, "ETORO_FEE_SCHEDULE_CONFIRMED", True),
            patch.object(Bot, "ETORO_ACCOUNT_CURRENCY_CONFIRMED", True),
            patch.object(Bot, "STRATEGY_VALIDATED", True),
            patch.object(Bot, "classify_asset_economic", return_value={
                "status": "ELIGIBLE", "blockers": [],
            }),
            patch.object(Bot, "estimate_verified_registry_unit_costs", return_value={
                "valid": True,
                "complete": False,
                "unpriced_costs": ["historical_spread_model_not_validated"],
            }),
            patch.object(Bot, "calculate_position_size") as calculate,
        ):
            result = Bot.apply_validation_gate(candidate, portfolio)

        self.assertEqual(result["validation_status"], "BLOCKED")
        self.assertIn(
            "Bloqueo de coste unitario: historical_spread_model_not_validated",
            result["validation_reasons"],
        )
        calculate.assert_not_called()


class TestTwelveDataDailyRequestSuppression(unittest.TestCase):

    @patch("Bot.download_data")
    def test_unverified_daily_twelvedata_is_skipped_before_api_request(
        self,
        mock_download,
    ):
        with patch("Bot.is_twelvedata_daily_adjustment_verified", return_value=False):
            result = Bot.analyze_asset("TSLA", "1d")
        mock_download.assert_not_called()
        self.assertEqual(result["action"], "NO TRADE")
        self.assertIn("no se solicita histórico", result["reason"])

    @patch("Bot.download_data", return_value=None)
    def test_manual_m15_lab_still_requests_twelvedata(
        self,
        mock_download,
    ):
        result = Bot.analyze_asset("TSLA", "15m")
        mock_download.assert_called_once_with("TSLA", "15m")
        self.assertEqual(result["action"], "NO TRADE")



    def test_legacy_telegram_path_never_sends_blocked_candidates(self):
        scan = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "analyses_completed": 1,
            "technical_candidates_found": 1,
            "candidates_blocked": 1,
            "validated_candidates": 0,
            "no_trade_count": 0,
            "results": [{
                "action": "BUY CANDIDATE",
                "asset": "AAPL",
                "timeframe": "1d",
                "validation_status": "BLOCKED",
                "tradable": False,
                "validated": False,
                "economic_eligibility": {
                    "status": "COSTS_UNVERIFIED",
                    "blockers": ["round_trip_fee_evidence_missing"],
                },
            }],
        }
        with (
            patch.object(Bot, "TELEGRAM_ENABLED", True),
            patch.object(Bot, "SIGNAL_ALERTS_ENABLED", True),
            patch.object(Bot, "STRATEGY_VALIDATED", True),
            patch.object(Bot, "send_telegram_message") as send,
        ):
            result = Bot.send_telegram_notifications(scan)

        self.assertEqual(result, "held:no_eligible_candidates")
        send.assert_not_called()

    def test_legacy_telegram_path_requires_global_alert_and_strategy_gates(self):
        with (
            patch.object(Bot, "TELEGRAM_ENABLED", True),
            patch.object(Bot, "SIGNAL_ALERTS_ENABLED", False),
            patch.object(Bot, "STRATEGY_VALIDATED", True),
            patch.object(Bot, "send_telegram_message") as send,
        ):
            result = Bot.send_telegram_notifications({"results": []})

        self.assertEqual(result, "held:global_validation_gate")
        send.assert_not_called()



if __name__ == "__main__":
    unittest.main()
