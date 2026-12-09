import tempfile
import unittest
from pathlib import Path

from research.twelvedata_historical_price_crosscheck import (
    max_ohlc_deviation_pct,
    read_bars,
    relative_volume_threshold_summary,
    session_alignment,
    split_boundary_report,
)


class TestTwelveDataHistoricalPriceCrosscheck(unittest.TestCase):
    def test_exact_ohlc_match_passes(self):
        bars = {
            "2024-06-07": {"Open": 120.0, "High": 122.0, "Low": 119.0, "Close": 121.0, "Volume": 10.0},
            "2024-06-10": {"Open": 121.0, "High": 123.0, "Low": 120.0, "Close": 122.0, "Volume": 11.0},
        }
        maximum, fields, common, comparisons = max_ohlc_deviation_pct(bars, bars)
        self.assertEqual(maximum, 0.0)
        self.assertEqual(len(common), 2)
        self.assertEqual(comparisons, 8)
        self.assertTrue(all(value == 0.0 for value in fields.values()))

    def test_unmatched_twelvedata_session_fails_alignment(self):
        td = {
            "2025-12-24": {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0},
            "2025-12-25": {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0},
            "2025-12-26": {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0},
        }
        yahoo = {
            "2025-12-24": dict(td["2025-12-24"]),
            "2025-12-26": dict(td["2025-12-26"]),
        }
        td_only, yahoo_only = session_alignment(td, yahoo)
        self.assertEqual(td_only, ["2025-12-25"])
        self.assertEqual(yahoo_only, [])

    def test_missing_twelvedata_session_is_reported(self):
        td = {
            "2025-12-24": {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0},
            "2025-12-26": {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0},
        }
        yahoo = {
            "2025-12-24": dict(td["2025-12-24"]),
            "2025-12-25": {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1.0},
            "2025-12-26": dict(td["2025-12-26"]),
        }
        td_only, yahoo_only = session_alignment(td, yahoo)
        self.assertEqual(td_only, [])
        self.assertEqual(yahoo_only, ["2025-12-25"])

    def test_relative_volume_threshold_flip_is_reported_not_verified(self):
        td = {}
        yahoo = {}
        for index in range(20):
            day = f"2025-01-{index + 1:02d}"
            volume_td = 13.0 if index == 19 else 10.0
            volume_yahoo = 12.0 if index == 19 else 10.0
            base = {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0}
            td[day] = {**base, "Volume": volume_td}
            yahoo[day] = {**base, "Volume": volume_yahoo}
        result = relative_volume_threshold_summary(
            td, yahoo, sorted(td)
        )
        self.assertEqual(result["valid_sessions"], 1)
        self.assertEqual(result["threshold_flips"], 1)
        self.assertEqual(result["threshold_flip_dates"], ["2025-01-20"])
        self.assertEqual(result["twelvedata_only_bonus_dates"], ["2025-01-20"])
        self.assertEqual(result["yahoo_only_bonus_dates"], [])
        self.assertEqual(result["volume_verification"], "NOT_ESTABLISHED")

    def test_split_boundary_is_checked_without_inventing_split_returns(self):
        bars = {
            "2024-06-07": {"Open": 120.0, "High": 122.0, "Low": 119.0, "Close": 120.0, "Volume": 10.0},
            "2024-06-10": {"Open": 121.0, "High": 123.0, "Low": 120.0, "Close": 122.0, "Volume": 11.0},
        }
        result = split_boundary_report(bars, {
            "date": "2024-06-10",
            "ratio": 10.0,
            "official_source": "https://example.com/split",
        })
        self.assertEqual(result["status"], "CONTINUOUS")
        self.assertEqual(result["split_ratio"], 10.0)
        self.assertLess(result["boundary_close_ratio"], 1.25)

    def test_split_boundary_gap_fails_closed(self):
        bars = {
            "2022-08-24": {"Open": 900.0, "High": 910.0, "Low": 890.0, "Close": 900.0, "Volume": 10.0},
            "2022-08-25": {"Open": 300.0, "High": 310.0, "Low": 290.0, "Close": 300.0, "Volume": 11.0},
        }
        with self.assertRaisesRegex(ValueError, "discontinuity"):
            split_boundary_report(bars, {
                "date": "2022-08-25",
                "ratio": 3.0,
                "official_source": "https://example.com/split",
            })

    def test_read_bars_rejects_duplicate_dates(self):
        content = (
            "datetime,Open,High,Low,Close,Volume\n"
            "2024-06-07 00:00:00+00:00,120,122,119,121,10\n"
            "2024-06-07 00:00:00+00:00,120,122,119,121,10\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.csv"
            path.write_text(content, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate daily date"):
                read_bars(path, "datetime")


if __name__ == "__main__":
    unittest.main()
