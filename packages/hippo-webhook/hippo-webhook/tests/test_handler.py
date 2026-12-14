"""Unit tests for the Flask Hippopotamus webhook receiver."""

from __future__ import annotations

import os
from unittest import TestCase
from unittest.mock import patch

from app import app

VALID_PAYLOAD = {
    "event": "session.quarantined",
    "occurred_at": "2026-12-09T15:04:05Z",
    "session_id": "550e8400-e29b-41d4-a716-446655440000",
    "msg": "Session was quarantined.",
}


class FlaskRouteTests(TestCase):
    def setUp(self) -> None:
        self.environment = patch.dict(
            os.environ,
            {
                "WEBHOOK_TOKEN": "test-token",
                "X_SECRET_KEY": "test-secret",
                "TELEGRAM_BOT_TOKEN": "test-bot-token",
                "TELEGRAM_CHAT_ID": "123456789",
            },
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.sender = patch("app.send_message")
        self.mock_send_message = self.sender.start()
        self.addCleanup(self.sender.stop)
        self.client = app.test_client()

    @staticmethod
    def headers(authorization: str | None = "Bearer test-token") -> dict[str, str]:
        headers = {"X-SECRET-KEY": "test-secret"}
        if authorization is not None:
            headers["Authorization"] = authorization
        return headers

    def test_health_is_protected_and_serialized_as_json(self) -> None:
        response = self.client.get("/health", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ok"})

    def test_secret_header_is_required_on_health_and_webhook(self) -> None:
        health = self.client.get("/health")
        webhook = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers={"Authorization": "Bearer test-token"},
        )
        self.assertEqual(health.status_code, 401)
        self.assertEqual(webhook.status_code, 401)

    def test_wrong_secret_header_is_rejected(self) -> None:
        response = self.client.get("/health", headers={"X-SECRET-KEY": "wrong"})
        self.assertEqual(response.status_code, 401)

    def test_secret_header_name_is_case_insensitive(self) -> None:
        response = self.client.get("/health", headers={"x-secret-key": "test-secret"})
        self.assertEqual(response.status_code, 200)

    def test_missing_secret_configuration_fails_closed(self) -> None:
        with patch.dict(os.environ, {"X_SECRET_KEY": ""}):
            response = self.client.get("/health", headers=self.headers())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json, {"error": "receiver is not configured"})

    def test_valid_event_is_parsed_and_acknowledged(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json, {"accepted": True})
        self.mock_send_message.assert_called_once_with(VALID_PAYLOAD["msg"])

    def test_telegram_configuration_error_is_service_unavailable(self) -> None:
        from telegram_provider import TelegramConfigurationError

        self.mock_send_message.side_effect = TelegramConfigurationError
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json, {"error": "Telegram delivery is not configured"})

    def test_telegram_delivery_error_is_bad_gateway(self) -> None:
        from telegram_provider import TelegramDeliveryError

        self.mock_send_message.side_effect = TelegramDeliveryError
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json, {"error": "Telegram delivery failed"})

    def test_no_value_validation_is_applied_to_dataclass_fields(self) -> None:
        payload = {
            "event": "anything",
            "occurred_at": 123,
            "session_id": ["not", "a", "uuid"],
            "msg": {"nested": "value"},
        }
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=payload,
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 202)

    def test_missing_dataclass_field_returns_bad_request(self) -> None:
        payload = {key: value for key, value in VALID_PAYLOAD.items() if key != "msg"}
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=payload,
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json, {"error": "invalid request body"})

    def test_invalid_json_is_rejected_by_flask_parser(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            data="{not json",
            content_type="application/json",
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json, {"error": "invalid request body"})

    def test_non_json_content_type_is_rejected_by_flask_parser(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            data='{"event":"session.quarantined"}',
            content_type="text/plain",
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 415)
        self.assertEqual(
            response.json,
            {"error": "content type must be application/json"},
        )

    def test_missing_token_configuration_fails_closed(self) -> None:
        with patch.dict(os.environ, {"WEBHOOK_TOKEN": ""}):
            response = self.client.post(
                "/webhooks/hippopotamus",
                json=VALID_PAYLOAD,
                headers=self.headers(),
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json, {"error": "receiver is not configured"})

    def test_missing_authorization_is_rejected_after_global_header_passes(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers=self.headers(authorization=None),
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")

    def test_wrong_authorization_is_rejected_after_global_header_passes(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers=self.headers(authorization="Bearer wrong"),
        )
        self.assertEqual(response.status_code, 401)

    def test_middleware_runs_for_routing_errors(self) -> None:
        unauthorized = self.client.get("/missing")
        missing_route = self.client.get("/missing", headers=self.headers())
        wrong_method = self.client.get(
            "/webhooks/hippopotamus",
            headers=self.headers(),
        )
        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(missing_route.status_code, 404)
        self.assertEqual(wrong_method.status_code, 405)


if __name__ == "__main__":
    import unittest

    unittest.main()
