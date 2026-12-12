"""AWS Lambda REST receiver for Hippopotamus quarantine webhook events."""

from __future__ import annotations

import base64
import binascii
from datetime import datetime, timedelta
import hmac
import json
import os
import re
import uuid
from typing import Any


HEALTH_PATH = "/health"
WEBHOOK_PATH = "/webhooks/hippopotamus"
MAX_BODY_BYTES = 64 * 1024
REQUIRED_EVENT_FIELDS = {"event", "occurred_at", "session_id", "msg"}
RFC3339_UTC = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|\+00:00)$"
)


class PayloadTooLarge(Exception):
    """Raised when a webhook request exceeds the receiver's size limit."""


class InvalidPayload(Exception):
    """Raised when a webhook body cannot be decoded or validated."""


def _response(
    status_code: int,
    payload: dict[str, Any],
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    headers = {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
    }
    if extra_headers:
        headers.update(extra_headers)
    return {
        "statusCode": status_code,
        "headers": headers,
        "body": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        "isBase64Encoded": False,
    }


def _normalise_path(value: Any) -> str | None:
    if not isinstance(value, str) or not value.startswith("/"):
        return None
    return value.rstrip("/") or "/"


def _request_path(event: dict[str, Any]) -> str | None:
    # API Gateway REST API proxy events provide both resource (the configured
    # route) and path (the concrete request path). Prefer a known route so a
    # stage prefix in path does not affect dispatch.
    resource = _normalise_path(event.get("resource"))
    if resource in {HEALTH_PATH, WEBHOOK_PATH}:
        return resource
    return _normalise_path(event.get("path"))


def _request_headers(event: dict[str, Any]) -> dict[str, Any]:
    headers = event.get("headers")
    return headers if isinstance(headers, dict) else {}


def _header(headers: dict[str, Any], name: str) -> Any:
    wanted = name.lower()
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == wanted:
            return value
    return None


def _authorised(headers: dict[str, Any]) -> dict[str, Any] | None:
    expected = os.environ.get("WEBHOOK_TOKEN", "")
    if not expected:
        return _response(503, {"error": "receiver is not configured"})

    value = _header(headers, "Authorization")
    if not isinstance(value, str):
        return _response(
            401,
            {"error": "unauthorized"},
            {"WWW-Authenticate": "Bearer"},
        )

    scheme, separator, supplied = value.partition(" ")
    if scheme.lower() != "bearer" or not separator or not supplied:
        return _response(
            401,
            {"error": "unauthorized"},
            {"WWW-Authenticate": "Bearer"},
        )

    if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        return _response(
            401,
            {"error": "unauthorized"},
            {"WWW-Authenticate": "Bearer"},
        )
    return None


def _check_content_type(headers: dict[str, Any]) -> bool:
    value = _header(headers, "Content-Type")
    if not isinstance(value, str):
        return False
    return value.split(";", 1)[0].strip().lower() == "application/json"


def _decode_body(event: dict[str, Any]) -> bytes:
    body = event.get("body")
    if not isinstance(body, str):
        raise InvalidPayload("request body must be a string")

    try:
        if event.get("isBase64Encoded") is True:
            raw = base64.b64decode(body, validate=True)
        else:
            raw = body.encode("utf-8")
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise InvalidPayload("request body encoding is invalid") from exc

    if len(raw) > MAX_BODY_BYTES:
        raise PayloadTooLarge
    return raw


def _parse_body(event: dict[str, Any]) -> Any:
    raw = _decode_body(event)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise InvalidPayload("request body must contain valid JSON") from exc


def _validate_event(payload: Any) -> None:
    if not isinstance(payload, dict) or set(payload) != REQUIRED_EVENT_FIELDS:
        raise InvalidPayload("request body does not match the webhook event schema")

    if payload["event"] != "session.quarantined":
        raise InvalidPayload("unsupported event type")

    occurred_at = payload["occurred_at"]
    if not isinstance(occurred_at, str) or not RFC3339_UTC.fullmatch(occurred_at):
        raise InvalidPayload("occurred_at must be a UTC RFC 3339 timestamp")
    try:
        parsed_time = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidPayload("occurred_at must be a valid UTC RFC 3339 timestamp") from exc
    if parsed_time.utcoffset() != timedelta(0):
        raise InvalidPayload("occurred_at must be a UTC RFC 3339 timestamp")

    session_id = payload["session_id"]
    if not isinstance(session_id, str):
        raise InvalidPayload("session_id must be a UUID")
    try:
        parsed_uuid = uuid.UUID(session_id)
    except (ValueError, AttributeError) as exc:
        raise InvalidPayload("session_id must be a UUID") from exc
    if str(parsed_uuid) != session_id.lower():
        raise InvalidPayload("session_id must be a canonical UUID")

    if not isinstance(payload["msg"], str):
        raise InvalidPayload("msg must be a string")


def lambda_handler(event: Any, context: Any) -> dict[str, Any]:
    """Handle API Gateway REST API (Lambda proxy v1) requests."""
    if not isinstance(event, dict):
        return _response(400, {"error": "invalid request"})

    method = event.get("httpMethod")
    path = _request_path(event)
    if not isinstance(method, str) or path is None:
        return _response(400, {"error": "invalid API Gateway request"})

    method = method.upper()
    headers = _request_headers(event)

    if path == HEALTH_PATH:
        if method != "GET":
            return _response(405, {"error": "method not allowed"}, {"Allow": "GET"})
        return _response(200, {"status": "ok"})

    if path != WEBHOOK_PATH:
        return _response(404, {"error": "not found"})

    if method != "POST":
        return _response(405, {"error": "method not allowed"}, {"Allow": "POST"})

    auth_error = _authorised(headers)
    if auth_error is not None:
        return auth_error

    if not _check_content_type(headers):
        return _response(415, {"error": "content type must be application/json"})

    try:
        payload = _parse_body(event)
        _validate_event(payload)
    except PayloadTooLarge:
        return _response(413, {"error": "request body is too large"})
    except InvalidPayload as exc:
        return _response(400, {"error": str(exc)})

    # Acknowledge only. Do not log rendered message text or invent a sink.
    return _response(202, {"accepted": True})
