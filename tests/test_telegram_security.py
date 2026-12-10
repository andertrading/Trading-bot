import unittest
from unittest.mock import patch

import requests

import Bot
import notifier


class TestTelegramTokenLogging(unittest.TestCase):

    def test_bot_message_request_error_does_not_log_token(self):
        token = "BOT_TOKEN_SECRET"

        with (
            patch.object(Bot, "TELEGRAM_ENABLED", True),
            patch.object(
                Bot,
                "TELEGRAM_API_URL",
                f"https://api.telegram.org/bot{token}",
            ),
            patch(
                "Bot.requests.post",
                side_effect=requests.RequestException(
                    f"Request failed for bot{token}/sendMessage"
                ),
            ),
        ):
            with self.assertLogs("Bot", level="ERROR") as captured:
                result = Bot.send_telegram_message("test")

        self.assertFalse(result)
        self.assertNotIn(token, "\n".join(captured.output))

    def test_bot_photo_request_error_does_not_log_token(self):
        token = "BOT_TOKEN_SECRET"

        with (
            patch.object(Bot, "TELEGRAM_ENABLED", True),
            patch.object(
                Bot,
                "TELEGRAM_API_URL",
                f"https://api.telegram.org/bot{token}",
            ),
            patch(
                "Bot.requests.post",
                side_effect=requests.RequestException(
                    f"Request failed for bot{token}/sendPhoto"
                ),
            ),
        ):
            with self.assertLogs("Bot", level="ERROR") as captured:
                result = Bot.send_telegram_photo(b"image", "caption")

        self.assertFalse(result)
        self.assertNotIn(token, "\n".join(captured.output))

    def test_bot_rejects_overlong_photo_caption_without_truncating(self):
        """Oversized captions must be rejected instead of silently shortened."""
        with (
            patch.object(Bot, "TELEGRAM_ENABLED", True),
            patch.object(Bot, "TELEGRAM_API_URL", "https://api.telegram.org/botTEST"),
            patch("Bot.requests.post") as post,
        ):
            with self.assertLogs("Bot", level="ERROR") as captured:
                result = Bot.send_telegram_photo(b"image", "X" * 1025)

        self.assertFalse(result)
        post.assert_not_called()
        self.assertIn("CAPTION REJECTED", "\n".join(captured.output))

    def test_send_requires_telegram_message_acknowledgement(self):
        token = "BOT_TOKEN_SECRET"
        responses = (
            ({"ok": True, "result": {"message_id": 123}}, True),
            ({"ok": True, "result": {"message_id": 0}}, True),
            ({"ok": "true", "result": {"message_id": 123}}, False),
            ({"ok": True, "result": {"message_id": True}}, False),
            ({"ok": True}, False),
            ([], False),
            ({"ok": False, "description": token}, False),
        )
        senders = (
            (Bot.send_telegram_message, ("test",)),
            (Bot.send_telegram_photo, (b"png", "caption")),
            (notifier.send_telegram, ("test",)),
        )
        with (
            patch.object(Bot, "TELEGRAM_ENABLED", True),
            patch.object(notifier, "TELEGRAM_TOKEN", token),
            patch.object(notifier, "TELEGRAM_CHAT_ID", "123"),
            patch("requests.post") as post,
        ):
            for sender, args in senders:
                for payload, accepted in responses:
                    with self.subTest(sender=sender.__name__, payload=payload):
                        post.return_value.json.return_value = payload
                        if accepted:
                            self.assertTrue(sender(*args))
                        else:
                            with self.assertLogs(level="ERROR") as captured:
                                self.assertFalse(sender(*args))
                            self.assertNotIn(token, "\n".join(captured.output))

    def test_legacy_notifier_does_not_log_token(self):
        token = "BOT_TOKEN_SECRET"

        with (
            patch.object(notifier, "TELEGRAM_TOKEN", token),
            patch.object(notifier, "TELEGRAM_CHAT_ID", "123"),
            patch(
                "notifier.requests.post",
                side_effect=requests.RequestException(
                    f"Request failed for bot{token}/sendMessage"
                ),
            ),
        ):
            with self.assertLogs("notifier", level="ERROR") as captured:
                result = notifier.send_telegram("test")

        self.assertFalse(result)
        self.assertNotIn(token, "\n".join(captured.output))


if __name__ == "__main__":
    unittest.main()
