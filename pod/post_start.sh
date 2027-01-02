#!/usr/bin/env bash
# Kaggle agent pod boot script (v3) — lives on the persistent network volume
# at /workspace-data/post_start.sh and is mirrored to /post_start.sh (root
# hook) on every run. Idempotent: safe to run any number of times, concurrently
# (flock), and from any entry point (image hook, pod CMD, Render watchdog exec).
# It never sleeps forever and always exits 0; services are daemonized.
set -u

WS_DIR="/workspace-data"
SVC="$WS_DIR/services"
LOG="$SVC/boot.log"
mkdir -p "$SVC" "$WS_DIR/ollama-models" 2>/dev/null || true

log() { echo "[$(date '+%F %T')] post_start: $*" | tee -a "$LOG"; }

# --- single-instance guard -------------------------------------------------
exec 9>"$SVC/boot.lock" 2>/dev/null || true
if ! flock -n 9 2>/dev/null; then
  log "another boot is already running; exiting"
  exit 0
fi

# --- keep volume copy and root hook in sync --------------------------------
SELF="$(readlink -f "$0" 2>/dev/null || echo "$0")"
if [ "$SELF" != "$WS_DIR/post_start.sh" ] && [ -f "$SELF" ]; then
  cp -f "$SELF" "$WS_DIR/post_start.sh" 2>/dev/null || true
fi
if [ -f "$WS_DIR/post_start.sh" ]; then
  cp -f "$WS_DIR/post_start.sh" /post_start.sh 2>/dev/null || true
  chmod +x /post_start.sh "$WS_DIR/post_start.sh" 2>/dev/null || true
fi

# --- pod id: env wins, otherwise keep whatever runpod.env already has ------
RUNPOD_ENV="$SVC/runpod.env"
RESOLVED_POD_ID="${POD_ID:-${RUNPOD_POD_ID:-}}"
if [ -n "$RESOLVED_POD_ID" ]; then
  touch "$RUNPOD_ENV"
  if grep -q '^POD_ID=' "$RUNPOD_ENV" 2>/dev/null; then
    sed -i "s|^POD_ID=.*|POD_ID=$RESOLVED_POD_ID|" "$RUNPOD_ENV"
  else
    echo "POD_ID=$RESOLVED_POD_ID" >> "$RUNPOD_ENV"
  fi
  chmod 600 "$RUNPOD_ENV" 2>/dev/null || true
  log "POD_ID=$RESOLVED_POD_ID recorded in runpod.env"
fi

# --- load service env (keys never printed) ----------------------------------
for f in "$SVC/agent.env" "$RUNPOD_ENV"; do
  if [ -f "$f" ]; then
    set -a; . "$f" 2>/dev/null || true; set +a
  fi
done

# --- ollama binary: persisted on the volume first ---------------------------
OLLAMA_BIN=""
if [ -x "$WS_DIR/ollama-dist/bin/ollama" ]; then
  OLLAMA_BIN="$WS_DIR/ollama-dist/bin/ollama"
elif command -v ollama >/dev/null 2>&1; then
  OLLAMA_BIN="$(command -v ollama)"
else
  log "ollama not found; downloading to volume"
  mkdir -p "$WS_DIR/ollama-dist"
  if curl -fsSL https://ollama.com/download/ollama-linux-amd64.tgz -o /tmp/ollama.tgz \
     && tar xzf /tmp/ollama.tgz -C "$WS_DIR/ollama-dist" 2>>"$LOG"; then
    OLLAMA_BIN="$(find "$WS_DIR/ollama-dist" -maxdepth 3 -name ollama -type f 2>/dev/null | head -1)"
  fi
  rm -f /tmp/ollama.tgz
fi
if [ -z "$OLLAMA_BIN" ] || [ ! -x "$OLLAMA_BIN" ]; then
  log "ERROR: ollama binary unavailable; aborting boot"
  exit 0
fi
log "ollama binary: $OLLAMA_BIN ($($OLLAMA_BIN --version 2>/dev/null | head -1))"

