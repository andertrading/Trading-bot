import unittest
from unittest.mock import Mock, call

from upstash_isolated_probe import UpstashProbeError, run_probe


class FakeResponse:
    def __init__(self, result):
        self.payload = {"result": result}

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class UpstashIsolatedProbeTests(unittest.TestCase):
    def test_probe_uses_only_unique_temporary_key_and_deletes_it(self):
        responses = [
            FakeResponse("PONG"),
            FakeResponse("OK"),
            # GET must return the exact random value sent in SET.
            None,
            FakeResponse(1),
        ]
        seen_commands = []

        def fake_post(url, json, headers, timeout):
            seen_commands.append(json)
            if len(seen_commands) == 3:
                return FakeResponse(json[1] if False else set_value)
            return responses[len(seen_commands) - 1]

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
        self.assertEqual(seen_commands[1][4:], ["NX", "EX", 120])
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

    def test_probe_rejects_non_https_before_network(self):
        post = Mock()
        with self.assertRaisesRegex(UpstashProbeError, "HTTPS"):
            run_probe("http://example.upstash.io", "test-token", post=post)
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
