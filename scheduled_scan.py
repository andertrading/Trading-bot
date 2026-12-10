"""Scheduled research-signal scanner.

This entry point is intended for a single scheduled GitHub Actions job.
It never places orders and does not access the user's broker account.
"""

from __future__ import annotations

import argparse
import logging
import os
from datetime import datetime, timezone

import Bot
from config import SIGNAL_ALERTS_ENABLED, STRATEGY_VALIDATED
from data_engine import (
    signal_expiry_at,
    next_expected_completed_bar_timestamp,
)
from signal_lifecycle import (
    UpstashSignalStateStore,
    advance_signal,
    build_signal_record,
    make_signal_id,
)
from paper_forward import (
    new_paper_state,
    paper_summary,
    paper_portfolio_snapshot,
    process_signal_bar,
    new_bar_admission_context,
    prune_terminal_processed_bars,
    discard_equity_history_cache,
    TERMINAL_PAPER_TRADE_STATUSES,
)


logger = logging.getLogger("scheduled_scan")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

# The daily book is operational reference; 15m is a separate research-only book.
PAPER_LEDGER_KEYS_BY_TIMEFRAME = {
    "1d": ("paper_forward_1d", "paper_forward_1d_verified"),
    "15m": ("paper_forward_15m", "paper_forward_15m_verified"),
}
LEGACY_SHARED_PAPER_LEDGER_KEYS = (
    "paper_forward",
    "paper_forward_verified",
)


def _legacy_shared_paper_has_history(state: dict) -> bool:
    """Refuse to split any non-pristine legacy book without verified migration."""
    for ledger_key in LEGACY_SHARED_PAPER_LEDGER_KEYS:
        ledger = state.get(ledger_key)
        if ledger is None:
            continue
        if not isinstance(ledger, dict):
            return True
        # Compare the complete object, not just known accounting fields. This
        # also catches older caches, changed peak equity, unknown metadata and
        # archive references that a narrower field-by-field check could miss.
        if ledger != new_paper_state(Bot.INITIAL_CAPITAL_USD):
            return True
    return False


def _send_signal_report(scan_result: dict, candidate: dict, signal: dict) -> bool:
    """Send production alerts only for individually admitted daily REAL candidates.

    The global strategy switch is not an override for per-candidate validation.
    M15 remains a research/lab timeframe and cannot emit operational alerts.
    """
    if (
        not Bot.is_operational_alert_candidate(candidate)
        or STRATEGY_VALIDATED is not True
    ):
        logger.warning(
            "OPERATIONAL ALERT BLOCKED | %s | %s | candidate admission incomplete",
            candidate.get("asset") if isinstance(candidate, dict) else "UNKNOWN",
            candidate.get("timeframe") if isinstance(candidate, dict) else "UNKNOWN",
        )
        return False

    report_candidate = dict(candidate)
    report_candidate["expires_at"] = signal["expires_at"]
    report_candidate["generated_at"] = signal.get("generated_at")
    report_candidate["signal_id"] = signal["signal_id"]
    report_candidate["strategy_validated"] = STRATEGY_VALIDATED

    report_scan = dict(scan_result)
    report_scan.update({
        "technical_candidates_found": 1,
        "candidates_blocked": 0,
        "validated_candidates": 1,
        "no_trade_count": 0,
        "results": [report_candidate],
    })

    messages = Bot.build_telegram_messages(report_scan)
    if len(messages) < 2:
        logger.error("No se pudo construir el informe Telegram para %s", signal["signal_id"])
        return False

    # Telegram photo captions are limited to 1024 characters. Send the full
    # report as text first so expiry, entry window and risk warnings cannot be
    # silently truncated by the photo-caption limit.
    if not Bot.send_telegram_message(messages[1]):
        logger.error(
            "No se pudo enviar el informe completo para %s",
            signal["signal_id"],
        )
        return False

    try:
        chart = Bot.generate_candidate_chart(report_candidate)
    except Exception:
        logger.exception(
            "No se pudo generar el gráfico para %s; el informe completo ya se envió",
            signal["signal_id"],
        )
        return True

    if chart is not None:
        caption = (
            "📈 <b>Gráfico técnico</b> · "
            f"<b>{Bot.escape_html(candidate.get('asset', 'N/D'))}</b> · "
            f"{Bot.escape_html(candidate.get('timeframe', 'N/D'))}\n"
            "El informe completo se ha enviado en el mensaje anterior."
        )
        try:
            if not Bot.send_telegram_photo(chart, caption):
                logger.warning(
                    "No se pudo enviar el gráfico para %s; el informe completo ya se envió",
                    signal["signal_id"],
                )
        except Exception:
            logger.exception(
                "Falló el envío del gráfico para %s; el informe completo ya se envió",
                signal["signal_id"],
            )

    return True


