#!/usr/bin/env bash
#
# Bring the whole of market_lab up with one command: the moomoo OpenD
# gateway, the moomoo MCP server, the FastAPI backend and the Vite dev
# server.
#
#   scripts/start_market_lab.sh          # start whatever isn't already up
#   scripts/start_market_lab.sh --stop   # stop the servers (leaves OpenD)
#   scripts/start_market_lab.sh --status # report without changing anything
#
# Idempotent: each piece is started only if its port is free, so running it
# twice is safe and re-running it after one piece dies restarts just that
# piece.
#
# OpenD is included because without it the backend cannot serve US/HK
# symbols at all (they route through the gateway; only AU/ASX falls back to
# yfinance) and every /api/moomoo route times out. It is a GUI app, so this
# launches it and waits for its port -- but note it may still need a manual
# login, and **trading must be unlocked with the button in the OpenD window**;
# the GUI build has deprecated API unlocking, so no script can do it for you.

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${MARKET_LAB_LOG_DIR:-$ROOT/scripts/outputs/logs}"
OPEND_APP="${MOOMOO_OPEND_APP:-/Applications/moomoo_OpenD.app}"

OPEND_PORT="${MOOMOO_OPEND_PORT:-11111}"
API_PORT=8000
WEB_PORT=5173
MCP_PORT="${MOOMOO_MCP_PORT:-8765}"
MCP_DIR="${MOOMOO_MCP_DIR:-/Users/psharma/Documents/personal/moomoo-api-mcp}"

mkdir -p "$LOG_DIR"

port_open() { nc -z -w 1 127.0.0.1 "$1" >/dev/null 2>&1; }

# Start a long-lived service in its own session, so a signal aimed at this
# script never reaches it. `nohup ... &` alone is not enough: the child stays
# in the launcher's process group, so a Ctrl-C during startup -- or any tool
# that kills the script by process group -- takes the services down with it.
# macOS ships no setsid(1), hence the python fallback.
detach() {
  if command -v setsid >/dev/null 2>&1; then
    setsid "$@"
  else
    python3 -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' "$@"
  fi
}

# Vite binds to IPv6 [::1] on some machines and IPv4 on others, so the
# readiness probe has to try both -- checking only 127.0.0.1 reports a
# false failure on a server that is actually up and serving.
http_ok() {
  curl -s -o /dev/null -m 3 "http://localhost:$1$2" 2>/dev/null \
    || curl -s -o /dev/null -m 3 "http://127.0.0.1:$1$2" 2>/dev/null
}

wait_for() {  # wait_for <label> <seconds> <command...>
  local label="$1" limit="$2"; shift 2
  for ((i = 0; i < limit; i++)); do
    if "$@"; then printf '  %-9s ready (%ss)\n' "$label" "$i"; return 0; fi
    sleep 1
  done
  printf '  %-9s DID NOT COME UP within %ss -- see %s\n' "$label" "$limit" "$LOG_DIR"
  return 1
}

status() {
  printf '%-9s %s\n' "opend"    "$(port_open $OPEND_PORT && echo "up   (127.0.0.1:$OPEND_PORT)" || echo 'down')"
  printf '%-9s %s\n' "backend"  "$(http_ok $API_PORT /api/indicators && echo "up   (http://localhost:$API_PORT)" || echo 'down')"
  printf '%-9s %s\n' "frontend" "$(http_ok $WEB_PORT / && echo "up   (http://localhost:$WEB_PORT)" || echo 'down')"
  printf '%-9s %s\n' "mcp"      "$(port_open $MCP_PORT && echo "up   (http://127.0.0.1:$MCP_PORT/mcp)" || echo 'down')"
}

stop() {
  pkill -f "uvicorn market_lab.dashboard_api" >/dev/null 2>&1 \
    && echo "stopped backend" || echo "backend was not running"
  pkill -f "$ROOT/frontend.*vite" >/dev/null 2>&1 || pkill -f "vite" >/dev/null 2>&1
  echo "stopped frontend"
  pkill -f "moomoo-api-mcp" >/dev/null 2>&1 \
    && echo "stopped mcp server" || echo "mcp server was not running"
  echo "left OpenD alone -- quit it from its own window if you want it down"
}

case "${1:-}" in
  --status) status; exit 0 ;;
  --stop)   stop;   exit 0 ;;
  "")       ;;
  *)        echo "usage: $0 [--status|--stop]" >&2; exit 2 ;;
esac

cd "$ROOT"

