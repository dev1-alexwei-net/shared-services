"""Flask REST receiver for Hippopotamus quarantine webhooks."""

from __future__ import annotations

import hmac
import json
import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass, fields

from flask import Flask, g, jsonify, request
from werkzeug.exceptions import BadRequest, UnsupportedMediaType

from telegram_provider import (
    TelegramConfigurationError,
    TelegramDeliveryError,
    send_message,
)

HEALTH_PATH = "/health"
WEBHOOK_PATH = "/webhooks/hippopotamus"


@dataclass
class QuarantineEvent:
    event: str
    occurred_at: str
    session_id: str
    msg: str


QUARANTINE_EVENT_FIELDS = frozenset(field.name for field in fields(QuarantineEvent))


def _quarantine_event_from_payload(payload: object) -> QuarantineEvent:
    """Construct the event from known fields while ignoring additive JSON keys."""
    if not isinstance(payload, dict):
        raise TypeError("webhook body must be a JSON object")
    values = {key: value for key, value in payload.items() if key in QUARANTINE_EVENT_FIELDS}
    return QuarantineEvent(**values)


@dataclass
class HealthResponse:
    status: str


@dataclass
class AcceptedResponse:
    accepted: bool


@dataclass
class ErrorResponse:
    error: str


app = Flask(__name__)
app.logger.setLevel(logging.INFO)


def _route_label() -> str:
    if request.path == HEALTH_PATH:
        return "health"
    if request.path == WEBHOOK_PATH:
        return "webhook"
    return "unmatched"


def _log_event(level: int, name: str, **fields: object) -> None:
    record = {"event": name, **fields}
    app.logger.log(level, json.dumps(record, separators=(",", ":")))


def _loggable_event_type(value: object) -> str:
    if isinstance(value, str):
        return value[:64]
    return type(value).__name__


@app.before_request
def log_request_received():
    """Log request arrival before auth or webhook handling can fail or time out."""
    g.request_id = uuid.uuid4().hex
    g.request_started_at = time.perf_counter()
    _log_event(
        logging.INFO,
        "http.request_received",
        request_id=g.request_id,
        method=request.method,
        route=_route_label(),
    )


@app.after_request
def log_request_completed(response):
    """Log status and duration without logging headers or request bodies."""
    request_id = getattr(g, "request_id", None)
    if request_id is not None:
        duration_ms = round((time.perf_counter() - g.request_started_at) * 1000, 2)
        _log_event(
            logging.INFO,
            "http.request_completed",
            request_id=request_id,
            method=request.method,
            route=_route_label(),
            status=response.status_code,
            duration_ms=duration_ms,
        )
        response.headers["X-Request-ID"] = request_id
    return response


@app.before_request
def require_secret_key():
    """Require the configured shared key on every incoming request."""
    expected = os.environ.get("X_SECRET_KEY", "")
    request_id = getattr(g, "request_id", "unknown")
    if not expected:
        _log_event(
            logging.ERROR,
            "auth.configuration_missing",
            request_id=request_id,
            route=_route_label(),
        )
        return jsonify(asdict(ErrorResponse(error="receiver is not configured"))), 503

    supplied = request.headers.get("X-SECRET-KEY", "")
    if not supplied or not hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("utf-8")
    ):
        _log_event(
            logging.WARNING,
            "auth.denied",
            request_id=request_id,
            route=_route_label(),
            reason="header_missing" if not supplied else "header_invalid",
        )
        return jsonify(asdict(ErrorResponse(error="unauthorized"))), 401
    return None


@app.route(HEALTH_PATH, methods=["GET"])
@app.route(WEBHOOK_PATH, methods=["POST"])
def route():
    """Serve health and authenticated webhook requests."""
    if request.path == HEALTH_PATH:
        _log_event(
            logging.INFO,
            "health.checked",
            request_id=getattr(g, "request_id", "unknown"),
        )
        return jsonify(asdict(HealthResponse(status="ok")))

    request_id = getattr(g, "request_id", "unknown")
    try:
        _event = _quarantine_event_from_payload(request.get_json())
    except UnsupportedMediaType:
        _log_event(
            logging.WARNING,
            "webhook.rejected",
            request_id=request_id,
            reason="unsupported_media_type",
        )
        return jsonify(
            asdict(ErrorResponse(error="content type must be application/json"))
        ), 415
    except BadRequest:
        _log_event(
            logging.WARNING,
            "webhook.rejected",
            request_id=request_id,
            reason="invalid_json",
        )
        return jsonify(asdict(ErrorResponse(error="invalid request body"))), 400
    except TypeError:
        _log_event(
            logging.WARNING,
            "webhook.rejected",
            request_id=request_id,
            reason="invalid_event_shape",
        )
        return jsonify(asdict(ErrorResponse(error="invalid request body"))), 400

    _log_event(
        logging.INFO,
        "webhook.received",
        request_id=getattr(g, "request_id", "unknown"),
        event_type=_loggable_event_type(_event.event),
    )
    try:
        send_message(_event.msg)
    except TelegramConfigurationError:
        _log_event(
            logging.ERROR,
            "telegram.delivery_failed",
            request_id=getattr(g, "request_id", "unknown"),
            reason="not_configured",
        )
        return (
            jsonify(asdict(ErrorResponse(error="Telegram delivery is not configured"))),
            503,
        )
    except TelegramDeliveryError:
        _log_event(
            logging.ERROR,
            "telegram.delivery_failed",
            request_id=getattr(g, "request_id", "unknown"),
            reason="provider_error",
        )
        return (
            jsonify(asdict(ErrorResponse(error="Telegram delivery failed"))),
            502,
        )

    _log_event(
        logging.INFO,
        "telegram.delivery_succeeded",
        request_id=getattr(g, "request_id", "unknown"),
    )

    # Dataclass annotations describe the event shape; no value validation is applied.
    return jsonify(asdict(AcceptedResponse(accepted=True))), 202
