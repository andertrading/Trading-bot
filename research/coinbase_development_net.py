"""Measure the archived Coinbase M15 development cohort under eToro cost assumptions."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from backtest_v3 import run_backtest
from portfolio_backtest import simulate_portfolio
from research.development_daily_strategy_screen import ETORO_SCENARIOS, SPREADS
from strategy_research import _net_portfolio_cost_scenarios

ASSETS = ("BTC", "ETH", "SOL", "XLM", "XRP")
SNAPSHOT_SHA256 = "e77a7222993e68ecc8436e2ff98bff9e3e12da14059e87d6da209973304edf69"
DEVELOPMENT_GRID = pd.date_range(
    "2025-01-07 22:45", "2025-12-08 23:15", freq="15min", tz="UTC",
)


def development_trades(snapshot):
    if sha256(snapshot.read_bytes()).hexdigest() != SNAPSHOT_SHA256:
        raise ValueError("Unexpected Coinbase archive checksum")
    trades = []
    with ZipFile(snapshot) as archive:
        for asset in ASSETS:
            with archive.open(f"{asset}_15m.csv") as handle:
                history = pd.read_csv(handle, nrows=len(DEVELOPMENT_GRID), parse_dates=["timestamp"])
            history = history.set_index("timestamp")
            if not history.index.equals(DEVELOPMENT_GRID):
                raise ValueError(f"{asset}: unexpected development grid")
            history = history[["open", "high", "low", "close", "volume"]].rename(columns=str.title)
            volume = history["Volume"]
            zeros = int(volume.eq(0).sum())
            history.attrs.update(
                volume_quality="contains_zero_bars" if zeros else "available",
                volume_column_present=True,
                volume_invalid_count_before_normalization=0,
                volume_positive_count_before_normalization=len(history) - zeros,
                volume_zero_count_before_normalization=zeros,
            )
            ledger, error = run_backtest(
                asset, f"{asset}-USD", "15m", history=history,
                require_positive_entry_volume=True, require_positive_exit_volume=True,
            )
            if error:
                raise ValueError(f"{asset}: {error}")
            trades.extend(ledger)
    return trades


def audit(snapshot):
    trades = development_trades(snapshot)
    scenarios = {name: model for name, model, _ in _net_portfolio_cost_scenarios()}
    # In a crypto-only cohort the eToro stock-fee variants are identical.
    etoro = scenarios[ETORO_SCENARIOS[0]]
    risk_limits = dict(capital_usd=1000.0, max_risk_per_trade_pct=0.01, max_portfolio_risk_pct=0.03)
    gross = simulate_portfolio(trades, **risk_limits)
    rows = []
    for minimum in (0.0, 10.0, 25.0, 50.0):
        for spread in SPREADS:
            net = simulate_portfolio(
                trades, **risk_limits, execution_costs={**etoro, "spread_bps": spread, "minimum_order_usd": minimum},
                reserve_net_stop_risk=True,
            )
            summary = net["summary"]
            accepted = summary["trades_accepted"]
            rows.append({
                **summary,
                "minimum_order_usd": minimum,
                "minimum_order_rejections": sum(
                    row["reason"] == "below_minimum_order_usd" for row in net["rejections"]
                ),
                "evaluation_period": "DEVELOPMENT_ONLY",
                "source_venue": "Coinbase Exchange",
                "crypto_fee_per_side": etoro["crypto_rate_per_side"],
                "net_expectancy_usd": summary["net_pnl_usd"] / accepted if accepted else None,
                "zero_cost_portfolio_return_pct": gross["summary"]["return_pct"],
                "zero_cost_portfolio_trades": gross["summary"]["trades_accepted"],
            })
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("summary_csv", type=Path)
    args = parser.parse_args()
    audit(args.snapshot).to_csv(args.summary_csv, index=False)


if __name__ == "__main__":
    main()
