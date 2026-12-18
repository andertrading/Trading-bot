"""Trading Bot 4's frozen Bitvavo development-only replay."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
import pandas as pd

from indicators import calculate_atr
from portfolio_backtest import simulate_portfolio

ASSETS = ("BTC", "ETH")
HISTORY_START = pd.Timestamp("2020-01-01", tz="UTC")
DEVELOPMENT_START = pd.Timestamp("2020-08-11", tz="UTC")
DEVELOPMENT_END = pd.Timestamp("2023-10-10", tz="UTC")
MIDPOINT = (DEVELOPMENT_START + (DEVELOPMENT_END - DEVELOPMENT_START) / 2).floor("D")
FX = 1.12
TAKER_RATE = 0.0025
CAPITAL = 1000.0
DAY = pd.Timedelta(days=1)


def load_history(asset):
    records = []
    chunk = 900 * DAY
    start = HISTORY_START
    while start < DEVELOPMENT_END:
        end = min(start + chunk, DEVELOPMENT_END)
        query = urlencode({
            "interval": "1d", "limit": 1000, "start": (start - DAY).value // 10**6,
            "end": end.value // 10**6,
        })
        with urlopen(f"https://api.bitvavo.com/v2/{asset}-EUR/candles?{query}", timeout=15) as response:
            rows = json.load(response)
        records.extend(row for row in rows if start.value // 10**6 <= row[0] < end.value // 10**6)
        start = end

    frame = pd.DataFrame(records, columns=["time", "Open", "High", "Low", "Close", "Volume"])
    frame.index = pd.to_datetime(frame.pop("time"), unit="ms", utc=True)
    frame = frame.sort_index().astype(float)
    expected = pd.date_range(HISTORY_START, DEVELOPMENT_END - DAY, freq="D")
    if not frame.index.equals(expected):
        raise ValueError(f"{asset}: missing or duplicate days in development")
    prices = frame[["Open", "High", "Low", "Close"]]
    if (
        not np.isfinite(frame.to_numpy()).all()
        or prices.le(0).any().any()
        or frame["Volume"].lt(0).any()
        or frame["High"].lt(prices.max(axis=1)).any()
        or frame["Low"].gt(prices.min(axis=1)).any()
    ):
        raise ValueError(f"{asset}: invalid OHLCV in development")
    return frame


def signals(history):
    weekly = history["Close"].resample("W-SUN").last()
    above = weekly.gt(weekly.rolling(40).mean()).where(weekly.rolling(40).count().eq(40))
    flags = pd.DataFrame({
        "enter": above.eq(True) & above.shift().eq(False),
        "leave": above.eq(False) & above.shift().eq(True),
        "stop": weekly - 3 * calculate_atr(history, 14).reindex(weekly.index),
    })
    flags.index += DAY
    return flags


def breakout_signals(history):
    highs = history["High"].shift().rolling(20).max()
    lows = history["Low"].shift().rolling(10).min()
    median_volume = history["Volume"].shift().rolling(20).median()
    close = history["Close"]
    flags = pd.DataFrame({
        "enter": close.gt(highs) & history["Volume"].ge(1.5 * median_volume),
        "leave": close.lt(lows),
        "stop": close - 3 * calculate_atr(history, 14),
    })
    flags.index += DAY
    return flags


def reversal_signals(history):
    close = history["Close"]
    prior_atr = calculate_atr(history, 14).shift()
    flags = pd.DataFrame({
        "enter": close.gt(close.rolling(200).mean()) & close.diff().le(-2 * prior_atr),
        "leave": False,
        "stop": close - 2 * prior_atr,
    })
    flags.index += DAY
    return flags


def trades_in_window(
    asset, history, start, end, rule=None, exit_reason="WEEKLY_EXIT", max_days=None,
):
    events = (signals if rule is None else rule)(history)
    position = None
    trades = []
    window = history.loc[(history.index >= start) & (history.index < end)]
    for timestamp, row in window.iterrows():
        if position is None and timestamp in events.index:
            event = events.loc[timestamp]
            stop = event.stop
            if event.enter and 0 < stop < row.Open:
                position = {
                    "asset": asset, "timeframe": "1d", "score": 85,
                    "entry_time": timestamp, "entry": row.Open * FX, "stop": stop * FX,
                }
        if position is None:
            continue

        stop_eur = position["stop"] / FX
        if row.Open <= stop_eur:
            exit_price, reason = row.Open, "STOP_GAP"
        elif max_days is not None and timestamp - position["entry_time"] >= max_days * DAY:
            exit_price, reason = row.Open, "TIME_EXIT"
        elif timestamp in events.index and events.loc[timestamp, "leave"]:
            exit_price, reason = row.Open, exit_reason
        elif row.Low <= stop_eur:
            exit_price, reason = stop_eur, "STOP"
        elif timestamp == window.index[-1]:
            exit_price, reason = row.Close, "WINDOW_END"
        else:
            continue

        exit_usd = exit_price * FX
        trades.append({
            **position, "exit": exit_usd, "exit_time": timestamp,
            "result_R": (exit_usd - position["entry"]) / (position["entry"] - position["stop"]),
            "exit_reason": reason,
        })
        position = None
    return trades


def trade_attribution(trades):
    by_asset = {}
    for asset in ASSETS:
        asset_trades = [trade for trade in trades if trade["asset"] == asset]
        pnl = [trade["realized_pnl_usd"] for trade in asset_trades]
        by_asset[asset] = {
            "trades": len(pnl),
            "net_pnl_usd": round(sum(pnl), 8),
            "median_trade_net_usd": round(median(pnl), 8) if pnl else None,
        }

    winners = sorted(
        (trade["realized_pnl_usd"] for trade in trades if trade["realized_pnl_usd"] > 0),
        reverse=True,
    )
    return {
        "by_asset": by_asset,
        "winning_trades": len(winners),
        "largest_win_usd": winners[0] if winners else None,
        "top_three_share_of_winning_pnl_pct": (
            round(100 * sum(winners[:3]) / sum(winners), 6) if winners else None
        ),
    }


def audit(rule=signals, exit_reason="WEEKLY_EXIT", *, max_days=None, trim_best=False):
    history = {asset: load_history(asset) for asset in ASSETS}
    hashes = {
        asset: sha256(frame.to_csv().encode("utf-8")).hexdigest()
        for asset, frame in history.items()
    }
    rows = []
    for label, start, end in (
        ("first_half", DEVELOPMENT_START, MIDPOINT),
        ("second_half", MIDPOINT, DEVELOPMENT_END),
    ):
        trades = [
            trade for asset, frame in history.items()
            for trade in trades_in_window(asset, frame, start, end, rule, exit_reason, max_days)
        ]
        for friction_bps in (10, 30):
            rate = TAKER_RATE + friction_bps / 10_000
            costs = {
                "venue": "BITVAVO_SPOT", "stock_fee_per_side_usd": 0.0,
                "crypto_rate_per_side": TAKER_RATE, "spread_bps": 2 * friction_bps,
                "minimum_order_usd": 5 * FX,
            }
            result = simulate_portfolio(
                trades, capital_usd=CAPITAL, max_risk_per_trade_pct=0.01,
                max_portfolio_risk_pct=0.03, execution_costs=costs,
                reserve_net_stop_risk=True,
            )
            passive_equity = sum(
                CAPITAL / len(ASSETS) / (1 + rate)
                * frame.loc[end - DAY, "Close"] / frame.loc[start, "Open"]
                * (1 - rate)
                for frame in history.values()
            )
            rows.append({
                "period": label, "start_utc": start.isoformat(), "end_exclusive_utc": end.isoformat(),
                "friction_bps_per_side": friction_bps, "passive_ending_equity_usd": passive_equity,
                **result["summary"],
                "trade_attribution": trade_attribution(result["trades"]),
            })

    stress = [row for row in rows if row["friction_bps_per_side"] == 30]
    passed = sum(row["trades_accepted"] for row in stress) >= 30 and all(
        row["net_pnl_usd"] > 0 for row in stress
    )
    if trim_best:
        for row in rows:
            best_trade = row["trade_attribution"]["largest_win_usd"] or 0
            row["net_pnl_excluding_best_win_usd"] = round(row["net_pnl_usd"] - best_trade, 8)
        passed = passed and all(row["net_pnl_excluding_best_win_usd"] > 0 for row in stress)
    return {"decision": "PASS_DEVELOPMENT" if passed else "STOP_HYPOTHESIS",
            "history_sha256": hashes, "scenarios": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    strategy = parser.add_mutually_exclusive_group()
    strategy.add_argument("--volume-breakout", action="store_true")
    strategy.add_argument("--shock-reversal", action="store_true")
    args = parser.parse_args()
    if args.shock_reversal:
        result = audit(reversal_signals, max_days=7, trim_best=True)
    elif args.volume_breakout:
        result = audit(breakout_signals, "BREAKOUT_EXIT")
    else:
        result = audit()
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
