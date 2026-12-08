import contextlib
import io
import unittest
from unittest.mock import Mock

from upstash_readonly_state_size import (
    REQUEST_GUARD_BYTES,
    STATE_KEY,
    StateSizeReadError,
    main,
    measure_state_bytes,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class ReadOnlyStateSizeTests(unittest.TestCase):
    def test_reads_exactly_one_key_and_returns_utf8_byte_count(self):
        get = Mock(return_value=FakeResponse({"result": '{"texto":"á"}'}))
        present, size = measure_state_bytes(
            "https://example.upstash.io", "secret-token", get=get
        )
        self.assertTrue(present)
        self.assertEqual(size, len('{"texto":"á"}'.encode("utf-8")))
        get.assert_called_once()
        args, kwargs = get.call_args
        self.assertEqual(args[0], f"https://example.upstash.io/get/{STATE_KEY}")
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer secret-token")

    def test_missing_key_is_zero_bytes(self):
        get = Mock(return_value=FakeResponse({"result": None}))
        self.assertEqual(
            measure_state_bytes("https://example.upstash.io", "token", get=get),
            (False, 0),
        )
        get.assert_called_once()

    def test_rejects_non_https_without_request(self):
        get = Mock()
        with self.assertRaises(StateSizeReadError):
            measure_state_bytes("http://example.upstash.io", "token", get=get)
        get.assert_not_called()

    def test_rejects_redirect_or_invalid_payload_without_followup(self):
        response = Mock()
        response.raise_for_status.side_effect = RuntimeError("redirect")
        get = Mock(return_value=response)
        with self.assertRaises(StateSizeReadError):
            measure_state_bytes("https://example.upstash.io", "token", get=get)
        get.assert_called_once()

    def test_main_prints_only_size_metadata(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with unittest.mock.patch(
                "upstash_readonly_state_size.measure_state_bytes",
                return_value=(True, 1234),
            ):
                with unittest.mock.patch.dict(
                    "os.environ",
                    {
                        "UPSTASH_REDIS_REST_URL": "https://example.upstash.io",
                        "UPSTASH_REDIS_REST_TOKEN": "do-not-print-this",
                    },
                ):
                    self.assertEqual(main(), 0)
        rendered = output.getvalue()
        self.assertIn("TAMAÑO_ESTADO_UTF8_BYTES: 1234", rendered)
        self.assertNotIn("do-not-print-this", rendered)
        self.assertNotIn('{"texto"', rendered)
        self.assertIn(str(REQUEST_GUARD_BYTES), rendered)


if __name__ == "__main__":
    unittest.main()
