# hippo-webhook

A small, authenticated AWS Lambda REST receiver for the quarantine webhook requests emitted by Hippopotamus.

- **Runtime:** Python 3.15
- **Image:** `ghcr.io/dev1-alexwei-net/shared-services/hippo-webhook`
- **API Gateway integration:** REST API Lambda proxy (payload v1)
- **Dependencies:** Python standard library only

## Routes

| Method | Path | Response |
| --- | --- | --- |
| `GET` | `/health` | `200 {"status":"ok"}` |
| `POST` | `/webhooks/hippopotamus` | `202 {"accepted":true}` for a valid authenticated event |

Unknown paths return `404`. Unsupported methods on a known path return `405` and an `Allow` header. Invalid JSON or event fields return `400`, non-JSON requests return `415`, and request bodies over 64 KiB return `413`.

The receiver validates but does not persist or forward events. It does not log the authorization token or rendered `msg` content.

## Webhook request

Configure an API Gateway REST API Lambda proxy integration for both routes and deploy the API. Set the Hippopotamus webhook endpoint URL to the deployed invoke URL plus `/webhooks/hippopotamus`, for example:

~~~text
https://<api-id>.execute-api.<region>.amazonaws.com/<stage>/webhooks/hippopotamus
~~~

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

Set a non-empty `WEBHOOK_TOKEN` environment variable on the Lambda function, preferably from an AWS-managed secret at deployment time. Configure the Hippopotamus webhook's headers with:

~~~json
{"Authorization": "Bearer <the same token>"}
~~~

The token is compared in constant time. Missing or incorrect credentials receive `401`. If `WEBHOOK_TOKEN` is not configured, the webhook route fails closed with `503`. The health route is unauthenticated and returns no configuration details.

## Container deployment

The package is built by the repository's package workflow and published to GHCR on pushes to `main`. AWS Lambda container images must be stored in Amazon ECR, so mirror the published image to an ECR repository before creating or updating a Lambda function. Select the Lambda architecture matching the image (`arm64` or `x86_64`).

## Local checks

Run the unit tests with Python 3.15:

~~~bash
python3.15 -m unittest discover -s tests -v
~~~

Build the Lambda image with Docker:

~~~bash
docker build -t hippo-webhook:local .
~~~
