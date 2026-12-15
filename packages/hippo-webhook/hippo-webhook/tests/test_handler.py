"""Unit tests for the Flask Hippopotamus webhook receiver."""

from __future__ import annotations

import json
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
    def headers() -> dict[str, str]:
        return {"X-SECRET-KEY": "test-secret"}

    def test_health_is_protected_and_serialized_as_json(self) -> None:
        response = self.client.get("/health", headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ok"})

    def test_health_request_is_logged_and_correlated(self) -> None:
        with self.assertLogs(app.logger, level="INFO") as captured:
            response = self.client.get("/health", headers=self.headers())

        request_id = response.headers["X-Request-ID"]
        self.assertTrue(request_id)
        events = [json.loads(record.getMessage()) for record in captured.records]
        self.assertEqual(events[0]["event"], "http.request_received")
        self.assertEqual(events[0]["route"], "health")
        self.assertIn(
            {"event": "health.checked", "request_id": request_id},
            events,
        )
        self.assertEqual(events[-1]["event"], "http.request_completed")
        self.assertEqual(events[-1]["status"], 200)
        self.assertEqual(events[-1]["request_id"], request_id)

    def test_secret_header_is_required_on_health_and_webhook(self) -> None:
        health = self.client.get("/health")
        webhook = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers={"Authorization": "Bearer obsolete-token"},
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

    def test_additive_hippo_and_future_fields_are_ignored(self) -> None:
        payload = {
            **VALID_PAYLOAD,
            "server_details": "server metadata",
            "server_address": "example.invalid",
            "ip_address": "192.0.2.1",
            "user_ip_address": "198.51.100.1",
            "future_metadata": {"version": 2},
        }
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=payload,
            headers=self.headers(),
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json, {"accepted": True})
        self.mock_send_message.assert_called_once_with(VALID_PAYLOAD["msg"])

    def test_webhook_logs_safe_metadata_without_secrets_or_message(self) -> None:
        with self.assertLogs(app.logger, level="INFO") as captured:
            response = self.client.post(
                "/webhooks/hippopotamus",
                json=VALID_PAYLOAD,
                headers=self.headers(),
            )

        self.assertEqual(response.status_code, 202)
        events = [json.loads(record.getMessage()) for record in captured.records]
        received = next(event for event in events if event["event"] == "webhook.received")
        self.assertEqual(received["event_type"], VALID_PAYLOAD["event"])
        self.assertIn(
            "telegram.delivery_succeeded",
            [event["event"] for event in events],
        )
        output = "\n".join(record.getMessage() for record in captured.records)
        self.assertNotIn(VALID_PAYLOAD["msg"], output)
        self.assertNotIn("test-secret", output)
        self.assertNotIn("test-bot-token", output)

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
        with self.assertLogs(app.logger, level="WARNING") as captured:
            response = self.client.post(
                "/webhooks/hippopotamus",
                json=payload,
                headers=self.headers(),
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json, {"error": "invalid request body"})
        events = [json.loads(record.getMessage()) for record in captured.records]
        self.assertIn(
            {
                "event": "webhook.rejected",
                "request_id": response.headers["X-Request-ID"],
                "reason": "invalid_event_shape",
            },
            events,
        )

    def test_non_object_json_body_returns_bad_request(self) -> None:
        with self.assertLogs(app.logger, level="WARNING") as captured:
            response = self.client.post(
                "/webhooks/hippopotamus",
                json=["not", "an", "object"],
                headers=self.headers(),
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json, {"error": "invalid request body"})
        events = [json.loads(record.getMessage()) for record in captured.records]
        self.assertTrue(
            any(event.get("reason") == "invalid_event_shape" for event in events)
        )

    def test_invalid_json_is_rejected_by_flask_parser(self) -> None:
        with self.assertLogs(app.logger, level="WARNING") as captured:
            response = self.client.post(
                "/webhooks/hippopotamus",
                data="{not json",
                content_type="application/json",
                headers=self.headers(),
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json, {"error": "invalid request body"})
        events = [json.loads(record.getMessage()) for record in captured.records]
        self.assertTrue(any(event.get("reason") == "invalid_json" for event in events))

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

    def test_authorization_header_is_not_required_or_checked(self) -> None:
        headers = self.headers()
        headers["Authorization"] = "Bearer obsolete-token"
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers=headers,
        )
        self.assertEqual(response.status_code, 202)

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
