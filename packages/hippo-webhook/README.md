# hippo-webhook

A small, authenticated Flask receiver for the quarantine webhook requests emitted by Hippopotamus, packaged for AWS Lambda.

- **Runtime:** Python 3.15
- **Image:** `ghcr.io/dev1-alexwei-net/shared-services/hippo-webhook`
- **API Gateway integration:** REST API Lambda proxy (payload v1)
- **Dependencies:** Flask, Gunicorn, and the AWS Lambda Web Adapter

## Routes

| Method | Path | Response |
| --- | --- | --- |
| `GET` | `/health` | `200 {"status":"ok"}` when the shared header is valid |
| `POST` | `/webhooks/hippopotamus` | `202 {"accepted":true}` after Telegram accepts the message |

A global Flask `before_request` middleware requires `X-SECRET-KEY` on every request, including health and routing-error responses. Flask supplies the usual `404` and `405` routing responses after the middleware passes. Invalid JSON or a body that cannot be passed to the dataclass constructor returns `400`; a non-JSON content type returns `415`.

The webhook body is parsed into the `QuarantineEvent` dataclass. Unknown top-level JSON keys are ignored so additive Hippopotamus metadata does not break older receivers; the dataclass still requires its core fields. Dataclass annotations do not validate values at runtime, and this route intentionally performs no event, UUID, timestamp, or field-value validation. After authentication, the receiver sends the event's `msg` as a plain-text Telegram message. It does not persist events and does not log credentials or message content.

## Webhook request

Configure an API Gateway REST API Lambda proxy integration for both routes and deploy the API. Set the Hippopotamus webhook endpoint URL to the deployed invoke URL plus `/webhooks/hippopotamus`, for example:

~~~text
https://<api-id>.execute-api.<region>.amazonaws.com/<stage>/webhooks/hippopotamus
~~~

If the REST API stage is included in the path forwarded to the container (for example, `/prod/webhooks/hippopotamus`), set the Lambda environment variable `AWS_LWA_REMOVE_BASE_PATH` to that stage prefix (for example, `/prod`).

Hippopotamus sends `Content-Type: application/json` and a JSON body matching its quarantine webhook schema:

~~~json
{
  "event": "session.quarantined",
  "occurred_at": "2026-12-09T15:04:05Z",
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "msg": "Session 550e8400-e29b-41d4-a716-446655440000 was quarantined."
}
~~~

The `msg` is the configured Hippopotamus message template rendered as plain text; this handler does not parse template expressions.

## Authentication

Set a non-empty `X_SECRET_KEY` environment variable on the Lambda function, preferably from an AWS-managed secret at deployment time. Every request, including `GET /health` and the webhook route, must include `X-SECRET-KEY` matching `X_SECRET_KEY`:

~~~json
{
  "X-SECRET-KEY": "<the X_SECRET_KEY value>"
}
~~~

The shared key is compared in constant time and never logged. A missing or incorrect header receives `401`; if `X_SECRET_KEY` is unset, every request fails closed with `503`. The webhook does not use a separate `WEBHOOK_TOKEN` or `Authorization: Bearer` gate.

## Telegram delivery

Set non-empty `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` environment variables on the Lambda function. Create the token with [@BotFather](https://t.me/BotFather). For a private chat, the recipient must first start the bot. For a group, add the bot and use that group's numeric chat ID (group and supergroup IDs are commonly negative); the bot must have permission to send messages. For a channel, make the bot an administrator with permission to post and set the numeric chat ID or the public `@channelusername`. The Bot API cannot address a recipient by phone number. Keep the bot token in an AWS-managed secret and never expose it in logs or responses.

The handler returns `202` only after Telegram reports success. Missing Telegram configuration returns `503`, while network failures or Telegram API rejections return `502`. Telegram requests use HTTPS with a 10-second timeout; set the Lambda function timeout to 30 seconds to allow for cold starts and provider latency. Automated tests mock the API and do not send real messages.

## Logging and troubleshooting

The receiver writes one-line JSON logs for request arrival and completion, including a generated request ID, route label, HTTP status, and duration. The `X-Request-ID` response header lets you correlate a client response with CloudWatch logs. Additional events record health checks, rejected shared-key auth (without logging the key), parsed webhook event type, and Telegram delivery success or failure. Request headers, credentials, and the rendered `msg` are never logged.

## Lambda sizing and worker diagnostics

Lambda memory and execution timeout are configured on the Lambda function; they are not set by this container image. Keep the function timeout at 30 seconds to allow for cold starts and Telegram's 10-second request timeout. For troubleshooting worker terminations on a 128 MB function, use 512 MB as a temporary load-test baseline, then tune from repeated CloudWatch `Max Memory Used` measurements and representative concurrent traffic. This is a diagnostic starting point, not a guarantee that 512 MB is the final required size.

Gunicorn is deliberately configured with one worker. Its message `Worker ... was sent SIGKILL! Perhaps out of memory?` reports a killed process but does not prove the cause was OOM. Correlate the timestamp with the Lambda `REPORT` line (`Max Memory Used`, `Memory Size`, and `Status`), function timeout, and preceding extension/application logs. A peak well below the configured memory limit should prompt investigation of timeout or another process termination cause instead of assuming OOM.

## Container deployment

The image uses the [AWS Lambda Web Adapter](https://aws.github.io/aws-lambda-web-adapter/) to forward API Gateway HTTP requests to Gunicorn on port `8080`. The Lambda Web Adapter uses a TCP readiness check because the HTTP `/health` route requires `X-SECRET-KEY`. `XDG_RUNTIME_DIR=/tmp` keeps Gunicorn's control socket on Lambda's writable temporary filesystem. The package is built by the repository's package workflow and published to GHCR on pushes to `main`. AWS Lambda container images must be stored in Amazon ECR, so mirror the published image to an ECR repository before creating or updating a Lambda function. Select the Lambda architecture matching the image (`arm64` or `x86_64`).

## Local checks

Install the package dependencies, then run the unit tests with Python 3.15 from the package directory:

~~~bash
python3.15 -m pip install .
(cd hippo-webhook && python3.15 -m unittest discover -s tests -v)
~~~

Build the Lambda image with Docker:

~~~bash
docker build -t hippo-webhook:local .
~~~
