"""Measure shared BTC and ETH market exposure using development candles only."""

import json

import pandas as pd

from trading_bot_4.development import ASSETS, DEVELOPMENT_END, DEVELOPMENT_START, MIDPOINT, load_history


def compare_returns(returns):
    btc = returns["BTC"]
    eth = returns["ETH"]
    btc_tail = btc.le(btc.quantile(0.10))
    eth_tail = eth.le(eth.quantile(0.10))
    return {
        "days": len(returns),
        "pearson": round(btc.corr(eth), 4),
        "spearman": round(btc.rank().corr(eth.rank()), 4),
        "same_direction_pct": round(100 * (btc.mul(eth) > 0).mean(), 2),
        "btc_worst_decile_days": int(btc_tail.sum()),
        "shared_worst_decile_days": int((btc_tail & eth_tail).sum()),
    }


def main():
    closes = pd.DataFrame({asset: load_history(asset)["Close"] for asset in ASSETS})
    returns = closes.pct_change(fill_method=None)
    periods = {
        "development": (DEVELOPMENT_START, DEVELOPMENT_END),
        "first_half": (DEVELOPMENT_START, MIDPOINT),
        "second_half": (MIDPOINT, DEVELOPMENT_END),
    }
    report = {
        name: compare_returns(returns.loc[(returns.index >= start) & (returns.index < end)])
        for name, (start, end) in periods.items()
    }
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
