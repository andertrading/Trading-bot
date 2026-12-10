
import logging
import faulthandler
import threading
import sys
import platform
import math
import html
import io

import pandas as pd
import numpy as np
import requests

from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from uuid import uuid4

from flask import Flask, jsonify

from config import (
    BOT_VERSION,
    ASSETS,
    INTRADAY_INTERVAL,
    SWING_INTERVAL,
    ACCOUNT_CURRENCY,
    INITIAL_CAPITAL_USD,
    MAX_RISK_PER_TRADE,
    MAX_PORTFOLIO_RISK,
    ALLOW_POSITION_SIZING,
    CLOSE_FEES_CONFIRMED,
    SPREADS_CONFIRMED,
    FX_CONVERSION_CONFIRMED,
    ETORO_EXECUTION_TYPES_CONFIRMED,
    ETORO_FEE_SCHEDULE_CONFIRMED,
    ETORO_ACCOUNT_CURRENCY_CONFIRMED,
    ETORO_EXECUTION_PRICE_BASIS_CONFIRMED,
    TELEGRAM_TOKEN,
    TELEGRAM_CHAT_ID,
    TIMEZONE,
    SIGNAL_ALERTS_ENABLED,
    STRATEGY_VALIDATED,
)

from data_engine import (
    PROVIDER_MAP,
    download_data,
    get_data_timestamp,
    is_data_fresh,
    is_intraday_market_open,
    is_twelvedata_daily_adjustment_verified,
)

from strategies import evaluate_signal
from risk_manager import risk_pct_for_score, calculate_position_size
from portfolio import get_portfolio_status, can_add_sized_trade
from transaction_costs import (
    estimate_verified_registry_trade_costs,
    estimate_verified_registry_unit_costs,
    estimate_verified_net_target_usd,
)
from asset_economic_eligibility import classify_asset as classify_asset_economic
from paper_forward import paper_portfolio_snapshot
from notifier import telegram_message_accepted


faulthandler.enable(all_threads=True)

app = Flask(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger(__name__)

state_lock = threading.Lock()
chart_data_lock = threading.Lock()

TELEGRAM_ENABLED = bool(
    TELEGRAM_TOKEN and TELEGRAM_CHAT_ID
)

TELEGRAM_API_URL = (
    f"https://api.telegram.org/bot{TELEGRAM_TOKEN}"
    if TELEGRAM_TOKEN
    else None
)

try:
    LOCAL_TIMEZONE = ZoneInfo(TIMEZONE)
except Exception:
    logger.exception(
        "INVALID TIMEZONE CONFIGURATION | Using Europe/Madrid"
    )
    LOCAL_TIMEZONE = ZoneInfo("Europe/Madrid")


# Los DataFrames se conservan temporalmente en memoria
# para generar los gráficos de las candidatas.
# No se incluyen en las respuestas JSON.
telegram_chart_data = {}

scan_state = {
    "status": "idle",
    "scan_id": None,
    "started_at": None,
    "finished_at": None,
    "analyses_completed": 0,
    "total_analyses": 0,
    "results": [],
    "error": None,
    "telegram_alerts_enabled": TELEGRAM_ENABLED,
    "telegram_notification_status": "not_sent",
}


def local_timestamp(value=None):
    """
    Convierte una fecha a la zona horaria configurada.
    """

    try:
        if value is None:
            dt = datetime.now(timezone.utc)
        elif isinstance(value, datetime):
            dt = value
        else:
            text = str(value).replace("Z", "+00:00")
            dt = datetime.fromisoformat(text)

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)

        return dt.astimezone(LOCAL_TIMEZONE)

    except (TypeError, ValueError, OverflowError):
        return datetime.now(LOCAL_TIMEZONE)


def format_timestamp(value=None):
    dt = local_timestamp(value)

    return (
        dt.strftime("%d/%m/%Y · %H:%M:%S")
        + f" ({dt.tzname()})"
    )


def format_number(value, decimals=4):
    try:
        number = float(value)

        if not math.isfinite(number):
            return "N/D"

        return f"{number:,.{decimals}f}"

    except (TypeError, ValueError):
        return "N/D"


def _format_entry_window(generated_at, expires_at):
    """Format the original entry window without assuming a timezone."""
    try:
        start = datetime.fromisoformat(
            str(generated_at).strip().replace("Z", "+00:00")
        )
        end = datetime.fromisoformat(
            str(expires_at).strip().replace("Z", "+00:00")
        )
        if start.tzinfo is None or end.tzinfo is None:
            return "NO CONFIGURADA"
        total_minutes = math.ceil((end - start).total_seconds() / 60)
        if total_minutes <= 0:
            return "NO CONFIGURADA"
    except (TypeError, ValueError, OverflowError):
        return "NO CONFIGURADA"

    days, remainder = divmod(total_minutes, 1440)
    hours, minutes = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days} día" if days == 1 else f"{days} días")
    if hours:
        parts.append(f"{hours} h")
    if minutes:
        parts.append(f"{minutes} min")
    return " ".join(parts) or "1 min"



def format_risk(value):
    try:
        number = float(value)

        if not math.isfinite(number):
            return "N/D"

        return f"{number * 100:.2f}%"

    except (TypeError, ValueError):
        return "N/D"


def escape_html(value):
    return html.escape(str(value))


def send_telegram_message(message):
    """
    Envía un mensaje HTML a Telegram.
    Nunca ejecuta operaciones.
    """

    if not TELEGRAM_ENABLED:
        logger.warning(
            "TELEGRAM DISABLED | Missing credentials"
        )
        return False

    try:
        response = requests.post(
            f"{TELEGRAM_API_URL}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )

        response.raise_for_status()

        data = response.json()

        if not telegram_message_accepted(data):
            logger.error("TELEGRAM MESSAGE NOT CONFIRMED")
            return False

        logger.info("TELEGRAM MESSAGE SENT")
        return True

    except requests.RequestException as exc:
        # No registrar la excepción: su URL puede incluir el token
        # del bot de Telegram en la ruta de la petición.
        logger.error(
            "TELEGRAM CONNECTION ERROR | %s",
            type(exc).__name__,
        )
        return False

    except ValueError as exc:
        logger.error(
            "TELEGRAM INVALID RESPONSE | %s",
            type(exc).__name__,
        )
        return False

    except Exception as exc:
        logger.error(
            "TELEGRAM UNEXPECTED ERROR | %s",
            type(exc).__name__,
        )
        return False


def send_telegram_photo(image_bytes, caption):
    """
    Envía un gráfico PNG directamente a Telegram.
    """

    if not TELEGRAM_ENABLED:
        return False

    if not image_bytes:
        return False

    if not isinstance(caption, str) or len(caption) > 1024:
        logger.error(
            "TELEGRAM PHOTO CAPTION REJECTED | length=%s | limit=1024",
            len(caption) if isinstance(caption, str) else "invalid",
        )
        return False

    try:
        response = requests.post(
            f"{TELEGRAM_API_URL}/sendPhoto",
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption,
                "parse_mode": "HTML",
            },
            files={
                "photo": (
                    "trading_chart.png",
                    image_bytes,
                    "image/png",
                )
            },
            timeout=30,
        )

        response.raise_for_status()

        data = response.json()

        if not telegram_message_accepted(data):
            logger.error("TELEGRAM PHOTO NOT CONFIRMED")
            return False

        logger.info("TELEGRAM CHART SENT")
        return True

    except requests.RequestException as exc:
        logger.error(
            "TELEGRAM PHOTO CONNECTION ERROR | %s",
            type(exc).__name__,
        )
        return False

    except ValueError as exc:
        logger.error(
            "TELEGRAM PHOTO INVALID RESPONSE | %s",
            type(exc).__name__,
        )
        return False

    except Exception as exc:
        logger.error(
            "TELEGRAM PHOTO UNEXPECTED ERROR | %s",
            type(exc).__name__,
        )
        return False


