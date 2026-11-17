#!/usr/bin/env bash
# test_held_port_sig.sh — unit table for the held-.port retry matcher in
# scripts/regression.sh (T-255).
#
# The retry exists for exactly one flake: a browser-harness daemon that just
# exited keeps its *.port endpoint file handle-held on Windows, so the next
# step's cleanup_endpoint() dies before its own checks run (T-253). The
# matcher must therefore accept ONLY evidence that names a *.port endpoint on
# the same line as the exception — a permission error on any other file
# (daemon.log, verify_pin.py, ...) is a real failure and must NOT be retried
# into a PASS.
#
# Mechanism: held_port_sig() is sed-extracted out of scripts/regression.sh and
# eval'd into this shell — sourcing regression.sh directly would resolve the
# browser-harness python and run the whole suite (main "$@" at file end).
#
# Usage:  bash scripts/tests/test_held_port_sig.sh     (from anywhere)
# Exit:   0 when every row matches, non-zero on any mismatch (prints the row).
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SRC="$REPO/scripts/regression.sh"

body="$(sed -n '/^held_port_sig()/,/^}/p' "$SRC")"
if [ -z "$body" ]; then
  echo "test_held_port_sig: could not extract held_port_sig from $SRC" >&2
  exit 2
fi
eval "$body"
if ! declare -F held_port_sig >/dev/null; then
  echo "test_held_port_sig: extraction did not define held_port_sig" >&2
  exit 2
fi

tf="$(mktemp "${TMPDIR:-/tmp}/hpsig-XXXXXX.log")"
trap 'rm -f "$tf"' EXIT
fails=0

# check <name> <want-rc> — step log on stdin. want 0 = retry, 1 = no retry.
check() {
  local name="$1" want="$2" got
  cat >"$tf"
  if held_port_sig "$tf"; then got=0; else got=1; fi
  if [ "$got" -ne "$want" ]; then
    echo "FAIL  $name — want rc=$want, got rc=$got"
    fails=$((fails + 1))
  else
    echo "ok    $name (rc=$got)"
  fi
}

check "PermissionError WinError 5 on a .port endpoint" 0 <<'EOF'
Traceback (most recent call last):
  File "C:\Users\atton\.config\browser-harness\lib\browser_harness\daemon.py", line 412, in cleanup_endpoint
PermissionError: [WinError 5] Access is denied: 'C:\Users\atton\.config\browser-harness\runtime\bu-bhkit-pin.port'
EOF

check "PermissionError WinError 32 on a .port endpoint" 0 <<'EOF'
Traceback (most recent call last):
  File "C:\Users\atton\.config\browser-harness\lib\browser_harness\daemon.py", line 412, in cleanup_endpoint
PermissionError: [WinError 32] The process cannot access the file because it is being used by another process: 'C:\Users\atton\.config\browser-harness\runtime\bu-bhkit-site.port'
EOF

check "PermissionError WinError 5 on daemon.log (not an endpoint)" 1 <<'EOF'
Traceback (most recent call last):
  File "C:\Users\atton\.config\browser-harness\lib\browser_harness\daemon.py", line 88, in rotate_log
PermissionError: [WinError 5] Access is denied: 'C:\Users\atton\.config\browser-harness\runtime\daemon.log'
EOF

check "AssertionError" 1 <<'EOF'
Traceback (most recent call last):
  File "C:\hermes-browser-kit-worktrees\t-243\tests\verify_pin.py", line 57, in main
AssertionError: expected 3 got 4
EOF

check "WinError 5 text with no exception and no path" 1 <<'EOF'
ERROR: WinError 5 somewhere else entirely
EOF

check "PermissionError WinError 5 on verify_pin.py (not an endpoint)" 1 <<'EOF'
Traceback (most recent call last):
  File "C:\hermes-browser-kit-worktrees\t-243\tests\verify_pin.py", line 91, in main
PermissionError: [WinError 5] Access is denied: 'C:\Users\atton\.config\browser-harness\runtime\verify_pin.py'
EOF

check "PermissionError line + .port on a different line" 1 <<'EOF'
Traceback (most recent call last):
  File "C:\Users\atton\data\store.py", line 12, in save
PermissionError: [WinError 5] Access is denied: 'C:\Users\atton\data\store.txt'
note: endpoint marker was bu-bhkit-pin.port
EOF

echo
if [ "$fails" -eq 0 ]; then
  echo "held_port_sig: all 7 rows match"
  exit 0
fi
echo "held_port_sig: $fails row(s) mismatched"
exit 1
