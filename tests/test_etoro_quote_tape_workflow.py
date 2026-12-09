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
