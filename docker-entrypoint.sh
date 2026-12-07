#!/usr/bin/env bash
set -euo pipefail

ts() { echo "[entrypoint $(date -u +%H:%M:%S)] $*"; }

ts "Starting"

export DOCS_DIR="${DOCS_DIR:-/data/docs}"
PORT="${PORT:-8080}"
RUN_SYNC_ON_START="${RUN_SYNC_ON_START:-1}"
SYNC_MODE="${SYNC_MODE:-incremental}"
DOCS_SEED_DIR="${DOCS_SEED_DIR:-}"

mkdir -p "${DOCS_DIR}"

if [[ -n "${DOCS_SEED_DIR}" && "${DOCS_SEED_DIR}" != "${DOCS_DIR}" && -d "${DOCS_SEED_DIR}" ]]; then
  if [[ -z "$(ls -A "${DOCS_DIR}" 2>/dev/null)" ]]; then
    ts "Priming ${DOCS_DIR} from ${DOCS_SEED_DIR}"
    cp -a "${DOCS_SEED_DIR}/." "${DOCS_DIR}/"
    ts "Priming complete"
  fi
fi

start_sync() {
  ts "Starting documentation sync (${SYNC_MODE})"
  if [[ "${SYNC_MODE}" == "full" ]]; then
    python scripts/sync_docs.py && ts "Full sync complete" || ts "Full sync failed"
    return
  fi

  if python scripts/sync_docs.py --incremental; then
    ts "Incremental sync complete"
    return
  fi

  ts "Incremental sync failed; falling back to full sync"
  python scripts/sync_docs.py && ts "Full sync complete" || ts "Full sync failed"
}

SERVER_PID=""
SYNC_PID=""

forward_signal() {
  local signal=$1
  [[ -n "${SERVER_PID}" ]] && kill "-${signal}" "${SERVER_PID}" 2>/dev/null || true
  [[ -n "${SYNC_PID}" ]] && kill "-${signal}" "${SYNC_PID}" 2>/dev/null || true
}

trap 'forward_signal TERM' TERM
trap 'forward_signal INT' INT

ts "Launching MCP server on port ${PORT}"
fastmcp run fastmcp.json --transport http --host 0.0.0.0 --port "${PORT}" &
SERVER_PID=$!

server_healthy() {
  HEALTH_URL="http://127.0.0.1:${PORT}/health" python -c '
import os, sys, urllib.request
try:
    urllib.request.urlopen(os.environ["HEALTH_URL"], timeout=2).read()
except Exception:
    sys.exit(1)
'
}

wait_for_health() {
  for _ in $(seq 1 "${HEALTH_WAIT_SECONDS:-180}"); do
    server_healthy && return 0
    kill -0 "${SERVER_PID}" 2>/dev/null || return 1
    sleep 1
  done
  return 1
}

# Wait until the server is healthy (and its initial index build is done)
# before running startup sync to avoid Whoosh write-lock contention.
if [[ "${RUN_SYNC_ON_START}" != "0" ]]; then
  if wait_for_health; then
    ts "Server healthy; launching startup sync"
    start_sync &
    SYNC_PID=$!
  else
    ts "Server did not become healthy in time; skipping startup sync"
  fi
else
  ts "Skipping startup sync (RUN_SYNC_ON_START=${RUN_SYNC_ON_START})"
fi

wait "${SERVER_PID}"
SERVER_EXIT=$?

if [[ -n "${SYNC_PID}" ]]; then
  wait "${SYNC_PID}" || ts "Startup sync exited with an error"
fi

exit "${SERVER_EXIT}"
