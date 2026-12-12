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
        self.environment = patch.dict(os.environ, {"WEBHOOK_TOKEN": "test-token"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.client = app.test_client()

    def test_health_is_public_and_serialized_as_json(self) -> None:
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ok"})

    def test_valid_event_is_parsed_and_acknowledged(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers={"Authorization": "Bearer test-token"},
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json, {"accepted": True})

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
            headers={"Authorization": "Bearer test-token"},
        )
        self.assertEqual(response.status_code, 202)

    def test_missing_dataclass_field_returns_bad_request(self) -> None:
        payload = {key: value for key, value in VALID_PAYLOAD.items() if key != "msg"}
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=payload,
            headers={"Authorization": "Bearer test-token"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json, {"error": "invalid request body"})

    def test_invalid_json_is_rejected_by_flask_parser(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            data="{not json",
            content_type="application/json",
            headers={"Authorization": "Bearer test-token"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json, {"error": "invalid request body"})

    def test_non_json_content_type_is_rejected_by_flask_parser(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            data='{"event":"session.quarantined"}',
            content_type="text/plain",
            headers={"Authorization": "Bearer test-token"},
        )
        self.assertEqual(response.status_code, 415)
        self.assertEqual(response.json, {"error": "content type must be application/json"})

    def test_missing_token_configuration_fails_closed(self) -> None:
        with patch.dict(os.environ, {"WEBHOOK_TOKEN": ""}):
            response = self.client.post(
                "/webhooks/hippopotamus",
                json=VALID_PAYLOAD,
                headers={"Authorization": "Bearer test-token"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json, {"error": "receiver is not configured"})

    def test_missing_authorization_is_rejected(self) -> None:
        response = self.client.post("/webhooks/hippopotamus", json=VALID_PAYLOAD)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")

    def test_wrong_authorization_is_rejected(self) -> None:
        response = self.client.post(
            "/webhooks/hippopotamus",
            json=VALID_PAYLOAD,
            headers={"Authorization": "Bearer wrong"},
        )
        self.assertEqual(response.status_code, 401)

    def test_unknown_path_and_wrong_method_use_flask_routing(self) -> None:
        self.assertEqual(self.client.get("/missing").status_code, 404)
        self.assertEqual(self.client.get("/webhooks/hippopotamus").status_code, 405)


if __name__ == "__main__":
    import unittest

    unittest.main()
