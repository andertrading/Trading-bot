"""Estimate a simulated taker round trip against one public Bitvavo book."""

from datetime import datetime, timezone
from decimal import Decimal
import json
from urllib.request import urlopen


TAKER_RATE = Decimal("0.0025")


def levels(rows, *, descending):
    parsed = [(Decimal(price), Decimal(size)) for price, size in rows]
    if not parsed or any(
        not value.is_finite() or value <= 0 for level in parsed for value in level
    ):
        raise ValueError("Book levels must have finite positive prices and sizes")
    prices = [price for price, _ in parsed]
    if prices != sorted(prices, reverse=descending):
        raise ValueError("Book levels are out of order")
    return parsed


def round_trip(book, notional):
    if not notional.is_finite() or notional <= 0:
        raise ValueError("Notional must be finite and positive")
    asks = levels(book["asks"], descending=False)
    bids = levels(book["bids"], descending=True)
    if bids[0][0] >= asks[0][0]:
        raise ValueError("Book is locked or crossed")

    quote_left = notional
    base_bought = Decimal(0)
    for price, available in asks:
        spend = min(quote_left, price * available)
        base_bought += spend / price
        quote_left -= spend
        if not quote_left:
            break
    if quote_left:
        raise ValueError("Insufficient ask depth")

    base_left = base_bought
    proceeds = Decimal(0)
    for price, available in bids:
        filled = min(base_left, available)
        proceeds += filled * price
        base_left -= filled
        if not base_left:
            break
    if base_left:
        raise ValueError("Insufficient bid depth")

    commission = (notional + proceeds) * TAKER_RATE
    book_cost = notional - proceeds
    total_cost = book_cost + commission
    return {
        "book_cost_eur": book_cost,
        "commission_eur": commission,
        "total_cost_eur": total_cost,
        "total_bps": total_cost / notional * 10_000,
    }


def main():
    for market in ("BTC-EUR", "ETH-EUR"):
        with urlopen(f"https://api.bitvavo.com/v2/{market}/book?depth=25", timeout=15) as response:
            book = json.load(response)
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for notional in (Decimal(100), Decimal(200)):
            costs = round_trip(book, notional)
            print(json.dumps({
                "retrieved_utc": timestamp,
                "market": market,
                "notional_eur": str(notional),
                **{key: format(value, ".6f") for key, value in costs.items()},
            }))


if __name__ == "__main__":
    main()
