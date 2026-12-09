import unittest
from pathlib import Path


class EtoroMarketEvidenceWorkflowTests(unittest.TestCase):
    def test_three_daily_session_captures_are_read_only_manual_and_retained(self):
        workflow = Path(".github/workflows/etoro_market_evidence.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn('cron: "45 14 * * 1-5"', workflow)
        self.assertIn('cron: "0 17 * * 1-5"', workflow)
        self.assertIn('cron: "30 19 * * 1-5"', workflow)
        self.assertNotIn('cron: "30 13 * * 1-5"', workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("permissions:\n  contents: read", workflow)
        self.assertIn("retention-days: 90", workflow)
        self.assertIn("        env:\n          ETORO_API_KEY:", workflow)
        self.assertIn(
            '"etoro_market_evidence.py", "--sample-amount-usd", "100"',
            workflow,
        )
        self.assertIn("subprocess.run(", workflow)


if __name__ == "__main__":
    unittest.main()
