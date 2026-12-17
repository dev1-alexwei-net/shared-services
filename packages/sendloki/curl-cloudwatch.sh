#!/bin/sh
# Poll the OpenClaw Prometheus diagnostics endpoint for selected counters.
# This is the standalone equivalent of the ECS curl-cloudwatch command.

PROMETHEUS_URL=${OPENCLAW_PROMETHEUS_URL:-http://localhost:18789/api/diagnostics/prometheus}
POLL_INTERVAL_SECONDS=${POLL_INTERVAL_SECONDS:-60}
METRIC_FILTER='^(openclaw_message_received_total\{|openclaw_message_delivery_total\{|openclaw_model_call_total\{)'

printf '%s\n' 'openclaw_message_received_total{} 0'

while true; do
    if metrics=$(curl -sSk "$PROMETHEUS_URL"); then
        printf '%s\n' "$metrics" | grep -E "$METRIC_FILTER" || :
    else
        curl_status=$?
        printf 'curl-cloudwatch: scrape failed (curl exit %s); retrying in %s seconds\n' \
            "$curl_status" "$POLL_INTERVAL_SECONDS" >&2
    fi
    sleep "$POLL_INTERVAL_SECONDS"
done
