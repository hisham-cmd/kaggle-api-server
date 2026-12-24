#!/bin/sh
# Runs the control server on the platform port ($PORT on Render) and, when
# NGROK_AUTH_TOKEN + NGROK_STATIC_DOMAIN are set, the ngrok tunnel to the
# fixed static domain inside the same container.
set -eu

PORT="${PORT:-${CONTROL_PORT:-8787}}"
export DATA_DIR="${DATA_DIR:-/tmp/kaggle-control-data}"
mkdir -p "$DATA_DIR"

uvicorn app.main:app --host 0.0.0.0 --port "$PORT" \
  --ws-ping-interval 20 --ws-ping-timeout 20 --proxy-headers --forwarded-allow-ips='*' &
APP_PID=$!

NGROK_PID=""
if [ "${EMBED_NGROK:-1}" != "0" ] && [ -n "${NGROK_AUTH_TOKEN:-}" ] && [ -n "${NGROK_STATIC_DOMAIN:-}" ]; then
  export NGROK_AUTHTOKEN="$NGROK_AUTH_TOKEN"
  (
    while kill -0 "$APP_PID" 2>/dev/null; do
      ngrok http "http://127.0.0.1:$PORT" --domain "$NGROK_STATIC_DOMAIN" --log stdout || true
      sleep 3
    done
  ) &
  NGROK_PID=$!
fi

cleanup() {
  if [ -n "$NGROK_PID" ]; then kill "$NGROK_PID" 2>/dev/null || true; fi
  kill "$APP_PID" 2>/dev/null || true
}
trap cleanup TERM INT

wait "$APP_PID" || true
cleanup
