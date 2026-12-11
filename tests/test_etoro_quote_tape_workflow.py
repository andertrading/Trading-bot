import re
import unittest
from pathlib import Path


class EtoroQuoteTapeWorkflowTests(unittest.TestCase):
    def test_quote_tape_is_scheduled_every_15_minutes(self):
        path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "etoro_quote_tape.yml"
        content = path.read_text(encoding="utf-8")
        self.assertIn('cron: "*/15 * * * *"', content)
        for secret in (
            "ETORO_API_KEY",
            "ETORO_USER_KEY",
            "UPSTASH_REDIS_REST_URL",
            "UPSTASH_REDIS_REST_TOKEN",
        ):
            self.assertIn(secret, content)
        self.assertIn("python etoro_quote_tape.py", content)
        self.assertIn("default: false", content)
        self.assertIn("inputs.confirm_read_only_capture == true", content)

    def test_quote_tape_retains_only_the_sanitized_capture_summary(self):
        path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "etoro_quote_tape.yml"
        content = path.read_text(encoding="utf-8")
        self.assertIn("set -o pipefail", content)
        self.assertIn("python etoro_quote_tape.py | tee quote-capture-diagnostics.json", content)
        self.assertIn("path: quote-capture-diagnostics.json", content)
        self.assertIn("retention-days: 7", content)

    def test_manual_report_workflow_is_read_only_and_requires_confirmation(self):
        path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "etoro_quote_tape_report.yml"
        content = path.read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", content)
        self.assertIn("default: false", content)
        self.assertIn("confirm_read_only_report", content)
        self.assertIn("inputs.confirm_read_only_report == true", content)
        self.assertIn("etoro_quote_tape_report.py", content)
        self.assertIn("etoro_quote_tape_signal_alignment.py", content)
        self.assertIn("UPSTASH_REDIS_REST_URL", content)
        self.assertIn("UPSTASH_REDIS_REST_TOKEN", content)
        self.assertNotIn("ETORO_API_KEY", content)
        self.assertNotIn("ETORO_USER_KEY", content)
        self.assertNotIn("TELEGRAM_TOKEN", content)
        self.assertIn("contents: read", content)
        expression_start = "$" + "{{"
        self.assertIn("if: " + expression_start + " inputs.confirm_read_only_report == true }}", content)
        self.assertNotIn(chr(92) + expression_start, content)
        self.assertIn("REPORT_DAYS: " + expression_start + " inputs.days }}", content)
        self.assertIn('etoro_quote_tape_signal_alignment.py --days "${REPORT_DAYS}"', content)
        self.assertNotIn('etoro_quote_tape_signal_alignment.py --days "__REPORT_DAYS__"', content)

    def test_quote_tape_has_read_only_repository_permissions(self):
        path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "etoro_quote_tape.yml"
        content = path.read_text(encoding="utf-8")
        permissions = re.search(r"permissions:\s*\n\s+contents:\s+(\w+)", content)
        self.assertIsNotNone(permissions)
        self.assertEqual(permissions.group(1), "read")
        self.assertNotIn("TELEGRAM_TOKEN", content)
        self.assertNotIn("ETORO_ACCOUNT", content)


if __name__ == "__main__":
    unittest.main()