# --- start ollama if not healthy --------------------------------------------
export OLLAMA_MODELS="$WS_DIR/ollama-models"
export OLLAMA_HOST="127.0.0.1:11434"
export OLLAMA_FLASH_ATTENTION="1"
export OLLAMA_KV_CACHE_TYPE="q8_0"
export OLLAMA_KEEP_ALIVE="-1"
export OLLAMA_NUM_PARALLEL="1"
export OLLAMA_MAX_LOADED_MODELS="1"

if curl -fsS -m 3 http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
  log "ollama already healthy"
else
  log "starting ollama serve"
  setsid nohup "$OLLAMA_BIN" serve >>"$SVC/ollama.log" 2>&1 &
  echo $! > "$SVC/ollama.pid"
  for i in $(seq 1 90); do
    curl -fsS -m 2 http://127.0.0.1:11434/api/version >/dev/null 2>&1 && break
    sleep 1
  done
  curl -fsS -m 3 http://127.0.0.1:11434/api/version >/dev/null 2>&1 \
    && log "ollama healthy" || log "ERROR: ollama did not come up (see ollama.log)"
fi

# --- model + alias (pull/create only when missing) ---------------------------
BASE_MODEL="fredrezones55/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4"
ALIAS_MODEL="kaggle-agent/Qwen3.6-35B-A3B-Uncensored-HauhauCS-Aggressive:Q4"
LIST="$("$OLLAMA_BIN" list 2>/dev/null || true)"
case "$LIST" in
  *"$BASE_MODEL"*) log "base model present" ;;
  *)
    log "pulling base model (one-time, on volume)"
    "$OLLAMA_BIN" pull "$BASE_MODEL" >>"$LOG" 2>&1 \
      && log "base model pulled" || log "ERROR: model pull failed"
    ;;
esac
LIST="$("$OLLAMA_BIN" list 2>/dev/null || true)"
case "$LIST" in
  *"$ALIAS_MODEL"*) log "alias present" ;;
  *)
    cat > "$SVC/Modelfile.agent" <<EOF
FROM $BASE_MODEL
PARAMETER num_ctx 131072
PARAMETER num_predict 16384
EOF
    "$OLLAMA_BIN" create "$ALIAS_MODEL" -f "$SVC/Modelfile.agent" >>"$LOG" 2>&1 \
      && log "alias created" || log "ERROR: alias create failed"
    ;;
esac

# --- python deps --------------------------------------------------------------
PY="$(command -v python3 || command -v python || true)"
if [ -z "$PY" ]; then
  log "ERROR: python3 not found; services cannot start"
  exit 0
fi
"$PY" -c 'import websockets' 2>/dev/null || {
  log "installing python deps (websockets)"
  pip install -q websockets >>"$LOG" 2>&1 || pip3 install -q websockets >>"$LOG" 2>&1 || true
}

# --- services (pidfile-guarded) ------------------------------------------------
start_svc() {
  local name="$1" script="$2" logfile="$3"
  local pidfile="$SVC/$name.pid"
  if [ -f "$pidfile" ]; then
    local old_pid; old_pid="$(cat "$pidfile" 2>/dev/null || true)"
    if [ -n "$old_pid" ] && kill -0 "$old_pid" 2>/dev/null; then
      log "$name already running (pid $old_pid)"; return 0
    fi
  fi
  if [ ! -f "$SVC/$script" ]; then
    log "ERROR: $SVC/$script missing; skipping $name"; return 0
  fi
  setsid nohup "$PY" "$SVC/$script" >>"$SVC/$logfile" 2>&1 &
  echo $! > "$pidfile"
  log "started $name (pid ${pidfile:+$(cat "$pidfile")})"
}
start_svc auth_proxy auth_proxy.py proxy.log
start_svc agent agent.py agent.log
start_svc autostop autostop.py autostop.log

# --- summary ---------------------------------------------------------------------
sleep 2
log "ollama version: $(curl -s -m 3 http://127.0.0.1:11434/api/version 2>/dev/null | head -c 120)"
log "proxy health: $(curl -s -m 3 http://127.0.0.1:8100/health 2>/dev/null | head -c 120)"
log "models: $("$OLLAMA_BIN" list 2>/dev/null | wc -l) entries"
log "BOOT DONE"
exit 0
