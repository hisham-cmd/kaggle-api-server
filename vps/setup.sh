#!/usr/bin/env bash
# ============================================================================
# Kaggle Control — تجهيز VPS (Ubuntu 22.04 / 24.04 — amd64 أو arm64)
#   - يثبّت uv + Python venv + Playwright Chromium
#   - يثبّت ngrok agent بنطاق ثابت
#   - ينشئ خدمتين systemd: kaggle-control + kaggle-ngrok
#
# الاستخدام (من جذر المشروع بعد وضع ملف .env):
#   sudo bash vps/setup.sh
# ============================================================================
set -euo pipefail

APP_DIR=/opt/kaggle-control
DATA_DIR=/var/lib/kaggle-control
ENV_FILE=/etc/kaggle-control.env
BROWSERS_DIR=$APP_DIR/browsers
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "شغّل السكربت بصلاحيات root:  sudo bash vps/setup.sh"
  exit 1
fi

echo "==> [1/6] تثبيت المتطلبات الأساسية"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends curl ca-certificates git rsync tar

echo "==> [2/6] تثبيت uv"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
fi
uv --version

echo "==> [3/6] تجهيز الإعدادات"
if [[ ! -f "$ENV_FILE" ]]; then
  if [[ ! -f "$SRC_DIR/.env" ]]; then
    echo "❌ لم أجد .env — انسخ .env.example إلى .env في جذر المشروع واملأ القيم أولاً."
    exit 1
  fi
  install -m 600 "$SRC_DIR/.env" "$ENV_FILE"
fi
chmod 600 "$ENV_FILE"
grep -q '^CONTROL_PORT=' "$ENV_FILE" || echo 'CONTROL_PORT=8787' >> "$ENV_FILE"
grep -q '^KEEPER_AUTOSTART=' "$ENV_FILE" || echo 'KEEPER_AUTOSTART=1' >> "$ENV_FILE"
set -a
# shellcheck disable=SC1090
source <(tr -d '\r' < "$ENV_FILE")
set +a
: "${NGROK_AUTH_TOKEN:?NGROK_AUTH_TOKEN مطلوب في .env}"
: "${NGROK_STATIC_DOMAIN:?NGROK_STATIC_DOMAIN مطلوب في .env}"
: "${DASHBOARD_TOKEN:?DASHBOARD_TOKEN مطلوب في .env}"
: "${API_KEY:?API_KEY مطلوب في .env}"

echo "==> [4/6] نسخ المشروع إلى $APP_DIR"
if [[ "$SRC_DIR" != "$APP_DIR" ]]; then
  mkdir -p "$APP_DIR"
  rsync -a --delete \
    --exclude '.git' --exclude '.env' --exclude '.freebuff' --exclude '.screenshots' \
    --exclude 'control/.venv' --exclude 'control/data' --exclude 'control/.uv-cache' \
    --exclude '__pycache__' \
    "$SRC_DIR"/ "$APP_DIR"/
fi

echo "==> [5/6] تثبيت Python venv + Playwright Chromium"
id -u kaggle >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin kaggle
mkdir -p "$DATA_DIR" "$BROWSERS_DIR"
if [[ -f "$APP_DIR/control/uv.lock" ]]; then
  uv sync --project "$APP_DIR/control" --frozen --no-dev || uv sync --project "$APP_DIR/control" --no-dev
else
  uv sync --project "$APP_DIR/control" --no-dev
fi
PLAYWRIGHT_BROWSERS_PATH="$BROWSERS_DIR" \
  uv run --project "$APP_DIR/control" playwright install --with-deps chromium
chown -R kaggle:kaggle "$DATA_DIR"
chmod -R a+rX "$BROWSERS_DIR" "$APP_DIR"

echo "==> [6/6] تثبيت ngrok + خدمات systemd"
if ! command -v ngrok >/dev/null 2>&1; then
  case "$(uname -m)" in
    x86_64) NGROK_TGZ="ngrok-v3-stable-linux-amd64.tgz" ;;
    aarch64|arm64) NGROK_TGZ="ngrok-v3-stable-linux-arm64.tgz" ;;
    *) echo "❌ معمارية غير مدعومة: $(uname -m)"; exit 1 ;;
  esac
  curl -fsSL "https://ngrok-agent.s3.amazonaws.com/${NGROK_TGZ}" -o /tmp/ngrok.tgz
  tar -xzf /tmp/ngrok.tgz -C /usr/local/bin ngrok
  chmod 755 /usr/local/bin/ngrok
  rm -f /tmp/ngrok.tgz
fi
ngrok version >/dev/null

cat > /etc/ngrok.yml <<EOF
version: "3"
agent:
    authtoken: ${NGROK_AUTH_TOKEN}
EOF
chmod 600 /etc/ngrok.yml

install -m 644 "$APP_DIR/vps/kaggle-control.service" /etc/systemd/system/kaggle-control.service
install -m 644 "$APP_DIR/vps/kaggle-ngrok.service" /etc/systemd/system/kaggle-ngrok.service
systemctl daemon-reload
systemctl enable kaggle-control.service kaggle-ngrok.service
systemctl restart kaggle-control.service
systemctl restart kaggle-ngrok.service
sleep 3
systemctl --no-pager --full status kaggle-control.service kaggle-ngrok.service || true

echo
echo "✅ تم التثبيت."
echo "   لوحة التحكم : https://${NGROK_STATIC_DOMAIN}/"
echo "   الرابط الثابت: https://${NGROK_STATIC_DOMAIN}/v1  (نفس رابط العملاء الحالي)"
echo "   السجلات     : journalctl -u kaggle-control -f"