def get_candidate_entry(candidate):
    """
    Utiliza entry_reference, con entry como alternativa.
    """

    value = candidate.get("entry_reference")

    if value is None:
        value = candidate.get("entry")

    return value


def find_dataframe_column(df, possible_names):
    """
    Busca una columna sin distinguir mayúsculas,
    minúsculas, espacios o guiones bajos.
    """

    normalized = {}

    for column in df.columns:
        key = (
            str(column)
            .lower()
            .replace("_", "")
            .replace(" ", "")
            .replace("-", "")
        )
        normalized[key] = column

    for name in possible_names:
        key = (
            name.lower()
            .replace("_", "")
            .replace(" ", "")
            .replace("-", "")
        )

        if key in normalized:
            return normalized[key]

    return None


def generate_candidate_chart(candidate):
    """
    Genera un gráfico PNG en memoria.

    Incluye:
    - Evolución del precio.
    - EMA 20 y EMA 50 si están disponibles.
    - Entrada técnica.
    - Stop técnico.
    - Objetivo técnico.
    """

    asset = candidate.get("asset", "N/D")
    timeframe = candidate.get("timeframe", "N/D")

    with chart_data_lock:
        df = telegram_chart_data.get(
            (asset, timeframe)
        )

        if df is not None:
            df = df.copy()

    if df is None or df.empty:
        logger.warning(
            "CHART DATA NOT AVAILABLE | %s | %s",
            asset,
            timeframe,
        )
        return None

    try:
        import matplotlib

        matplotlib.use("Agg")

        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates

        close_column = find_dataframe_column(
            df,
            ["Close", "Adj Close", "close"],
        )

        if close_column is None:
            logger.warning(
                "CHART CLOSE COLUMN NOT FOUND | %s",
                asset,
            )
            return None

        plot_df = df.tail(120).copy()

        close = pd.to_numeric(
            plot_df[close_column],
            errors="coerce",
        )

        valid = close.notna()

        plot_df = plot_df.loc[valid]
        close = close.loc[valid]

        if len(close) < 2:
            return None

        entry = get_candidate_entry(candidate)
        stop = candidate.get("stop")
        target = candidate.get("target")

        fig, ax = plt.subplots(
            figsize=(12, 7),
            dpi=150,
        )

        fig.patch.set_facecolor("#111827")
        ax.set_facecolor("#111827")

        ax.plot(
            plot_df.index,
            close,
            label="Precio",
            linewidth=2.2,
            color="#60A5FA",
        )

        ema20_column = find_dataframe_column(
            plot_df,
            ["EMA20", "EMA_20", "ema20"],
        )

        ema50_column = find_dataframe_column(
            plot_df,
            ["EMA50", "EMA_50", "ema50"],
        )

        if ema20_column is not None:
            ema20 = pd.to_numeric(
                plot_df[ema20_column],
                errors="coerce",
            )

            if ema20.notna().any():
                ax.plot(
                    plot_df.index,
                    ema20,
                    label="EMA 20",
                    linewidth=1.5,
                    color="#FBBF24",
                )

        if ema50_column is not None:
            ema50 = pd.to_numeric(
                plot_df[ema50_column],
                errors="coerce",
            )

            if ema50.notna().any():
                ax.plot(
                    plot_df.index,
                    ema50,
                    label="EMA 50",
                    linewidth=1.5,
                    color="#A78BFA",
                )

        levels = [
            (entry, "Entrada", "#34D399"),
            (stop, "Stop-loss", "#F87171"),
            (target, "Objetivo", "#FBBF24"),
        ]

        for value, label, color in levels:
            try:
                number = float(value)

                if math.isfinite(number):
                    ax.axhline(
                        number,
                        color=color,
                        linestyle="--",
                        linewidth=1.5,
                        label=f"{label}: {number:.4f}",
                    )

            except (TypeError, ValueError):
                continue

        ax.set_title(
            f"{asset} · {timeframe}",
            color="white",
            fontsize=17,
            fontweight="bold",
            pad=18,
        )

        ax.set_xlabel(
            "Fecha",
            color="#D1D5DB",
        )

        ax.set_ylabel(
            "Precio",
            color="#D1D5DB",
        )

        ax.tick_params(
            axis="both",
            colors="#D1D5DB",
        )

        ax.grid(
            True,
            alpha=0.18,
            linestyle=":",
        )

        for spine in ax.spines.values():
            spine.set_color("#374151")

        ax.xaxis.set_major_formatter(
            mdates.DateFormatter("%d/%m")
        )

        legend = ax.legend(
            loc="best",
            facecolor="#1F2937",
            edgecolor="#374151",
            fontsize=8,
        )

        for text_item in legend.get_texts():
            text_item.set_color("white")

        fig.autofmt_xdate()
        fig.tight_layout()

        buffer = io.BytesIO()

        fig.savefig(
            buffer,
            format="png",
            facecolor=fig.get_facecolor(),
            bbox_inches="tight",
        )

        plt.close(fig)

        buffer.seek(0)

        return buffer.getvalue()

    except Exception:
        logger.exception(
            "CHART GENERATION ERROR | %s | %s",
            asset,
            timeframe,
        )
        return None


def _percentage_between(start, end):
    """Gross percentage change between two positive price levels."""
    try:
        start_value = float(start)
        end_value = float(end)
        if (
            not math.isfinite(start_value)
            or not math.isfinite(end_value)
            or start_value <= 0
            or end_value <= 0
        ):
            return None
        return (end_value / start_value - 1.0) * 100.0
    except (TypeError, ValueError, OverflowError):
        return None


