#!/usr/bin/env bash
# Start Pankaj's OpenD on port 11111 -- market_lab's default gateway.
#
# One OpenD process serves ONE moomoo login. The GUI app in /Applications is
# signed in as Shivani on 11112, so Pankaj's account needs its own process --
# this one. Which account sits in the GUI and which in the CLI is arbitrary;
# what matters is that each gets its own port.
#
# The password is already remembered for both accounts (see
# ~/.com.moomoo.OpenD/UI/user.json), so -login_by_remember=1 normally skips
# the password prompt entirely, and often the CAPTCHA with it.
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
#   scripts/start_opend_pankaj.sh                  # uses the remembered login
#   scripts/start_opend_pankaj.sh --ask            # prompt for the password
#   scripts/start_opend_pankaj.sh other@email.com  # a different account
#
# Use --ask when OpenD says "Login failed, Password re-entry required to log
# in": moomoo has expired the remembered password, and with
# -login_by_remember OpenD exits on that instead of asking. Typing it once
# re-remembers it, so the plain command works again afterwards.
#
# Once it says it is listening:
#   curl 'localhost:8000/api/moomoo/health'          # Pankaj, the default

set -euo pipefail

OPEND_DIR="${MOOMOO_OPEND_CLI_DIR:-$HOME/moomoo_opend_cli}"
CFG="$OPEND_DIR/OpenD_pankaj.xml"
BIN="$OPEND_DIR/OpenD.app/Contents/MacOS/OpenD"
PORT=11111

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

echo "Starting OpenD for Pankaj on 127.0.0.1:$PORT"
echo "Config: $CFG"
echo
echo "  >> A wall of [INFO] lines comes first. WAIT for the line that says"
echo "     'Please enter account' -- it takes about 5 seconds, because OpenD"
echo "     has to reach moomoo's auth servers before it can prompt. Then type"
echo "     the account and press Enter."
echo "  >> Australian phone number? The area code is +61."
echo "  >> Ctrl-C stops it."
echo

ASK=0
if [[ "${1:-}" == "--ask" ]]; then
  ASK=1
  shift
fi

ACCOUNT="${1:-pankajs.phy@gmail.com}"
# -login_by_remember reuses the password OpenD already stored for this
# account, which is what turns this from an interactive chore into a
# one-command start. --ask leaves it off so OpenD prompts instead.
ARGS=(-cfg_file="$CFG" -lang=en -login_account="$ACCOUNT" -login_by_remember=1)
if [[ "$ASK" == 1 ]]; then
  KEEP=()
  for a in "${ARGS[@]}"; do
    [[ "$a" == -login_by_remember=* ]] || KEEP+=("$a")
  done
  ARGS=("${KEEP[@]}")
  echo "  >> --ask: OpenD will prompt for the password. Type it and press Enter."
  echo
fi

cd "$OPEND_DIR"
exec "$BIN" "${ARGS[@]}"
