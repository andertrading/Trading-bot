"""Replay the frozen UCITS ETF trend study from archived Yahoo Chart responses."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

SYMBOLS = ("SPYI", "EUNA")
INITIAL_EUR = 892.86
HISTORY_START = pd.Timestamp("2018-01-01")
RESERVED_START = pd.Timestamp("2023-10-10")
PERIODS = (
    (pd.Timestamp("2019-01-01"), pd.Timestamp("2021-01-01")),
    (pd.Timestamp("2021-01-01"), RESERVED_START),
)


def load_quotes(path, symbol):
    result, = json.loads(path.read_bytes())["chart"]["result"]
    meta = result["meta"]
    if (meta["symbol"], meta["currency"], meta["fullExchangeName"]) != (f"{symbol}.DE", "EUR", "XETRA"):
        raise ValueError(f"{symbol}: unexpected listing")
    index = (
        pd.to_datetime(result["timestamp"], unit="s", utc=True)
        .tz_convert(ZoneInfo("Europe/Berlin")).tz_localize(None).normalize()
    )
    quote, = result["indicators"]["quote"]
    adjusted, = result["indicators"]["adjclose"]
    prices = pd.DataFrame({
        "open": quote["open"], "close": quote["close"], "adjusted": adjusted["adjclose"],
    }, index=index)
    prices = prices.loc[(prices.index >= HISTORY_START) & (prices.index < RESERVED_START)]
    if (
        prices.empty or not prices.index.is_unique or not prices.index.is_monotonic_increasing
        or not np.isfinite(prices.to_numpy()).all() or prices.le(0).any().any()
    ):
        raise ValueError(f"{symbol}: invalid development prices")
    return pd.DataFrame({
        "open": prices["open"] * prices["adjusted"] / prices["close"],
        "close": prices["adjusted"],
        "reported_open": prices["open"],
        "reported_close": prices["close"],
    })


def monthly_states(closes):
    closes_at_month_end = closes.groupby(closes.index.to_period("M")).last()
    mean = closes_at_month_end.rolling(10).mean()
    return closes_at_month_end.gt(mean).shift(1, fill_value=False)


def replay(quotes, start, end, *, passive, stress):
    # The stress rate includes the variable part of clearing.
    fixed_exchange, variable = (0.92, 0.001008) if stress else (0.0, 0.0005)
    cash = {symbol: INITIAL_EUR / len(quotes) for symbol in quotes}
    units = dict.fromkeys(quotes, 0.0)
    states = {symbol: monthly_states(frame["close"]) for symbol, frame in quotes.items()}
    sessions = next(iter(quotes.values())).index
    sessions = sessions[(sessions >= start) & (sessions < end)]
    equity = [INITIAL_EUR]
    fees = 0.0
    orders = 0
    last_month = None

    for date in sessions:
        month = date.to_period("M")
        if month != last_month:
            for symbol, frame in quotes.items():
                buy = passive or bool(states[symbol].loc[month])
                price = float(frame.at[date, "open"])
                if buy and not units[symbol] and cash[symbol] > fixed_exchange + 1.25:
                    notional = min(
                        (cash[symbol] - fixed_exchange - 1.25) / (1 + variable),
                        (cash[symbol] - fixed_exchange) / (1 + variable + 0.0005),
                    )
                    units[symbol] = notional / price
                    fees += cash[symbol] - notional
                    cash[symbol] = 0.0
                    orders += 1
                elif not buy and units[symbol]:
                    notional = units[symbol] * price
                    charge = max(1.25, 0.0005 * notional) + fixed_exchange + variable * notional
                    cash[symbol] += notional - charge
                    units[symbol] = 0.0
                    fees += charge
                    orders += 1
            last_month = month
        equity.append(sum(cash[symbol] + units[symbol] * frame.at[date, "close"] for symbol, frame in quotes.items()))

    ending = equity[-1]
    for symbol, frame in quotes.items():
        if units[symbol]:
            notional = units[symbol] * float(frame.at[sessions[-1], "close"])
            charge = max(1.25, 0.0005 * notional) + fixed_exchange + variable * notional
            ending -= charge
            fees += charge
            orders += 1
    equity.append(ending)
    curve = np.array(equity)
    drawdown = (1 - curve / np.maximum.accumulate(curve)).max()
    years = (end - start).days / 365.2425
    return {
        "ending_eur": round(float(ending), 8),
        "annualized_return_pct": round(float(100 * ((ending / INITIAL_EUR) ** (1 / years) - 1)), 8),
        "max_drawdown_pct": round(float(100 * drawdown), 8),
        "orders": orders,
        "execution_cost_eur": round(fees, 8),
    }


def audit(archive_dir):
    paths = {symbol: archive_dir / symbol for symbol in SYMBOLS}
    quotes = {symbol: load_quotes(path, symbol) for symbol, path in paths.items()}
    if not quotes["SPYI"].index.equals(quotes["EUNA"].index) or len(quotes["SPYI"]) != 1467:
        raise ValueError("Expected 1,467 matching development sessions")
    scenarios = []
    for start, end in PERIODS:
        for stress in (False, True):
            trend = replay(quotes, start, end, passive=False, stress=stress)
            passive = replay(quotes, start, end, passive=True, stress=stress)
            passes = (
                trend["max_drawdown_pct"] <= 0.8 * passive["max_drawdown_pct"]
                and trend["annualized_return_pct"] >= passive["annualized_return_pct"] - 2
            )
            scenarios.append({
                "start": str(start.date()), "end_exclusive": str(end.date()),
                "stress": stress, "trend": trend, "passive": passive, "passes": passes,
            })
    passed = all(row["passes"] for row in scenarios if row["stress"])
    return {
        "archive_sha256": {symbol: sha256(path.read_bytes()).hexdigest() for symbol, path in paths.items()},
        "decision": "PASS_DEVELOPMENT" if passed else "STOP_HYPOTHESIS",
        "scenarios": scenarios,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_dir", type=Path, help="Directory with files SPYI and EUNA")
    args = parser.parse_args()
    print(json.dumps(audit(args.archive_dir), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
