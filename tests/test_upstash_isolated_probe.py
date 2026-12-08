import contextlib
import io
import os
import unittest
from unittest.mock import Mock, patch

from upstash_isolated_probe import UpstashProbeError, main, run_probe


class FakeResponse:
    def __init__(self, result):
        self.payload = {"result": result}

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class UpstashIsolatedProbeTests(unittest.TestCase):
    def test_probe_uses_only_unique_temporary_key_and_deletes_it(self):
        seen_commands = []
        # Capture the generated nonce from SET and return it for GET.
        set_value = None

        def post(url, json, headers, timeout):
            nonlocal set_value
            seen_commands.append(json)
            if json[0] == "SET":
                set_value = json[2]
                return FakeResponse("OK")
            if json[0] == "GET":
                return FakeResponse(set_value)
            if json[0] == "DEL":
                return FakeResponse(1)
            return FakeResponse("PONG")

        result = run_probe("https://example.upstash.io", "test-token", post=post)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["commands"], 4)
        self.assertEqual([command[0] for command in seen_commands], ["PING", "SET", "GET", "DEL"])
        self.assertTrue(seen_commands[1][1].startswith("tradingbot:diagnostics:isolated-probe:"))
        self.assertEqual(seen_commands[1][3:], ["NX", "EX", 120])
        self.assertEqual(seen_commands[3], ["DEL", seen_commands[1][1]])
        self.assertTrue(all("tradingbot:signals:v1" not in str(c) for c in seen_commands))

    def test_probe_cleans_up_if_readback_does_not_match(self):
        seen_commands = []

        def post(url, json, headers, timeout):
            seen_commands.append(json)
            if json[0] == "PING":
                return FakeResponse("PONG")
            if json[0] == "SET":
                return FakeResponse("OK")
            if json[0] == "GET":
                return FakeResponse("wrong-value")
            if json[0] == "DEL":
                return FakeResponse(1)
            raise AssertionError("Unexpected Redis command")

        with self.assertRaisesRegex(UpstashProbeError, "no coincide"):
            run_probe("https://example.upstash.io", "test-token", post=post)
        self.assertEqual([command[0] for command in seen_commands], ["PING", "SET", "GET", "DEL"])


    def test_noninteractive_mode_fails_closed_without_credentials(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"UPSTASH_PROBE_NONINTERACTIVE": "1"}, clear=True), patch(
            "builtins.input"
        ) as input_mock, patch("getpass.getpass") as getpass_mock, contextlib.redirect_stdout(output):
            self.assertEqual(main(), 1)
        input_mock.assert_not_called()
        getpass_mock.assert_not_called()
        self.assertIn("no se ha enviado ninguna petición", output.getvalue())

    def test_probe_rejects_non_https_before_network(self):
        post = Mock()
        with self.assertRaisesRegex(UpstashProbeError, "HTTPS"):
            run_probe("http://example.upstash.io", "test-token", post=post)
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
