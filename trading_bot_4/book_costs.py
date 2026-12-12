"""Estimate a simulated taker round trip against one public Bitvavo book."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
from statistics import median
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


def capture():
    snapshots = []
    for market in ("BTC-EUR", "ETH-EUR"):
        with urlopen(f"https://api.bitvavo.com/v2/{market}/book?depth=25", timeout=15) as response:
            book = json.load(response)
        snapshots.append({
            "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
            "market": market,
            "book": book,
        })
    return snapshots


def observations(snapshots):
    for snapshot in snapshots:
        for notional in (Decimal(100), Decimal(200)):
            yield {
                "retrieved_utc": snapshot["retrieved_utc"],
                "market": snapshot["market"],
                "notional_eur": str(notional),
                **round_trip(snapshot["book"], notional),
            }


def summarize(snapshots):
    groups = defaultdict(dict)
    for row in observations(snapshots):
        group = groups[row["market"], row["notional_eur"]]
        timestamp = datetime.fromisoformat(row["retrieved_utc"])
        if timestamp.utcoffset() is None:
            raise ValueError("Archived timestamps must include an offset")
        timestamp = timestamp.astimezone(timezone.utc)
        cost = row["total_bps"]
        if group.setdefault(timestamp, cost) != cost:
            raise ValueError("Conflicting costs for the same market, size and timestamp")

    for (market, notional), samples in sorted(groups.items()):
        costs = list(samples.values())
        coverage = {
            day: {band: 0 for band in ("00-08", "08-16", "16-24")}
            for day in ("weekday", "weekend")
        }
        for timestamp in samples:
            day = "weekend" if timestamp.weekday() >= 5 else "weekday"
            start = timestamp.hour // 8 * 8
            coverage[day][f"{start:02d}-{start + 8:02d}"] += 1
        yield {
            "market": market,
            "notional_eur": notional,
            "samples": len(samples),
            "distinct_hours_utc": len({time.replace(minute=0, second=0, microsecond=0) for time in samples}),
            "coverage_utc": coverage,
            "first_utc": min(samples).isoformat(),
            "last_utc": max(samples).isoformat(),
            "min_bps": min(costs),
            "median_bps": median(costs),
            "max_bps": max(costs),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--save", type=Path, help="Save the public books to a new JSON file")
    source.add_argument("--summary", nargs="+", type=Path, help="Summarize saved books offline")
    args = parser.parse_args()
    if args.summary:
        snapshots = [sample for path in args.summary for sample in json.loads(path.read_text())]
        if not snapshots:
            parser.error("No archived snapshots to summarize")
        rows = list(summarize(snapshots))
    else:
        snapshots = capture()
        rows = list(observations(snapshots))
        if args.save:
            with args.save.open("x", encoding="utf-8") as file:
                json.dump(snapshots, file)
                file.write("\n")
    for row in rows:
        print(json.dumps(row, default=lambda value: format(value, ".6f")))


if __name__ == "__main__":
    main()
