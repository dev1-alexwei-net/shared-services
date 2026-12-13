# hippo-webhook

A small, authenticated Flask receiver for the quarantine webhook requests emitted by Hippopotamus, packaged for AWS Lambda.

- **Runtime:** Python 3.15
- **Image:** `ghcr.io/dev1-alexwei-net/shared-services/hippo-webhook`
- **API Gateway integration:** REST API Lambda proxy (payload v1)
- **Dependencies:** Flask, Gunicorn, and the AWS Lambda Web Adapter

## Routes

| Method | Path | Response |
| --- | --- | --- |
| `GET` | `/health` | `200 {"status":"ok"}` |
| `POST` | `/webhooks/hippopotamus` | `202 {"accepted":true}` for an authenticated JSON request |

Flask supplies the usual `404` and `405` routing responses. Invalid JSON or a body that cannot be passed to the dataclass constructor returns `400`; a non-JSON content type returns `415`.

The webhook body is parsed with `QuarantineEvent(**request.get_json())`. Dataclass annotations do not validate values at runtime; this route intentionally performs no event, UUID, timestamp, or field-value validation. The constructor requires the dataclass fields. The receiver does not persist or forward events, and does not log the authorization token or rendered `msg` content.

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

Set a non-empty `WEBHOOK_TOKEN` environment variable on the Lambda function, preferably from an AWS-managed secret at deployment time. Configure the Hippopotamus webhook's headers with:

~~~json
{"Authorization": "Bearer <the same token>"}
~~~

The token is compared in constant time. Missing or incorrect credentials receive `401`; if `WEBHOOK_TOKEN` is not configured, the webhook route fails closed with `503`. The health route is unauthenticated and returns no configuration details.

## Container deployment

The image uses the [AWS Lambda Web Adapter](https://aws.github.io/aws-lambda-web-adapter/) to forward API Gateway HTTP requests to Gunicorn on port `8080`. The readiness check uses `/health`. The package is built by the repository's package workflow and published to GHCR on pushes to `main`. AWS Lambda container images must be stored in Amazon ECR, so mirror the published image to an ECR repository before creating or updating a Lambda function. Select the Lambda architecture matching the image (`arm64` or `x86_64`).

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