def _lifecycle_message(signal: dict, event: str) -> str:
    asset = signal.get("asset", "N/D")
    timeframe = signal.get("timeframe", "N/D")
    expiry = signal.get("expires_at", "N/D")
    signal_id = str(signal.get("signal_id", "N/D"))[:12]
    signal_id_line = f"ID: <code>{signal_id}</code>\n"

    messages = {
        "SIGNAL_EXPIRED": (
            "⌛ <b>SEÑAL CADUCADA — NO OPERAR</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"📌 <b>{asset}</b> | {timeframe}\n"
            f"{signal_id_line}"
            f"Caducidad: <code>{expiry}</code>\n"
            "Ha terminado la ventana de entrada de esta señal. "
            "No abras una nueva operación con esta alerta. "
            "Esto no es una instrucción para cerrar una posición ya abierta; "
            "el bot no puede saber si ejecutaste manualmente."
        ),
        "SIGNAL_ENTRY_ZONE_INVALIDATED": (
            "⚠️ <b>PRECIO FUERA DE LA ZONA DE ENTRADA</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"📌 <b>{asset}</b> | {timeframe}\n"
            f"{signal_id_line}"
            "El precio ya no conserva el riesgo/recompensa mínimo ni la "
            "distancia de seguridad prevista hasta el stop. No abrir una "
            "nueva entrada. Esto no ordena cerrar una posición existente."
        ),
        "SIGNAL_INVALIDATED": (
            "⚠️ <b>SEÑAL INVALIDADA</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"📌 <b>{asset}</b> | {timeframe}\n"
            f"{signal_id_line}"
            "Las condiciones técnicas que originaron la señal ya no se cumplen. "
            "No abrir una nueva operación basándose en esta alerta."
        ),
        "SIGNAL_INVALIDATED_STOP_LEVEL": (
            "🛑 <b>NIVEL DE INVALIDACIÓN ALCANZADO</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"📌 <b>{asset}</b> | {timeframe}\n"
            f"{signal_id_line}"
            "El precio ha alcanzado el stop técnico de referencia. "
            "La hipótesis queda invalidada. Esto no confirma si abriste "
            "una operación ni si tu stop se ejecutó."
        ),
        "TARGET_LEVEL_REACHED": (
            "🎯 <b>OBJETIVO TÉCNICO ALCANZADO</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"📌 <b>{asset}</b> | {timeframe}\n"
            f"{signal_id_line}"
            "El mercado ha alcanzado el objetivo de referencia. "
            "La señal deja de ser una nueva entrada. No podemos saber "
            "si entraste ni calcular el resultado de una posición."
        ),
    }
    return messages.get(event, "")


def _pending_notification_events(signal: dict) -> list[str]:
    """Return queued lifecycle events, including the legacy single-event field."""
    queued = signal.get("pending_notification_events")
    events = list(queued) if isinstance(queued, list) else []
    legacy = signal.get("pending_notification_event")
    if legacy and legacy not in events:
        events.insert(0, legacy)
    return events


def _set_pending_notification_events(signal: dict, events: list[str]) -> dict:
    updated = dict(signal)
    # Keep the first item in the legacy field for old readers and pruning logic.
    updated["pending_notification_events"] = list(events)
    updated["pending_notification_event"] = events[0] if events else None
    return updated


