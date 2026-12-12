"""Unit tests for the Hippopotamus AWS Lambda REST receiver."""

from __future__ import annotations

import base64
import json
import os
from unittest import TestCase
from unittest.mock import patch

from app import MAX_BODY_BYTES, lambda_handler


SESSION_ID = "550e8400-e29b-41d4-a716-446655440000"
VALID_PAYLOAD = {
    "event": "session.quarantined",
    "occurred_at": "2026-12-09T15:04:05Z",
    "session_id": SESSION_ID,
    "msg": "Session was quarantined. Release: /sessions/example/release",
}


def request(
    method: str = "POST",
    path: str = "/webhooks/hippopotamus",
    body: str | None = None,
    headers: dict[str, str] | None = None,
    *,
    base64_encoded: bool = False,
    resource: str | None = None,
) -> dict[str, object]:
    if body is None:
        body = json.dumps(VALID_PAYLOAD)
    event: dict[str, object] = {
        "httpMethod": method,
        "path": path,
        "headers": headers or {},
        "body": body,
        "isBase64Encoded": base64_encoded,
    }
    if resource is not None:
        event["resource"] = resource
    return event


def response_body(response: dict[str, object]) -> dict[str, object]:
    return json.loads(response["body"])


class LambdaHandlerTests(TestCase):
    def setUp(self) -> None:
        self.environment = patch.dict(os.environ, {"WEBHOOK_TOKEN": "test-token"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_health_is_public_and_returns_json(self) -> None:
        response = lambda_handler(request("GET", "/health", body=""), None)
        self.assertEqual(response["statusCode"], 200)
        self.assertEqual(response_body(response), {"status": "ok"})
        self.assertEqual(response["headers"]["Content-Type"], "application/json")

    def test_trailing_slash_is_normalised(self) -> None:
        response = lambda_handler(request("GET", "/health/"), None)
        self.assertEqual(response["statusCode"], 200)

    def test_valid_event_is_acknowledged(self) -> None:
        response = lambda_handler(
            request(headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"}),
            None,
        )
        self.assertEqual(response["statusCode"], 202)
        self.assertEqual(response_body(response), {"accepted": True})

    def test_base64_encoded_api_gateway_body_is_supported(self) -> None:
        body = base64.b64encode(json.dumps(VALID_PAYLOAD).encode("utf-8")).decode("ascii")
        response = lambda_handler(
            request(
                body=body,
                headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
                base64_encoded=True,
            ),
            None,
        )
        self.assertEqual(response["statusCode"], 202)

    def test_utc_timestamp_with_nanoseconds_is_supported(self) -> None:
        payload = {**VALID_PAYLOAD, "occurred_at": "2026-12-09T15:04:05.123456789Z"}
        response = lambda_handler(
            request(
                body=json.dumps(payload),
                headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
            ),
            None,
        )
        self.assertEqual(response["statusCode"], 202)

    def test_known_route_uses_rest_resource_when_path_contains_stage_prefix(self) -> None:
        response = lambda_handler(
            request(
                "GET",
                "/prod/health",
                body="",
                resource="/health",
            ),
            None,
        )
        self.assertEqual(response["statusCode"], 200)

    def test_missing_authorization_is_rejected(self) -> None:
        response = lambda_handler(request(headers={"Content-Type": "application/json"}), None)
        self.assertEqual(response["statusCode"], 401)
        self.assertEqual(response["headers"]["WWW-Authenticate"], "Bearer")

    def test_wrong_authorization_is_rejected(self) -> None:
        response = lambda_handler(
            request(headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"}),
            None,
        )
        self.assertEqual(response["statusCode"], 401)

    def test_authorization_header_name_is_case_insensitive(self) -> None:
        response = lambda_handler(
            request(headers={"authorization": "Bearer test-token", "content-type": "application/json"}),
            None,
        )
        self.assertEqual(response["statusCode"], 202)

    def test_missing_token_configuration_fails_closed(self) -> None:
        with patch.dict(os.environ, {"WEBHOOK_TOKEN": ""}):
            response = lambda_handler(
                request(headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"}),
                None,
            )
        self.assertEqual(response["statusCode"], 503)

    def test_content_type_must_be_json(self) -> None:
        response = lambda_handler(
            request(headers={"Authorization": "Bearer test-token", "Content-Type": "text/plain"}),
            None,
        )
        self.assertEqual(response["statusCode"], 415)

    def test_invalid_json_is_rejected(self) -> None:
        response = lambda_handler(
            request(body="{not json", headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"}),
            None,
        )
        self.assertEqual(response["statusCode"], 400)

    def test_excessively_nested_json_is_rejected(self) -> None:
        nested = "[" * 2000 + "0" + "]" * 2000
        response = lambda_handler(
            request(body=nested, headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"}),
            None,
        )
        self.assertEqual(response["statusCode"], 400)

    def test_invalid_base64_is_rejected(self) -> None:
        response = lambda_handler(
            request(
                body="not*base64",
                headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
                base64_encoded=True,
            ),
            None,
        )
        self.assertEqual(response["statusCode"], 400)

    def test_oversized_request_is_rejected_before_json_parsing(self) -> None:
        response = lambda_handler(
            request(
                body="x" * (MAX_BODY_BYTES + 1),
                headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
            ),
            None,
        )
        self.assertEqual(response["statusCode"], 413)

    def test_schema_and_value_errors_are_rejected(self) -> None:
        invalid_payloads = [
            {},
            {**VALID_PAYLOAD, "event": "session.released"},
            {**VALID_PAYLOAD, "session_id": "not-a-uuid"},
            {**VALID_PAYLOAD, "occurred_at": "2026-12-09T15:04:05"},
            {**VALID_PAYLOAD, "occurred_at": "2026-12-09T15:04:05+01:00"},
            {**VALID_PAYLOAD, "msg": 12},
            {**VALID_PAYLOAD, "extra": "not allowed"},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = lambda_handler(
                    request(
                        body=json.dumps(payload),
                        headers={"Authorization": "Bearer test-token", "Content-Type": "application/json"},
                    ),
                    None,
                )
                self.assertEqual(response["statusCode"], 400)

    def test_unknown_path_returns_not_found(self) -> None:
        response = lambda_handler(request("POST", "/unknown"), None)
        self.assertEqual(response["statusCode"], 404)

    def test_wrong_method_returns_allow_header(self) -> None:
        response = lambda_handler(
            request("GET", "/webhooks/hippopotamus"),
            None,
        )
        self.assertEqual(response["statusCode"], 405)
        self.assertEqual(response["headers"]["Allow"], "POST")

    def test_wrong_health_method_returns_allow_header(self) -> None:
        response = lambda_handler(request("POST", "/health"), None)
        self.assertEqual(response["statusCode"], 405)
        self.assertEqual(response["headers"]["Allow"], "GET")

    def test_non_api_gateway_event_is_rejected(self) -> None:
        response = lambda_handler([], None)
        self.assertEqual(response["statusCode"], 400)

    def test_missing_api_gateway_route_fields_are_rejected(self) -> None:
        response = lambda_handler({"body": ""}, None)
        self.assertEqual(response["statusCode"], 400)


if __name__ == "__main__":
    import unittest

    unittest.main()
