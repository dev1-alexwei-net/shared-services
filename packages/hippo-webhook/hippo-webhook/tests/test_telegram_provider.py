"""Unit tests for the Telegram Bot API sender."""

from __future__ import annotations

import json
import os
from unittest import TestCase
from unittest.mock import patch

from telegram_provider import (
    SEND_MESSAGE_TIMEOUT_SECONDS,
    TelegramConfigurationError,
    TelegramDeliveryError,
    send_message,
)


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


class TelegramProviderTests(TestCase):
    def test_send_message_posts_plain_text_to_configured_chat(self) -> None:
        with (
            patch.dict(
                os.environ,
                {"TELEGRAM_BOT_TOKEN": "bot-token", "TELEGRAM_CHAT_ID": "123456789"},
                clear=True,
            ),
            patch(
                "telegram_provider.urlopen",
                return_value=FakeResponse(b'{"ok":true}'),
            ) as urlopen,
        ):
            send_message("A quarantine event")

        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url, "https://api.telegram.org/botbot-token/sendMessage"
        )
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(
            json.loads(request.data),
            {"chat_id": 123456789, "text": "A quarantine event"},
        )
        self.assertEqual(
            urlopen.call_args.kwargs["timeout"], SEND_MESSAGE_TIMEOUT_SECONDS
        )

    def test_non_numeric_chat_id_is_passed_as_username(self) -> None:
        with (
            patch.dict(
                os.environ,
                {
                    "TELEGRAM_BOT_TOKEN": "bot-token",
                    "TELEGRAM_CHAT_ID": "@example",
                },
                clear=True,
            ),
            patch(
                "telegram_provider.urlopen",
                return_value=FakeResponse(b'{"ok":true}'),
            ) as urlopen,
        ):
            send_message("hello")

        self.assertEqual(
            json.loads(urlopen.call_args.args[0].data)["chat_id"], "@example"
        )

    def test_negative_group_chat_id_is_passed_as_integer(self) -> None:
        with (
            patch.dict(
                os.environ,
                {
                    "TELEGRAM_BOT_TOKEN": "bot-token",
                    "TELEGRAM_CHAT_ID": "-1001234567890",
                },
                clear=True,
            ),
            patch(
                "telegram_provider.urlopen",
                return_value=FakeResponse(b'{"ok":true}'),
            ) as urlopen,
        ):
            send_message("hello group")

        self.assertEqual(
            json.loads(urlopen.call_args.args[0].data)["chat_id"], -1001234567890
        )

    def test_missing_environment_configuration_fails_without_request(self) -> None:
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("telegram_provider.urlopen") as urlopen,
        ):
            with self.assertRaises(TelegramConfigurationError):
                send_message("hello")
        urlopen.assert_not_called()

    def test_telegram_rejection_returns_sanitized_error(self) -> None:
        with (
            patch.dict(
                os.environ,
                {"TELEGRAM_BOT_TOKEN": "sensitive-token", "TELEGRAM_CHAT_ID": "123"},
                clear=True,
            ),
            patch(
                "telegram_provider.urlopen",
                return_value=FakeResponse(b'{"ok":false,"description":"bad token"}'),
            ),
        ):
            with self.assertRaises(TelegramDeliveryError) as caught:
                send_message("hello")
        self.assertNotIn("sensitive-token", str(caught.exception))
        self.assertEqual(str(caught.exception), "Telegram rejected the message")

    def test_transport_error_returns_sanitized_error(self) -> None:
        from urllib.error import URLError

        with (
            patch.dict(
                os.environ,
                {"TELEGRAM_BOT_TOKEN": "sensitive-token", "TELEGRAM_CHAT_ID": "123"},
                clear=True,
            ),
            patch("telegram_provider.urlopen", side_effect=URLError("network failed")),
        ):
            with self.assertRaises(TelegramDeliveryError) as caught:
                send_message("hello")
        self.assertNotIn("sensitive-token", str(caught.exception))
        self.assertEqual(str(caught.exception), "Telegram sendMessage request failed")


if __name__ == "__main__":
    import unittest

    unittest.main()