def _notify_lifecycle_event(store, signal: dict, event: str, alerts_enabled: bool):
    if not alerts_enabled or not signal.get("alert_sent"):
        return signal

    message = _lifecycle_message(signal, event)
    if not message:
        return signal

    pending = _pending_notification_events(signal)
    if Bot.send_telegram_message(message):
        if event in pending:
            pending.remove(event)
        updated = _set_pending_notification_events(signal, pending)
        updated["last_notification_event"] = event
        updated["last_notification_at"] = datetime.now(timezone.utc).isoformat()
        store.update(updated)
        return updated

    if event not in pending:
        pending.append(event)
    updated = _set_pending_notification_events(signal, pending)
    store.update(updated)
    return updated


def _retry_pending_notifications(store, state: dict, timeframe: str, alerts_enabled: bool):
    """Retry pending Telegram events and refresh the in-memory snapshot.

    The scan loop below consumes this same state snapshot. Keeping it in sync
    with successful retries prevents an old pending event from being written
    back to storage when the signal is updated later in the same scan.
    """
    for stored_signal in list(state["signals"].values()):
        if stored_signal.get("timeframe") != timeframe:
            continue
        pending_events = _pending_notification_events(stored_signal)
        if pending_events and stored_signal.get("alert_sent") and alerts_enabled:
            updated = stored_signal
            # Preserve event order. If Telegram is unavailable, leave this and
            # all later events queued for the next scheduled scan.
            for pending_event in pending_events:
                previous_count = len(_pending_notification_events(updated))
                updated = _notify_lifecycle_event(
                    store, updated, pending_event, alerts_enabled
                )
                remaining = _pending_notification_events(updated)
                if pending_event in remaining or len(remaining) >= previous_count:
                    break
            state["signals"][stored_signal["signal_id"]] = updated
    return state


