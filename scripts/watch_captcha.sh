#!/usr/bin/env bash
# Keep an enlarged, always-current copy of OpenD's CAPTCHA on screen.
#
# OpenD writes a new 85x34 PNG to the same path every time it issues a code,
# which is too small to read and too short-lived to round-trip through
# anything slow. This watches that file and re-renders it at 12x the moment
# it changes, so the readable version is already up when the prompt appears.
#
# Run it in its own terminal alongside the OpenD login:
#   scripts/watch_captcha.sh
#
# Ctrl-C to stop.

set -uo pipefail

SRC="${MOOMOO_OPEND_DATA:-$HOME/.com.moomoo.OpenD}/F3CNN/PicVerifyCode.png"
OUT="${TMPDIR:-/tmp}/captcha_big.png"
ZOOM=12

command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }

echo "Watching $SRC"
echo "Enlarged copy: $OUT (${ZOOM}x)"
echo "Waiting for OpenD to request a code... Ctrl-C to stop."

last=""
while true; do
  if [[ -f "$SRC" ]]; then
    now=$(shasum -a 256 "$SRC" 2>/dev/null | awk '{print $1}')
    if [[ -n "$now" && "$now" != "$last" ]]; then
      # Copy first: OpenD may rewrite the file mid-read.
      cp "$SRC" "$OUT.src" 2>/dev/null || { sleep 0.3; continue; }
      if python3 - "$OUT.src" "$OUT" "$ZOOM" <<'PY' 2>/dev/null
import sys
from PIL import Image
src, out, zoom = sys.argv[1], sys.argv[2], int(sys.argv[3])
im = Image.open(src).convert("RGB")
im.resize((im.width * zoom, im.height * zoom), Image.LANCZOS).save(out)
PY
      then
        open -a Preview "$OUT" 2>/dev/null
        echo "[$(date +%H:%M:%S)] new code image -> $OUT"
      else
        echo "[$(date +%H:%M:%S)] could not render (is pillow installed?)" >&2
      fi
      last="$now"
    fi
  fi
  sleep 0.5
done
