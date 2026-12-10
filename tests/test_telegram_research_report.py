import unittest
from unittest.mock import patch

import Bot


class TestTelegramResearchReport(unittest.TestCase):
    def setUp(self):
        self.candidate = {
            "action": "BUY CANDIDATE",
            "asset": "NVDA",
            "timeframe": "15m",
            "validation_status": "BLOCKED",
            "score": 85,
            "entry_reference": 180.0,
            "stop": 178.2,
            "target": 183.6,
            "risk_reward": 2.0,
            "provisional_risk_pct": 0.0025,
            "data_timestamp": "2026-11-21T11:45:00+00:00",
            "data_age_minutes": 3.5,
            "reasons": ["EMA20 favorable", "MACD bullish"],
            "validation_reasons": ["Spread not confirmed"],
        }
        self.scan = {
            "timestamp": "2026-11-21T12:00:00+00:00",
            "analyses_completed": 24,
            "technical_candidates_found": 1,
            "candidates_blocked": 1,
            "validated_candidates": 0,
            "no_trade_count": 23,
            "portfolio_status": {"status": "UNKNOWN"},
            "results": [self.candidate],
        }

    @patch.object(Bot, "send_telegram_message", side_effect=[True, True])
    @patch.object(Bot, "send_telegram_photo", return_value=True)
    @patch.object(Bot, "generate_candidate_chart", return_value=b"chart")
    def test_legacy_notification_sends_full_text_before_short_chart_caption(
        self, generate_chart, send_photo, send_text
    ):
        """The older scan path must also avoid Telegram caption truncation."""
        self.candidate["generated_at"] = "2026-11-21T12:00:00+00:00"
        self.candidate["expires_at"] = "2026-11-21T12:30:00+00:00"
        self.candidate.update({
            "timeframe": "1d",
            "validation_status": "APPROVED",
            "tradable": True,
            "validated": True,
            "economic_eligibility": {"status": "ELIGIBLE", "blockers": []},
        })
        self.scan.update({
            "technical_candidates_found": 1,
            "candidates_blocked": 0,
            "validated_candidates": 1,
            "no_trade_count": 23,
        })
        with (
            patch.object(Bot, "TELEGRAM_ENABLED", True),
            patch.object(Bot, "SIGNAL_ALERTS_ENABLED", True),
            patch.object(Bot, "STRATEGY_VALIDATED", True),
        ):
            result = Bot.send_telegram_notifications(self.scan)

        self.assertEqual(result, "sent:2")
        self.assertEqual(send_text.call_count, 2)
        summary = send_text.call_args_list[0].args[0]
        self.assertIn("Candidatas pendientes de validación: <b>0</b>", summary)
        self.assertIn("Candidatas validadas para operativa: <b>1</b>", summary)
        full_report = send_text.call_args_list[1].args[0]
        self.assertIn("Ventana para entrar: <b>30 min</b>", full_report)
        send_photo.assert_called_once()
        caption = send_photo.call_args.args[1]
        self.assertLessEqual(len(caption), 1024)
        self.assertIn("Gráfico técnico", caption)
        self.assertIn("informe completo se ha enviado", caption)
        self.assertNotEqual(caption, full_report)

    def test_approved_report_uses_sized_net_payoff_only_with_complete_costs(self):
        self.candidate.update({
            "timeframe": "1d",
            "validation_status": "APPROVED",
            "tradable": True,
            "validated": True,
            "economic_eligibility": {"status": "ELIGIBLE", "blockers": []},
            "sizing_result": {
                "position_size": 2.0, "total_reserved_risk_usd": 4.0, "quote_to_usd": 1.0,
            },
        })
        costs = {
            "valid": True, "complete": True, "currency": "USD",
            "registry_status": "ELIGIBLE", "known_costs_total": 1.2,
        }
        with patch("transaction_costs.estimate_verified_registry_trade_costs", return_value=costs) as estimate:
            report = Bot.build_telegram_messages(self.scan)[1]

        estimate.assert_called_once_with("NVDA", 180.0, 183.6, 2.0, registry=None)
        self.assertIn("Riesgo neto estimado al stop: 4.00 USD", report)
        self.assertIn("Resultado neto estimado al objetivo: 6.00 USD", report)
        self.assertIn("Ratio beneficio/riesgo neto estimado: 1.50", report)

        with patch.object(Bot, "estimate_verified_registry_trade_costs", return_value={
            **costs, "complete": False,
        }):
            report = Bot.build_telegram_messages(self.scan)[1]
        self.assertNotIn("Resultado neto estimado al objetivo", report)
        self.assertIn("rentabilidad neta no calculable", report)

    def test_report_contains_gross_reward_risk_and_reference_capital(self):
        messages = Bot.build_telegram_messages(self.scan)
        self.assertEqual(len(messages), 2)
        report = messages[1]
        self.assertIn("SOLO INVESTIGACIÓN", report)
        self.assertIn("NO OPERAR", report)
        self.assertIn("+2.00%", report)
        self.assertIn("1.00%", report)
        self.assertIn("2.50 USD", report)
        self.assertIn("5.00 USD", report)
        self.assertIn("suponiendo que el tamaño se ajusta al riesgo", report)
        self.assertIn("antes de costes y slippage", report)
        self.assertIn("Riesgo de gap", report)
        self.assertIn("el stop no garantiza el precio de salida", report)
        self.assertIn("puede superar la pérdida teórica", report)

    def test_report_separates_strategy_reasons_from_validation_blockers(self):
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("JUSTIFICACIÓN TÉCNICA", report)
        self.assertIn("EMA20 favorable", report)
        self.assertIn("VALIDACIONES PENDIENTES", report)
        self.assertIn("Spread not confirmed", report)



    def test_report_displays_stable_signal_id_when_present(self):
        self.candidate["signal_id"] = "abcdef1234567890"
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("ID: <code>abcdef123456</code>", report)

    def test_report_displays_data_provider_and_ohlc_policy(self):
        self.candidate["data_provider"] = "twelvedata"
        self.candidate["price_adjustment_policy"] = "raw_unadjusted_intraday"
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("Proveedor: <b>twelvedata</b>", report)
        self.assertIn("raw_unadjusted_intraday", report)

    def test_report_discloses_unvalidated_probability_and_expiry(self):
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("Probabilidad histórica: <b>NO VALIDADA</b>", report)
        self.assertIn("Caducidad de la señal: <b>NO CONFIGURADA</b>", report)
        self.assertIn("Ventana para entrar: <b>NO CONFIGURADA</b>", report)
        self.assertIn("Duración estimada de operación: <b>NO VALIDADA</b>", report)
        self.assertIn("Noticias y costes: <b>NO INCORPORADOS AÚN</b>", report)


    def test_strategy_validated_report_still_requires_manual_cost_checks(self):
        self.candidate["strategy_validated"] = True
        with patch.object(Bot, "STRATEGY_VALIDATED", True):
            report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("SEÑAL TÉCNICA · DECISIÓN MANUAL", report)
        self.assertIn("CONFIRMA COSTES Y CONDICIONES", report)
        self.assertNotIn("NO OPERAR — ESTRATEGIA NO VALIDADA", report)
        self.assertIn("La decisión y ejecución siguen siendo manuales", report)

    def test_unknown_portfolio_is_explained_without_broker_access(self):
        self.candidate["validation_reasons"] = [
            "Cartera no confirmada o riesgo de cartera bloqueado"
        ]
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("el bot no consulta posiciones", report)
        self.assertIn("límite del 3%", report)

    def test_report_escapes_untrusted_text(self):
        self.candidate["reasons"] = ["Breakout <script>"]
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("Breakout &lt;script&gt;", report)
        self.assertNotIn("<script>", report)

    def test_no_candidate_summary_is_clear(self):
        self.scan["results"] = []
        messages = Bot.build_telegram_messages(self.scan)
        self.assertEqual(len(messages), 2)
        self.assertIn("No se han detectado candidatas técnicas", messages[1])


    def test_report_displays_calendar_aware_signal_expiry_and_entry_window(self):
        """The alert states how long the entry remains valid."""
        self.candidate["generated_at"] = "2026-11-21T12:00:00+00:00"
        self.candidate["expires_at"] = "2026-11-21T12:30:00+00:00"
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("Caducidad de la señal:", report)
        self.assertNotIn("Caducidad de la señal: <b>NO CONFIGURADA</b>", report)
        self.assertIn("Ventana para entrar: <b>30 min</b>", report)

    def test_report_recomputes_rr_instead_of_trusting_candidate_field(self):
        self.candidate["risk_reward"] = 999
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("Ratio riesgo/beneficio teórico: <b>2.00</b>", report)
        self.assertIn("Beneficio teórico al TP: <b>5.00 USD</b>", report)
        self.assertNotIn("999.00", report)

    def test_report_marks_rr_unavailable_for_invalid_long_levels(self):
        self.candidate["stop"] = 181.0
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("Ratio riesgo/beneficio teórico: <b>N/D</b>", report)
        self.assertIn("Beneficio teórico al TP: <b>N/D</b>", report)

    def test_candidate_without_valid_levels_does_not_crash(self):
        self.candidate["entry_reference"] = None
        self.candidate["stop"] = None
        self.candidate["target"] = None
        report = Bot.build_telegram_messages(self.scan)[1]
        self.assertIn("Potencial bruto hasta objetivo: <b>N/D</b>", report)
        self.assertIn("Movimiento adverso hasta stop: <b>N/D</b>", report)


if __name__ == "__main__":
    unittest.main()