def _format_sized_net_payoff(candidate, entry, target):
    """Report the modeled net payoff for an admitted PAPER position."""
    sizing = candidate.get("sizing_result")
    if not is_operational_alert_candidate(candidate) or not isinstance(sizing, dict):
        return None

    try:
        quantity = float(sizing["position_size"])
        rate = float(sizing["quote_to_usd"])
        stop_risk_usd = float(sizing["total_reserved_risk_usd"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(value) and value > 0 for value in (quantity, rate, stop_risk_usd)):
        return None

    reward_usd = estimate_verified_net_target_usd(candidate.get("asset"), entry, target, quantity, rate)
    if reward_usd is None:
        return None
    net_rr = reward_usd / stop_risk_usd
    if not math.isfinite(net_rr):
        return None

    return [
        f"Tamaño simulado: {quantity:.8g} unidades.",
        f"Riesgo neto estimado al stop: {stop_risk_usd:.2f} USD.",
        f"Resultado neto estimado al objetivo: {reward_usd:.2f} USD.",
        f"Ratio beneficio/riesgo neto estimado: {net_rr:.2f}.",
    ]


def _format_cost_readiness(candidate):
    """Report a sized net estimate or explain which cost inputs are missing."""
    entry = get_candidate_entry(candidate)
    target = candidate.get("target")
    try:
        entry_value = float(entry)
        target_value = float(target)
        if not all(math.isfinite(value) and value > 0 for value in (entry_value, target_value)):
            raise ValueError("invalid reference prices")
    except (TypeError, ValueError, OverflowError):
        return [
            "Estado: INCOMPLETO — rentabilidad neta no calculable.",
            "• Faltan niveles de entrada u objetivo válidos para auditar costes.",
        ]

    sized_payoff = _format_sized_net_payoff(candidate, entry_value, target_value)
    if sized_payoff is not None:
        return sized_payoff

    estimate = estimate_verified_registry_trade_costs(
        candidate.get("asset"), entry_value, target_value, 1.0
    )
    if not isinstance(estimate, dict) or not estimate.get("valid"):
        return [
            "Estado: INCOMPLETO — rentabilidad neta no calculable.",
            "• El modelo no puede validar los costes de este instrumento.",
        ]

    labels = {
        "instrument_identity_evidence_missing": "Identidad del instrumento y listing/ISIN sin verificar.",
        "execution_type_evidence_missing": "Tipo de ejecución REAL/CFD pendiente de confirmar en el ticket.",
        "mvp_requires_REAL_execution": "El MVP exige ejecución REAL; los CFD quedan excluidos.",
        "round_trip_fee_evidence_missing": "Comisiones de entrada y salida no verificadas.",
        "observed_bid_ask_spread_evidence_missing": "Spread bid/ask observado y fechado no disponible.",
        "execution_price_basis_evidence_missing": "Correspondencia entre histórico y precio ejecutable no documentada.",
        "minimum_order_rules_evidence_missing": "Mínimo de orden y reglas de fraccionamiento no verificados.",
        "fx_conversion_evidence_missing": "Conversión FX de la operación pendiente de verificar.",
    }
    missing = estimate.get("unpriced_costs", [])
    lines = []
    for reason in missing:
        label = labels.get(reason, f"Componente sin valorar: {reason}.")
        if label not in lines:
            lines.append(label)

    registry_status = estimate.get("registry_status")
    if estimate.get("complete") and registry_status == "ELIGIBLE" and not missing:
        status = "Evidencia económica verificada para una unidad de referencia."
    elif registry_status == "INELIGIBLE":
        status = "INELIGIBLE para el MVP REAL."
    else:
        status = "INCOMPLETO — rentabilidad neta no calculable."

    return [
        f"Estado: {status}",
        *[f"• {line}" for line in lines],
        "• No se calcula beneficio neto hasta confirmar tamaño, ejecución y costes efectivos.",
    ]


def build_telegram_messages(scan_result):
    """
    Construye un resumen y un informe por candidata técnica.

    Los movimientos entre niveles se muestran en bruto. La sección de costes
    incluye una estimación neta cuando hay tamaño y costes verificados.
    """

    timestamp = scan_result.get(
        "timestamp",
        datetime.now(timezone.utc).isoformat(),
    )
    analyses = scan_result.get("analyses_completed", 0)
    technical = scan_result.get("technical_candidates_found", 0)
    blocked = scan_result.get("candidates_blocked", 0)
    validated = scan_result.get("validated_candidates", 0)
    no_trade_count = scan_result.get("no_trade_count", 0)

    portfolio = scan_result.get("portfolio_status", {})
    portfolio_status = (
        portfolio.get("status", "UNKNOWN")
        if isinstance(portfolio, dict)
        else "UNKNOWN"
    )

    candidates = [
        item
        for item in scan_result.get("results", [])
        if (
            isinstance(item, dict)
            and item.get("action") == "BUY CANDIDATE"
            and item.get("validation_status") in {"BLOCKED", "APPROVED"}
        )
    ]

    summary = (
        "📊 <b>TRADING BOT 3.0</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "✅ <b>ANÁLISIS COMPLETADO</b>\n\n"
        f"🕒 {escape_html(format_timestamp(timestamp))}\n\n"
        "📈 <b>RESULTADOS</b>\n"
        f"• Análisis realizados: <b>{analyses}</b>\n"
        f"• Candidatas técnicas: <b>{technical}</b>\n"
        f"• Candidatas pendientes de validación: <b>{blocked}</b>\n"
        f"• Candidatas validadas para operativa: <b>{validated}</b>\n"
        f"• Sin oportunidad técnica: <b>{no_trade_count}</b>\n\n"
        "🛡️ <b>MODO DE FUNCIONAMIENTO</b>\n"
        "Alertas informativas: <b>SÍ</b>\n"
        "Ejecución automática: <b>DESACTIVADA</b>\n"
        "Acceso a cuenta eToro: <b>NO REQUERIDO</b>\n"
        f"Estado de cartera: <b>{escape_html(portfolio_status)}</b> "
        "(no conectado)"
    )

    messages = [summary]

    if not candidates:
        messages.append(
            "🔎 <b>RESUMEN DE OPORTUNIDADES</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "No se han detectado candidatas técnicas en este análisis."
        )
        return messages

    for candidate in candidates:
        asset = escape_html(candidate.get("asset", "N/D"))
        timeframe = escape_html(candidate.get("timeframe", "N/D"))
        score = escape_html(candidate.get("score", "N/D"))
        signal_id = candidate.get("signal_id")
        signal_id_text = (
            f"ID: <code>{escape_html(str(signal_id)[:12])}</code>\n"
            if signal_id
            else ""
        )

        entry_value = get_candidate_entry(candidate)
        stop_value = candidate.get("stop")
        target_value = candidate.get("target")

        entry = format_number(entry_value, 4)
        stop = format_number(stop_value, 4)
        target = format_number(target_value, 4)
        # El RR mostrado debe derivarse de los niveles reales, no de un
        # campo auxiliar que podría estar desactualizado o ser inconsistente.
        try:
            entry_numeric = float(entry_value)
            stop_numeric = float(stop_value)
            target_numeric = float(target_value)
            if not all(
                math.isfinite(value)
                for value in (entry_numeric, stop_numeric, target_numeric)
            ):
                raise ValueError("non-finite signal levels")
            reward_distance = target_numeric - entry_numeric
            risk_distance = entry_numeric - stop_numeric
            if reward_distance <= 0 or risk_distance <= 0:
                raise ValueError("invalid LONG signal levels")
            rr_numeric = reward_distance / risk_distance
            if not math.isfinite(rr_numeric) or rr_numeric <= 0:
                raise ValueError("invalid risk/reward")
        except (TypeError, ValueError, OverflowError):
            rr_numeric = None

        rr = format_number(rr_numeric, 2)

        potential_reward = _percentage_between(
            entry_value, target_value
        )
        potential_risk = _percentage_between(
            entry_value, stop_value
        )
        reward_text = (
            f"+{potential_reward:.2f}%"
            if potential_reward is not None and potential_reward >= 0
            else "N/D"
        )
        risk_text = (
            f"{abs(potential_risk):.2f}%"
            if potential_risk is not None and potential_risk <= 0
            else "N/D"
        )

        risk_fraction = candidate.get("provisional_risk_pct")
        risk = format_risk(risk_fraction)
        try:
            risk_amount = float(INITIAL_CAPITAL_USD) * float(risk_fraction)
            if not math.isfinite(risk_amount) or risk_amount < 0:
                raise ValueError("invalid risk amount")
            risk_amount_text = f"{risk_amount:.2f} USD"
        except (TypeError, ValueError, OverflowError):
            risk_amount_text = "N/D"
            risk_amount = None

        reward_amount = (
            risk_amount * rr_numeric
            if risk_amount is not None and rr_numeric is not None
            else None
        )
        reward_amount_text = (
            f"{reward_amount:.2f} USD"
            if reward_amount is not None and math.isfinite(reward_amount)
            else "N/D"
        )

        data_timestamp = candidate.get("data_timestamp")
        data_age = candidate.get("data_age_minutes")
        data_provider = escape_html(candidate.get("data_provider", "N/D"))
        adjustment_policy = escape_html(
            candidate.get("price_adjustment_policy", "N/D")
        )
        signal_expiry = candidate.get("expires_at")
        duration_estimate = candidate.get("duration_estimate")
        duration_text = (
            str(duration_estimate)
            if duration_estimate not in (None, "", "N/D")
            else "NO VALIDADA"
        )
        if data_timestamp:
            data_time_text = escape_html(format_timestamp(data_timestamp))
        else:
            data_time_text = "N/D"
        if signal_expiry:
            expiry_text = escape_html(format_timestamp(signal_expiry))
        else:
            expiry_text = "NO CONFIGURADA"
        entry_window_text = _format_entry_window(
            candidate.get("generated_at"), signal_expiry
        )
        try:
            age_value = float(data_age)
            age_text = f"{age_value:.1f} min" if math.isfinite(age_value) else "N/D"
        except (TypeError, ValueError, OverflowError):
            age_text = "N/D"

        technical_reasons = candidate.get("reasons", [])
        if not isinstance(technical_reasons, list):
            technical_reasons = [str(technical_reasons)]
        technical_text = "\n".join(
            f"• {escape_html(reason)}"
            for reason in technical_reasons
        ) or "• Sin motivos técnicos detallados."
        if len(technical_text) > 600:
            technical_text = technical_text[:600] + "..."

        blockers = candidate.get("validation_reasons", [])
        if not isinstance(blockers, list):
            blockers = [str(blockers)]
        blockers_display = []
        for reason in blockers:
            if "Cartera no confirmada" in str(reason):
                blockers_display.append(
                    "Riesgo agregado de cartera no verificado; el bot no consulta "
                    "posiciones. Comprueba manualmente el límite del 3%."
                )
            else:
                blockers_display.append(str(reason))
        blocker_text = "\n".join(
            f"• {escape_html(reason)}"
            for reason in blockers_display
        ) or "• Validación pendiente."
        if len(blocker_text) > 600:
            blocker_text = blocker_text[:600] + "..."

        strategy_validated = (
            STRATEGY_VALIDATED
            and candidate.get("strategy_validated") is True
        )
        if strategy_validated:
            report_title = "📡 <b>SEÑAL TÉCNICA · DECISIÓN MANUAL</b>"
            report_status = (
                "⚠️ <b>CONFIRMA COSTES Y CONDICIONES ANTES DE ENTRAR</b>"
            )
            report_closing = (
                "La estrategia ha superado la validación histórica definida. "
                "La decisión y ejecución siguen siendo manuales."
            )
        else:
            report_title = "🔎 <b>CANDIDATA TÉCNICA · SOLO INVESTIGACIÓN</b>"
            report_status = "🚫 <b>NO OPERAR — ESTRATEGIA NO VALIDADA</b>"
            report_closing = (
                "La estrategia aún no ha superado la validación histórica. "
                "No utilizar como instrucción de entrada."
            )

        message = (
            f"{report_title}\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"{report_status}\n\n"
            f"📌 <b>{asset}</b>  |  {timeframe}  |  Score <b>{score}/100</b>\n"
            f"{signal_id_text}"
            "🟢 Dirección: <b>LONG</b>\n\n"
            "💰 <b>NIVELES Y MOVIMIENTO POTENCIAL</b>\n"
            f"Entrada de referencia: <code>{entry}</code>\n"
            f"Stop técnico: <code>{stop}</code>\n"
            f"Objetivo técnico: <code>{target}</code>\n"
            f"Potencial bruto hasta objetivo: <b>{reward_text}</b>\n"
            f"Movimiento adverso hasta stop: <b>{risk_text}</b>\n"
            f"Ratio riesgo/beneficio teórico: <b>{rr}</b>\n"
            "<i>Porcentajes sobre niveles OHLC; antes de costes y slippage.</i>\n"
            "⚠️ <b>Riesgo de gap:</b> el stop no garantiza el precio de salida; "
            "un salto de mercado o slippage puede superar la pérdida teórica.\n\n"
            "💸 <b>COMPROBACIÓN DE COSTES</b>\n"
            + "\n".join(escape_html(line) for line in _format_cost_readiness(candidate))
            + "\n\n"
            "🧮 <b>RIESGO DE REFERENCIA</b>\n"
            f"Tier provisional: <b>{risk}</b>\n"
            f"Pérdida teórica al SL sobre {INITIAL_CAPITAL_USD:.0f} USD: "
            f"<b>{risk_amount_text}</b>\n"
            f"Beneficio teórico al TP: <b>{reward_amount_text}</b>\n"
            "<i>Estimación suponiendo que el tamaño se ajusta al riesgo indicado; "
            "no es tamaño real ni incluye costes.</i>\n\n"
            "📊 <b>JUSTIFICACIÓN TÉCNICA</b>\n"
            f"{technical_text}\n\n"
            "🕒 <b>CALIDAD DEL DATO</b>\n"
            f"Última vela: {data_time_text}\n"
            f"Antigüedad al analizar: <b>{age_text}</b>\n"
            f"Proveedor: <b>{data_provider}</b>\n"
            f"Ajuste OHLC: <code>{adjustment_policy}</code>\n\n"
            "🔒 <b>VALIDACIONES PENDIENTES</b>\n"
            f"{blocker_text}\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Probabilidad histórica: <b>NO VALIDADA</b>\n"
            f"Caducidad de la señal: <b>{expiry_text}</b>\n"
            f"Ventana para entrar: <b>{escape_html(entry_window_text)}</b>\n"
            f"Duración estimada de operación: <b>{escape_html(duration_text)}</b>\n"
            "Noticias y costes: <b>NO INCORPORADOS AÚN</b>\n"
            f"{escape_html(report_closing)}\n"
            "Este informe no constituye asesoramiento financiero."
        )
        messages.append(message)

    return messages


def is_operational_alert_candidate(candidate):
    """Return True only for an individually admitted production candidate."""
    if not isinstance(candidate, dict):
        return False
    economic = candidate.get("economic_eligibility")
    return bool(
        candidate.get("action") == "BUY CANDIDATE"
        and candidate.get("timeframe") == "1d"
        and candidate.get("direction", "LONG") == "LONG"
        and candidate.get("validation_status") == "APPROVED"
        and candidate.get("tradable") is True
        and candidate.get("validated") is True
        and isinstance(economic, dict)
        and economic.get("status") == "ELIGIBLE"
    )


def send_telegram_notifications(scan_result):
    """
    Envía informes únicamente para candidatas aprobadas individualmente.
    Las alertas globales y la validación de estrategia también son obligatorias.
    """

    if not TELEGRAM_ENABLED:
        return "disabled"
    if not SIGNAL_ALERTS_ENABLED or not STRATEGY_VALIDATED:
        return "held:global_validation_gate"

    try:
        candidates = [
            item
            for item in scan_result.get("results", [])
            if is_operational_alert_candidate(item)
        ]
        if not candidates:
            logger.info("TELEGRAM NOTIFICATIONS HELD | no admitted daily candidates")
            return "held:no_eligible_candidates"

        # Filter only the candidate reports. Preserve the original scan
        # counters so the summary does not relabel excluded candidates as
        # validated or silently erase blocked/no-trade counts.
        report_scan = dict(scan_result)
        report_scan["results"] = candidates
        messages = build_telegram_messages(report_scan)

        sent = 0
        failed = 0

        # Primer mensaje: resumen general.
        if messages:
            if send_telegram_message(messages[0]):
                sent += 1
            else:
                failed += 1

        # Enviar siempre el informe completo como texto antes del gráfico.
        # Telegram limita los pies de foto a 1024 caracteres y truncarlos
        # podría ocultar la caducidad o las advertencias finales.
        for index, message in enumerate(messages[1:]):
            if index >= len(candidates):
                if send_telegram_message(message):
                    sent += 1
                else:
                    failed += 1
                continue

            candidate = candidates[index]
            if not send_telegram_message(message):
                failed += 1
                continue

            sent += 1
            try:
                chart = generate_candidate_chart(candidate)
            except Exception:
                logger.exception(
                    "CHART GENERATION FAILED | %s | %s; full text report was sent",
                    candidate.get("asset"),
                    candidate.get("timeframe"),
                )
                chart = None

            if chart is None:
                continue

            caption = (
                "📈 <b>Gráfico técnico</b> · "
                f"<b>{escape_html(candidate.get('asset', 'N/D'))}</b> · "
                f"{escape_html(candidate.get('timeframe', 'N/D'))}\n"
                "El informe completo se ha enviado en el mensaje anterior."
            )
            try:
                if not send_telegram_photo(chart, caption):
                    logger.warning(
                        "CHART DELIVERY FAILED | %s | %s; full text report was sent",
                        candidate.get("asset"),
                        candidate.get("timeframe"),
                    )
            except Exception:
                logger.exception(
                    "CHART DELIVERY ERROR | %s | %s; full text report was sent",
                    candidate.get("asset"),
                    candidate.get("timeframe"),
                )

        if failed == 0:
            logger.info(
                "TELEGRAM NOTIFICATIONS COMPLETED | sent=%s",
                sent,
            )
            return f"sent:{sent}"

        logger.warning(
            "TELEGRAM NOTIFICATIONS PARTIAL | sent=%s failed=%s",
            sent,
            failed,
        )

        if sent > 0:
            return f"partial:{sent}/{failed}"

        return "failed"

    except Exception:
        logger.exception(
            "TELEGRAM NOTIFICATION BUILD ERROR"
        )
        return "failed"


def no_trade(asset, timeframe, reason):
    return {
        "action": "NO TRADE",
        "asset": asset,
        "timeframe": timeframe,
        "reason": reason,
        "mode": "PAPER_ONLY",
        "tradable": False,
        "validated": False,
        "data_valid": False,
    }


def build_scan_portfolio_status(paper_portfolio_state=None):
    """Build risk/cash status from the isolated virtual ledger only.

    Direct scans without a paper-state snapshot remain UNKNOWN. This function
    never reads or infers the user's real broker positions.
    """
    if paper_portfolio_state is None:
        try:
            status = get_portfolio_status(
                open_positions=None,
                positions_confirmed=False,
                capital_usd=INITIAL_CAPITAL_USD,
            )
            if not isinstance(status, dict):
                raise ValueError("El gestor de cartera devolvió un resultado no válido")
            status.setdefault("open_positions", None)
            status.setdefault("positions_confirmed", False)
            status.setdefault("capital_usd", INITIAL_CAPITAL_USD)
            return status
        except Exception:
            logger.exception("PORTFOLIO STATUS ERROR")
            return {
                "status": "UNKNOWN",
                "current_portfolio_risk_usd": None,
                "max_portfolio_risk_usd": (
                    INITIAL_CAPITAL_USD * min(MAX_PORTFOLIO_RISK, 0.03)
                ),
                "remaining_risk_usd": None,
                "capital_usd": INITIAL_CAPITAL_USD,
                "open_positions": None,
                "positions_confirmed": False,
                "currency": "USD",
                "error": "No se pudo confirmar el estado de la cartera",
            }

    try:
        snapshot = paper_portfolio_snapshot(
            paper_portfolio_state,
            expected_initial_capital_usd=INITIAL_CAPITAL_USD,
        )
        status = get_portfolio_status(
            open_positions=snapshot["open_positions"],
            positions_confirmed=True,
            capital_usd=snapshot["capital_usd"],
        )
        status.update(snapshot)
        status["portfolio_source"] = "PAPER_FORWARD_ONLY"
        return status
    except Exception as exc:
        logger.exception("PAPER PORTFOLIO SNAPSHOT ERROR")
        return {
            "status": "BLOCKED",
            "reason": "El estado de la cartera virtual no es válido; no se puede confirmar el riesgo ni el efectivo.",
            "capital_usd": INITIAL_CAPITAL_USD,
            "open_positions": None,
            "positions_confirmed": False,
            "available_capital_usd": None,
            "currency": "USD",
            "portfolio_source": "PAPER_FORWARD_ONLY",
            "error": str(exc),
        }


def get_validation_blockers(portfolio_status, asset=None):
    blockers = []

    if not ALLOW_POSITION_SIZING:
        blockers.append(
            "Cálculo de tamaño de posición desactivado"
        )

    if not CLOSE_FEES_CONFIRMED:
        blockers.append(
            "Comisiones de cierre pendientes de confirmar"
        )

    if not SPREADS_CONFIRMED:
        blockers.append(
            "Spreads pendientes de confirmar"
        )

    if not ETORO_EXECUTION_PRICE_BASIS_CONFIRMED:
        blockers.append(
            "Correspondencia entre OHLC históricos y precios bid/ask ejecutables de eToro no verificada"
        )

    asset_config = ASSETS.get(asset) if asset else None
    if asset_config is not None:
        fx_required = (
            str(asset_config.get("currency") or "").upper()
            != str(ACCOUNT_CURRENCY).upper()
        )
    else:
        fx_required = any(
            str(item.get("currency") or "").upper()
            != str(ACCOUNT_CURRENCY).upper()
            for item in ASSETS.values()
            if item.get("enabled", True)
        )

    if fx_required and not FX_CONVERSION_CONFIRMED:
        blockers.append(
            "Conversión de divisa pendiente de confirmar"
        )

    if not ETORO_EXECUTION_TYPES_CONFIRMED:
        blockers.append(
            "Tipo de ejecución REAL/CFD pendiente de verificar en cada instrumento de eToro"
        )

    if not ETORO_FEE_SCHEDULE_CONFIRMED:
        blockers.append(
            "Nivel Club y comisiones personales de eToro pendientes de confirmar"
        )

    if not ETORO_ACCOUNT_CURRENCY_CONFIRMED:
        blockers.append(
            "Divisa real de la cuenta eToro pendiente de confirmar"
        )

    if ACCOUNT_CURRENCY != "USD":
        blockers.append(
            "La divisa de la cuenta no está configurada en USD"
        )

    if not isinstance(portfolio_status, dict):
        blockers.append(
            "Estado de cartera no disponible"
        )
    elif portfolio_status.get("status") != "OK":
        blockers.append(
            "Cartera no confirmada o riesgo de cartera bloqueado"
        )
    elif (
        portfolio_status.get("positions_confirmed") is not True
        or not isinstance(portfolio_status.get("open_positions"), (list, tuple))
    ):
        blockers.append(
            "Las posiciones abiertas de la cartera virtual no están confirmadas"
        )

    if (
        isinstance(portfolio_status, dict)
        and portfolio_status.get("portfolio_source") == "PAPER_FORWARD_ONLY"
        and portfolio_status.get("costs_status") != "COSTS_CONFIRMED"
    ):
        blockers.append(
            "La cartera virtual prospectiva aún solo contiene resultados brutos; costes netos no confirmados"
        )

    if not STRATEGY_VALIDATED:
        blockers.append(
            "La estrategia no ha superado la validación histórica y walk-forward"
        )

    return blockers


def apply_validation_gate(result, portfolio_status):
    """
    Conserva las candidatas técnicas, pero bloquea todas
    las operaciones hasta completar la validación integral.
    """

    result = result.copy()
    # The global validation gate is the source of truth; never trust a
    # caller-supplied per-candidate flag for Telegram's validated/unvalidated label.
    result["strategy_validated"] = bool(STRATEGY_VALIDATED)

    if result.get("action") != "BUY CANDIDATE":
        result["tradable"] = False
        result["validated"] = False
        return result

    score = result.get("score")

    try:
        provisional_risk_pct = risk_pct_for_score(score)
    except Exception:
        logger.exception("RISK MANAGER ERROR")
        provisional_risk_pct = 0.0

    result["strategy_status"] = result.get("status")
    result["provisional_risk_pct"] = provisional_risk_pct

    blockers = get_validation_blockers(
        portfolio_status,
        asset=result.get("asset"),
    )

    try:
        economic_eligibility = classify_asset_economic(result.get("asset"))
    except Exception:
        logger.exception("ECONOMIC ELIGIBILITY ERROR")
        economic_eligibility = {
            "status": "COSTS_UNVERIFIED",
            "blockers": ["economic_eligibility_audit_failed"],
        }
    result["economic_eligibility"] = economic_eligibility
    if (
        not isinstance(economic_eligibility, dict)
        or economic_eligibility.get("status") != "ELIGIBLE"
    ):
        eligibility_status = (
            economic_eligibility.get("status", "COSTS_UNVERIFIED")
            if isinstance(economic_eligibility, dict)
            else "COSTS_UNVERIFIED"
        )
        blockers.append(
            f"Elegibilidad económica del instrumento: {eligibility_status}."
        )
        if isinstance(economic_eligibility, dict):
            blockers.extend(
                f"Bloqueo económico: {reason}"
                for reason in economic_eligibility.get("blockers", [])
            )

    data_timestamp = result.get("data_timestamp")
    data_age_minutes = result.get("data_age_minutes")
    data_validation_ok = False
    try:
        parsed_data_timestamp = datetime.fromisoformat(
            str(data_timestamp).replace("Z", "+00:00")
        )
        data_validation_ok = (
            result.get("data_valid") is True
            and parsed_data_timestamp.tzinfo is not None
            and parsed_data_timestamp <= datetime.now(timezone.utc)
            and isinstance(data_age_minutes, (int, float))
            and not isinstance(data_age_minutes, bool)
            and math.isfinite(float(data_age_minutes))
            and float(data_age_minutes) >= 0
        )
    except (TypeError, ValueError, OverflowError):
        data_validation_ok = False

    result["data_validation_status"] = (
        "VALID" if data_validation_ok else "INVALID"
    )
    if not data_validation_ok:
        blockers.append(
            "Datos de mercado no validados o timestamp de datos no verificable"
        )

    if (
        result.get("timeframe") == "1d"
        and result.get("data_provider") == "twelvedata"
    ):
        asset_config = ASSETS.get(str(result.get("asset", "")).upper(), {})
        is_crypto_spot = (
            isinstance(asset_config, dict)
            and str(asset_config.get("type", "")).upper() == "CRYPTO"
        )
        if is_crypto_spot:
            if (
                result.get("price_adjustment_verified") is not True
                or result.get("price_adjustment_verification_status")
                != "NOT_APPLICABLE_CRYPTO_SPOT"
            ):
                blockers.append(
                    "La serie cripto diaria no acredita el estado NOT_APPLICABLE_CRYPTO_SPOT"
                )
        elif (
            result.get("price_adjustment_verified") is not True
            or result.get("price_adjustment_verification_status")
            != "INDEPENDENTLY_VERIFIED"
            or not is_twelvedata_daily_adjustment_verified(
                result.get("asset")
            )
        ):
            blockers.append(
                "Ajuste diario por splits de Twelve Data solicitado, pero no verificado independientemente"
            )

    try:
        risk_is_valid = (
            isinstance(provisional_risk_pct, (int, float))
            and not isinstance(provisional_risk_pct, bool)
            and math.isfinite(provisional_risk_pct)
            and provisional_risk_pct > 0
            and provisional_risk_pct <= MAX_RISK_PER_TRADE
            and provisional_risk_pct <= 0.01
        )
    except (TypeError, ValueError):
        risk_is_valid = False

    if not risk_is_valid:
        blockers.append(
            "Nivel de riesgo provisional no válido"
        )

    # Never trust a caller-supplied size. Always derive it again from
    # the current registry evidence and the confirmed virtual portfolio.
    result.pop("sizing_result", None)
    result.pop("sizing_cost_evidence", None)
    sizing_result = None
    if not blockers:
        entry_price = get_candidate_entry(result)
        target_price = result.get("target")
        reward_pct = _percentage_between(entry_price, target_price)
        if (
            isinstance(target_price, bool)
            or reward_pct is None
            or not math.isfinite(reward_pct)
            or reward_pct <= 0
        ):
            blockers.append("El objetivo debe ser un precio válido y superior a la entrada")

    if not blockers:
        # The sizing path is reachable only after every global, instrument,
        # market-data, strategy and paper-portfolio gate has passed.
        try:
            stop_price = result.get("stop")
            # Reserve the round trip at the stop, as the PAPER ledger does.
            unit_costs = estimate_verified_registry_unit_costs(
                result.get("asset"),
                entry_price,
                stop_price,
            )
            result["sizing_cost_evidence"] = unit_costs
            if not unit_costs.get("complete"):
                blockers.append(
                    "No se pueden calcular costes unitarios completos con evidencia verificada"
                )
                blockers.extend(
                    f"Bloqueo de coste unitario: {reason}"
                    for reason in unit_costs.get("unpriced_costs", [])
                )
            else:
                sizing_result = calculate_position_size(
                    entry=entry_price,
                    stop=stop_price,
                    score=score,
                    capital_usd=portfolio_status.get("capital_usd"),
                    available_capital_usd=portfolio_status.get("available_capital_usd"),
                    quote_to_usd=unit_costs["quote_to_usd"],
                    portfolio_risk_usd=portfolio_status.get("current_portfolio_risk_usd"),
                    costs_per_unit_quote=unit_costs["costs_per_unit_quote"],
                    fixed_costs_quote=unit_costs["fixed_costs_quote"],
                    minimum_order_notional_usd=unit_costs["minimum_order_notional_usd"],
                    fractional_allowed=unit_costs["fractional_allowed"],
                )
                result["sizing_result"] = sizing_result
        except Exception:
            logger.exception("POSITION SIZING PIPELINE ERROR")
            blockers.append(
                "Falló el cálculo de tamaño basado en costes e instrumento verificados"
            )

    if sizing_result is None:
        blockers.append(
            "Validación integral y cálculo de posición pendientes"
        )
        blockers.append(
            "No existe un resultado completo de cálculo de tamaño para esta candidata"
        )
    else:
        try:
            admission = can_add_sized_trade(
                sizing_result,
                open_positions=(
                    portfolio_status.get("open_positions")
                    if isinstance(portfolio_status, dict)
                    else None
                ),
                positions_confirmed=(
                    isinstance(portfolio_status, dict)
                    and portfolio_status.get("positions_confirmed") is True
                ),
                capital_usd=(
                    portfolio_status.get("capital_usd", INITIAL_CAPITAL_USD)
                    if isinstance(portfolio_status, dict)
                    else INITIAL_CAPITAL_USD
                ),
            )
        except Exception:
            logger.exception("SIZED PORTFOLIO ADMISSION ERROR")
            admission = {
                "allowed": False,
                "reason": "Falló la comprobación independiente de riesgo de cartera.",
            }

        result["portfolio_admission"] = admission
        if not isinstance(admission, dict) or admission.get("allowed") is not True:
            reason = (
                admission.get("reason", "La comprobación de riesgo de cartera no ha sido superada.")
                if isinstance(admission, dict)
                else "La comprobación de riesgo de cartera devolvió un resultado no válido."
            )
            blockers.append(reason)
        else:
            net_target = estimate_verified_net_target_usd(
                result.get("asset"), entry_price, target_price,
                sizing_result.get("position_size"), sizing_result.get("quote_to_usd"),
            )
            if net_target is None:
                blockers.append("No se pudo verificar el resultado neto estimado al objetivo")
            elif net_target <= 0:
                blockers.append("El resultado neto estimado al objetivo no es positivo")

    if blockers:
        result["validation_status"] = "BLOCKED"
        result["status"] = "BLOCKED_VALIDATION"
        result["tradable"] = False
        result["validated"] = False
        result["validation_reasons"] = blockers
    else:
        result["validation_status"] = "APPROVED"
        result["status"] = "APPROVED_MANUAL_REVIEW"
        result["tradable"] = True
        result["validated"] = True
        result["validation_reasons"] = []

    # Even an approved candidate is a manual-review signal only. This gate
    # never places orders or authorizes broker execution.

    logger.log(
        logging.WARNING if blockers else logging.INFO,
        "CANDIDATE %s | %s | %s | reasons=%s",
        "BLOCKED" if blockers else "APPROVED",
        result.get("asset"),
        result.get("timeframe"),
        blockers,
    )

    return result


def _build_paper_bars(dataframe):
    """Serialize every available completed candle for durable PAPER catch-up.

    The signal and ledger cursors discard already-processed candles. Truncating
    this list to a fixed recent window can silently skip stop/target events
    after a long scheduler outage, so keep the provider-validated history.
    """
    if dataframe is None or dataframe.empty:
        return []

    bar_provenance = {
        "data_provider": dataframe.attrs.get("data_provider", "unknown"),
        "price_adjustment_policy": dataframe.attrs.get(
            "price_adjustment_policy", "unknown"
        ),
        "price_adjustment_verified": (
            dataframe.attrs.get("price_adjustment_verified") is True
        ),
        "price_adjustment_verification_status": dataframe.attrs.get(
            "price_adjustment_verification_status", "NOT_RECORDED"
        ),
        "price_adjustment_verification_source": dataframe.attrs.get(
            "price_adjustment_verification_source"
        ),
        "price_adjustment_verified_at": dataframe.attrs.get(
            "price_adjustment_verified_at"
        ),
        "currency": dataframe.attrs.get("currency", ACCOUNT_CURRENCY),
    }
    bars = []
    for bar_timestamp, bar_row in dataframe.iterrows():
        bar_time = pd.Timestamp(bar_timestamp)
        if bar_time.tzinfo is None:
            bar_time = bar_time.tz_localize("UTC")
        else:
            bar_time = bar_time.tz_convert("UTC")
        bars.append({
            "timestamp": bar_time.isoformat(),
            "open": float(bar_row["Open"]),
            "high": float(bar_row["High"]),
            "low": float(bar_row["Low"]),
            "close": float(bar_row["Close"]),
            **bar_provenance,
        })
    return bars


def analyze_asset(asset, timeframe, include_paper_bars=False):
    logger.info(
        "ANALYSIS START | %s | %s",
        asset,
        timeframe,
    )

    try:
        asset_config = ASSETS.get(str(asset).upper(), {})
        is_crypto_spot = (
            isinstance(asset_config, dict)
            and str(asset_config.get("type", "")).upper() == "CRYPTO"
        )
        if (
            timeframe == "1d"
            and PROVIDER_MAP.get(asset) == "twelvedata"
            and not is_crypto_spot
            and not is_twelvedata_daily_adjustment_verified(asset)
        ):
            return no_trade(
                asset,
                timeframe,
                "Escaneo diario omitido: el ajuste de splits de Twelve Data no está verificado independientemente; no se solicita histórico",
            )

        logger.info(
            "DATA DOWNLOAD START | %s | %s",
            asset,
            timeframe,
        )

        df = download_data(asset, timeframe)

        logger.info(
            "DATA DOWNLOAD END | %s | %s | rows=%s",
            asset,
            timeframe,
            0 if df is None else len(df),
        )

        if df is None or df.empty:
            return no_trade(
                asset,
                timeframe,
                "Datos no disponibles",
            )

        timestamp = get_data_timestamp(df)

        if timestamp is None:
            return no_trade(
                asset,
                timeframe,
                "No se pudo determinar la fecha de los datos",
            )

        if timestamp.tzinfo is None:
            timestamp = timestamp.tz_localize("UTC")

        timestamp = timestamp.tz_convert("UTC")

        now = datetime.now(timezone.utc)

        age_minutes = (
            now - timestamp.to_pydatetime()
        ).total_seconds() / 60

        if age_minutes < 0:
            return no_trade(
                asset,
                timeframe,
                "Los datos tienen una fecha futura",
            )

        if not is_data_fresh(
            df,
            asset=asset,
            interval=timeframe,
        ):
            return no_trade(
                asset,
                timeframe,
                "Datos desactualizados",
            )

        logger.info(
            "STRATEGY START | %s | %s",
            asset,
            timeframe,
        )

        result = evaluate_signal(
            df,
            asset,
            timeframe,
        )

        logger.info(
            "STRATEGY END | %s | %s",
            asset,
            timeframe,
        )

        if not isinstance(result, dict):
            return no_trade(
                asset,
                timeframe,
                "La estrategia devolvió un resultado no válido",
            )

        result = result.copy()
        result["asset"] = asset
        result["timeframe"] = timeframe
        result["data_timestamp"] = timestamp.isoformat()
        result["data_age_minutes"] = round(age_minutes, 2)
        result["data_valid"] = True
        result["last_open"] = float(df["Open"].iloc[-1])
        result["last_price"] = float(df["Close"].iloc[-1])
        result["last_high"] = float(df["High"].iloc[-1])
        result["last_low"] = float(df["Low"].iloc[-1])
        if include_paper_bars:
            result["paper_bars"] = _build_paper_bars(df)
        result["data_provider"] = df.attrs.get("data_provider", "unknown")
        result["price_adjustment_policy"] = df.attrs.get(
            "price_adjustment_policy", "unknown"
        )
        result["price_adjustment_verified"] = (
            df.attrs.get("price_adjustment_verified") is True
        )
        result["price_adjustment_verification_status"] = df.attrs.get(
            "price_adjustment_verification_status",
            "NOT_RECORDED",
        )
        result["price_adjustment_verification_source"] = df.attrs.get(
            "price_adjustment_verification_source"
        )
        result["price_adjustment_verified_at"] = df.attrs.get(
            "price_adjustment_verified_at"
        )
        result["mode"] = "PAPER_ONLY"
        result["currency"] = ACCOUNT_CURRENCY

        # Guardamos únicamente los datos de candidatas.
        # Se usarán después para generar el gráfico de Telegram.
        if result.get("action") == "BUY CANDIDATE":
            with chart_data_lock:
                telegram_chart_data[(asset, timeframe)] = (
                    df.tail(120).copy()
                )

        logger.info(
            "ANALYSIS END | %s | %s | action=%s",
            asset,
            timeframe,
            result.get("action"),
        )

        return result

    except Exception:
        logger.exception(
            "PYTHON ERROR | %s | %s",
            asset,
            timeframe,
        )

        return no_trade(
            asset,
            timeframe,
            "Error interno de análisis",
        )


def run_scan(
    timeframes=None,
    include_paper_bars=False,
    paper_assets=None,
    paper_portfolio_state=None,
):
    """Analyze selected timeframes without requiring broker/account access."""
    results = []
    paper_assets = {
        str(asset).upper() for asset in (paper_assets or [])
    }

    if timeframes is None:
        # The production MVP runs daily swing only. M15 remains an explicit,
        # manually invoked research/paper timeframe.
        selected_timeframes = (SWING_INTERVAL,)
    else:
        selected_timeframes = tuple(dict.fromkeys(timeframes))
        if not selected_timeframes or any(
            timeframe not in (INTRADAY_INTERVAL, SWING_INTERVAL)
            for timeframe in selected_timeframes
        ):
            raise ValueError("Temporalidades de escaneo no válidas")

    logger.info(
        "SCAN LOOP START | timeframes=%s",
        selected_timeframes,
    )

    # Only a supplied PAPER_ONLY ledger can confirm the virtual portfolio.
    # Never substitute real eToro holdings or inferred account positions.
    portfolio_status = build_scan_portfolio_status(paper_portfolio_state)

    logger.info(
        "PORTFOLIO STATUS | %s",
        portfolio_status.get("status"),
    )

    enabled_assets = [
        asset for asset, settings in ASSETS.items()
        if settings.get("enabled", False)
    ]
    total_analyses = len(enabled_assets) * len(selected_timeframes)

    with state_lock:
        scan_state["total_analyses"] = total_analyses

    for asset in enabled_assets:
        for timeframe in selected_timeframes:
            market_closed = (
                timeframe == INTRADAY_INTERVAL
                and not is_intraday_market_open(asset)
            )
            if market_closed and (
                not include_paper_bars or asset not in paper_assets
            ):
                result = no_trade(
                    asset,
                    timeframe,
                    "Mercado cerrado o aún sin vela intradía completa",
                )
                result["market_closed"] = True
            else:
                if include_paper_bars:
                    result = analyze_asset(
                        asset,
                        timeframe,
                        include_paper_bars=asset in paper_assets,
                    )
                else:
                    result = analyze_asset(asset, timeframe)
                if market_closed:
                    # A closed-market scan may replay the last completed bars
                    # for existing paper trades, but must not create a fresh
                    # entry signal from a stale close.
                    result["action"] = "NO TRADE"
                    result["market_closed"] = True
                    result["reason"] = (
                        "Mercado cerrado: datos utilizados solo para "
                        "actualizar la simulación prospectiva"
                    )

            result = apply_validation_gate(
                result,
                portfolio_status,
            )

            results.append(result)

            with state_lock:
                scan_state["results"] = list(results)
                scan_state["analyses_completed"] = len(results)

            logger.info(
                "SCAN PROGRESS | %s/%s",
                len(results),
                total_analyses,
            )

    technical_candidates = [
        result for result in results
        if result.get("action") == "BUY CANDIDATE"
    ]

    blocked_candidates = [
        result for result in technical_candidates
        if result.get("validation_status") == "BLOCKED"
    ]

    validated_candidates = [
        result for result in technical_candidates
        if result.get("validation_status") == "APPROVED"
        and result.get("tradable") is True
        and result.get("validated") is True
    ]

    no_trades = [
        result for result in results
        if result.get("action") == "NO TRADE"
    ]

    logger.info("SCAN LOOP END")

    return {
        "version": BOT_VERSION,
        "status": "analysis_completed",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "analyses_completed": len(results),
        "timeframes": list(selected_timeframes),
        "technical_candidates_found": len(technical_candidates),
        "candidates_blocked": len(blocked_candidates),
        "validated_candidates": len(validated_candidates),
        "candidates_found": len(validated_candidates),
        "no_trade_count": len(no_trades),
        "portfolio_status": portfolio_status,
        "portfolio_risk_limit": min(MAX_PORTFOLIO_RISK, 0.03),
        "max_risk_per_trade": min(MAX_RISK_PER_TRADE, 0.01),
        "currency": ACCOUNT_CURRENCY,
        "results": results,
        "mode": "PAPER_ONLY",
        "telegram_alerts_enabled": TELEGRAM_ENABLED,
        "automatic_execution": False,
        "real_trading_authorized": False,
    }


def _scan_worker():
    logger.info("SCAN WORKER START")

    try:
        result = run_scan()

        # Las notificaciones se envían al terminar el análisis.
        # Si Telegram falla, el análisis no se pierde.
        telegram_status = send_telegram_notifications(result)

        result["telegram_alerts_enabled"] = TELEGRAM_ENABLED
        result["telegram_notification_status"] = telegram_status

        with state_lock:
            scan_state.update(result)
            scan_state["status"] = "completed"
            scan_state["finished_at"] = datetime.now(
                timezone.utc
            ).isoformat()

        logger.info("SCAN WORKER COMPLETED")

    except Exception as exc:
        logger.exception("SCAN WORKER PYTHON ERROR")

        with state_lock:
            scan_state["status"] = "error"
            scan_state["error"] = str(exc)
            scan_state["finished_at"] = datetime.now(
                timezone.utc
            ).isoformat()


def start_scan():
    with state_lock:
        if scan_state["status"] == "running":
            return False

        enabled_assets = [
            asset
            for asset, settings in ASSETS.items()
            if settings.get("enabled", False)
        ]

        scan_state.update({
            "status": "running",
            "scan_id": str(uuid4()),
            "started_at": datetime.now(
                timezone.utc
            ).isoformat(),
            "finished_at": None,
            "analyses_completed": 0,
            "total_analyses": len(enabled_assets) * 2,
            "results": [],
            "error": None,
            "telegram_alerts_enabled": TELEGRAM_ENABLED,
            "telegram_notification_status": "pending",
        })

    # Evita reutilizar gráficos de un escaneo anterior.
    with chart_data_lock:
        telegram_chart_data.clear()

    try:
        logger.info("SCAN REQUEST RECEIVED")

        thread = threading.Thread(
            target=_scan_worker,
            daemon=True,
            name="trading-scan-worker",
        )

        thread.start()

        logger.info("SCAN THREAD STARTED")

        return True

    except Exception as exc:
        logger.exception("SCAN THREAD START ERROR")

        with state_lock:
            scan_state["status"] = "error"
            scan_state["error"] = str(exc)
            scan_state["finished_at"] = datetime.now(
                timezone.utc
            ).isoformat()

        return False


@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "name": "Trading Bot",
        "version": BOT_VERSION,
        "status": "online",
        "mode": "PAPER_ONLY",
        "automatic_execution": False,
        "real_trading_authorized": False,
        "telegram_alerts_enabled": TELEGRAM_ENABLED,
    })


@app.route("/health", methods=["GET"])
def health():
    return jsonify({
        "status": "healthy",
        "version": BOT_VERSION,
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),
        "mode": "PAPER_ONLY",
        "telegram_alerts_enabled": TELEGRAM_ENABLED,
    })


@app.route("/diagnostics", methods=["GET"])
def diagnostics():
    return jsonify({
        "python_version": sys.version,
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "pandas_version": pd.__version__,
        "numpy_version": np.__version__,
        "mode": "PAPER_ONLY",
        "telegram_alerts_enabled": TELEGRAM_ENABLED,
    })


@app.route("/scan", methods=["GET"])
def scan():
    started = start_scan()

    with state_lock:
        response = dict(scan_state)

    response["scan_started"] = started
    response["automatic_execution"] = False
    response["real_trading_authorized"] = False

    return jsonify(response), 202 if started else 200


@app.route("/scan/status", methods=["GET"])
def scan_status():
    with state_lock:
        response = dict(scan_state)

    response["automatic_execution"] = False
    response["real_trading_authorized"] = False

    return jsonify(response)


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=5000,
    )
