import unittest

from etoro_quote_tape import summarize_quote_capture_assets


class QuoteCaptureDiagnosticsTests(unittest.TestCase):
    def test_returns_per_asset_status_without_bid_ask_or_provider_errors(self):
        snapshot = {
            "assets": {
                "AAPL": {
                    "status": "FRESH_REALTIME",
                    "actionable_quote": True,
                    "quote_age_seconds": 2.5,
                    "spread_bps": "3.25",
                    "bid": "100.00",
                    "ask": "100.03",
                    "error": None,
                },
                "BTC": {
                    "status": "QUOTE_REJECTED",
                    "actionable_quote": False,
                    "quote_age_seconds": None,
                    "spread_bps": None,
                    "bid": None,
                    "ask": None,
                    "error": "provider detail must not be logged",
                    "rejection_reason": "untrusted diagnostic text",
                },
            }
        }

        result = summarize_quote_capture_assets(snapshot)

        self.assertEqual(
            result,
            {
                "AAPL": {
                    "status": "FRESH_REALTIME",
                    "actionable_quote": True,
                    "quote_age_seconds": 2.5,
                    "spread_bps": "3.25",
                },
                "BTC": {
                    "status": "QUOTE_REJECTED",
                    "actionable_quote": False,
                    "quote_age_seconds": None,
                    "spread_bps": None,
                    "rejection_reason": "UNCLASSIFIED",
                },
            },
        )
        self.assertEqual(list(result), ["AAPL", "BTC"])
        self.assertNotIn("bid", str(result))
        self.assertNotIn("ask", str(result))
        self.assertNotIn("provider detail", str(result))

    def test_rejects_invalid_asset_status(self):
        with self.assertRaises(ValueError):
            summarize_quote_capture_assets({
                "assets": {"AAPL": {"status": "UNKNOWN"}}
            })

    def test_rejects_invalid_assets_container(self):
        with self.assertRaises(ValueError):
            summarize_quote_capture_assets({"assets": []})


if __name__ == "__main__":
    unittest.main()
