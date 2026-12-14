"""Minimal Telegram Bot API client for sending webhook messages."""

from __future__ import annotations

import json
from http.client import HTTPException
import os
from urllib.error import URLError
from urllib.request import Request, urlopen


BOT_API_ROOT = "https://api.telegram.org"
SEND_MESSAGE_TIMEOUT_SECONDS = 10


class TelegramConfigurationError(Exception):
    """Raised when the Telegram bot or destination is not configured."""


class TelegramDeliveryError(Exception):
    """Raised when Telegram cannot accept a message."""


def send_message(text: str) -> None:
    """Send plain text to the chat configured by environment variables."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    configured_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not configured_chat_id:
        raise TelegramConfigurationError("Telegram bot token and chat ID are required")

    try:
        chat_id: int | str
        try:
            chat_id = int(configured_chat_id)
        except ValueError:
            chat_id = configured_chat_id

        payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
        api_request = Request(
            f"{BOT_API_ROOT}/bot{token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(api_request, timeout=SEND_MESSAGE_TIMEOUT_SECONDS) as response:
            result = json.loads(response.read())
    except (HTTPException, URLError, OSError, ValueError):
        # urlopen errors can include the request URL, which contains the bot token.
        raise TelegramDeliveryError("Telegram sendMessage request failed") from None

    if not isinstance(result, dict) or result.get("ok") is not True:
        raise TelegramDeliveryError("Telegram rejected the message")