# ---------------------------------------------------------------- OpenD
if port_open $OPEND_PORT; then
  echo "  opend     already up"
elif [[ -d "$OPEND_APP" ]]; then
  echo "  opend     launching $OPEND_APP"
  open -a "$OPEND_APP" >/dev/null 2>&1
  # Slow: it has to start a GUI and re-establish its session.
  wait_for opend 40 port_open $OPEND_PORT \
    || echo "            (it may be waiting for you to log in -- check its window)"
else
  echo "  opend     not installed at $OPEND_APP -- skipping"
  echo "            US/HK symbols and the live-broker panel will be unavailable"
fi

# -------------------------------------------------------------- backend
if http_ok $API_PORT /api/indicators; then
  echo "  backend   already up"
else
  ( detach .venv/bin/uvicorn market_lab.dashboard_api.app:app --port $API_PORT \
  ) > "$LOG_DIR/uvicorn.log" 2>&1 < /dev/null &
  disown
  wait_for backend 60 http_ok $API_PORT /api/indicators
fi

# ------------------------------------------------------------- frontend
if http_ok $WEB_PORT /; then
  echo "  frontend  already up"
else
  ( cd frontend && detach npm run dev ) > "$LOG_DIR/vite.log" 2>&1 < /dev/null &
  disown
  wait_for frontend 60 http_ok $WEB_PORT /
fi

# ------------------------------------------------------------ mcp server
#
# Run over streamable-http rather than stdio so it is a real service this
# script can own. In the usual stdio arrangement the MCP *client* spawns the
# server, which means it inherits whatever the client saw at startup -- that
# is exactly how this session ended up with a dead `moomoo` server after
# OpenD had been down at launch. As a daemon it starts after OpenD, and a
# client can reconnect to it without a restart.
#
# The trade-off: a client pointed at a URL cannot start the server itself,
# so this script has to run before Claude Code connects.
if port_open $MCP_PORT; then
  echo "  mcp       already up"
elif [[ -d "$MCP_DIR" ]]; then
  # `.env` carries MOOMOO_TRADE_PASSWORD_MD5; `set -a` exports it for the child.
  # Every fd of the whole subshell is redirected, not just the command's.
  # A background child that still holds this script's stdout keeps the pipe
  # open, so `start_market_lab.sh | tail` would hang forever waiting for an
  # EOF that never comes.
  ( set -a; [[ -f "$ROOT/.env" ]] && . "$ROOT/.env"; set +a
    export MOOMOO_MCP_TRANSPORT=streamable-http MOOMOO_MCP_PORT="$MCP_PORT"
    export MOOMOO_SECURITY_FIRM="${MOOMOO_SECURITY_FIRM:-FUTUAU}"
    export MOOMOO_TRD_MARKET="${MOOMOO_TRD_MARKET:-US}"
    cd "$MCP_DIR" && detach uv run moomoo-api-mcp
  ) > "$LOG_DIR/mcp.log" 2>&1 < /dev/null &
  disown
  wait_for mcp 45 port_open $MCP_PORT
else
  echo "  mcp       not found at $MCP_DIR -- skipping"
fi

# The option chain archive. Topped up in the background and only when it has
# fallen behind: eight rate-limited chain calls is too slow to block a launch
# on, and pointless to repeat several times a day.
#
# An option price not recorded on the day cannot be fetched later at any
# price, so a gap here is permanent. That is why the state is printed on every
# start even when nothing needs doing -- a silent stop is the failure mode.
if port_open $OPEND_PORT; then
  marks_summary=$(cd "$ROOT" && uv run python scripts/refresh_option_marks.py --status 2>/dev/null)
  if [[ $? -ne 0 ]]; then
    echo "  marks     ${marks_summary:-archive unreadable} -- topping up in the background"
    ( cd "$ROOT" && detach uv run python scripts/refresh_option_marks.py
    ) > "$LOG_DIR/option_marks.log" 2>&1 < /dev/null &
    disown
  else
    echo "  marks     $marks_summary"
  fi
fi

echo
echo "market_lab:  http://localhost:$WEB_PORT"
echo "api docs:    http://localhost:$API_PORT/docs"
echo "mcp server:  http://127.0.0.1:$MCP_PORT/mcp"
echo "logs:        $LOG_DIR"
if port_open $OPEND_PORT; then
  echo
  echo "OpenD is up. Trading stays LOCKED until you press Unlock in its window --"
  echo "read-only quotes and positions work regardless."
fi
