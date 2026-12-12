from decimal import Decimal

import pytest

from trading_bot_4.book_costs import round_trip


def test_round_trip_walks_both_sides_and_charges_on_each_fill_value():
    book = {"asks": [["10", "1"], ["12", "5"]], "bids": [["9", "2"], ["8", "5"]]}
    costs = round_trip(book, Decimal(34))
    assert costs["book_cost_eur"] == Decimal(8)
    assert costs["commission_eur"] == Decimal("0.15")
    assert costs["total_cost_eur"] == Decimal("8.15")


@pytest.mark.parametrize(
    ("asks", "bids", "side"),
    [([["10", "1"]], [["9", "10"]], "ask"), ([["10", "10"]], [["9", "1"]], "bid")],
)
def test_round_trip_rejects_insufficient_depth(asks, bids, side):
    with pytest.raises(ValueError, match=f"Insufficient {side} depth"):
        round_trip({"asks": asks, "bids": bids}, Decimal(20))
