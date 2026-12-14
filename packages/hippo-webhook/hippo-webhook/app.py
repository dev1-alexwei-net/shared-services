"""Flask REST receiver for Hippopotamus quarantine webhooks."""

from __future__ import annotations

import hmac
import os
from dataclasses import asdict, dataclass

from flask import Flask, jsonify, request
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


@app.before_request
def require_secret_key():
    """Require the configured shared key on every incoming request."""
    expected = os.environ.get("X_SECRET_KEY", "")
    if not expected:
        return jsonify(asdict(ErrorResponse(error="receiver is not configured"))), 503

    supplied = request.headers.get("X-SECRET-KEY", "")
    if not supplied or not hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("utf-8")
    ):
        return jsonify(asdict(ErrorResponse(error="unauthorized"))), 401
    return None


@app.route(HEALTH_PATH, methods=["GET"])
@app.route(WEBHOOK_PATH, methods=["POST"])
def route():
    """Serve health and authenticated webhook requests."""
    if request.path == HEALTH_PATH:
        return jsonify(asdict(HealthResponse(status="ok")))

    expected = os.environ.get("WEBHOOK_TOKEN", "")
    if not expected:
        return jsonify(asdict(ErrorResponse(error="receiver is not configured"))), 503

    scheme, separator, supplied = request.headers.get("Authorization", "").partition(
        " "
    )
    if (
        scheme.lower() != "bearer"
        or not separator
        or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))
    ):
        return (
            jsonify(asdict(ErrorResponse(error="unauthorized"))),
            401,
            {"WWW-Authenticate": "Bearer"},
        )

    try:
        _event = QuarantineEvent(**request.get_json())
    except UnsupportedMediaType:
        return jsonify(
            asdict(ErrorResponse(error="content type must be application/json"))
        ), 415
    except BadRequest:
        return jsonify(asdict(ErrorResponse(error="invalid request body"))), 400
    except TypeError:
        return jsonify(asdict(ErrorResponse(error="invalid request body"))), 400

    try:
        send_message(_event.msg)
    except TelegramConfigurationError:
        return (
            jsonify(asdict(ErrorResponse(error="Telegram delivery is not configured"))),
            503,
        )
    except TelegramDeliveryError:
        return (
            jsonify(asdict(ErrorResponse(error="Telegram delivery failed"))),
            502,
        )

    # Dataclass annotations describe the event shape; no value validation is applied.
    return jsonify(asdict(AcceptedResponse(accepted=True))), 202
