#!/usr/bin/env bash
# Shared env for the run_*.sh launchers -- `source` it, never run it.
#
# Sets: ROOT (repo root, cwd), PY (this repo's uv-locked .venv, via _venv.sh), PYTHONPATH,
# PYTHONUNBUFFERED/PYTHONIOENCODING, and -- for ONLINE stages -- the transport
# (NCAA_VENDOR preferred; MFB_PROXY_POOL fallback from .Renviron Decodo creds).
# Pass OFFLINE=1 before sourcing to skip the transport block entirely.
#
# Usage inside a launcher:
#   source "$(dirname "$0")/_env.sh"            # online stage
#   OFFLINE=1 source "$(dirname "$0")/_env.sh"  # offline stage
#   run_stage <log-prefix> python/<shim>.py "$@"
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1   # -> ncaa-mfb-football-raw repo root
ROOT="$(pwd)"

# This repo's own locked .venv (uv.lock pins sportsdataverse), not a sibling sdv-py checkout.
. scripts/_venv.sh || exit 1

if [ -n "${OFFLINE:-}" ]; then
  echo "offline stage: no proxy / transport needed"
elif [ -n "${NCAA_VENDOR:-}" ]; then
  echo "transport: NCAA_VENDOR=${NCAA_VENDOR} (canary_vendors.toml)"
  # Preflight the browser transport. patchright is imported lazily inside the
  # fetch, so a missing package or an uninstalled chromium revision surfaces as
  # "NCAA fetch failed after rotating proxies" -- a transport error for what is
  # really a setup error, and the cron dies looking like a ban. This install is
  # idempotent and ~0.7s when everything is already present, so it either fixes
  # the box or fails here where the message is honest.
  #
  # patchright is declared in pyproject.toml (and comes with sdv-py's `all` extra), so a
  # `uv sync --frozen --all-extras --all-groups` keeps it; the browser build is installed here.
  # Note the chromium revision is pinned per patchright version -- a populated
  # ms-playwright cache does NOT imply the right build is present.
  if ! timeout 900 "${PY}" -m patchright install chromium >/dev/null 2>&1; then
    echo "ERROR: ${PY} cannot provide the patchright chromium transport." >&2
    echo "       Fix: (cd ${ROOT} && uv sync --frozen --all-extras --all-groups && ${PY} -m patchright install chromium)" >&2
    exit 2
  fi
else
  # Fallback: US residential sticky pool (Decodo). Creds from .Renviron (call time only).
  RENV="${HOME}/.Renviron"; [ -f "$RENV" ] || RENV="${HOME}/Documents/.Renviron"
  getcred() { grep -E "^$1=" "$RENV" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"' | tr -d '\r'; }
  DECODO_USER="$(getcred DECODO_USER_NAME)"; DECODO_PASS="$(getcred DECODO_PASSWORD)"
  if [ -n "${DECODO_USER}" ] && [ -n "${DECODO_PASS}" ]; then
    pool=""
    for p in $(seq 10001 10010); do
      pool="${pool}${pool:+,}http://${DECODO_USER}:${DECODO_PASS}@us.decodo.com:${p}"
    done
    export MFB_PROXY_POOL="${pool}"
    echo "proxy pool: 10 US residential sticky sessions (creds hidden)"
  else
    echo "WARNING: no NCAA_VENDOR and no Decodo creds in ${RENV}; MFB_PROXY_POOL empty" >&2
  fi
fi

export PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8

# run_stage <log-prefix> <python-entrypoint> [args...]
# Tees to logs/<prefix>_<ts>.log and propagates the PYTHON exit code -- `$?`
# after a pipe is tee's status, and a bare trailing `echo` would mask a ban
# hard-stop as success.
run_stage() {
  local prefix="$1" entry="$2"; shift 2
  mkdir -p logs
  local log="logs/${prefix}_$(date +%Y%m%d_%H%M%S).log"
  echo "log -> ${log}  (watch: tail -f ${log})"
  "${PY}" "${entry}" "$@" 2>&1 | tee -a "${log}"
  local rc=${PIPESTATUS[0]}
  echo "EXIT=${rc}" | tee -a "${log}"
  return "${rc}"
}
