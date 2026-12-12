from decimal import Decimal
import unittest

from trading_bot_4.book_costs import round_trip, summarize


class BookCostTests(unittest.TestCase):
    def test_round_trip_walks_both_sides_and_charges_on_each_fill_value(self):
        book = {"asks": [["10", "1"], ["12", "5"]], "bids": [["9", "2"], ["8", "5"]]}
        costs = round_trip(book, Decimal(34))
        self.assertEqual(costs["book_cost_eur"], Decimal(8))
        self.assertEqual(costs["commission_eur"], Decimal("0.15"))
        self.assertEqual(costs["total_cost_eur"], Decimal("8.15"))

    def test_round_trip_rejects_insufficient_depth(self):
        cases = [
            ([["10", "1"]], [["9", "10"]], "ask"),
            ([["10", "10"]], [["9", "1"]], "bid"),
        ]
        for asks, bids, side in cases:
            with self.subTest(side=side):
                with self.assertRaisesRegex(ValueError, f"Insufficient {side} depth"):
                    round_trip({"asks": asks, "bids": bids}, Decimal(20))

    def test_summary_deduplicates_files_and_reports_time_coverage(self):
        first = {
            "market": "BTC-EUR",
            "retrieved_utc": "2026-12-12T00:00:00+01:00",
            "book": {"asks": [["100", "3"]], "bids": [["99", "3"]]},
        }
        later = {
            **first,
            "retrieved_utc": "2026-12-12T08:00:00+00:00",
            "book": {"asks": [["100", "3"]], "bids": [["98", "3"]]},
        }
        rows = list(summarize([first, later, first]))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["samples"], 2)
            self.assertEqual(row["distinct_hours_utc"], 2)
            self.assertEqual(row["coverage_utc"], {
                "weekday": {"00-08": 0, "08-16": 0, "16-24": 1},
                "weekend": {"00-08": 0, "08-16": 1, "16-24": 0},
            })
            self.assertLess(row["min_bps"], row["median_bps"])
            self.assertLess(row["median_bps"], row["max_bps"])
