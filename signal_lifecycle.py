"""Persistent, execution-free lifecycle primitives for research signals.

This module never opens, closes, or infers a broker position. A signal is an
analysis opportunity only; price milestones are market observations.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import threading
from urllib.parse import quote, urlparse

import requests
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from config import (
    EXECUTION_RR_TOLERANCE,
    MAX_HOLD_BARS_BY_TIMEFRAME,
    MIN_EXECUTION_RR,
    MIN_REMAINING_RISK_FRACTION,
)


SCHEMA_VERSION = 1
TERMINAL_STATUSES = {"EXPIRED", "INVALIDATED", "TARGET_REACHED"}


def _as_utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        value = datetime.fromisoformat(text)
    if not isinstance(value, datetime):
        raise TypeError("timestamp must be a datetime or ISO-8601 string")
    if value.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return value.astimezone(timezone.utc)


def _positive_number(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a finite positive number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be a finite positive number") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be a finite positive number")
    return number

def _policy_number(value: Any, field: str, *, maximum: float | None = None) -> float:
    """Parse a finite positive policy value without accepting booleans."""
    number = _positive_number(value, field)
    if maximum is not None and number > maximum:
        raise ValueError(f"{field} must be in (0, {maximum}]")
    return number


def _positive_integer(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive integer")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be a positive integer") from exc
    if not math.isfinite(number) or number < 1 or not number.is_integer():
        raise ValueError(f"{field} must be a positive integer")
    return int(number)


def make_signal_id(asset: str, timeframe: str, candle_timestamp: str,
                   direction: str = "LONG") -> str:
    """Stable ID: rerunning the same candle cannot create a new signal."""
    parts = (asset.strip().upper(), timeframe.strip().lower(),
             _as_utc(candle_timestamp).isoformat(), direction.strip().upper())
    if not all(parts):
        raise ValueError("asset, timeframe, timestamp and direction are required")
    raw = "|".join(parts).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:20]


def build_signal_record(result: dict, generated_at: datetime | str,
                        validity_minutes: int | None = None,
                        expires_at: datetime | str | None = None) -> dict:
    """Convert a technical candidate into a time-bounded research signal.

    The caller supplies either a validated duration or an explicit calendar-aware
    expiry. This function deliberately does not invent a universal expiry window.
    """
    if not isinstance(result, dict):
        raise ValueError("result must be a dictionary")
    if result.get("action") != "BUY CANDIDATE":
        raise ValueError("only technical candidates can become signals")
    if (validity_minutes is None) == (expires_at is None):
        raise ValueError("supply exactly one of validity_minutes or expires_at")
    if validity_minutes is not None:
        if isinstance(validity_minutes, bool) or not isinstance(validity_minutes, int):
            raise ValueError("validity_minutes must be a positive integer")
        if validity_minutes <= 0:
            raise ValueError("validity_minutes must be a positive integer")

    generated = _as_utc(generated_at)
    expiry = (
        generated + timedelta(minutes=validity_minutes)
        if expires_at is None
        else _as_utc(expires_at)
    )
    if expiry <= generated:
        raise ValueError("expires_at must be later than generated_at")
    effective_validity_minutes = max(
        1, math.ceil((expiry - generated).total_seconds() / 60)
    )
    entry = _positive_number(result.get("entry_reference"), "entry_reference")
    stop = _positive_number(result.get("stop"), "stop")
    target = _positive_number(result.get("target"), "target")
    direction = str(result.get("direction") or "LONG").upper()
    if direction not in {"LONG", "SHORT"}:
        raise ValueError("direction must be LONG or SHORT")

    if direction == "LONG" and not (stop < entry < target):
        raise ValueError("LONG levels must satisfy stop < entry < target")
    if direction == "SHORT" and not (target < entry < stop):
        raise ValueError("SHORT levels must satisfy target < entry < stop")

    candle_timestamp = result.get("data_timestamp") or generated.isoformat()
    signal_id = make_signal_id(
        str(result.get("asset", "")),
        str(result.get("timeframe", "")),
        candle_timestamp,
        direction,
    )
    risk_pct = abs(entry - stop) / entry * 100
    reward_pct = abs(target - entry) / entry * 100
    minimum_rr = _policy_number(
        result.get("minimum_risk_reward", MIN_EXECUTION_RR), "minimum_risk_reward"
    )
    minimum_remaining = _policy_number(
        result.get("minimum_remaining_risk_fraction", MIN_REMAINING_RISK_FRACTION),
        "minimum_remaining_risk_fraction",
        maximum=1.0,
    )
    timeframe = str(result.get("timeframe", ""))
    if timeframe not in MAX_HOLD_BARS_BY_TIMEFRAME:
        raise ValueError("signal timeframe is unsupported for PAPER holding policy")
    raw_max_hold_bars = result.get("max_hold_bars")
    if raw_max_hold_bars is None:
        raw_max_hold_bars = MAX_HOLD_BARS_BY_TIMEFRAME[timeframe]
    max_hold_bars = _positive_integer(raw_max_hold_bars, "max_hold_bars")

    signal_bar_fields = {
        "open": result.get("last_open"),
        "high": result.get("last_high"),
        "low": result.get("last_low"),
        "close": result.get("last_price"),
    }
    signal_bar_evidence = None
    if all(value is not None for value in signal_bar_fields.values()):
        signal_bar_evidence = {
            "timestamp": _as_utc(candle_timestamp).isoformat(),
            **signal_bar_fields,
            "data_provider": result.get("data_provider", "unknown"),
            "price_adjustment_policy": result.get(
                "price_adjustment_policy", "unknown"
            ),
            "price_adjustment_verified": (
                result.get("price_adjustment_verified") is True
            ),
            "price_adjustment_verification_status": result.get(
                "price_adjustment_verification_status", "NOT_RECORDED"
            ),
            "price_adjustment_verification_source": result.get(
                "price_adjustment_verification_source"
            ),
            "price_adjustment_verified_at": result.get(
                "price_adjustment_verified_at"
            ),
            "currency": result.get("currency", "USD"),
        }

    record = {
        "schema_version": SCHEMA_VERSION,
        "signal_id": signal_id,
        "asset": str(result.get("asset", "")).upper(),
        "timeframe": str(result.get("timeframe", "")),
        "direction": direction,
        "status": "PENDING",
        "monitor_status": "ACTIVE",
        "generated_at": generated.isoformat(),
        "expires_at": expiry.isoformat(),
        "entry_window_closed_at": None,
        "monitoring_expires_at": (
            expiry + (
                timedelta(hours=8)
                if str(result.get("timeframe", "")) == "15m"
                else timedelta(days=90)
            )
        ).isoformat(),
        "validity_minutes": effective_validity_minutes,
        "max_hold_bars": max_hold_bars,
        "minimum_risk_reward": minimum_rr,
        "minimum_remaining_risk_fraction": minimum_remaining,
        "data_timestamp": _as_utc(candle_timestamp).isoformat(),
        "signal_bar_evidence": signal_bar_evidence,
        "entry_reference": entry,
        "stop": stop,
        "target": target,
        # Recompute from the validated levels instead of trusting a
        # caller-supplied ratio that may be stale or inconsistent.
        "risk_reward": round(reward_pct / risk_pct, 4),
        "potential_reward_pct": round(reward_pct, 4),
        "potential_risk_pct": round(risk_pct, 4),
        "data_provider": result.get("data_provider", "unknown"),
        "price_adjustment_policy": result.get(
            "price_adjustment_policy", "unknown"
        ),
        "price_adjustment_verified": (
            result.get("price_adjustment_verified") is True
        ),
        "price_adjustment_verification_status": result.get(
            "price_adjustment_verification_status", "NOT_RECORDED"
        ),
        "price_adjustment_verification_source": result.get(
            "price_adjustment_verification_source"
        ),
        "price_adjustment_verified_at": result.get(
            "price_adjustment_verified_at"
        ),
        "currency": result.get("currency", "USD"),
        "score": result.get("score"),
        "reasons": list(result.get("reasons") or []),
        "validation_reasons": list(result.get("validation_reasons") or []),
        "provisional_risk_pct": result.get("provisional_risk_pct"),
        "data_age_minutes": result.get("data_age_minutes"),
        "alert_sent": False,
        "pending_notification_event": None,
        "probability": None,
        "probability_status": "NOT_CALIBRATED",
        "position_status": "UNKNOWN",
        "last_event": "SIGNAL_CREATED",
    }
    return record


def _entry_zone_is_valid(signal: dict, price: float) -> bool:
    direction = str(signal.get("direction", "LONG")).upper()
    entry = _positive_number(signal.get("entry_reference"), "entry_reference")
    stop = _positive_number(signal.get("stop"), "stop")
    target = _positive_number(signal.get("target"), "target")
    minimum_rr = _policy_number(
        signal.get("minimum_risk_reward", MIN_EXECUTION_RR), "minimum_risk_reward"
    )
    minimum_remaining = _policy_number(
        signal.get("minimum_remaining_risk_fraction", MIN_REMAINING_RISK_FRACTION),
        "minimum_remaining_risk_fraction",
        maximum=1.0,
    )

    if direction == "LONG":
        planned_risk = entry - stop
        remaining_risk = price - stop
        reward = target - price
    elif direction == "SHORT":
        planned_risk = stop - entry
        remaining_risk = stop - price
        reward = price - target
    else:
        raise ValueError("unsupported signal direction")

    if planned_risk <= 0 or remaining_risk <= 0 or reward <= 0:
        return False

    remaining_fraction = remaining_risk / planned_risk
    current_rr = reward / remaining_risk

    return (
        remaining_fraction + 1e-9 >= minimum_remaining
        and current_rr + EXECUTION_RR_TOLERANCE >= minimum_rr
    )


def advance_signal(
    signal: dict,
    now: datetime | str,
    latest_price: float | None = None,
    conditions_valid: bool = True,
    latest_high: float | None = None,
    latest_low: float | None = None,
    latest_data_timestamp: datetime | str | None = None,
    completed_bars: list[dict] | None = None,
) -> tuple[dict, str | None]:
    """
    Advance entry validity and market-level monitoring independently.

    An expired/invalidated entry remains monitored for stop/target touches,
    because the bot cannot know whether the user entered manually. When a
    provider returns several newly completed bars after a delay, replay them
    chronologically so intermediate stop/target touches are not lost.
    """
    if not isinstance(signal, dict):
        return {}, None

    if completed_bars is not None:
        if not isinstance(completed_bars, list):
            raise ValueError("completed_bars must be a list")
        scan_time = _as_utc(now)
        replay_cursor_values = [
            signal.get("data_timestamp"),
            signal.get("last_market_data_timestamp"),
        ]
        replay_cursor_values = [value for value in replay_cursor_values if value]
        replay_cursor = (
            max(_as_utc(value) for value in replay_cursor_values)
            if replay_cursor_values else None
        )
        ordered_bars = []
        for bar in completed_bars:
            if not isinstance(bar, dict):
                raise ValueError("completed market bar must be a dictionary")
            bar_time = _as_utc(bar.get("timestamp"))
            # Never process a bar whose timestamp is ahead of the scan clock.
            if bar_time > scan_time:
                continue
            if replay_cursor is not None and bar_time <= replay_cursor:
                continue
            ordered_bars.append((bar_time, bar))
        ordered_bars.sort(key=lambda item: item[0])
        replayed = dict(signal)
        for index, (bar_time, bar) in enumerate(ordered_bars):
            is_latest_bar = index == len(ordered_bars) - 1
            replayed, replay_event = advance_signal(
                replayed,
                scan_time if is_latest_bar else bar_time,
                latest_price=bar.get("close"),
                conditions_valid=(
                    conditions_valid if is_latest_bar else True
                ),
                latest_high=bar.get("high"),
                latest_low=bar.get("low"),
                latest_data_timestamp=bar_time,
            )
            # Preserve event order across scheduler runs. Once an event is
            # emitted, persist its cursor and let the next run replay later bars.
            if replay_event:
                return replayed, replay_event
        return advance_signal(
            replayed,
            scan_time,
            latest_price=latest_price,
            conditions_valid=conditions_valid,
            latest_high=latest_high,
            latest_low=latest_low,
            latest_data_timestamp=latest_data_timestamp,
        )

    updated = dict(signal)
    current = _as_utc(now)
    entry_status = updated.get("status", "PENDING")
    monitor_status = updated.get("monitor_status")

    if monitor_status is None:
        monitor_status = (
            "ACTIVE"
            if entry_status in {"PENDING", "EXPIRED", "INVALIDATED"}
            else "ENDED"
        )
        updated["monitor_status"] = monitor_status

    if monitor_status != "ACTIVE":
        return updated, None

    expires = _as_utc(updated["expires_at"])
    monitoring_expiry_raw = updated.get("monitoring_expires_at")
    if monitoring_expiry_raw:
        monitoring_expires = _as_utc(monitoring_expiry_raw)
    else:
        monitoring_window = (
            timedelta(hours=8)
            if updated.get("timeframe") == "15m"
            else timedelta(days=90)
        )
        monitoring_expires = expires + monitoring_window
        updated["monitoring_expires_at"] = monitoring_expires.isoformat()

    monitoring_expired = current >= monitoring_expires
    expired_now = entry_status == "PENDING" and current >= expires
    event = None

    # Never evaluate the candle that created the signal: its high/low
    # happened before the alert could be acted on. Only later completed
    # candles may advance the signal lifecycle.
    price_data_is_new = True
    signal_data_timestamp = updated.get("data_timestamp")
    last_market_timestamp = updated.get("last_market_data_timestamp")
    if latest_data_timestamp is not None:
        incoming_timestamp = _as_utc(latest_data_timestamp)
        reference_timestamps = [
            _as_utc(value)
            for value in (signal_data_timestamp, last_market_timestamp)
            if value
        ]
        # A candle timestamp later than the scan clock is not completed data.
        # Ignore it rather than letting a provider clock error advance state.
        if incoming_timestamp > current:
            price_data_is_new = False
        else:
            # Ignore duplicate or out-of-order candles. Without this guard, a
            # delayed provider response can invalidate a live entry using an old
            # stop/target touch that predates the most recently processed candle.
            price_data_is_new = not reference_timestamps or (
                incoming_timestamp > max(reference_timestamps)
            )
        # Monitoring may finish while a provider is delayed. Process a late
        # response only when its candle belongs to the monitoring window; a
        # post-expiry candle must never manufacture a stop/target outcome.
        if incoming_timestamp > monitoring_expires:
            price_data_is_new = False
        if price_data_is_new and (
            latest_price is not None
            or latest_high is not None
            or latest_low is not None
        ):
            updated["last_market_data_timestamp"] = incoming_timestamp.isoformat()
    elif monitoring_expired:
        # Legacy callers without a candle timestamp cannot prove that the
        # supplied price belongs to the monitoring window.
        price_data_is_new = False

    # Use the completed candle's high/low so intrabar stop/target touches
    # are not missed merely because the candle later closed back inside.
    # Validate the OHLC envelope before accepting its timestamp as processed.
    high = None
    low = None
    if price_data_is_new and (latest_high is not None or latest_low is not None):
        if (latest_high is None) != (latest_low is None):
            raise ValueError("latest_high and latest_low must be supplied together")
        fallback = (
            _positive_number(latest_price, "latest_price")
            if latest_price is not None
            else None
        )
        high = (
            _positive_number(latest_high, "latest_high")
            if latest_high is not None
            else fallback
        )
        low = (
            _positive_number(latest_low, "latest_low")
            if latest_low is not None
            else fallback
        )
        if high is not None and low is not None and high < low:
            raise ValueError("latest_high must be greater than or equal to latest_low")
        if latest_price is not None:
            close = _positive_number(latest_price, "latest_price")
            if high is not None and close > high:
                raise ValueError("latest_price must not exceed latest_high")
            if low is not None and close < low:
                raise ValueError("latest_price must not be below latest_low")
    elif price_data_is_new and latest_price is not None:
        price = _positive_number(latest_price, "latest_price")
        high = price
        low = price

    if price_data_is_new and latest_data_timestamp is not None and (
        latest_price is not None or latest_high is not None or latest_low is not None
    ):
        updated["last_market_data_timestamp"] = _as_utc(
            latest_data_timestamp
        ).isoformat()

    direction = str(updated.get("direction", "LONG")).upper()
    stop = _positive_number(updated.get("stop"), "stop")
    target = _positive_number(updated.get("target"), "target")

    stop_hit = False
    target_hit = False
    if high is not None and low is not None:
        if direction == "LONG":
            stop_hit = low <= stop
            target_hit = high >= target
        elif direction == "SHORT":
            stop_hit = high >= stop
            target_hit = low <= target
        else:
            raise ValueError("unsupported signal direction")

    # Conservative ordering: if both levels were touched in one candle,
    # assume the stop happened first.
    if stop_hit:
        updated["monitor_status"] = "STOP_TOUCHED"
        if entry_status == "PENDING":
            updated["status"] = "EXPIRED" if expired_now else "INVALIDATED"
        event = "SIGNAL_INVALIDATED_STOP_LEVEL"
    elif target_hit:
        updated["monitor_status"] = "TARGET_TOUCHED"
        if entry_status == "PENDING":
            updated["status"] = "EXPIRED" if expired_now else "TARGET_REACHED"
        event = "TARGET_LEVEL_REACHED"
    elif monitoring_expired:
        updated["monitor_status"] = "ENDED"
        if entry_status == "PENDING" and expired_now:
            updated["status"] = "EXPIRED"
            event = "SIGNAL_EXPIRED"
        else:
            updated["last_checked_at"] = current.isoformat()
            updated["last_event"] = "SIGNAL_MONITORING_ENDED"
            updated["position_status"] = "UNKNOWN"
            return updated, None
    elif entry_status == "PENDING":
        if expired_now:
            updated["status"] = "EXPIRED"
            event = "SIGNAL_EXPIRED"
        elif price_data_is_new and not conditions_valid:
            updated["status"] = "INVALIDATED"
            event = "SIGNAL_INVALIDATED"
        elif price_data_is_new and latest_price is not None:
            price = _positive_number(latest_price, "latest_price")
            if not _entry_zone_is_valid(updated, price):
                updated["status"] = "INVALIDATED"
                event = "SIGNAL_ENTRY_ZONE_INVALIDATED"

    if event is None:
        return updated, None

    updated["last_event"] = event
    updated["last_checked_at"] = current.isoformat()
    if (
        entry_status == "PENDING"
        and updated.get("status") != "PENDING"
        and not updated.get("entry_window_closed_at")
    ):
        # Preserve the first timestamp that closed the entry window. Later
        # monitoring events may overwrite last_event/last_checked_at, but must
        # not make an invalidated or expired entry appear valid again.
        updated["entry_window_closed_at"] = current.isoformat()
    # The bot cannot know whether the user entered manually.
    updated["position_status"] = "UNKNOWN"
    return updated, event


class SignalStateStore:
    """Small atomic JSON store for a persistent host volume.

    GitHub Actions runners are ephemeral; this store must not be treated as
    persistent across Actions jobs unless its file is backed by durable storage.
    """

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self) -> dict:
        with self._lock:
            if not self.path.exists():
                return {"schema_version": SCHEMA_VERSION, "signals": {}}
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ValueError(f"signal state file is unreadable: {self.path}") from exc
            if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("unsupported signal state schema")
            if not isinstance(payload.get("signals"), dict):
                raise ValueError("signal state has an invalid signals collection")
            return payload

    def upsert(self, signal: dict) -> bool:
        """Store a signal once. Return False for a duplicate signal ID."""
        signal_id = signal.get("signal_id") if isinstance(signal, dict) else None
        if not signal_id:
            raise ValueError("signal must contain signal_id")
        with self._lock:
            payload = self.load()
            if signal_id in payload["signals"]:
                return False
            payload["signals"][signal_id] = dict(signal)
            self._write_atomic(payload)
            return True

    def update(self, signal: dict) -> None:
        signal_id = signal.get("signal_id") if isinstance(signal, dict) else None
        if not signal_id:
            raise ValueError("signal must contain signal_id")
        with self._lock:
            payload = self.load()
            if signal_id not in payload["signals"]:
                raise KeyError(signal_id)
            payload["signals"][signal_id] = dict(signal)
            self._write_atomic(payload)

    def _write_atomic(self, payload: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise



class UpstashSignalStateStore:
    """Persistent signal store with atomic compare-and-set writes.

    The scheduler still serializes its own runs, but every mutation also uses
    Redis-side EVAL compare-and-set so another process cannot silently overwrite
    a state change made after this process read the previous value.
    Render Free local files are not durable storage.
    """

    _MISSING_VALUE = "__TRADING_BOT_STATE_MISSING__"
    _NO_WRITE = object()
    _MAX_CAS_ATTEMPTS = 5
    _MAX_REQUEST_BYTES = 10_000_000
    _CAS_SCRIPT = (
        "local current = redis.call('GET', KEYS[1]); "
        "local expected = ARGV[1]; "
        "if expected == '" + _MISSING_VALUE + "' then "
        "if current then return 0 end; "
        "else if (not current) or redis.sha1hex(current) ~= expected then return 0 end; end; "
        "redis.call('SET', KEYS[1], ARGV[2]); return 1"
    )

    def __init__(
        self,
        url: str,
        token: str,
        key: str = "tradingbot:signals:v1",
        timeout: int = 10,
        max_request_bytes: int = 8_000_000,
    ):
        if (
            not isinstance(url, str) or not url.strip()
            or urlparse(url).scheme != "https"
            or not urlparse(url).netloc
            or not isinstance(token, str) or not token.strip()
        ):
            raise ValueError("Upstash HTTPS REST URL and token are required")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Upstash signal-state key is required")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(float(timeout))
            or timeout <= 0
        ):
            raise ValueError("Upstash timeout must be a positive number")
        self.url = url.rstrip("/")
        self.token = token
        if (
            isinstance(max_request_bytes, bool)
            or not isinstance(max_request_bytes, int)
            or max_request_bytes <= 0
            or max_request_bytes > self._MAX_REQUEST_BYTES
        ):
            raise ValueError("Upstash state request byte limit must be between 1 and 10 MB")
        self.key = key
        self.timeout = timeout
        self.max_request_bytes = max_request_bytes
        self._lock = threading.RLock()
        self._headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def _get_raw(self):
        endpoint = f"{self.url}/get/{quote(self.key, safe=':')}"
        response = requests.get(
            endpoint, headers=self._headers, timeout=self.timeout
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise RuntimeError("Upstash GET command failed")
        raw = payload.get("result")
        if raw is not None and not isinstance(raw, str):
            raise ValueError("Upstash signal state must be stored as a JSON string")
        return raw


    def measure_state_write_budget(self) -> dict:
        """Read-only estimate of the current state's next CAS request size."""
        raw = self._get_raw()
        current_value = (
            raw if raw is not None else json.dumps(
                {"schema_version": SCHEMA_VERSION, "signals": {}},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        expected = (
            self._MISSING_VALUE
            if raw is None
            else hashlib.sha1(raw.encode("utf-8")).hexdigest()
        )
        command = [
            "EVAL",
            self._CAS_SCRIPT,
            1,
            self.key,
            expected,
            current_value,
        ]
        request_bytes = len(
            json.dumps(
                command, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        )
        state_bytes = 0 if raw is None else len(raw.encode("utf-8"))
        utilization = request_bytes / self.max_request_bytes
        if request_bytes > self.max_request_bytes:
            status = "OVER_LIMIT"
        elif utilization >= 0.8:
            status = "NEAR_LIMIT"
        else:
            status = "OK"
        return {
            "status": status,
            "state_exists": raw is not None,
            "state_bytes": state_bytes,
            "estimated_cas_request_bytes": request_bytes,
            "max_request_bytes": self.max_request_bytes,
            "request_limit_utilization_pct": round(utilization * 100, 2),
            "note": "Estimate uses the current stored value; the next mutation may be larger.",
        }

    def _decode_payload(self, raw) -> dict:
        if raw is None:
            return {"schema_version": SCHEMA_VERSION, "signals": {}}
        try:
            payload = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Upstash signal state contains invalid JSON") from exc
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != SCHEMA_VERSION
            or not isinstance(payload.get("signals"), dict)
        ):
            raise ValueError("Upstash signal state schema is invalid")
        return payload

    def _compare_and_set_raw(self, expected_raw: str | None, value: str) -> bool:
        """Atomically replace the state only if its raw value is unchanged."""
        expected = (
            self._MISSING_VALUE
            if expected_raw is None
            else hashlib.sha1(expected_raw.encode("utf-8")).hexdigest()
        )
        command = [
            "EVAL", self._CAS_SCRIPT, 1, self.key, expected, value,
        ]
        body = json.dumps(
            command, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        if len(body) > self.max_request_bytes:
            raise ValueError(
                "Upstash state write exceeds the configured request byte limit"
            )
        response = requests.post(
            self.url,
            data=body,
            headers=self._headers,
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise RuntimeError("Upstash atomic compare-and-set failed")
        result = payload.get("result")
        if type(result) is int and result == 1:
            return True
        if type(result) is int and result == 0:
            return False
        raise RuntimeError("Upstash compare-and-set returned an invalid result")

    def _mutate_payload(self, mutator):
        """Apply a mutation with bounded retries when another writer wins."""
        with self._lock:
            for _ in range(self._MAX_CAS_ATTEMPTS):
                raw = self._get_raw()
                payload = self._decode_payload(raw)
                outcome = mutator(payload)
                if outcome is self._NO_WRITE:
                    return outcome
                encoded = json.dumps(
                    payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
                )
                if self._compare_and_set_raw(raw, encoded):
                    return outcome
            raise RuntimeError(
                "Upstash signal state changed repeatedly; retry the operation later"
            )

    def load(self) -> dict:
        with self._lock:
            return self._decode_payload(self._get_raw())

    def upsert(self, signal: dict) -> bool:
        signal_id = signal.get("signal_id") if isinstance(signal, dict) else None
        if not signal_id:
            raise ValueError("signal must contain signal_id")
        detached_signal = dict(signal)

        def mutate(payload):
            if signal_id in payload["signals"]:
                return self._NO_WRITE
            payload["signals"][signal_id] = detached_signal
            return True

        result = self._mutate_payload(mutate)
        return False if result is self._NO_WRITE else result

    def update(self, signal: dict) -> None:
        signal_id = signal.get("signal_id") if isinstance(signal, dict) else None
        if not signal_id:
            raise ValueError("signal must contain signal_id")
        detached_signal = dict(signal)

        def mutate(payload):
            if signal_id not in payload["signals"]:
                raise KeyError(signal_id)
            payload["signals"][signal_id] = detached_signal
            return None

        self._mutate_payload(mutate)

    def update_paper_state(
        self,
        paper_state: dict,
        *,
        ledger_key: str = "paper_forward",
    ) -> None:
        """Persist one isolated PAPER_ONLY ledger with compare-and-set."""
        if ledger_key not in {
            "paper_forward", "paper_forward_verified",
            "paper_forward_1d", "paper_forward_1d_verified",
            "paper_forward_15m", "paper_forward_15m_verified",
        }:
            raise ValueError("unsupported paper ledger key")
        if not isinstance(paper_state, dict) or paper_state.get("execution_mode") != "PAPER_ONLY":
            raise ValueError("paper_state must be an isolated PAPER_ONLY state")
        detached_state = dict(paper_state)

        def mutate(payload):
            payload[ledger_key] = detached_state
            return None

        self._mutate_payload(mutate)

    def update_paper_states(
        self,
        paper_state: dict,
        verified_paper_state: dict,
        *,
        timeframe: str | None = None,
    ) -> None:
        """Persist one isolated timeframe pair in a single CAS replacement.

        Omitting timeframe retains the legacy key pair for backwards compatibility.
        Scheduled scans must always pass an explicit timeframe.
        """
        for label, value in (
            ("paper_state", paper_state),
            ("verified_paper_state", verified_paper_state),
        ):
            if not isinstance(value, dict) or value.get("execution_mode") != "PAPER_ONLY":
                raise ValueError(f"{label} must be an isolated PAPER_ONLY state")
        detached_paper = dict(paper_state)
        detached_verified = dict(verified_paper_state)

        if timeframe is None:
            paper_key, verified_key = "paper_forward", "paper_forward_verified"
        elif timeframe == "1d":
            paper_key, verified_key = "paper_forward_1d", "paper_forward_1d_verified"
        elif timeframe == "15m":
            paper_key, verified_key = "paper_forward_15m", "paper_forward_15m_verified"
        else:
            raise ValueError("unsupported PAPER ledger timeframe")

        def mutate(payload):
            payload[paper_key] = detached_paper
            payload[verified_key] = detached_verified
            return None

        self._mutate_payload(mutate)

    def prune(self, now=None, retention_days: int = 90,
              max_terminal_records: int = 10000) -> int:
        """Bound state growth without dropping active trades or pending alerts."""
        if isinstance(retention_days, bool) or retention_days <= 0:
            raise ValueError("retention_days must be positive")
        if isinstance(max_terminal_records, bool) or max_terminal_records <= 0:
            raise ValueError("max_terminal_records must be positive")

        current = _as_utc(now or datetime.now(timezone.utc))
        cutoff = current - timedelta(days=retention_days)

        def mutate(payload):
            signals = payload["signals"]
            removed = 0
            terminal = []
            active_paper_signal_ids = set()
            for ledger_key in (
                "paper_forward", "paper_forward_verified",
                "paper_forward_1d", "paper_forward_1d_verified",
                "paper_forward_15m", "paper_forward_15m_verified",
            ):
                ledger = payload.get(ledger_key)
                if ledger is None:
                    continue
                if not isinstance(ledger, dict) or not isinstance(
                    ledger.get("trades"), dict
                ):
                    raise ValueError(f"{ledger_key} paper ledger is invalid")
                for signal_id, trade in ledger["trades"].items():
                    if not isinstance(trade, dict):
                        raise ValueError(
                            f"{ledger_key} trade {signal_id} is invalid"
                        )
                    if trade.get("status") in {"WAITING", "OPEN"}:
                        active_paper_signal_ids.add(signal_id)

            for signal_id, signal in list(signals.items()):
                if signal.get("status") not in TERMINAL_STATUSES:
                    continue
                if signal_id in active_paper_signal_ids:
                    continue
                if (
                    signal.get("pending_notification_event")
                    or signal.get("pending_notification_events")
                ):
                    continue
                terminal_at = signal.get("last_checked_at") or signal.get("generated_at")
                try:
                    terminal_time = _as_utc(terminal_at)
                except (TypeError, ValueError):
                    terminal_time = current
                if terminal_time < cutoff:
                    del signals[signal_id]
                    removed += 1
                else:
                    terminal.append((terminal_time, signal_id))

            if len(terminal) > max_terminal_records:
                terminal.sort(reverse=True)
                for _, signal_id in terminal[max_terminal_records:]:
                    del signals[signal_id]
                    removed += 1

            return self._NO_WRITE if removed == 0 else removed

        result = self._mutate_payload(mutate)
        return 0 if result is self._NO_WRITE else result
