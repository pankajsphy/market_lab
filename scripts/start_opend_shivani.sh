#!/usr/bin/env bash
# Start the second OpenD -- Shivani's moomoo login -- on port 11112.
#
# One OpenD process serves ONE moomoo login. The GUI OpenD in /Applications
# is signed in as Pankaj and cannot see her account no matter how many API
# contexts point at it, which is the whole reason this exists.
#
# This must be the *moomoo* build, from moomoo.com -- NOT the Futu build the
# moomoo API docs link to on futunn.com. They are separate products with
# separate account systems, and a moomoo account against the Futu build
# fails at the password prompt as though the password were wrong. The
# bundle identifier is cn.futu.FutuOpenDGUI in both and is no help; the
# config root element (<moomoo_opend> vs <futu_opend>) is the real tell.
#
# Runs in the FOREGROUND on purpose. OpenD 10.10 prompts for the account and
# password interactively, so it needs a terminal someone is sitting at; there
# is nothing to detach until the login is done.
#
#   scripts/start_opend_shivani.sh                 # prompts for everything
#   scripts/start_opend_shivani.sh 12345678        # pre-fills the account
#
# Once it says it is listening, in another terminal:
#   echo 'MOOMOO_OPEND_PORT_SHIVANI=11112' >> .env
#   scripts/start_market_lab.sh          # restart the backend to pick it up
#   curl 'localhost:8000/api/moomoo/health?owner=Shivani'

set -euo pipefail

OPEND_DIR="${MOOMOO_OPEND_CLI_DIR:-$HOME/moomoo_opend_cli}"
CFG="$OPEND_DIR/OpenD_shivani.xml"
BIN="$OPEND_DIR/OpenD.app/Contents/MacOS/OpenD"
PORT=11112

if [[ ! -x "$BIN" ]]; then
  echo "No command-line OpenD at $BIN" >&2
  echo "Download the *moomoo* build (not the Futu one) from:" >&2
  echo "  https://www.moomoo.com/download/fetch-lasted-link?name=opend-macos" >&2
  exit 1
fi
if [[ ! -f "$CFG" ]]; then
  echo "Missing config $CFG" >&2
  exit 1
fi

# The GUI OpenD owns 11111. Refusing to start on a port already in use is the
# difference between a clear message here and the GUI hanging with an
# "application not responding" warning, which is what a collision looks like.
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "Port $PORT is already in use -- Shivani's OpenD may already be running." >&2
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >&2
  exit 1
fi

echo "Starting OpenD for Shivani on 127.0.0.1:$PORT"
echo "Config: $CFG"
echo
echo "  >> A wall of [INFO] lines comes first. WAIT for the line that says"
echo "     'Please enter account' -- it takes about 5 seconds, because OpenD"
echo "     has to reach moomoo's auth servers before it can prompt. Then type"
echo "     the account number and press Enter."
echo "  >> Australian phone number? The area code is +61."
echo "  >> Ctrl-C stops it."
echo

ARGS=(-cfg_file="$CFG" -lang=en)
if [[ -n "${1:-}" ]]; then
  ARGS+=(-login_account="$1")
fi

cd "$OPEND_DIR"
exec "$BIN" "${ARGS[@]}"
