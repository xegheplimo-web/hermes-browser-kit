#!/usr/bin/env bash
# ci-chrome.sh — T-248: isolated headless Chrome + full regression suite.
#
#   1. launches Chrome --headless=new on BH_CDP_PORT (default 9333 — NEVER
#      9222, the shared dev Chrome) with a throwaway --user-data-dir
#   2. polls http://127.0.0.1:<port>/json/version until HTTP 200 (30 s cap)
#   3. exports BH_CDP_URL and runs `bash scripts/regression.sh` under a
#      watchdog timeout (git-bash has no GNU `timeout`)
#   4. kills Chrome by the recorded PID — never by process/image name
#
# Env knobs: BH_CDP_PORT (default 9333), BH_CHROME_EXE (binary override,
# same convention as tests/stress_concurrency.py), BH_PYTHON (forwarded to
# regression.sh's harness-python resolution), CI_CHROME_TIMEOUT (default
# 600 s for the whole regression run).
#
# Exit codes: regression.sh's own rc; 124 watchdog timeout; 2 no Chrome;
# 3 Chrome never answered /json/version; 4 port already serving CDP.
set -uo pipefail

# Stock Python 3.12 on Windows decodes redirected std streams as cp1252, and
# browser_harness.run exec()s the piped test file via sys.stdin.read() — so
# any non-ASCII literal in the script mojibakes before exec (T-249). UTF-8
# mode makes every python child use UTF-8 streams and locale-independent
# defaults (already the default on 3.14+/Linux).
export PYTHONUTF8=1

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && { pwd -W 2>/dev/null || pwd; })"
cd "$REPO" || { echo "ci-chrome: cannot cd to $REPO" >&2; exit 1; }

PORT="${BH_CDP_PORT:-9333}"
TIMEOUT="${CI_CHROME_TIMEOUT:-600}"
UDD="$(mktemp -d "${TMPDIR:-/tmp}/bhkit-chrome-XXXXXX")"
LOG="$(mktemp "${TMPDIR:-/tmp}/bhkit-regression-XXXXXX.log")"
CHROME_PID=""

http_ok() {
  # 0 when $1 answers HTTP 200 — curl preferred, urllib fallback.
  local out py
  if command -v curl >/dev/null 2>&1; then
    out="$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "$1" 2>/dev/null)"
    [ "${out:-000}" = "200" ]
    return
  fi
  for py in python3 python; do
    command -v "$py" >/dev/null 2>&1 || continue
    "$py" - "$1" <<'PY' >/dev/null 2>&1
import sys, urllib.request
try:
    sys.exit(0 if urllib.request.urlopen(sys.argv[1], timeout=2).status == 200 else 1)
except Exception:
    sys.exit(1)
PY
    return
  done
  return 1
}

resolve_chrome() {
  local c
  if [ -n "${BH_CHROME_EXE:-}" ] && [ -f "$BH_CHROME_EXE" ]; then
    printf '%s\n' "$BH_CHROME_EXE"; return 0
  fi
  for c in google-chrome chrome chromium chromium-browser chrome.exe; do
    command -v "$c" >/dev/null 2>&1 && { command -v "$c"; return 0; }
  done
  for c in \
    "/c/Program Files/Google/Chrome/Application/chrome.exe" \
    "/c/Program Files (x86)/Google/Chrome/Application/chrome.exe" \
    "${LOCALAPPDATA:-$HOME/AppData/Local}/Google/Chrome/Application/chrome.exe" \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    /usr/bin/google-chrome /usr/bin/chromium /usr/bin/chromium-browser; do
    [ -f "$c" ] && { printf '%s\n' "$c"; return 0; }
  done
  return 1
}

cleanup() {
  if [ -n "$CHROME_PID" ]; then
    kill "$CHROME_PID" 2>/dev/null
    sleep 1
    if kill -0 "$CHROME_PID" 2>/dev/null; then
      taskkill /PID "$CHROME_PID" /T /F >/dev/null 2>&1 || true
    fi
  fi
  rm -rf "$UDD" 2>/dev/null || true
}
trap cleanup EXIT

CHROME="$(resolve_chrome)" || {
  echo "ci-chrome: no Chrome found (set BH_CHROME_EXE)" >&2
  exit 2
}

# Same rule as regression.sh: never disturb a foreign listener — if the
# port already serves CDP we refuse instead of hijacking someone else's Chrome.
if http_ok "http://127.0.0.1:$PORT/json/version"; then
  echo "ci-chrome: 127.0.0.1:$PORT already answers CDP — refusing to run" >&2
  echo "  pick another port via BH_CDP_PORT" >&2
  exit 4
fi

echo "ci-chrome: $CHROME --headless=new --remote-debugging-port=$PORT (udd=$UDD)"
"$CHROME" --headless=new \
  "--remote-debugging-port=$PORT" \
  "--user-data-dir=$UDD" \
  --no-first-run --no-default-browser-check \
  "--disable-features=TranslateUI,OptimizationHints" \
  about:blank >/dev/null 2>&1 &
CHROME_PID=$!
echo "ci-chrome: chrome pid=$CHROME_PID"

deadline=$(( $(date +%s) + 30 ))
until http_ok "http://127.0.0.1:$PORT/json/version"; do
  if ! kill -0 "$CHROME_PID" 2>/dev/null; then
    echo "ci-chrome: chrome pid $CHROME_PID exited before CDP came up" >&2
    exit 3
  fi
  if [ "$(date +%s)" -ge "$deadline" ]; then
    echo "ci-chrome: no /json/version on :$PORT within 30 s" >&2
    exit 3
  fi
  sleep 0.5
done
echo "ci-chrome: CDP up on http://127.0.0.1:$PORT"

export BH_CDP_URL="http://127.0.0.1:$PORT"
echo "ci-chrome: BH_CDP_URL=$BH_CDP_URL — running regression.sh (timeout ${TIMEOUT}s, log $LOG)"

bash scripts/regression.sh >"$LOG" 2>&1 &
REG_PID=$!
deadline=$(( $(date +%s) + TIMEOUT ))
TIMED_OUT=""
while kill -0 "$REG_PID" 2>/dev/null; do
  if [ "$(date +%s)" -ge "$deadline" ]; then
    echo "ci-chrome: regression exceeded ${TIMEOUT}s — killing pid $REG_PID" >&2
    TIMED_OUT=1
    kill "$REG_PID" 2>/dev/null
    taskkill /PID "$REG_PID" /T /F >/dev/null 2>&1 || true
    break
  fi
  sleep 2
done
wait "$REG_PID" 2>/dev/null
REG_RC=$?

cat "$LOG"
if [ -n "$TIMED_OUT" ]; then
  echo "ci-chrome: FAIL — regression timed out after ${TIMEOUT}s"
  exit 124
fi
echo "ci-chrome: regression rc=$REG_RC"
exit "$REG_RC"