def _parse_utc_cursor(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a timezone-aware timestamp")
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _matches_stored_signal(candidate, signal):
    timestamp = candidate.get("data_timestamp")
    if not timestamp:
        return False
    try:
        candidate_id = make_signal_id(
            candidate["asset"], candidate["timeframe"], timestamp,
            candidate.get("direction") or "LONG",
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return candidate_id == signal["signal_id"] and all(
        candidate.get(field) == signal.get(field)
        for field in ("entry_reference", "stop", "target")
    )


def _first_available_bar_timestamp(current):
    bars = current.get("paper_bars")
    if not isinstance(bars, list) or not bars:
        # Legacy adapters may expose only the latest completed candle. Use
        # that timestamp for the same gap check rather than treating an empty
        # history as proof that no gap exists.
        fallback = current.get("data_timestamp")
        return (
            _parse_utc_cursor(fallback, "paper data timestamp")
            if fallback else None
        )
    timestamps = [
        _parse_utc_cursor(bar.get("timestamp"), "paper bar timestamp")
        for bar in bars
        if isinstance(bar, dict)
    ]
    return min(timestamps) if timestamps else None


def _paper_replay_cursor(signal, paper_states):
    """Return the earliest effective cursor across both isolated PAPER ledgers."""
    signal_id = str(signal.get("signal_id") or "")
    baseline = _parse_utc_cursor(
        signal.get("data_timestamp") or signal.get("generated_at"),
        "signal data timestamp",
    )
    # The signal's original candle is only the fallback when either
    # isolated ledger has never recorded progress. Once both ledgers have
    # cursors, compare the provider's history against the slower ledger;
    # keeping the original baseline in the minimum would report a permanent
    # false gap after both ledgers had already advanced.
    cursors = []
    for paper_state in paper_states:
        processed = paper_state.get("processed_bars", {}).get(signal_id)
        if not processed:
            return baseline
        cursors.append(max(
            baseline,
            _parse_utc_cursor(processed, "paper processed-bar cursor"),
        ))
    return min(cursors) if cursors else baseline


def _bar_history_has_gap_after_cursor(current, asset, timeframe, cursor):
    """Fail closed on gaps anywhere in the returned completed-bar sequence."""
    bars = current.get("paper_bars")
    if not isinstance(bars, list) or not bars:
        # Legacy adapters may expose only the latest completed candle.
        latest = current.get("data_timestamp")
        if not latest:
            return False
        timestamps = [_parse_utc_cursor(latest, "paper data timestamp")]
    else:
        timestamps = [
            _parse_utc_cursor(bar.get("timestamp"), "paper bar timestamp")
            for bar in bars
            if isinstance(bar, dict)
        ]
        if not timestamps:
            latest = current.get("data_timestamp")
            if not latest:
                return False
            timestamps = [_parse_utc_cursor(latest, "paper data timestamp")]

    try:
        ordered_timestamps = sorted(set(timestamps))
        expected = next_expected_completed_bar_timestamp(
            asset, timeframe, cursor
        ).to_pydatetime()
        for timestamp in ordered_timestamps:
            if timestamp <= cursor or timestamp < expected:
                continue
            if timestamp > expected:
                return True
            expected = next_expected_completed_bar_timestamp(
                asset, timeframe, timestamp
            ).to_pydatetime()

        # data_timestamp is the provider's newest completed candle. If it is
        # newer than the final serialized bar, the returned replay history is
        # truncated at the tail; if it is older, the payload is inconsistent.
        reported_latest = current.get("data_timestamp")
        if reported_latest and isinstance(bars, list) and bars:
            reported_latest = _parse_utc_cursor(
                reported_latest, "paper data timestamp"
            )
            final_bar = ordered_timestamps[-1]
            if reported_latest < final_bar:
                return True
            if reported_latest > final_bar:
                expected_after_final = next_expected_completed_bar_timestamp(
                    asset, timeframe, final_bar
                ).to_pydatetime()
                if reported_latest >= expected_after_final:
                    return True
    except (TypeError, ValueError, OverflowError):
        return True
    return False


def _paper_replay_has_history_gap(signal, current, paper_states, timeframe):
    """Check every returned PAPER candle against the shared replay cursor."""
    return _bar_history_has_gap_after_cursor(
        current,
        signal.get("asset"),
        timeframe,
        _paper_replay_cursor(signal, paper_states),
    )


def _lifecycle_replay_has_history_gap(signal, current, timeframe):
    """Check every returned lifecycle candle against its independent cursor."""
    baseline = _parse_utc_cursor(
        signal.get("data_timestamp") or signal.get("generated_at"),
        "signal data timestamp",
    )
    cursor = baseline
    if signal.get("last_market_data_timestamp"):
        cursor = max(
            cursor,
            _parse_utc_cursor(
                signal["last_market_data_timestamp"],
                "signal market-data cursor",
            ),
        )
    return _bar_history_has_gap_after_cursor(
        current, signal.get("asset"), timeframe, cursor
    )


def run_scheduled_scan(timeframe: str) -> dict:
    if timeframe not in {"15m", "1d"}:
        raise ValueError("Temporalidad no admitida: use 15m o 1d")

    # Only the production daily book may emit operational Telegram alerts.
    # The 15m ledger is research-only even after the daily strategy is validated.
    alerts_enabled = bool(
        timeframe == "1d" and SIGNAL_ALERTS_ENABLED and STRATEGY_VALIDATED
    )
    if timeframe == "1d" and SIGNAL_ALERTS_ENABLED and not STRATEGY_VALIDATED:
        logger.warning(
            "TELEGRAM ALERTS HELD | strategy has not passed the validation gate"
        )
    if alerts_enabled and not Bot.TELEGRAM_ENABLED:
        raise RuntimeError(
            "SIGNAL_ALERTS_ENABLED está activo, pero faltan TELEGRAM_TOKEN/TELEGRAM_CHAT_ID"
        )

    state_url = os.getenv("UPSTASH_REDIS_REST_URL", "")
    state_token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "")
    store = UpstashSignalStateStore(state_url, state_token)

    now = datetime.now(timezone.utc)
    state = store.load()
    if _legacy_shared_paper_has_history(state):
        raise RuntimeError(
            "LEGACY_SHARED_PAPER_MIGRATION_REQUIRED: the previous shared PAPER "
            "ledger contains history. It has been preserved unchanged; automatic "
            "splitting is blocked until a verified per-timeframe migration is prepared."
        )
    store.prune(now=now, retention_days=180, max_terminal_records=10000)
    state = store.load()
    paper_ledger_key, verified_paper_ledger_key = PAPER_LEDGER_KEYS_BY_TIMEFRAME[timeframe]
    paper_state = state.get(paper_ledger_key)
    verified_paper_state = state.get(verified_paper_ledger_key)
    paper_assets = {
        str(signal.get("asset", "")).upper()
        for signal in state.get("signals", {}).values()
        if signal.get("timeframe") == timeframe
        and signal.get("monitor_status", "ACTIVE") == "ACTIVE"
    }
    for ledger in (paper_state, verified_paper_state):
        if isinstance(ledger, dict):
            paper_assets.update(
                str(trade.get("asset", "")).upper()
                for trade in ledger.get("trades", {}).values()
                if trade.get("timeframe") == timeframe
                and trade.get("status") in {"WAITING", "OPEN"}
                and trade.get("asset")
            )
    paper_assets.discard("")
    if paper_state is None:
        paper_state = new_paper_state()
    else:
        # Never silently reset a malformed persisted paper ledger.
        paper_portfolio_snapshot(
            paper_state,
            expected_initial_capital_usd=Bot.INITIAL_CAPITAL_USD,
        )
    if verified_paper_state is None:
        verified_paper_state = new_paper_state()
    else:
        paper_portfolio_snapshot(
            verified_paper_state,
            expected_initial_capital_usd=Bot.INITIAL_CAPITAL_USD,
        )

    scan_result = Bot.run_scan(
        timeframes=[timeframe],
        include_paper_bars=True,
        paper_assets=sorted(paper_assets),
        # Operational candidate risk/cash checks must use the verified ledger;
        # gross-only history remains a separate diagnostic stream.
        paper_portfolio_state=verified_paper_state,
    )
    results = scan_result.get("results", [])
    by_asset = {
        item.get("asset"): item
        for item in results
        if isinstance(item, dict) and item.get("timeframe") == timeframe
    }

    paper_bars_processed = 0
    verified_paper_bars_processed = 0
    paper_replay_gaps = 0
    lifecycle_replay_gaps = 0
    replay_gap_assets = set()

    # Collect every signal/bar pair first. Replaying all bars for one signal
    # before moving to the next can let a later exit release capital for an
    # earlier entry on another signal (look-ahead across the portfolio).
    paper_bar_events = []
    for stored_signal in list(state["signals"].values()):
        if stored_signal.get("timeframe") != timeframe:
            continue
        signal_id = str(stored_signal.get("signal_id") or "")
        if not signal_id:
            raise ValueError("stored paper signal is missing signal_id")
        diagnostic_trade = paper_state.get("trades", {}).get(signal_id)
        verified_trade = verified_paper_state.get("trades", {}).get(signal_id)
        # A signal is fully terminal only when both isolated ledgers agree
        # that no further bar can change its trade. Keep processing if either
        # ledger is missing or still WAITING/OPEN.
        if (
            isinstance(diagnostic_trade, dict)
            and isinstance(verified_trade, dict)
            and diagnostic_trade.get("status") in TERMINAL_PAPER_TRADE_STATUSES
            and verified_trade.get("status") in TERMINAL_PAPER_TRADE_STATUSES
        ):
            continue
        current = by_asset.get(stored_signal.get("asset"))
        if not current or current.get("data_valid") is not True:
            # An active signal without validated market history is also a
            # portfolio-wide replay gap. Skipping only this asset would let
            # other assets advance shared cash/risk beyond an unknown candle.
            paper_replay_gaps += 1
            replay_gap_assets.add(str(stored_signal.get("asset", "")).upper())
            logger.error(
                "PAPER REPLAY HELD | %s | active asset has no valid market history",
                signal_id,
            )
            continue
        if _paper_replay_has_history_gap(
            stored_signal,
            current,
            (paper_state, verified_paper_state),
            timeframe,
        ):
            paper_replay_gaps += 1
            replay_gap_assets.add(str(stored_signal.get("asset", "")).upper())
            logger.error(
                "PAPER REPLAY HELD | %s | provider history starts after the next expected candle",
                signal_id,
            )
            continue
        required_bar_fields = (
            "data_timestamp", "last_open", "last_high", "last_low", "last_price"
        )
        if not all(current.get(field) is not None for field in required_bar_fields):
            continue

        bars = current.get("paper_bars")
        if not isinstance(bars, list) or not bars:
            # Compatibility for older scan adapters and unit-test fixtures.
            bars = [{
                "timestamp": current["data_timestamp"],
                "open": current["last_open"],
                "high": current["last_high"],
                "low": current["last_low"],
                "close": current["last_price"],
            }]
        signal_id = str(stored_signal.get("signal_id") or "")
        if not signal_id:
            raise ValueError("stored paper signal is missing signal_id")
        paper_replay_cursor = _paper_replay_cursor(
            stored_signal, (paper_state, verified_paper_state)
        )
        for completed_bar in bars:
            if not isinstance(completed_bar, dict):
                raise ValueError("completed paper bar must be a dictionary")
            raw_timestamp = completed_bar.get("timestamp")
            if not isinstance(raw_timestamp, str) or not raw_timestamp.strip():
                raise ValueError("completed paper bar is missing its timestamp")
            try:
                parsed_timestamp = datetime.fromisoformat(
                    raw_timestamp.strip().replace("Z", "+00:00")
                )
            except ValueError as exc:
                raise ValueError("completed paper bar timestamp is invalid") from exc
            if parsed_timestamp.tzinfo is None:
                raise ValueError("completed paper bar timestamp must include a timezone")
            if parsed_timestamp.astimezone(timezone.utc) <= paper_replay_cursor:
                continue
            paper_bar_events.append((
                parsed_timestamp.astimezone(timezone.utc),
                signal_id,
                stored_signal,
                completed_bar,
            ))

    # A missing history segment for any active signal makes the shared
    # portfolio timeline incomplete. Do not advance other assets past that
    # point: their later fills/exits could otherwise change cash and risk
    # before the missing asset is replayed on a subsequent scheduler run.
    if paper_replay_gaps:
        logger.error(
            "PAPER PORTFOLIO REPLAY HELD | %s | unresolved history gaps",
            ", ".join(sorted(replay_gap_assets)),
        )
        paper_bar_events = []

    # Stable signal-ID tie-breaker makes same-candle admission deterministic.
    paper_bar_events.sort(key=lambda event: (event[0], event[1]))
    current_bar_timestamp = None
    paper_admission_context = None
    verified_admission_context = None

    for bar_timestamp, signal_id, stored_signal, completed_bar in paper_bar_events:
        if bar_timestamp != current_bar_timestamp:
            current_bar_timestamp = bar_timestamp
            timestamp_text = bar_timestamp.isoformat()
            # Freeze pre-bar risk and cash for the whole candle batch. Positions
            # that close on this candle cannot fund another entry on that same
            # candle; newly opened positions also consume capacity until the
            # next completed bar, even if they hit target intrabar.
            paper_admission_context = new_bar_admission_context(
                paper_state, timestamp_text
            )
            verified_admission_context = new_bar_admission_context(
                verified_paper_state, timestamp_text
            )

        paper_risk = stored_signal.get("provisional_risk_pct")
        try:
            paper_risk = float(paper_risk) if paper_risk is not None else 0.0
        except (TypeError, ValueError, OverflowError):
            paper_risk = 0.0

        previous_bar = paper_state.get("processed_bars", {}).get(signal_id)
        process_signal_bar(
            paper_state,
            stored_signal,
            completed_bar,
            risk_fraction=paper_risk,
            admission_context=paper_admission_context,
        )
        if paper_state.get("processed_bars", {}).get(signal_id) != previous_bar:
            paper_bars_processed += 1

        previous_verified_bar = verified_paper_state.get("processed_bars", {}).get(
            signal_id
        )
        process_signal_bar(
            verified_paper_state,
            stored_signal,
            completed_bar,
            risk_fraction=paper_risk,
            require_verified_costs=True,
            admission_context=verified_admission_context,
        )
        if (
            verified_paper_state.get("processed_bars", {}).get(signal_id)
            != previous_verified_bar
        ):
            verified_paper_bars_processed += 1

    # A cursor is removable only when the same signal is terminal in both
    # isolated ledgers. Missing or still-active counterpart records are kept.
    fully_terminal_signal_ids = {
        signal_id
        for signal_id, diagnostic_trade in paper_state.get("trades", {}).items()
        if isinstance(diagnostic_trade, dict)
        and diagnostic_trade.get("status") in TERMINAL_PAPER_TRADE_STATUSES
        and isinstance(verified_paper_state.get("trades", {}).get(signal_id), dict)
        and verified_paper_state["trades"][signal_id].get("status")
        in TERMINAL_PAPER_TRADE_STATUSES
    }
    prune_terminal_processed_bars(paper_state, fully_terminal_signal_ids)
    prune_terminal_processed_bars(verified_paper_state, fully_terminal_signal_ids)
    # Migrate legacy persisted states away from the obsolete, unbounded cache.
    discard_equity_history_cache(paper_state)
    discard_equity_history_cache(verified_paper_state)
    store.update_paper_states(paper_state, verified_paper_state, timeframe=timeframe)
    transitions = 0
    retried_alerts = 0

    # Retry pending events first and refresh the in-memory snapshot so a
    # successful retry cannot be overwritten by stale state later this scan.
    pending_lifecycle_before = sum(
        len(_pending_notification_events(signal))
        for signal in state["signals"].values()
        if signal.get("timeframe") == timeframe and signal.get("alert_sent")
    )
    state = _retry_pending_notifications(store, state, timeframe, alerts_enabled)
    pending_lifecycle_after = sum(
        len(_pending_notification_events(signal))
        for signal in state["signals"].values()
        if signal.get("timeframe") == timeframe and signal.get("alert_sent")
    )
    lifecycle_notifications_retried = max(
        0, pending_lifecycle_before - pending_lifecycle_after
    )

    # Continue monitoring price levels even after the entry window expires
    # or technical conditions invalidate the setup. The bot cannot know
    # whether the user entered manually.
    for stored_signal in list(state["signals"].values()):
        if (
            stored_signal.get("timeframe") != timeframe
            or stored_signal.get("monitor_status", "ACTIVE") != "ACTIVE"
            or stored_signal.get("status") not in {"PENDING", "EXPIRED", "INVALIDATED"}
        ):
            continue

        current = by_asset.get(stored_signal.get("asset"))
        data_is_valid = bool(current and current.get("data_valid") is True)
        lifecycle_history_gap = bool(
            data_is_valid
            and _lifecycle_replay_has_history_gap(
                stored_signal, current, timeframe
            )
        )
        if lifecycle_history_gap:
            lifecycle_replay_gaps += 1
            replay_gap_assets.add(str(stored_signal.get("asset", "")).upper())
            logger.error(
                "SIGNAL LIFECYCLE REPLAY HELD | %s | provider history starts after the next expected candle",
                stored_signal.get("signal_id"),
            )

        updated, event = advance_signal(
            stored_signal,
            now,
            latest_price=(
                None if lifecycle_history_gap
                else current.get("last_price") if data_is_valid else None
            ),
            conditions_valid=(
                current.get("action") == "BUY CANDIDATE"
                if data_is_valid and not lifecycle_history_gap
                and stored_signal.get("status") == "PENDING"
                else True
            ),
            latest_high=(
                current.get("last_high")
                if data_is_valid and not lifecycle_history_gap else None
            ),
            latest_low=(
                current.get("last_low")
                if data_is_valid and not lifecycle_history_gap else None
            ),
            latest_data_timestamp=(
                current.get("data_timestamp")
                if data_is_valid and not lifecycle_history_gap else None
            ),
            completed_bars=(
                [] if lifecycle_history_gap else (
                    current.get("paper_bars")
                    if data_is_valid and isinstance(current.get("paper_bars"), list)
                    else None
                )
            ),
        )

        if event:
            pending_events = _pending_notification_events(updated)
            if event not in pending_events:
                pending_events.append(event)
            updated = _set_pending_notification_events(updated, pending_events)
            store.update(updated)
            transitions += 1
            if updated.get("alert_sent"):
                # Do not send a newer event ahead of an older queued event.
                if alerts_enabled and pending_events and pending_events[0] == event:
                    updated = _notify_lifecycle_event(
                        store, updated, event, alerts_enabled
                    )
            else:
                updated = _set_pending_notification_events(updated, [])
                store.update(updated)
            continue

        if updated != stored_signal:
            store.update(updated)

        # Retry an unsent initial alert only while the entry window is open
        # and the same opportunity remains valid.
        if (
            updated.get("status") == "PENDING"
            and alerts_enabled
            and data_is_valid
            and not lifecycle_history_gap
            and not paper_replay_gaps
            and str(updated.get("asset", "")).upper() not in replay_gap_assets
            and not updated.get("alert_sent")
            and current.get("action") == "BUY CANDIDATE"
            and _matches_stored_signal(current, updated)
        ):
            if _send_signal_report(scan_result, current, updated):
                updated["alert_sent"] = True
                updated["alert_sent_at"] = now.isoformat()
                store.update(updated)
                retried_alerts += 1

    # Create one stable signal per asset/timeframe/candle. Repeated scans of
    # the same completed candle cannot send duplicate initial alerts.
    created = 0
    sent = 0
    stale_candidates_skipped = 0
    for candidate in results:
        if (
            candidate.get("action") != "BUY CANDIDATE"
            or candidate.get("data_valid") is not True
        ):
            continue
        if paper_replay_gaps:
            logger.error(
                "NEW SIGNAL HELD | %s | shared PAPER portfolio replay is incomplete",
                candidate.get("asset"),
            )
            continue
        if str(candidate.get("asset", "")).upper() in replay_gap_assets:
            logger.error(
                "NEW SIGNAL HELD | %s | unresolved historical replay gap",
                candidate.get("asset"),
            )
            continue

        expiry = signal_expiry_at(
            candidate["asset"],
            timeframe,
            generated_at=now,
            data_timestamp=candidate.get("data_timestamp"),
            validity_bars=2,
        )
        if expiry <= now:
            stale_candidates_skipped += 1
            logger.warning(
                "STALE CANDIDATE NOT SENT | %s | %s | expiry=%s",
                candidate.get("asset"),
                timeframe,
                expiry.isoformat(),
            )
            continue

        signal = build_signal_record(
            candidate,
            now,
            expires_at=expiry,
        )

        if not store.upsert(signal):
            continue

        created += 1
        if alerts_enabled and _send_signal_report(scan_result, candidate, signal):
            signal["alert_sent"] = True
            signal["alert_sent_at"] = now.isoformat()
            store.update(signal)
            sent += 1

    valid_data_assets = []
    market_closed_without_data = []
    invalid_data_assets = []
    for asset, result in sorted(by_asset.items()):
        if result.get("data_valid") is True:
            valid_data_assets.append(asset)
        elif result.get("market_closed") is True:
            market_closed_without_data.append(asset)
        else:
            invalid_data_assets.append(asset)

    summary = {
        "timeframe": timeframe,
        "analyses_completed": scan_result.get("analyses_completed", 0),
        "data_valid_count": len(valid_data_assets),
        "data_valid_assets": valid_data_assets,
        "data_invalid_assets": invalid_data_assets,
        "market_closed_without_data_assets": market_closed_without_data,
        "technical_candidates_found": scan_result.get("technical_candidates_found", 0),
        "signals_created": created,
        "lifecycle_transitions": transitions,
        "alerts_sent": sent,
        "alerts_retried": retried_alerts,
        "lifecycle_notifications_retried": lifecycle_notifications_retried,
        "stale_candidates_skipped": stale_candidates_skipped,
        "paper_bars_processed": paper_bars_processed,
        "verified_paper_bars_processed": verified_paper_bars_processed,
        "paper_replay_gaps": paper_replay_gaps,
        "lifecycle_replay_gaps": lifecycle_replay_gaps,
        "replay_gap_assets": sorted(replay_gap_assets),
        "paper_forward": paper_summary(paper_state),
        "paper_forward_verified": paper_summary(verified_paper_state),
        "alerts_enabled": alerts_enabled,
        "automatic_execution": False,
        "real_trading_authorized": False,
    }
    logger.info("SCHEDULED SCAN SUMMARY | %s", summary)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeframe", choices=("15m", "1d"), required=True)
    args = parser.parse_args()
    run_scheduled_scan(args.timeframe)


if __name__ == "__main__":
    main()
