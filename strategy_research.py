"""Research-only comparison of fixed strategy hypotheses on immutable snapshots.

No parameter grid search, no execution, and no changes to production strategy.
All entries use the same next-bar execution, stop/target, risk and cost model.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

import backtest_v3 as bt
import portfolio_backtest as pb
import strategies


def _number(row, key):
    try:
        value = float(row[key])
        return value if math.isfinite(value) else None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _net_rr_trade_diagnostic_rows(
    trades,
    strategy,
    timeframe,
    broker_scenario,
    spread_bps,
    execution_costs,
    capital_usd=None,
    evaluation_period="VALIDATION_ONLY",
):
    """Build entry-time net-RR rows without consulting realized trade outcomes."""
    if evaluation_period not in {"VALIDATION_ONLY", "DEVELOPMENT_ONLY"}:
        raise ValueError("Unsupported diagnostic period")
    scenario_costs = {**execution_costs, "spread_bps": spread_bps}
    rows = []
    crypto_rates = scenario_costs.get("crypto_rate_by_asset")
    for trade_index, trade in enumerate(trades):
        asset = str(trade.get("asset", "")).upper()
        asset_type = str(bt.ASSETS.get(asset, {}).get("type", "")).upper()
        if (
            isinstance(crypto_rates, dict)
            and asset_type == "CRYPTO"
            and asset not in crypto_rates
        ):
            rows.append({
                "strategy": strategy,
                "timeframe": timeframe,
                "asset": asset,
                "entry_time": trade.get("entry_time"),
                "trade_index": trade_index,
                "broker_scenario": broker_scenario,
                "spread_bps_scenario": spread_bps,
                "diagnostic_status": "ASSET_NOT_IN_SCENARIO",
                "diagnostic_error": "asset_not_in_scenario_crypto_fee_schedule",
                "costs_verified": False,
                "evaluation_period": evaluation_period,
            })
            continue
        try:
            diagnostic = pb.estimate_candidate_net_rr(
                asset=trade["asset"],
                entry=trade["entry"],
                stop=trade["stop"],
                target=trade["target"],
                score=trade.get("score", 85),
                execution_costs=scenario_costs,
                capital_usd=(
                    bt.INITIAL_CAPITAL_USD if capital_usd is None else capital_usd
                ),
            )
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            rows.append({
                "strategy": strategy,
                "timeframe": timeframe,
                "asset": trade.get("asset"),
                "entry_time": trade.get("entry_time"),
                "trade_index": trade_index,
                "broker_scenario": broker_scenario,
                "spread_bps_scenario": spread_bps,
                "diagnostic_status": "INVALID_ENTRY_INPUT",
                "diagnostic_error": str(exc),
                "costs_verified": False,
                "evaluation_period": evaluation_period,
            })
            continue
        rows.append({
            "strategy": strategy,
            "timeframe": timeframe,
            "asset": trade["asset"],
            "entry_time": trade.get("entry_time"),
            "trade_index": trade_index,
            "broker_scenario": broker_scenario,
            "spread_bps_scenario": spread_bps,
            "diagnostic_status": "HYPOTHETICAL_ENTRY_TIME_DIAGNOSTIC",
            "evaluation_period": evaluation_period,
            "entry": trade["entry"],
            "stop": trade["stop"],
            "target": trade["target"],
            "score": trade.get("score", 85),
            **diagnostic,
            "binary_break_even_win_rate": (
                diagnostic["net_risk_usd"] / (diagnostic["net_risk_usd"] + diagnostic["net_reward_usd"])
                if diagnostic["net_reward_usd"] > 0 and diagnostic["net_risk_usd"] > 0 else None
            ),
        })
    return rows


def _candidate(data, asset, timeframe, index, reasons, *, target_atr=None):
    row = data.iloc[index]
    price = _number(row, "Close")
    atr = _number(row, "ATR")
    if price is None or atr is None or price <= 0 or atr <= 0:
        return {"action": "NO TRADE"}

    stop = price - strategies.STOP_ATR * atr
    target = price + (strategies.TARGET_ATR if target_atr is None else target_atr) * atr
    if stop <= 0 or target <= price:
        return {"action": "NO TRADE"}

    return {
        "action": "BUY CANDIDATE",
        "asset": asset,
        "timeframe": timeframe,
        "direction": "LONG",
        "entry_reference": round(price, 8),
        "stop": round(stop, 8),
        "target": round(target, 8),
        "risk_reward": round((target - price) / (price - stop), 4),
        "score": 85,
        "reasons": list(reasons),
        "status": "PENDING_VALIDATION",
        "tradable": False,
        "validated": False,
    }


def baseline(data, asset, timeframe, index=-1):
    signal = strategies.evaluate_signal_at(data, asset, timeframe, index)
    if signal.get("action") == "BUY CANDIDATE":
        # Equalize portfolio risk tier across all research hypotheses.
        signal = dict(signal)
        signal["score"] = 85
    return signal


def trend_pullback_reclaim(data, asset, timeframe, index=-1):
    """Uptrend + completed candle reclaiming EMA20 after a pullback."""
    if index < 1:
        return {"action": "NO TRADE"}
    row = data.iloc[index]
    previous = data.iloc[index - 1]
    required = ("Close", "Low", "EMA20", "EMA50", "EMA200", "RSI",
                "MACD", "MACD_SIGNAL", "ATR", "ATR_PERCENT")
    values = {key: _number(row, key) for key in required}
    previous_values = {
        key: _number(previous, key)
        for key in ("Close", "EMA20", "RSI")
    }
    if any(value is None for value in values.values()):
        return {"action": "NO TRADE"}
    if any(value is None for value in previous_values.values()):
        return {"action": "NO TRADE"}

    trend = values["EMA50"] > values["EMA200"] and values["Close"] > values["EMA200"]
    reclaim = (
        previous_values["Close"] <= previous_values["EMA20"]
        and values["Close"] > values["EMA20"]
        and values["Low"] <= values["EMA20"] + 0.20 * values["ATR"]
    )
    momentum = (
        45 <= values["RSI"] <= 65
        and values["RSI"] > previous_values["RSI"]
        and values["MACD"] > values["MACD_SIGNAL"]
    )
    if not (trend and reclaim and momentum and values["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT):
        return {"action": "NO TRADE"}

    return _candidate(
        data, asset, timeframe, index,
        ["EMA50 sobre EMA200", "Reclaim EMA20 tras pullback",
         "RSI ascendente", "MACD alcista"],
    )


def trend_continuation(data, asset, timeframe, index=-1):
    """Aligned EMA trend + momentum continuation, without a breakout trigger."""
    row = data.iloc[index]
    required = ("Close", "EMA20", "EMA50", "EMA200", "RSI",
                "MACD", "MACD_SIGNAL", "ATR", "ATR_PERCENT")
    values = {key: _number(row, key) for key in required}
    if any(value is None for value in values.values()):
        return {"action": "NO TRADE"}

    aligned = (
        values["EMA20"] > values["EMA50"] > values["EMA200"]
        and values["Close"] > values["EMA20"]
    )
    momentum = (
        52 <= values["RSI"] <= 68
        and values["MACD"] > values["MACD_SIGNAL"]
    )
    if not (aligned and momentum and values["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT):
        return {"action": "NO TRADE"}

    return _candidate(
        data, asset, timeframe, index,
        ["EMA20/50/200 alineadas", "Precio sobre EMA20",
         "RSI en zona de momentum", "MACD alcista"],
    )


def mtf_daily_trend_pullback(data, asset, timeframe, index=-1):
    """M15 pullback only when the last completed daily trend is bullish."""
    if timeframe != "15m":
        return {"action": "NO TRADE"}
    row = data.iloc[index]
    if row.get("DAILY_TREND_UP") is not True and row.get("DAILY_TREND_UP") != 1:
        return {"action": "NO TRADE"}
    return trend_pullback_reclaim(data, asset, timeframe, index)


def mtf_daily_price_confirmed_pullback(data, asset, timeframe, index=-1):
    """M15 pullback only when the last completed daily close is above EMA200."""
    if timeframe != "15m":
        return {"action": "NO TRADE"}
    row = data.iloc[index]
    if (
        row.get("DAILY_TREND_UP") is not True
        and row.get("DAILY_TREND_UP") != 1
    ):
        return {"action": "NO TRADE"}
    if (
        row.get("DAILY_PRICE_ABOVE_EMA200") is not True
        and row.get("DAILY_PRICE_ABOVE_EMA200") != 1
    ):
        return {"action": "NO TRADE"}
    return trend_pullback_reclaim(data, asset, timeframe, index)


def daily_swing_trend_pullback(data, asset, timeframe, index=-1):
    """Daily-only swing hypothesis: established trend + EMA20 pullback reclaim.

    Uses only the current and immediately preceding completed daily candles.
    The common backtest engine supplies next-bar entry and fixed ATR exits.
    """
    if timeframe != "1d" or index < 1:
        return {"action": "NO TRADE"}

    row = data.iloc[index]
    previous = data.iloc[index - 1]
    required = (
        "Close", "Low", "EMA20", "EMA50", "EMA200", "RSI",
        "MACD", "MACD_SIGNAL", "ATR", "ATR_PERCENT",
    )
    values = {key: _number(row, key) for key in required}
    previous_values = {
        key: _number(previous, key)
        for key in ("Close", "EMA20", "RSI")
    }
    if any(value is None for value in values.values()):
        return {"action": "NO TRADE"}
    if any(value is None for value in previous_values.values()):
        return {"action": "NO TRADE"}

    established_uptrend = (
        values["EMA50"] > values["EMA200"]
        and values["Close"] > values["EMA50"]
    )
    pullback_reclaim = (
        previous_values["Close"] <= previous_values["EMA20"]
        and values["Close"] > values["EMA20"]
        and values["Low"] <= values["EMA20"] + 0.20 * values["ATR"]
    )
    momentum_recovery = (
        45 <= values["RSI"] <= 65
        and values["RSI"] > previous_values["RSI"]
        and values["MACD"] > values["MACD_SIGNAL"]
    )
    volatility_ok = 0 < values["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT

    if not (
        established_uptrend
        and pullback_reclaim
        and momentum_recovery
        and volatility_ok
    ):
        return {"action": "NO TRADE"}

    return _candidate(
        data, asset, timeframe, index,
        [
            "Daily EMA50 sobre EMA200",
            "Cierre diario sobre EMA50",
            "Reclaim EMA20 tras pullback diario",
            "RSI diario ascendente",
            "MACD diario alcista",
        ],
    )


def daily_swing_ema_reclaim(data, asset, timeframe, index=-1):
    """Daily swing: established EMA trend plus a price-only EMA20 reclaim.

    This is a separately specified research hypothesis, not a parameter
    relaxation loop. It deliberately removes RSI/MACD confirmation to test
    whether those momentum gates caused the first candidate's low frequency.
    """
    if timeframe != "1d" or index < 1:
        return {"action": "NO TRADE"}

    row = data.iloc[index]
    previous = data.iloc[index - 1]
    required = (
        "Close", "Low", "EMA20", "EMA50", "EMA200", "ATR", "ATR_PERCENT",
    )
    values = {key: _number(row, key) for key in required}
    previous_values = {
        key: _number(previous, key)
        for key in ("Close", "EMA20")
    }
    if any(value is None for value in values.values()):
        return {"action": "NO TRADE"}
    if any(value is None for value in previous_values.values()):
        return {"action": "NO TRADE"}

    established_uptrend = (
        values["EMA50"] > values["EMA200"]
        and values["Close"] > values["EMA50"]
    )
    pullback_reclaim = (
        previous_values["Close"] <= previous_values["EMA20"]
        and values["Close"] > values["EMA20"]
        and values["Low"] <= values["EMA20"] + 0.20 * values["ATR"]
    )
    volatility_ok = 0 < values["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT

    if not (established_uptrend and pullback_reclaim and volatility_ok):
        return {"action": "NO TRADE"}

    return _candidate(
        data, asset, timeframe, index,
        [
            "Daily EMA50 sobre EMA200",
            "Cierre diario sobre EMA50",
            "Reclaim EMA20 tras pullback diario",
            "Confirmación por precio; sin filtro RSI/MACD",
        ],
    )


def daily_swing_donchian_breakout(data, asset, timeframe, index=-1):
    """Daily trend breakout above the prior 20 completed sessions' highs.

    The current candle is excluded from the Donchian reference window.
    Signals are evaluated only on completed daily bars; the shared engine
    handles next-bar entry, ATR exits, risk and cost accounting.
    """
    if timeframe != "1d":
        return {"action": "NO TRADE"}

    resolved_index = index if index >= 0 else len(data) + index
    if resolved_index < 20 or resolved_index >= len(data):
        return {"action": "NO TRADE"}

    row = data.iloc[resolved_index]
    previous_window = data.iloc[resolved_index - 20:resolved_index]
    if "High" not in previous_window.columns or len(previous_window) != 20:
        return {"action": "NO TRADE"}

    prior_highs = pd.to_numeric(previous_window["High"], errors="coerce")
    if prior_highs.isna().any():
        return {"action": "NO TRADE"}
    prior_20_session_high = float(prior_highs.max())

    values = {
        key: _number(row, key)
        for key in ("Close", "EMA50", "EMA200", "ATR", "ATR_PERCENT")
    }
    if any(value is None for value in values.values()):
        return {"action": "NO TRADE"}

    established_uptrend = (
        values["EMA50"] > values["EMA200"]
        and values["Close"] > values["EMA50"]
    )
    confirmed_breakout = values["Close"] > prior_20_session_high
    volatility_ok = (
        0 < values["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
        and values["ATR"] > 0
    )
    if not (established_uptrend and confirmed_breakout and volatility_ok):
        return {"action": "NO TRADE"}

    return _candidate(
        data, asset, timeframe, resolved_index,
        [
            "Tendencia diaria EMA50 sobre EMA200",
            "Cierre diario sobre EMA50",
            "Cierre supera el máximo de las 20 sesiones anteriores",
            "Ruptura confirmada por cierre; entrada en la siguiente barra",
        ],
    )


def _has_trusted_volume_provenance(data):
    """Fail closed unless raw volume values match persisted metadata and frame.

    This guard is intentionally limited to the volume-confirmed research
    hypotheses; non-volume strategies do not inherit this requirement.
    """
    if not isinstance(data, pd.DataFrame) or data.empty or "Volume" not in data.columns:
        return False

    metadata = getattr(data, "attrs", {}) or {}
    quality = metadata.get("volume_quality")
    column_present = metadata.get("volume_column_present")
    zero_count = metadata.get("volume_zero_count_before_normalization")
    positive_count = metadata.get("volume_positive_count_before_normalization")
    invalid_count = metadata.get("volume_invalid_count_before_normalization")

    if quality not in {"available", "contains_zero_bars"} or column_present is not True:
        return False
    counts = (zero_count, positive_count, invalid_count)
    source_row_count = metadata.get("volume_source_row_count", len(data))
    if any(type(value) is not int or value < 0 for value in counts):
        return False
    if type(source_row_count) is not int or source_row_count < len(data):
        return False
    # Provenance counts refer to the full persisted source. Research can
    # truncate rows before the locked holdout; compare source counts against
    # the original row count, not the shorter research frame.
    if zero_count + positive_count + invalid_count != source_row_count:
        return False
    if invalid_count != 0 or positive_count <= 0:
        return False
    if (quality == "available") != (zero_count == 0):
        return False

    volume = pd.to_numeric(data["Volume"], errors="coerce")
    if volume.isna().any() or (volume < 0).any():
        return False
    if not volume.map(math.isfinite).all():
        return False
    actual_zero_count = int((volume == 0).sum())
    actual_positive_count = int((volume > 0).sum())
    # Independently validate the retained subset without comparing its
    # counts to the full-source provenance totals.
    return actual_zero_count + actual_positive_count == len(data)


def daily_swing_volume_confirmed_breakout(data, asset, timeframe, index=-1):
    """Daily trend breakout confirmed by unusually high relative volume."""
    if timeframe != "1d":
        return {"action": "NO TRADE"}
    resolved_index = index if index >= 0 else len(data) + index
    if resolved_index < 20 or resolved_index >= len(data):
        return {"action": "NO TRADE"}
    if not _has_trusted_volume_provenance(data):
        return {"action": "NO TRADE"}

    row = data.iloc[resolved_index]
    required = (
        "Close", "EMA50", "EMA200", "ATR", "ATR_PERCENT",
        "HIGH20", "RELATIVE_VOLUME",
    )
    values = {key: _number(row, key) for key in required}
    if any(value is None for value in values.values()):
        return {"action": "NO TRADE"}

    established_uptrend = (
        values["EMA50"] > values["EMA200"]
        and values["Close"] > values["EMA50"]
    )
    confirmed_breakout = values["Close"] > values["HIGH20"]
    volume_confirmed = values["RELATIVE_VOLUME"] >= 1.5
    volatility_ok = (
        0 < values["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
        and values["ATR"] > 0
    )
    if not (
        established_uptrend
        and confirmed_breakout
        and volume_confirmed
        and volatility_ok
    ):
        return {"action": "NO TRADE"}

    return _candidate(
        data, asset, timeframe, resolved_index,
        [
            "Tendencia diaria EMA50 sobre EMA200",
            "Cierre diario sobre EMA50",
            "Ruptura del máximo de las 20 sesiones anteriores",
            "Volumen relativo igual o superior a 1,5",
        ],
    )


def mtf_daily_volume_confirmed_breakout(data, asset, timeframe, index=-1):
    """M15 breakout with completed-daily trend and relative-volume confirmation."""
    if timeframe != "15m" or not _has_trusted_volume_provenance(data):
        return {"action": "NO TRADE"}
    row = data.iloc[index]
    if row.get("DAILY_TREND_UP") is not True and row.get("DAILY_TREND_UP") != 1:
        return {"action": "NO TRADE"}
    if (
        row.get("DAILY_PRICE_ABOVE_EMA200") is not True
        and row.get("DAILY_PRICE_ABOVE_EMA200") != 1
    ):
        return {"action": "NO TRADE"}

    required = (
        "Close", "EMA20", "EMA50", "RSI", "MACD", "MACD_SIGNAL",
        "ATR", "ATR_PERCENT", "HIGH20", "RELATIVE_VOLUME",
    )
    values = {key: _number(row, key) for key in required}
    if any(value is None for value in values.values()):
        return {"action": "NO TRADE"}

    intraday_trend = (
        values["EMA20"] > values["EMA50"]
        and values["Close"] > values["EMA20"]
    )
    confirmed_breakout = values["Close"] > values["HIGH20"]
    momentum = (
        52 <= values["RSI"] <= 75
        and values["MACD"] > values["MACD_SIGNAL"]
    )
    volume_confirmed = values["RELATIVE_VOLUME"] >= 1.5
    volatility_ok = (
        0 < values["ATR_PERCENT"] <= strategies.MAX_ATR_PERCENT
        and values["ATR"] > 0
    )
    if not (
        intraday_trend
        and confirmed_breakout
        and momentum
        and volume_confirmed
        and volatility_ok
    ):
        return {"action": "NO TRADE"}

    return _candidate(
        data, asset, timeframe, index,
        [
            "Tendencia diaria completada alcista y precio sobre EMA200",
            "EMA20 intradía sobre EMA50",
            "Ruptura del máximo de las 20 velas anteriores",
            "RSI y MACD intradía alcistas",
            "Volumen relativo igual o superior a 1,5",
        ],
    )


STRATEGIES = {
    "baseline": baseline,
    "trend_pullback_reclaim": trend_pullback_reclaim,
    "trend_continuation": trend_continuation,
    "mtf_daily_trend_pullback": mtf_daily_trend_pullback,
    "mtf_daily_price_confirmed_pullback": mtf_daily_price_confirmed_pullback,
    "daily_swing_trend_pullback": daily_swing_trend_pullback,
    "daily_swing_ema_reclaim": daily_swing_ema_reclaim,
    "daily_swing_donchian_breakout": daily_swing_donchian_breakout,
    "daily_swing_volume_confirmed_breakout": daily_swing_volume_confirmed_breakout,
    "mtf_daily_volume_confirmed_breakout": mtf_daily_volume_confirmed_breakout,
}


def _net_portfolio_cost_scenarios():
    """Commission-only sensitivities; Bitvavo rate is a single unverified proxy.

    No maker/taker distinction is claimed: the available inputs assign the
    same 0.05% per-side rate to both, so they are represented once only.
    Spreads remain a separate sensitivity axis.
    """
    common = {
        "venue": "ETORO_REAL",
        "stock_fee_per_side_usd": 1.0,
        "crypto_rate_per_side": 0.01,
    }
    high_stock_fee = {**common, "stock_fee_per_side_usd": 2.0}
    bitvavo_usdc_rates = {
        "BTC": 0.0005,
        "ETH": 0.0005,
        "SOL": 0.0005,
        "XRP": 0.0005,
    }
    # Single hypothetical Bitvavo-USDC fee proxy; XLM excluded because its
    # USD/USDC quote and applicable fee tier have not been verified.
    hybrid = {
        **common,
        "venue": "HYBRID_ETORO_BITVAVO_USDC",
        "crypto_rate_by_asset": dict(bitvavo_usdc_rates),
    }
    hybrid_high_stock = {
        **high_stock_fee,
        "venue": "HYBRID_ETORO_BITVAVO_USDC",
        "crypto_rate_by_asset": dict(bitvavo_usdc_rates),
    }
    return [
        (
            "ETORO_REAL_STOCK_1USD_CRYPTO_1PCT",
            dict(common),
            (
                "eToro real stocks: $1 per side lower-fee scenario; ETFs: $0; "
                "crypto: standard 1% per side. Stock fee depends on residence "
                "and exchange; account Club tier and ticket remain unconfirmed."
            ),
        ),
        (
            "ETORO_REAL_STOCK_2USD_CRYPTO_1PCT",
            dict(high_stock_fee),
            (
                "eToro real stocks: $2 per side upper-fee scenario; ETFs: $0; "
                "crypto: standard 1% per side. Stock fee depends on residence "
                "and exchange; account Club tier and ticket remain unconfirmed."
            ),
        ),
        (
            "ETORO_STOCKS_BITVAVO_USDC_0P05PCT_STOCK_1USD",
            hybrid,
            (
                "Hypothetical hybrid commission proxy: eToro real stocks at "
                "$1 per side and ETFs at $0; Bitvavo BTC/ETH/SOL/XRP-USDC at "
                "0.05% per side. This is not a maker/taker comparison; the "
                "applicable Bitvavo account tier is unverified. USDC/USD is "
                "assumed 1:1; depeg, spread, slippage, deposit/withdrawal and "
                "network costs excluded."
            ),
        ),
        (
            "ETORO_STOCKS_BITVAVO_USDC_0P05PCT_STOCK_2USD",
            hybrid_high_stock,
            (
                "Hypothetical hybrid upper stock-fee proxy: eToro real stocks "
                "at $2 per side and ETFs at $0; Bitvavo BTC/ETH/SOL/XRP-USDC "
                "at 0.05% per side. This is not a maker/taker comparison; "
                "the applicable Bitvavo account tier is unverified. USDC/USD "
                "is assumed 1:1; depeg, spread, slippage, deposit/withdrawal "
                "and network costs excluded."
            ),
        ),
    ]

def _asset_class_universes(asset_names, assets_config=None):
    """Return deterministic stock/crypto subsets for isolated portfolio tests."""
    assets_config = assets_config or bt.ASSETS
    groups = {"US_STOCKS": [], "CRYPTO": []}
    for asset in sorted({str(name).upper() for name in asset_names}):
        asset_type = str(
            assets_config.get(asset, {}).get("type", "")
        ).upper()
        if asset_type == "STOCK":
            groups["US_STOCKS"].append(asset)
        elif asset_type == "CRYPTO":
            groups["CRYPTO"].append(asset)
    return {name: values for name, values in groups.items() if values}


def _snapshot_coverage(assets, timeframes, manifest):
    """Compare immutable snapshots with the configured asset/timeframe universe."""
    if not isinstance(manifest, list):
        raise ValueError("Snapshot manifest must be a list")

    available = set()
    for item in manifest:
        if not isinstance(item, dict):
            raise ValueError("Snapshot manifest contains a non-object entry")
        asset = str(item.get("asset", "")).upper()
        timeframe = str(item.get("timeframe", "")).lower()
        if not asset or not timeframe:
            raise ValueError("Snapshot manifest entry lacks asset/timeframe")
        key = (asset, timeframe)
        if key in available:
            raise ValueError(f"Duplicate snapshot manifest entry: {asset} {timeframe}")
        available.add(key)

    expected = {
        (str(asset).upper(), str(timeframe).lower())
        for asset, _ in assets
        for timeframe in timeframes
    }
    rows = []
    for asset, timeframe in sorted(expected):
        present = (asset, timeframe) in available
        rows.append({
            "asset": asset,
            "timeframe": timeframe,
            "status": "AVAILABLE" if present else "MISSING",
        })

    unexpected = sorted(available - expected)
    for asset, timeframe in unexpected:
        rows.append({
            "asset": asset,
            "timeframe": timeframe,
            "status": "UNEXPECTED",
        })

    missing = sorted(expected - available)
    return rows, {
        "status": "COMPLETE" if not missing and not unexpected else "PARTIAL",
        "expected_combinations": len(expected),
        "available_combinations": len(expected & available),
        "missing_combinations": [
            {"asset": asset, "timeframe": timeframe}
            for asset, timeframe in missing
        ],
        "unexpected_combinations": [
            {"asset": asset, "timeframe": timeframe}
            for asset, timeframe in unexpected
        ],
    }



def _history_calendar_coverage(history_bounds, assets, timeframes):
    """Audit whether every expected series shares a real calendar window.

    This compares actual first/last timestamps captured from immutable replay
    snapshots. It does not claim continuous candle coverage inside the bounds.
    """
    expected = {
        (str(asset).upper(), str(timeframe).lower())
        for asset, _ in assets
        for timeframe in timeframes
    }
    rows = []
    normalized = {}

    for asset, timeframe in sorted(expected):
        bounds = history_bounds.get((asset, timeframe))
        if bounds is None:
            rows.append({
                "asset": asset, "timeframe": timeframe,
                "history_status": "MISSING_HISTORY_BOUNDS",
                "history_start_utc": None, "history_end_utc": None,
                "history_duration_days": None,
            })
            continue
        try:
            start = _utc_timestamp(bounds[0])
            end = _utc_timestamp(bounds[1])
        except (TypeError, ValueError, OverflowError, IndexError):
            start = end = None
        if start is None or end is None or end <= start:
            rows.append({
                "asset": asset, "timeframe": timeframe,
                "history_status": "INVALID_HISTORY_BOUNDS",
                "history_start_utc": start.isoformat() if start is not None else None,
                "history_end_utc": end.isoformat() if end is not None else None,
                "history_duration_days": None,
            })
            continue
        normalized[(asset, timeframe)] = (start, end)
        rows.append({
            "asset": asset, "timeframe": timeframe,
            "history_status": "AVAILABLE",
            "history_start_utc": start.isoformat(),
            "history_end_utc": end.isoformat(),
            "history_duration_days": round((end - start).total_seconds() / 86400, 4),
        })

    def intersection(keys):
        available = [normalized[key] for key in keys if key in normalized]
        if not available:
            return {
                "available_series": 0, "common_window_exists": False,
                "common_start_utc": None, "common_end_utc": None,
                "common_duration_days": 0.0,
            }
        common_start = max(start for start, _ in available)
        common_end = min(end for _, end in available)
        exists = common_end > common_start
        return {
            "available_series": len(available),
            "common_window_exists": exists,
            "common_start_utc": common_start.isoformat(),
            "common_end_utc": common_end.isoformat(),
            "common_duration_days": (
                round((common_end - common_start).total_seconds() / 86400, 4)
                if exists else 0.0
            ),
        }

    by_timeframe = {}
    for timeframe in sorted({key[1] for key in expected}):
        keys = [key for key in sorted(expected) if key[1] == timeframe]
        result = intersection(keys)
        result["expected_series"] = len(keys)
        result["missing_history_bounds"] = [
            asset for asset, tf in keys if (asset, tf) not in normalized
        ]
        result["status"] = (
            "NO_COMMON_CALENDAR_WINDOW"
            if not result["common_window_exists"]
            else "PARTIAL_UNIVERSE"
            if len([key for key in keys if key in normalized]) != len(keys)
            else "COMPARABLE_BOUNDS_ONLY"
        )
        by_timeframe[timeframe] = result

    all_result = intersection(sorted(expected))
    all_result["expected_series"] = len(expected)
    all_result["missing_history_bounds"] = [
        {"asset": asset, "timeframe": timeframe}
        for asset, timeframe in sorted(expected)
        if (asset, timeframe) not in normalized
    ]
    all_result["status"] = (
        "NO_COMMON_CALENDAR_WINDOW"
        if not all_result["common_window_exists"]
        else "PARTIAL_UNIVERSE"
        if len(normalized) != len(expected)
        else "COMPARABLE_BOUNDS_ONLY"
    )
    return rows, {
        "all_timeframes": all_result,
        "by_timeframe": by_timeframe,
        "interpretation": (
            "Intersection uses first/last timestamps only; internal candle gaps "
            "must still be validated separately. A common calendar window is "
            "not, by itself, proof of synchronized executable prices."
        ),
    }



def _synchronized_development_entry_candidates(trades, timeframe, history_start, history_end):
    """Select only development entries; never inspect realized outcomes."""
    bounds = _chronological_period_bounds(history_start, history_end)
    if bounds is None:
        return []
    start, development_end, _, _ = bounds
    selected = []
    for trade in trades or []:
        if str(trade.get("timeframe", "")).lower() != str(timeframe).lower():
            continue
        try:
            entry_time = _utc_timestamp(trade["entry_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if start <= entry_time <= development_end:
            selected.append(dict(trade))
    return selected


def _synchronized_validation_entry_candidates(
    trades, timeframe, history_start, history_end
):
    """Select validation entries using entry time only, never realized exits."""
    bounds = _chronological_period_bounds(history_start, history_end)
    if bounds is None:
        return []
    _, development_end, _, folds = bounds
    validation_end = folds[-1][1]
    selected = []
    for trade in trades or []:
        if str(trade.get("timeframe", "")).lower() != str(timeframe).lower():
            continue
        try:
            entry_time = _utc_timestamp(trade["entry_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if development_end < entry_time < validation_end:
            selected.append(dict(trade))
    return selected


def _synchronized_oos_trades(trades, timeframe, history_start, history_end):
    """Select validation-only trades, excluding the locked final 15% holdout."""
    bounds = _chronological_period_bounds(history_start, history_end)
    if bounds is None:
        return []
    _, development_end, _, folds = bounds
    validation_end = folds[-1][1]
    selected = []
    for trade in trades or []:
        if str(trade.get("timeframe", "")).lower() != str(timeframe).lower():
            continue
        try:
            entry_time = _utc_timestamp(trade["entry_time"])
            exit_time = _utc_timestamp(trade["exit_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        # Validation is half-open at its end: no outcome may borrow a bar
        # from the locked final holdout, even if it exits exactly on the boundary.
        if (
            development_end < entry_time < validation_end
            and entry_time <= exit_time < validation_end
        ):
            selected.append(dict(trade))
    return selected


def _portfolio_allocated_cost_trades(trades, accepted_positions):
    """Rebase fee inputs to the exact quantity/risk actually allocated by portfolio simulation."""
    def key(row):
        return (
            str(row.get("asset", "")).upper(),
            str(row.get("timeframe", "")).lower(),
            _utc_timestamp(row["entry_time"]),
            _utc_timestamp(row["exit_time"]),
        )

    candidates = {}
    for trade in trades or []:
        try:
            candidates.setdefault(key(trade), []).append(dict(trade))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue

    allocated = []
    for position in accepted_positions or []:
        try:
            position_key = key(position)
            matches = candidates.get(position_key) or []
            if not matches:
                continue
            trade = matches.pop(0)
            quantity = float(position["quantity"])
            risk_budget = float(position["allocated_risk_usd"])
            gross_pnl = float(position["realized_pnl_usd"])
            if min(quantity, risk_budget) <= 0 or not all(
                math.isfinite(value) for value in (quantity, risk_budget, gross_pnl)
            ):
                continue
            trade["hypothetical_quantity"] = quantity
            trade["hypothetical_risk_budget_usd"] = risk_budget
            trade["hypothetical_gross_pnl_usd"] = gross_pnl
            trade["portfolio_allocated_notional_usd"] = float(
                position["notional_usd"]
            )
            trade["portfolio_allocation_factor"] = float(
                position["allocation_factor"]
            )
            allocated.append(trade)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return allocated


def _metrics_row(strategy_name, asset, timeframe, period, trades):
    metrics = bt.calculate_metrics(trades)
    return {
        "strategy": strategy_name,
        "asset": asset,
        "timeframe": timeframe,
        "period": period,
        **metrics,
    }


def _utc_timestamp(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        raise ValueError("invalid history boundary")
    if stamp.tzinfo is None:
        return stamp.tz_localize("UTC")
    return stamp.tz_convert("UTC")


def _chronological_period_bounds(history_start, history_end):
    """Return 50% development, 35% validation folds, and a locked final 15%."""
    if history_start is None or history_end is None:
        return None
    try:
        start_time = _utc_timestamp(history_start)
        end_time = _utc_timestamp(history_end)
    except (TypeError, ValueError, OverflowError):
        return None
    if end_time <= start_time:
        return None

    total_duration = end_time - start_time
    development_end = start_time + total_duration * 0.50
    validation_end = start_time + total_duration * 0.85
    validation_duration = (validation_end - development_end) / 3
    folds = []
    for fold in range(1, 4):
        fold_start = development_end + validation_duration * (fold - 1)
        fold_end = (
            validation_end
            if fold == 3
            else development_end + validation_duration * fold
        )
        folds.append((fold_start, fold_end))
    return start_time, development_end, end_time, folds


def _out_of_sample_trades(trades, history_start, history_end):
    """Select validation trades only; the final 15% remains locked and unscored."""
    bounds = _chronological_period_bounds(history_start, history_end)
    if bounds is None:
        return []
    _, development_end, _, folds = bounds
    validation_end = folds[-1][1]
    selected = []
    for trade in trades or []:
        try:
            entry_time = _utc_timestamp(trade["entry_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        try:
            exit_time = _utc_timestamp(trade["exit_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        # The validation interval is half-open at the locked holdout boundary.
        if (
            development_end < entry_time < validation_end
            and entry_time <= exit_time < validation_end
        ):
            selected.append(dict(trade))
    return selected


def _minimum_research_bars(timeframe):
    """Require indicator warmup plus a complete forward-exit window."""
    if timeframe not in bt.PERIODS:
        raise ValueError(f"Unsupported research timeframe: {timeframe}")
    return int(bt.MIN_BARS) + int(bt.PERIODS[timeframe]["max_bars"])


def _truncate_history_to_validation(data):
    """Return a frame ending before the locked holdout plus full source bounds."""
    if data is None or not isinstance(data, pd.DataFrame) or data.empty:
        return data, None, None
    valid_index = pd.to_datetime(data.index, utc=True, errors="coerce")
    valid_index = pd.DatetimeIndex(valid_index)
    valid_index = valid_index[~valid_index.isna()]
    if valid_index.empty:
        return data.iloc[0:0].copy(), None, None
    history_start = valid_index.min()
    history_end = valid_index.max()
    bounds = _chronological_period_bounds(history_start, history_end)
    if bounds is None:
        return data.iloc[0:0].copy(), (history_start, history_end), None
    validation_end = bounds[3][-1][1]
    full_index = pd.to_datetime(data.index, utc=True, errors="coerce")
    mask = (~pd.isna(full_index)) & (full_index < validation_end)
    truncated = data.iloc[mask].copy()
    return truncated, (history_start, history_end), validation_end


def _research_window_trades(trades, history_start, history_end):
    """Keep only development/validation outcomes; discard the locked final 15%."""
    bounds = _chronological_period_bounds(history_start, history_end)
    if bounds is None:
        return []
    _, _, _, folds = bounds
    validation_end = folds[-1][1]
    selected = []
    for trade in trades or []:
        try:
            entry_time = _utc_timestamp(trade["entry_time"])
            exit_time = _utc_timestamp(trade["exit_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if entry_time <= exit_time < validation_end:
            selected.append(dict(trade))
    return selected


def _walk_forward_rows(
    strategy_name, trades, asset, timeframe, history_start, history_end
):
    """Development diagnostic, three validation folds, and an unscored holdout marker.

    The first 50% is diagnostic development history. The next 35% is divided
    into three chronological validation folds. The final 15% is deliberately
    not evaluated for any candidate strategy; it is reserved for a later,
    separately locked single-strategy test.
    """
    bounds = _chronological_period_bounds(history_start, history_end)
    if bounds is None:
        periods = [
            "EARLY_HISTORY_DIAGNOSTIC",
            "OUT_OF_SAMPLE_FOLD_1",
            "OUT_OF_SAMPLE_FOLD_2",
            "OUT_OF_SAMPLE_FOLD_3",
            "FINAL_HOLDOUT_LOCKED_NOT_EVALUATED",
        ]
        rows = [
            _metrics_row(strategy_name, asset, timeframe, period, [])
            for period in periods[:-1]
        ]
        rows.append({
            "strategy": strategy_name,
            "asset": asset,
            "timeframe": timeframe,
            "period": periods[-1],
        })
        for row in rows:
            row.update({
                "fold_start_utc": None,
                "fold_end_utc": None,
                "sample_size_sufficient": False,
                "probability_calibrated": False,
                "history_bounds_valid": False,
                "evaluation_status": "INVALID_HISTORY_BOUNDS",
                "holdout_locked": row["period"] == periods[-1],
            })
        return rows

    start_time, development_end, end_time, folds = bounds
    validation_end = folds[-1][1]
    frame = pd.DataFrame(trades or [])
    if not frame.empty and "entry_time" in frame:
        frame["_entry_time"] = pd.to_datetime(
            frame["entry_time"], utc=True, errors="coerce"
        )
        if "exit_time" in frame:
            frame["_exit_time"] = pd.to_datetime(
                frame["exit_time"], utc=True, errors="coerce"
            )
        else:
            frame["_exit_time"] = pd.NaT
        frame = frame.dropna(
            subset=["_entry_time", "_exit_time"]
        ).sort_values("_entry_time")
    else:
        frame = pd.DataFrame(columns=["_entry_time", "_exit_time"])

    early = (
        frame.loc[
            (frame["_entry_time"] <= development_end)
            & (frame["_exit_time"] <= development_end)
        ]
        .drop(columns=["_entry_time", "_exit_time"], errors="ignore")
        .to_dict("records")
    )
    rows = [_metrics_row(
        strategy_name, asset, timeframe, "EARLY_HISTORY_DIAGNOSTIC", early
    )]
    rows[0].update({
        "fold_start_utc": start_time.isoformat(),
        "fold_end_utc": development_end.isoformat(),
        "sample_size_sufficient": len(early) >= 100,
        "probability_calibrated": False,
        "history_bounds_valid": True,
        "evaluation_status": "DEVELOPMENT_DIAGNOSTIC",
        "holdout_locked": False,
    })

    for fold_number, (fold_start, fold_end) in enumerate(folds, start=1):
        if frame.empty:
            fold_trades = []
        else:
            mask = (
                (frame["_entry_time"] > development_end)
                & (frame["_entry_time"] >= fold_start)
                & (frame["_entry_time"] < fold_end)
                # A fold cannot borrow an outcome from a later fold or the
                # reserved final holdout; boundary timestamps are excluded.
                & (frame["_exit_time"] >= frame["_entry_time"])
                & (frame["_exit_time"] < fold_end)
            )
            fold_trades = frame.loc[mask].drop(
                columns=["_entry_time", "_exit_time"], errors="ignore"
            ).to_dict("records")
        row = _metrics_row(
            strategy_name, asset, timeframe,
            f"OUT_OF_SAMPLE_FOLD_{fold_number}", fold_trades
        )
        row.update({
            "fold_start_utc": fold_start.isoformat(),
            "fold_end_utc": fold_end.isoformat(),
            "sample_size_sufficient": len(fold_trades) >= 100,
            "probability_calibrated": False,
            "history_bounds_valid": True,
            "evaluation_status": "VALIDATION_FOLD",
            "holdout_locked": False,
        })
        rows.append(row)

    # Do not calculate any metric on this period for the candidate strategies.
    # A later final-holdout run must receive one already-selected locked strategy.
    rows.append({
        "strategy": strategy_name,
        "asset": asset,
        "timeframe": timeframe,
        "period": "FINAL_HOLDOUT_LOCKED_NOT_EVALUATED",
        "fold_start_utc": validation_end.isoformat(),
        "fold_end_utc": end_time.isoformat(),
        "sample_size_sufficient": False,
        "probability_calibrated": False,
        "history_bounds_valid": True,
        "evaluation_status": "LOCKED_NOT_EVALUATED",
        "holdout_locked": True,
    })
    return rows

def main():
    assets = bt.get_assets()
    timeframes = bt.get_timeframes()
    all_summary = []
    all_walk_forward = []
    all_trades = []
    all_oos_trades = []
    all_errors = []
    portfolio_rows = []
    oos_portfolio_rows = []
    history_bounds = {}
    research_history_status = {}

    if bt.BACKTEST_DATA_MODE != "replay":
        raise SystemExit("Research requires BACKTEST_DATA_MODE=replay")

    manifest_path = bt.SNAPSHOT_DIR / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"Snapshot manifest missing: {manifest_path}")
    with open(manifest_path, "r", encoding="utf-8") as manifest_file:
        snapshot_manifest = json.load(manifest_file)
    coverage_rows, coverage_summary = _snapshot_coverage(
        assets, timeframes, snapshot_manifest
    )
    coverage_summary.update({
        "research_split_policy": "CHRONOLOGICAL_50_35_15",
        "development_fraction": 0.50,
        "validation_fraction": 0.35,
        "locked_final_holdout_fraction": 0.15,
        "final_holdout_policy": "RESERVED_NOT_EVALUATED_DURING_RESEARCH",
        "final_holdout_used_for_strategy_selection": False,
        "research_history_minimum_bar_policy": (
            "MIN_BARS + max_bars permits at least one fully evaluable entry; "
            "statistical sufficiency is separately assessed at 100 trades per validation fold."
        ),
        "oos_calendar_policy": "VALIDATION_ONLY_PER_ASSET_TIMEFRAME_HISTORY_BOUNDS",
        "oos_portfolio_calendar_comparable": False,
        "oos_portfolio_note": (
            "This portfolio contains validation-period trades only. The final "
            "15% of each history window is locked and not evaluated for any "
            "candidate strategy. Asset/timeframe history windows differ, so "
            "the aggregate validation portfolio is not a synchronized "
            "calendar backtest."
        ),
    })
    pd.DataFrame(coverage_rows).to_csv(
        "strategy_research_coverage.csv", index=False
    )
    with open("strategy_research_status.json", "w", encoding="utf-8") as status_file:
        json.dump(coverage_summary, status_file, ensure_ascii=False, indent=2)
    print(
        "UNIVERSE COVERAGE:",
        coverage_summary["status"],
        f'{coverage_summary["available_combinations"]}/'
        f'{coverage_summary["expected_combinations"]}',
    )
    if coverage_summary["missing_combinations"]:
        print("MISSING SNAPSHOTS:", coverage_summary["missing_combinations"])

    print("RESEARCH ONLY — no live alerts, no orders, no parameter optimization")
    print("Assets:", ", ".join(asset for asset, _ in assets))
    print("Timeframes:", ", ".join(timeframes))
    print("Snapshot directory:", bt.SNAPSHOT_DIR)

    # Add a completed-daily-trend filter to M15 rows. A daily candle only
    # becomes available from the following UTC date, preventing lookahead.
    original_download_history = bt.download_history
    daily_cache = {}

    def download_history_with_daily_trend(ticker, interval, asset=None):
        data = original_download_history(ticker, interval, asset=asset)
        if data is not None and not data.empty and asset is not None:
            data, source_bounds, validation_end = _truncate_history_to_validation(data)
            if source_bounds is not None:
                history_bounds.setdefault((asset, interval), source_bounds)
                research_history_status[(asset, interval)] = {
                    "available_bars": len(data),
                    "required_bars": _minimum_research_bars(interval),
                    "validation_end_utc": (
                        validation_end.isoformat()
                        if validation_end is not None else None
                    ),
                }
        if data is None or interval != "15m" or asset is None:
            return data

        if asset not in daily_cache:
            daily = original_download_history(ticker, "1d", asset=asset)
            if daily is None or daily.empty:
                daily_cache[asset] = None
            else:
                daily_indicators = bt.add_indicators(daily.copy())
                available = pd.DataFrame({
                    "available_from": (
                        daily_indicators.index.normalize()
                        + pd.Timedelta(days=1)
                    ),
                    "daily_trend_up": (
                        daily_indicators["EMA50"]
                        > daily_indicators["EMA200"]
                    ).fillna(False).to_numpy(),
                    "daily_price_above_ema200": (
                        daily_indicators["Close"]
                        > daily_indicators["EMA200"]
                    ).fillna(False).to_numpy(),
                }).sort_values("available_from")
                daily_cache[asset] = available

        available = daily_cache[asset]
        if available is None or available.empty:
            data["DAILY_TREND_UP"] = False
            return data

        intraday_dates = pd.DataFrame({
            "row_number": range(len(data)),
            "session_date": data.index.normalize(),
        }).sort_values("session_date")
        mapped = pd.merge_asof(
            intraday_dates,
            available,
            left_on="session_date",
            right_on="available_from",
            direction="backward",
        ).sort_values("row_number")
        data["DAILY_TREND_UP"] = (
            mapped["daily_trend_up"].fillna(False).to_numpy()
        )
        data["DAILY_PRICE_ABOVE_EMA200"] = (
            mapped["daily_price_above_ema200"].fillna(False).to_numpy()
        )
        return data

    bt.download_history = download_history_with_daily_trend

    for strategy_name, evaluator in STRATEGIES.items():
        print(f"\n=== STRATEGY: {strategy_name} ===")
        bt.evaluate_signal_at = evaluator
        strategy_trades = []
        strategy_oos_trades = []

        bt.DOWNLOAD_ERRORS.clear()
        bt.EXCLUDED_OHLC_CANDLES.clear()
        bt.RR_REJECTIONS.clear()
        bt.SIGNAL_DIAGNOSTICS.clear()
        bt.SNAPSHOT_MANIFEST.clear()

        for asset, ticker in assets:
            for timeframe in timeframes:
                trades, error = bt.run_backtest(asset, ticker, timeframe)
                window_status = research_history_status.get((asset, timeframe))
                if (
                    window_status is not None
                    and window_status["available_bars"] < window_status["required_bars"]
                ):
                    trades = []
                    error = (
                        "Insufficient completed bars before locked final holdout: "
                        f"available={window_status['available_bars']}, "
                        f"required={window_status['required_bars']} "
                        "(indicator warmup + maximum forward holding window)"
                    )
                if error:
                    all_errors.append({
                        "strategy": strategy_name,
                        "asset": asset,
                        "timeframe": timeframe,
                        "error": error,
                    })
                    continue

                bounds = history_bounds.get((asset, timeframe))
                history_start, history_end = bounds if bounds else (None, None)
                research_trades = _research_window_trades(
                    trades, history_start, history_end
                )
                for trade in research_trades:
                    item = dict(trade)
                    item["strategy"] = strategy_name
                    strategy_trades.append(item)
                    all_trades.append(item)

                metrics = bt.calculate_metrics(research_trades)
                all_summary.append({
                    "strategy": strategy_name,
                    "asset": asset,
                    "timeframe": timeframe,
                    "sample": "DEVELOPMENT_AND_VALIDATION_DIAGNOSTIC_NOT_FOR_SELECTION",
                    **metrics,
                })
                all_walk_forward.extend(
                    _walk_forward_rows(
                        strategy_name, research_trades, asset, timeframe,
                        history_start, history_end,
                    )
                )
                pair_oos_trades = _out_of_sample_trades(
                    research_trades, history_start, history_end
                )
                strategy_oos_trades.extend(pair_oos_trades)
                for oos_trade in pair_oos_trades:
                    item = dict(oos_trade)
                    item["strategy"] = strategy_name
                    all_oos_trades.append(item)
                print(
                    f"{asset} {timeframe}: n={metrics['trades']} "
                    f"avgR={metrics['average_R']:.4f} "
                    f"PF={metrics['profit_factor_R']}"
                )

        portfolio = bt.simulate_portfolio(
            strategy_trades,
            capital_usd=bt.INITIAL_CAPITAL_USD,
        )
        portfolio_rows.append({
            "strategy": strategy_name,
            "sample": "DEVELOPMENT_AND_VALIDATION_DIAGNOSTIC_NOT_FOR_SELECTION",
            **portfolio["summary"],
        })

        oos_portfolio = bt.simulate_portfolio(
            strategy_oos_trades,
            capital_usd=bt.INITIAL_CAPITAL_USD,
        )
        oos_portfolio_rows.append({
            "strategy": strategy_name,
            "sample": "VALIDATION_ONLY_FINAL_15PCT_LOCKED",
            "evaluation_period": "VALIDATION_ONLY",
            "universe_coverage_status": coverage_summary["status"],
            "universe_expected_combinations": coverage_summary["expected_combinations"],
            "universe_available_combinations": coverage_summary["available_combinations"],
            "oos_calendar_policy": coverage_summary["oos_calendar_policy"],
            "portfolio_calendar_comparable": False,
            **oos_portfolio["summary"],
        })

    broker_scenario_rows = _broker_cost_sensitivity_rows(all_oos_trades)
    for row in broker_scenario_rows:
        row["evaluation_period"] = "VALIDATION_ONLY"
    pd.DataFrame(broker_scenario_rows).to_csv(
        "strategy_research_broker_cost_scenarios.csv", index=False
    )

    failed_pairs = sorted({
        (str(row["asset"]).upper(), str(row["timeframe"]).lower())
        for row in all_errors
    })
    failed_pair_set = set(failed_pairs)
    for coverage_row in coverage_rows:
        key = (
            str(coverage_row["asset"]).upper(),
            str(coverage_row["timeframe"]).lower(),
        )
        if key in failed_pair_set and coverage_row["status"] == "AVAILABLE":
            coverage_row["status"] = "RESEARCH_ERROR"
    coverage_summary["research_error_combinations"] = [
        {"asset": asset, "timeframe": timeframe}
        for asset, timeframe in failed_pairs
    ]
    coverage_summary["research_history_window_bar_status"] = [
        {
            "asset": asset,
            "timeframe": timeframe,
            **status,
            "status": (
                "MINIMUM_EXECUTION_WINDOW_AVAILABLE"
                if status["available_bars"] >= status["required_bars"]
                else "INSUFFICIENT_AFTER_LOCKED_HOLDOUT"
            ),
        }
        for (asset, timeframe), status in sorted(research_history_status.items())
    ]
    if failed_pairs:
        coverage_summary["status"] = "PARTIAL"
    calendar_rows, calendar_summary = _history_calendar_coverage(
        history_bounds, assets, timeframes
    )
    core_assets = [
        (asset, ticker)
        for asset, ticker in assets
        if asset not in {"CSPX", "CNDX"}
    ]
    core_asset_names = {asset for asset, _ in core_assets}
    core_calendar_rows, core_calendar_summary = _history_calendar_coverage(
        history_bounds, core_assets, timeframes
    )
    coverage_summary["history_calendar_coverage"] = calendar_summary
    coverage_summary["core_stocks_crypto_history_calendar_coverage"] = (
        core_calendar_summary
    )
    pd.DataFrame(calendar_rows).to_csv(
        "strategy_research_history_calendar_coverage.csv", index=False
    )
    pd.DataFrame(core_calendar_rows).to_csv(
        "strategy_research_core_history_calendar_coverage.csv", index=False
    )

    synchronized_rows = []
    synchronized_cost_rows = []
    net_portfolio_rows = []
    net_rr_trade_rows = []
    net_sizing_sweep_rows = []
    sizing_caps = (0.0025, 0.005, 0.0075)
    for timeframe in timeframes:
        timeframe_window = calendar_summary["by_timeframe"][str(timeframe).lower()]
        if not timeframe_window["common_window_exists"]:
            for strategy_name in STRATEGIES:
                synchronized_rows.append({
                    "strategy": strategy_name,
                    "timeframe": timeframe,
                    "status": "NO_COMMON_CALENDAR_WINDOW",
                    "evaluation_period": "VALIDATION_ONLY",
                    "common_start_utc": timeframe_window["common_start_utc"],
                    "common_end_utc": timeframe_window["common_end_utc"],
                    "oos_start_utc": None,
                    "oos_end_utc": None,
                    "validation_start_utc": None,
                    "validation_end_exclusive_utc": None,
                    "locked_holdout_start_utc": None,
                    "locked_holdout_end_utc": None,
                    "universe_available_series": timeframe_window["available_series"],
                    "universe_expected_series": timeframe_window["expected_series"],
                    "costs_included": False,
                })
            continue

        common_start = timeframe_window["common_start_utc"]
        common_end = timeframe_window["common_end_utc"]
        split_bounds = _chronological_period_bounds(common_start, common_end)
        _, _, _, validation_folds = split_bounds
        validation_start = validation_folds[0][0]
        validation_end = validation_folds[-1][1]
        timeframe_universe_status = timeframe_window["status"]

        for strategy_name in STRATEGIES:
            source_trades = [
                trade for trade in all_trades
                if trade.get("strategy") == strategy_name
            ]
            selected = _synchronized_oos_trades(
                source_trades, timeframe, common_start, common_end
            )
            # For entry-time diagnostics, select by entry timestamp only.
            # Do not require a known exit inside validation.
            entry_candidates = _synchronized_validation_entry_candidates(
                source_trades, timeframe, common_start, common_end
            )
            development_candidates = _synchronized_development_entry_candidates(
                source_trades, timeframe, common_start, common_end
            )
            metrics = bt.calculate_metrics(selected)
            portfolio = bt.simulate_portfolio(
                selected, capital_usd=bt.INITIAL_CAPITAL_USD
            )
            for broker_scenario, cost_model, fee_model_note in _net_portfolio_cost_scenarios():
                for spread_bps in (0, 5, 10, 20):
                    scenario_costs = {
                        **cost_model,
                        "spread_bps": spread_bps,
                    }
                    net_portfolio = bt.simulate_portfolio(
                        selected,
                        capital_usd=bt.INITIAL_CAPITAL_USD,
                        execution_costs=scenario_costs,
                    )
                    # Realized exit/result fields are never passed to this
                    # entry-time opportunity diagnostic.
                    net_rr_trade_rows.extend(
                        _net_rr_trade_diagnostic_rows(
                            entry_candidates,
                            strategy_name,
                            timeframe,
                            broker_scenario,
                            spread_bps,
                            cost_model,
                            capital_usd=bt.INITIAL_CAPITAL_USD,
                        )
                    )
                    net_rr_trade_rows.extend(
                        _net_rr_trade_diagnostic_rows(
                            development_candidates, strategy_name, timeframe,
                            broker_scenario, spread_bps, cost_model,
                            capital_usd=bt.INITIAL_CAPITAL_USD,
                            evaluation_period="DEVELOPMENT_ONLY",
                        )
                    )
                    net_portfolio_rows.append({
                        "strategy": strategy_name,
                        "timeframe": timeframe,
                        "status": timeframe_universe_status,
                        "evaluation_period": "VALIDATION_ONLY",
                        "validation_start_utc": validation_start.isoformat(),
                        "validation_end_exclusive_utc": validation_end.isoformat(),
                        "locked_holdout_start_utc": validation_end.isoformat(),
                        "locked_holdout_end_utc": common_end,
                        "broker_scenario": broker_scenario,
                        "fee_model_note": fee_model_note,
                        "spread_bps_scenario": spread_bps,
                        **net_portfolio["summary"],
                    })

                    if (
                        strategy_name == "daily_swing_donchian_breakout"
                        and str(timeframe).lower() == "1d"
                    ):
                        for sizing_cap in sizing_caps:
                            sized_portfolio = bt.simulate_portfolio(
                                selected,
                                capital_usd=bt.INITIAL_CAPITAL_USD,
                                max_portfolio_risk_pct=0.03,
                                max_risk_per_trade_pct=sizing_cap,
                                execution_costs={
                                    **cost_model,
                                    "spread_bps": spread_bps,
                                },
                            )
                            net_sizing_sweep_rows.append({
                                "strategy": strategy_name,
                                "timeframe": timeframe,
                                "evaluation_period": "VALIDATION_ONLY",
                                "validation_start_utc": validation_start.isoformat(),
                                "validation_end_exclusive_utc": validation_end.isoformat(),
                                "locked_holdout_start_utc": validation_end.isoformat(),
                                "locked_holdout_end_utc": common_end,
                                "candidate_trades_same_input": len(selected),
                                "max_risk_per_trade_pct": sizing_cap,
                                "max_portfolio_risk_pct": 0.03,
                                "broker_scenario": broker_scenario,
                                "fee_model_note": fee_model_note,
                                "spread_bps_scenario": spread_bps,
                                "net_scenario_status": "HYPOTHETICAL_NET_SCENARIO_NOT_VERIFIED",
                                **sized_portfolio["summary"],
                            })
            synchronized_rows.append({
                "strategy": strategy_name,
                "timeframe": timeframe,
                "status": timeframe_universe_status,
                "evaluation_period": "VALIDATION_ONLY",
                "common_start_utc": common_start,
                "common_end_utc": common_end,
                "oos_start_utc": validation_start.isoformat(),
                "oos_end_utc": validation_end.isoformat(),
                "validation_start_utc": validation_start.isoformat(),
                "validation_end_exclusive_utc": validation_end.isoformat(),
                "locked_holdout_start_utc": validation_end.isoformat(),
                "locked_holdout_end_utc": common_end,
                "universe_available_series": timeframe_window["available_series"],
                "universe_expected_series": timeframe_window["expected_series"],
                "trades": metrics["trades"],
                "wins": metrics["wins"],
                "losses": metrics["losses"],
                "trade_win_rate_pct": metrics["win_rate_pct"],
                "total_R": metrics["total_R"],
                "average_R": metrics["average_R"],
                "profit_factor_R": metrics["profit_factor_R"],
                "max_drawdown_R": metrics["max_drawdown_R"],
                "average_duration_bars": metrics["average_duration_bars"],
                **portfolio["summary"],
                "costs_included": False,
                "interpretation": (
                    "Synchronized validation-only portfolio within this "
                    "timeframe; final 15% is locked and unscored. Broker costs "
                    "are in the separate validation-only sensitivity report."
                ),
            })
            allocated_cost_trades = _portfolio_allocated_cost_trades(
                selected, portfolio.get("trades", [])
            )
            allocated_cost_rows = _broker_cost_sensitivity_rows(
                allocated_cost_trades
            )
            for row in allocated_cost_rows:
                row["evaluation_period"] = "VALIDATION_ONLY"
            synchronized_cost_rows.extend(allocated_cost_rows)

    # The two ETFs have only ~59 days of shared 15m history. Run a second,
    # separately labelled OOS portfolio for the 10 stocks/crypto assets whose
    # shared 15m history spans almost the full 700-day snapshot.
    core_synchronized_rows = []
    core_net_portfolio_rows = []
    mtf_asset_class_net_rows = []
    for timeframe in timeframes:
        core_window = core_calendar_summary["by_timeframe"][
            str(timeframe).lower()
        ]
        if not core_window["common_window_exists"]:
            for strategy_name in STRATEGIES:
                core_synchronized_rows.append({
                    "universe_group": "CORE_STOCKS_CRYPTO_10",
                    "strategy": strategy_name,
                    "timeframe": timeframe,
                    "status": "NO_COMMON_CALENDAR_WINDOW",
                    "universe_available_series": core_window["available_series"],
                    "universe_expected_series": core_window["expected_series"],
                    "trades": 0,
                    "evaluation_period": "VALIDATION_ONLY",
                    "validation_start_utc": None,
                    "validation_end_exclusive_utc": None,
                    "locked_holdout_start_utc": None,
                    "locked_holdout_end_utc": None,
                    "costs_included": False,
                })
            continue

        core_start = core_window["common_start_utc"]
        core_end = core_window["common_end_utc"]
        core_split = _chronological_period_bounds(core_start, core_end)
        _, _, _, core_validation_folds = core_split
        core_validation_start = core_validation_folds[0][0]
        core_validation_end = core_validation_folds[-1][1]

        for strategy_name in STRATEGIES:
            source_trades = [
                trade for trade in all_trades
                if trade.get("strategy") == strategy_name
                and str(trade.get("asset", "")).upper() in core_asset_names
            ]
            selected = _synchronized_oos_trades(
                source_trades, timeframe, core_start, core_end
            )
            metrics = bt.calculate_metrics(selected)
            portfolio = bt.simulate_portfolio(
                selected, capital_usd=bt.INITIAL_CAPITAL_USD
            )
            core_synchronized_rows.append({
                "universe_group": "CORE_STOCKS_CRYPTO_10",
                "strategy": strategy_name,
                "timeframe": timeframe,
                "status": core_window["status"],
                "common_start_utc": core_start,
                "common_end_utc": core_end,
                "oos_start_utc": core_validation_start.isoformat(),
                "oos_end_utc": core_validation_end.isoformat(),
                "validation_start_utc": core_validation_start.isoformat(),
                "validation_end_exclusive_utc": core_validation_end.isoformat(),
                "locked_holdout_start_utc": core_validation_end.isoformat(),
                "locked_holdout_end_utc": core_end,
                "universe_available_series": core_window["available_series"],
                "universe_expected_series": core_window["expected_series"],
                "trades": metrics["trades"],
                "wins": metrics["wins"],
                "losses": metrics["losses"],
                "trade_win_rate_pct": metrics["win_rate_pct"],
                "total_R": metrics["total_R"],
                "average_R": metrics["average_R"],
                "profit_factor_R": metrics["profit_factor_R"],
                "max_drawdown_R": metrics["max_drawdown_R"],
                "average_duration_bars": metrics["average_duration_bars"],
                **portfolio["summary"],
                "costs_included": False,
                "interpretation": (
                    "Synchronized validation-only sample for five US stocks "
                    "and five crypto assets; ETFs excluded to avoid truncating "
                    "the common M15 history. Final 15% remains locked."
                ),
            })

            for broker_scenario, cost_model, fee_model_note in _net_portfolio_cost_scenarios():
                for spread_bps in (0, 5, 10, 20):
                    net_portfolio = bt.simulate_portfolio(
                        selected,
                        capital_usd=bt.INITIAL_CAPITAL_USD,
                        execution_costs={
                            **cost_model,
                            "spread_bps": spread_bps,
                        },
                    )
                    core_net_portfolio_rows.append({
                        "universe_group": "CORE_STOCKS_CRYPTO_10",
                        "strategy": strategy_name,
                        "timeframe": timeframe,
                        "status": core_window["status"],
                        "evaluation_period": "VALIDATION_ONLY",
                        "validation_start_utc": core_validation_start.isoformat(),
                        "validation_end_exclusive_utc": core_validation_end.isoformat(),
                        "locked_holdout_start_utc": core_validation_end.isoformat(),
                        "locked_holdout_end_utc": core_end,
                        "broker_scenario": broker_scenario,
                        "fee_model_note": fee_model_note,
                        "spread_bps_scenario": spread_bps,
                        **net_portfolio["summary"],
                    })

            # Isolate stock and crypto economics for one explicitly named
            # research hypothesis, without allowing one class to subsidize the
            # other. This exploratory breakdown is not a strategy ranking or
            # approval. Each class receives its own independent virtual $1,000.
            if (
                strategy_name == "mtf_daily_price_confirmed_pullback"
                and str(timeframe).lower() == "15m"
            ):
                class_universes = _asset_class_universes(core_asset_names)
                all_cost_scenarios = _net_portfolio_cost_scenarios()
                for asset_class, class_assets in class_universes.items():
                    class_asset_set = set(class_assets)
                    class_trades = [
                        trade for trade in selected
                        if str(trade.get("asset", "")).upper() in class_asset_set
                    ]
                    if not class_trades:
                        continue
                    class_portfolio = bt.simulate_portfolio(
                        class_trades, capital_usd=bt.INITIAL_CAPITAL_USD
                    )
                    if asset_class == "US_STOCKS":
                        relevant_scenarios = [
                            item for item in all_cost_scenarios
                            if item[0] in {
                                "ETORO_REAL_STOCK_1USD_CRYPTO_1PCT",
                                "ETORO_REAL_STOCK_2USD_CRYPTO_1PCT",
                            }
                        ]
                    else:
                        relevant_scenarios = [
                            item for item in all_cost_scenarios
                            if item[0] in {
                                "ETORO_REAL_STOCK_1USD_CRYPTO_1PCT",
                                "ETORO_STOCKS_BITVAVO_USDC_0P05PCT_STOCK_1USD",
                            }
                        ]
                    for broker_scenario, cost_model, fee_model_note in relevant_scenarios:
                        for spread_bps in (0, 5, 10, 20):
                            net_class_portfolio = bt.simulate_portfolio(
                                class_trades,
                                capital_usd=bt.INITIAL_CAPITAL_USD,
                                execution_costs={
                                    **cost_model,
                                    "spread_bps": spread_bps,
                                },
                            )
                            mtf_asset_class_net_rows.append({
                                "strategy": strategy_name,
                                "timeframe": timeframe,
                                "asset_class": asset_class,
                                "evaluation_period": "VALIDATION_ONLY",
                                "validation_start_utc": core_validation_start.isoformat(),
                                "validation_end_exclusive_utc": core_validation_end.isoformat(),
                                "locked_holdout_start_utc": core_validation_end.isoformat(),
                                "locked_holdout_end_utc": core_end,
                                "assets_included": ",".join(class_assets),
                                "trades_in_class": len(class_trades),
                                "independent_reference_capital_usd": bt.INITIAL_CAPITAL_USD,
                                "portfolio_is_additive": False,
                                "broker_scenario": broker_scenario,
                                "fee_model_note": fee_model_note,
                                "spread_bps_scenario": spread_bps,
                                "gross_ending_equity_usd": class_portfolio["summary"].get(
                                    "ending_equity_usd"
                                ),
                                **net_class_portfolio["summary"],
                            })

    pd.DataFrame(core_synchronized_rows).to_csv(
        "strategy_research_core_synchronized_calendar.csv", index=False
    )
    pd.DataFrame(core_net_portfolio_rows).to_csv(
        "strategy_research_core_net_aware_portfolio.csv", index=False
    )
    pd.DataFrame(mtf_asset_class_net_rows).to_csv(
        "strategy_research_mtf_asset_class_net_portfolio.csv", index=False
    )

    pd.DataFrame(synchronized_rows).to_csv(
        "strategy_research_synchronized_calendar.csv", index=False
    )
    pd.DataFrame(synchronized_cost_rows).to_csv(
        "strategy_research_synchronized_broker_cost_scenarios.csv",
        index=False,
    )
    pd.DataFrame(net_portfolio_rows).to_csv(
        "strategy_research_net_aware_portfolio.csv",
        index=False,
    )
    pd.DataFrame(net_rr_trade_rows).to_csv(
        "strategy_research_net_rr_by_trade.csv",
        index=False,
    )
    pd.DataFrame(net_sizing_sweep_rows).to_csv(
        "strategy_research_net_sizing_sweep.csv",
        index=False,
    )
    for portfolio_row in oos_portfolio_rows:
        portfolio_row["universe_coverage_status"] = coverage_summary["status"]
    pd.DataFrame(coverage_rows).to_csv(
        "strategy_research_coverage.csv", index=False
    )
    with open("strategy_research_status.json", "w", encoding="utf-8") as status_file:
        json.dump(coverage_summary, status_file, ensure_ascii=False, indent=2)

    pd.DataFrame(all_summary).to_csv("strategy_research_summary.csv", index=False)
    pd.DataFrame(all_walk_forward).to_csv("strategy_research_walkforward.csv", index=False)
    pd.DataFrame(all_trades).to_csv("strategy_research_trades.csv", index=False)
    pd.DataFrame(all_errors).to_csv("strategy_research_errors.csv", index=False)
    pd.DataFrame(portfolio_rows).to_csv("strategy_research_portfolio.csv", index=False)
    pd.DataFrame(oos_portfolio_rows).to_csv(
        "strategy_research_oos_portfolio.csv", index=False
    )

    print("\n=== PORTFOLIO COMPARISON (GROSS, COSTS NOT INCLUDED) ===")
    for row in portfolio_rows:
        print(
            row["strategy"],
            "GROSS_PNL_USD=", round(row.get("gross_pnl_usd", 0.0), 2),
            "max_DD_USD=", round(row.get("max_drawdown_usd", 0.0), 2),
            "accepted=", row.get("trades_accepted", 0),
        )

    print("\\n=== VALIDATION PORTFOLIO ONLY (GROSS, FINAL 15% LOCKED) ===")
    for row in oos_portfolio_rows:
        print(
            row["strategy"],
            "GROSS_PNL_USD=", round(row.get("gross_pnl_usd", 0.0), 2),
            "max_DD_USD=", round(row.get("max_drawdown_usd", 0.0), 2),
            "accepted=", row.get("trades_accepted", 0),
        )




XTB_OMI_SYMBOLS = {
    "AAPL": "AAPL.US",
    "MSFT": "MSFT.US",
    "NVDA": "NVDA.US",
    "TSLA": "TSLA.US",
    "TTWO": "TTWO.US",
    "CSPX": "CSPX.UK",
    "CNDX": "CNDX.UK",
}

def _broker_cost_sensitivity_rows(
    oos_trades,
    assets_config=None,
    spread_bps_values=(0, 5, 10, 20),
    xtb_monthly_turnover_limit_usd=100000.0,
):
    """Compare published-fee scenarios without pretending historical spreads are known.

    This is a per-trade expectancy sensitivity report, not a portfolio equity
    curve. XTB zero-commission rows are conditional on eligible real OMI
    instruments, a USD account for USD-quoted assets, monthly OMI turnover
    below the provider's published regulatory threshold (approximated
    conservatively in USD), and no additional turnover from activity outside
    this research strategy. Non-USD crypto quote pairs are excluded.
    """
    assets_config = assets_config or bt.ASSETS
    prepared = []

    for source in oos_trades or []:
        trade = dict(source)
        asset = str(trade.get("asset", "")).upper()
        config = assets_config.get(asset, {})
        asset_type = str(config.get("type", "")).upper()
        currency = str(config.get("currency", "")).upper()
        try:
            entry = float(trade["entry"])
            exit_price = float(trade["exit"])
            quantity = float(trade["hypothetical_quantity"])
            risk_budget = float(trade["hypothetical_risk_budget_usd"])
            gross_pnl = float(trade["hypothetical_gross_pnl_usd"])
            entry_time = _utc_timestamp(trade["entry_time"])
            exit_time = _utc_timestamp(trade["exit_time"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue

        values = (entry, exit_price, quantity, risk_budget, gross_pnl)
        if (
            asset_type not in {"STOCK", "ETF", "CRYPTO"}
            or not all(math.isfinite(value) for value in values)
            or min(entry, exit_price, quantity, risk_budget) <= 0
        ):
            continue

        trade["_asset"] = asset
        trade["_asset_type"] = asset_type
        trade["_currency"] = currency
        trade["_entry_notional"] = entry * quantity
        trade["_exit_notional"] = exit_price * quantity
        trade["_turnover"] = (entry + exit_price) * quantity
        trade["_risk_budget"] = risk_budget
        trade["_gross_pnl"] = gross_pnl
        trade["_entry_month"] = entry_time.strftime("%Y-%m")
        trade["_exit_month"] = exit_time.strftime("%Y-%m")
        prepared.append(trade)

    if not prepared:
        return []

    # XTB's advertised 0% OMI commission depends on monthly turnover. Estimate
    # turnover for each research strategy across all stock/ETF executions.
    monthly_turnover = {}
    strategy_currency_ok = {}
    strategy_instrument_ok = {}
    for trade in prepared:
        if trade["_asset_type"] not in {"STOCK", "ETF"}:
            continue
        strategy = str(trade.get("strategy", "unknown"))
        monthly_turnover.setdefault(strategy, {})
        strategy_currency_ok[strategy] = (
            strategy_currency_ok.get(strategy, True)
            and trade["_currency"] == "USD"
        )
        strategy_instrument_ok[strategy] = (
            strategy_instrument_ok.get(strategy, True)
            and trade["_asset"] in XTB_OMI_SYMBOLS
        )
        bucket = monthly_turnover[strategy]
        bucket[trade["_entry_month"]] = (
            bucket.get(trade["_entry_month"], 0.0)
            + trade["_entry_notional"]
        )
        bucket[trade["_exit_month"]] = (
            bucket.get(trade["_exit_month"], 0.0)
            + trade["_exit_notional"]
        )

    max_monthly_turnover = {
        strategy: max(months.values(), default=0.0)
        for strategy, months in monthly_turnover.items()
    }
    xtb_eligible = {
        strategy: (
            max_monthly_turnover.get(strategy, 0.0)
            <= float(xtb_monthly_turnover_limit_usd)
            and strategy_currency_ok.get(strategy, False)
            and strategy_instrument_ok.get(strategy, False)
        )
        for strategy in monthly_turnover
    }

    groups = {}
    for trade in prepared:
        strategy = str(trade.get("strategy", "unknown"))
        asset = trade["_asset"]
        asset_type = trade["_asset_type"]
        timeframe = str(trade.get("timeframe", "unknown"))
        key = (strategy, asset, timeframe)
        groups.setdefault(key, []).append(trade)

    rows = []
    for (strategy, asset, timeframe), group in sorted(groups.items()):
        asset_type = group[0]["_asset_type"]
        venues = []

        # eToro publishes $1 or $2 per side for stocks depending on country
        # of residence and exchange; the exact account ticket is not assumed.
        # Report both bounds for stocks. ETFs are commission-free and standard
        # real-crypto fees are 1% per side, subject to Club-tier reductions.
        if asset_type == "STOCK":
            venues.extend([
                ("ETORO_REAL", "published_fee_scenario"),
                ("ETORO_REAL", "published_fee_scenario_upper_bound"),
            ])
        elif asset_type in {"ETF", "CRYPTO"}:
            venues.append(("ETORO_REAL", "published_fee_scenario"))

        if asset_type in {"STOCK", "ETF"}:
            venues.append(("XTB_OMI", "zero_commission_conditional"))

        for venue, fee_mode in venues:
            if venue == "XTB_OMI" and not xtb_eligible.get(strategy, False):
                eligibility_note = (
                    "ZERO_COMMISSION_NOT_ASSUMED: monthly turnover threshold "
                    "or USD quote-currency condition not met"
                )
            elif venue == "XTB_OMI":
                eligibility_note = (
                    "CONDITIONAL: XTB OMI symbol mapping verified, USD account, "
                    "external account turnover not included"
                )
            else:
                eligibility_note = (
                    "REAL execution assumed; stock commission is shown at "
                    "$1/$2 per side depending on residence/exchange; Club tier "
                    "and exact ticket remain unconfirmed"
                )

            for spread_bps in spread_bps_values:
                gross_r_values = []
                net_r_values = []
                commission_total = 0.0
                spread_total = 0.0
                gross_total = 0.0
                net_total = 0.0
                valid = venue != "XTB_OMI" or xtb_eligible.get(strategy, False)

                if valid:
                    for trade in group:
                        turnover = trade["_turnover"]
                        if venue == "ETORO_REAL":
                            if asset_type == "STOCK":
                                commission = (
                                    4.0
                                    if fee_mode == "published_fee_scenario_upper_bound"
                                    else 2.0
                                )
                            elif asset_type == "ETF":
                                commission = 0.0
                            else:
                                commission = turnover * 0.01
                        elif venue == "XTB_OMI":
                            commission = 0.0

                        spread_cost = turnover * float(spread_bps) / 20000.0
                        total_cost = commission + spread_cost
                        gross_r = trade["_gross_pnl"] / trade["_risk_budget"]
                        net_pnl = trade["_gross_pnl"] - total_cost
                        net_r = net_pnl / trade["_risk_budget"]

                        gross_r_values.append(gross_r)
                        net_r_values.append(net_r)
                        commission_total += commission
                        spread_total += spread_cost
                        gross_total += trade["_gross_pnl"]
                        net_total += net_pnl

                positive_r = sum(value for value in net_r_values if value > 0)
                negative_r = -sum(value for value in net_r_values if value < 0)
                rows.append({
                    "strategy": strategy,
                    "asset": asset,
                    "timeframe": timeframe,
                    "broker_symbol": (
                        XTB_OMI_SYMBOLS.get(asset)
                        if venue == "XTB_OMI"
                        else asset
                    ),
                    "venue": venue,
                    "fee_mode": fee_mode,
                    "spread_bps_scenario": float(spread_bps),
                    "trades": len(group),
                    "gross_pnl_usd_reference": round(gross_total, 6) if valid else None,
                    "gross_total_R_reference": round(sum(gross_r_values), 6) if valid else None,
                    "commission_scenario_usd": round(commission_total, 6) if valid else None,
                    "spread_scenario_usd": round(spread_total, 6) if valid else None,
                    "total_assumed_cost_usd": round(commission_total + spread_total, 6) if valid else None,
                    "scenario_net_pnl_usd_reference": round(net_total, 6) if valid else None,
                    "scenario_net_total_R": round(sum(net_r_values), 6) if valid else None,
                    "scenario_net_average_R": (
                        round(sum(net_r_values) / len(net_r_values), 6)
                        if valid and net_r_values else None
                    ),
                    "scenario_win_rate_pct": (
                        round(100 * sum(value > 0 for value in net_r_values) / len(net_r_values), 4)
                        if valid and net_r_values else None
                    ),
                    "scenario_profit_factor_R": (
                        round(positive_r / negative_r, 6)
                        if valid and negative_r > 0 else None
                    ),
                    "xtb_max_monthly_omi_turnover_usd": (
                        round(max_monthly_turnover.get(strategy, 0.0), 2)
                        if venue == "XTB_OMI" else None
                    ),
                    "scenario_status": (
                        "NOT_PRICED_XTB_ZERO_COMMISSION_CONDITION_NOT_MET"
                        if not valid else "HYPOTHETICAL_FEE_AND_SPREAD_SCENARIO"
                    ),
                    "eligibility_note": eligibility_note,
                    "historical_spread_verified": False,
                    "actual_costs_complete": False,
                    "interpretation": "PER_TRADE_EXPECTANCY_ONLY_NOT_PORTFOLIO_RETURN",
                })

    return rows



if __name__ == "__main__":
    main()
