#!/usr/bin/env bash
# regression.sh — T-204 integrated regression: bhkit core + live-site E2E.
#
# Usage:  bash scripts/regression.sh          (from the repo root)
#
# Runs EVERY step even when one fails, prints a "STEP n: PASS/FAIL" table and
# exits 0 only when all steps pass. Idempotent: ports 8811/8812 must be free
# at start — if one is occupied the owning PID is reported and the script
# exits 1 WITHOUT touching the unknown process.
#
# Steps:
#   1  py_compile kit/bhkit/*.py
#   2  bhkit selftest (kit/bhkit/selftest.py — expect N/N, N>=21, grows with modules)
#   3  tests/verify_observe.py via bhkit-run.sh (expect VERIFY_OBSERVE OK — manifest/redaction/inspector)
#   4  tests/verify_pin.py via bhkit-run.sh (expect VERIFY_PIN OK — tab pin/drift, data: pages only)
#   5  start tests/site/server.py (8811/8812) + wait for both ports to answer
#   6  tests/verify_site.py via bhkit-run.sh (expect VERIFY_SITE OK)
#   7  tests/verify_bhkit_site.py via bhkit-run.sh (expect BHKIT_SITE OK)
#   8  stop the server (exact PID) + verify both ports free again
#   9  summary table + exit code
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && { pwd -W 2>/dev/null || pwd; })"
cd "$REPO" || { echo "regression.sh: cannot cd to $REPO" >&2; exit 1; }

PORT_MAIN=8811
PORT_PARTNER=8812

# Browser-harness python resolution — identical policy to scripts/bhkit-run.sh:
#   1. BH_PYTHON  ·  2. facts.json (recorded active venv)  ·  3. import probe.
# Never a hard-pinned venv hash (Hermes re-creates environments) and never a
# lexical `head -1` (it picked a venv without browser_harness — 2026-11-07).
HERMES_HOME="${HERMES_HOME:-${LOCALAPPDATA:-$HOME/AppData/Local}/hermes}"
VP="${BH_PYTHON:-}"
if [ -z "$VP" ] || [ ! -f "$VP" ]; then
  VP=""
  FACTS="$(ls -t "$HERMES_HOME"/installs/*/facts.json 2>/dev/null | head -1 || true)"
  if [ -n "$FACTS" ]; then
    ENVW="$(sed -n 's/.*"environment"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$FACTS" \
              | head -1 | sed 's|\\\\|/|g')"
    if [ -n "$ENVW" ] && [ -f "$ENVW/Scripts/python.exe" ]; then
      VP="$ENVW/Scripts/python.exe"
    fi
  fi
fi
if [ -z "$VP" ] || [ ! -f "$VP" ]; then
  for cand in "$HERMES_HOME"/installs/*/environments/*/venv/Scripts/python.exe; do
    [ -f "$cand" ] || continue
    if "$cand" -c 'import browser_harness' >/dev/null 2>&1; then VP="$cand"; break; fi
  done
fi
if [ -z "$VP" ] || [ ! -f "$VP" ]; then
  echo "regression.sh: cannot locate a browser_harness-capable python (set BH_PYTHON)" >&2
  exit 3
fi

SERVER_PID=""
NETSTAT=""
STEP_TAIL=""
ROWS=()

# --- port helpers --------------------------------------------------------------
# One netstat snapshot, reused until a caller refreshes it (NETSTAT="").
port_owner() {
  [ -n "$NETSTAT" ] || NETSTAT="$(netstat -ano 2>/dev/null)"
  printf '%s\n' "$NETSTAT" | awk -v port=":$1" \
    '$1=="TCP" && $2 ~ port"$" && $4=="LISTENING" {print $5; exit}'
}

pid_name() {
  tasklist /FI "PID eq $1" /NH /FO CSV 2>/dev/null \
    | grep -v '^INFO:' | head -1 | cut -d, -f1 | tr -d '"'
}

port_answering() {
  # 0 when the port serves HTTP, 1 otherwise (curl, python-socket fallback).
  local port="$1" out
  if command -v curl >/dev/null 2>&1; then
    out="$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 \
            "http://127.0.0.1:$port/" 2>/dev/null)"
    out="${out:-000}"
    if [ -n "$out" ] && [ "$out" != "000" ]; then return 0; fi
    return 1
  fi
  "$VP" - "$port" <<'PY' >/dev/null 2>&1
import socket, sys
s = socket.socket()
s.settimeout(0.5)
rc = s.connect_ex(("127.0.0.1", int(sys.argv[1])))
s.close()
sys.exit(0 if rc == 0 else 1)
PY
}

# --- step runner ---------------------------------------------------------------
# A held *.port endpoint file is an environment flake, not an assertion: a
# browser-harness daemon that just exited keeps its .port handle briefly on
# Windows, so the next daemon's cleanup_endpoint() dies with
# "PermissionError: [WinError 5] Access is denied: '...bu-*.port'" — before the
# step's own checks ever run. run_step retries ONCE on exactly that signature
# and nothing else; any real failure fails both attempts and stays FAIL.
held_port_sig() {
  # $1 = captured step log; 0 iff it carries the held-endpoint signature: a
  # PermissionError / WinError 5|32 sharing violation on the SAME line as a
  # path ending in .port. The exception must name the endpoint itself — a
  # "WinError 5" on daemon.log or verify_pin.py is a real failure elsewhere,
  # and independent greps over the whole file would retry it into a fake PASS.
  grep -qE '(PermissionError|WinError (5|32)).*\.port([^[:alnum:]_.-]|$)' "$1"
}

# Prints "== STEP n: name ==", runs the step, records PASS/FAIL. Never aborts.
run_step() {
  local name="$1"; shift
  local n=$((${#ROWS[@]} + 1)) rc=0 retried="" tf tp
  tf="$(mktemp "${TMPDIR:-/tmp}/bhkit-step-XXXXXX.log")"
  echo
  echo "== STEP $n: $name =="
  # Live view + capture without a pipe: the step writes $tf in THIS shell (a
  # `| tee` would subshell it and lose SERVER_PID; a `> >(tee)` substitution
  # deadlocks — the site server inherits the write end so tee never sees EOF).
  # tail -f only reads: $tf is authoritative and complete at step exit.
  # -n +1 anchors the reader at the first byte: plain -f prints the last 10
  # lines of any content already there, so a step that logs before tail execs
  # (the site server writes early) could lose its head lines on the console.
  tail -n +1 -f -s 0.05 "$tf" & tp=$!
  STEP_TAIL=$tp
  "$@" >"$tf" 2>&1 || rc=$?
  sleep 0.3   # let tail print the final chunk before we stop it
  kill "$tp" 2>/dev/null; wait "$tp" 2>/dev/null || true
  STEP_TAIL=""
  if [ "$rc" -ne 0 ] && held_port_sig "$tf"; then
    echo "regression.sh: STEP rc=$rc died on a held .port file (Windows handle lag, not an assertion) — retrying once in 3 s"
    sleep 3
    : >"$tf"; rc=0
    tail -n +1 -f -s 0.05 "$tf" & tp=$!
    STEP_TAIL=$tp
    "$@" >"$tf" 2>&1 || rc=$?
    sleep 0.3
    kill "$tp" 2>/dev/null; wait "$tp" 2>/dev/null || true
    STEP_TAIL=""
    retried=1
  fi
  if [ "$rc" -eq 0 ]; then
    rm -f "$tf" 2>/dev/null || true
  else
    # A FAIL's capture is the one artifact that explains it — the console
    # view may have been partial. Kept under TMPDIR; a run stops caring after
    # the first failure, so at most one file lingers per step that fails.
    echo "regression.sh: step output kept at $tf"
  fi
  local verdict=FAIL
  [ "$rc" -eq 0 ] && verdict=PASS
  [ -n "$retried" ] && verdict="$verdict (retried after held .port)"
  ROWS+=("STEP $n: $verdict — $name (exit $rc)")
  return 0
}

# Safety net: a failure inside steps 6/7 must still stop our own server.
cleanup() {
  if [ -n "$STEP_TAIL" ]; then
    kill "$STEP_TAIL" 2>/dev/null || true
  fi
  if [ -n "${SERVER_PID:-}" ] && kill -0 "${SERVER_PID}" 2>/dev/null; then
    echo "regression.sh: cleanup — stopping server pid=${SERVER_PID}"
    kill "${SERVER_PID}" 2>/dev/null
    sleep 0.5
    if kill -0 "${SERVER_PID}" 2>/dev/null; then
      taskkill /PID "${SERVER_PID}" /F >/dev/null 2>&1 || true
    fi
  fi
}
trap cleanup EXIT

# --- steps ---------------------------------------------------------------------
step1_py_compile() {
  local rc=0
  # shellcheck disable=SC2086
  "$VP" -m py_compile kit/bhkit/*.py || rc=$?
  [ "$rc" -eq 0 ] && echo "PY_COMPILE_OK"
  return "$rc"
}

step2_selftest() {
  local out rc
  out="$(bash scripts/bhkit-run.sh kit/bhkit/selftest.py bhkit-core 2>&1)"
  rc=$?
  echo "$out"
  if [ "$rc" -ne 0 ]; then
    echo "selftest exited $rc"
    return "$rc"
  fi
  echo "$out" | grep -q 'SELFTEST OK' || { echo "missing 'SELFTEST OK'"; return 1; }
  echo "$out" | awk -F'[ /]+' '/--- [0-9]+\/[0-9]+ cases passed ---/ { if ($2 == $3 && $2 >= 21) ok=1 } END { exit !ok }' \
    || { echo "selftest did not report N/N cases passed (N>=21)"; return 1; }
  return 0
}

verify_observe_step() {
  local out rc
  out="$(bash scripts/bhkit-run.sh tests/verify_observe.py bhkit-obs 2>&1)"
  rc=$?
  echo "$out"
  [ "$rc" -eq 0 ] || { echo "verify_observe exited $rc"; return "$rc"; }
  echo "$out" | grep -q 'VERIFY_OBSERVE OK' || { echo "missing 'VERIFY_OBSERVE OK'"; return 1; }
  return 0
}

verify_pin_step() {
  local out rc
  out="$(bash scripts/bhkit-run.sh tests/verify_pin.py bhkit-pin 2>&1)"
  rc=$?
  echo "$out"
  [ "$rc" -eq 0 ] || { echo "verify_pin exited $rc"; return "$rc"; }
  echo "$out" | grep -q 'VERIFY_PIN OK' || { echo "missing 'VERIFY_PIN OK'"; return 1; }
  return 0
}

step3_start_site() {
  local owne
  owner="$(port_owner "$PORT_MAIN")"
  if [ -n "$owner" ]; then
    echo "port $PORT_MAIN already occupied by PID $owner ($(pid_name "$owner")) — not starting"
    return 1
  fi
  owner="$(port_owner "$PORT_PARTNER")"
  if [ -n "$owner" ]; then
    echo "port $PORT_PARTNER already occupied by PID $owner ($(pid_name "$owner")) — not starting"
    return 1
  fi
  echo "starting: $VP tests/site/server.py"
  "$VP" tests/site/server.py &
  SERVER_PID=$!
  echo "server pid=$SERVER_PID"
  local deadline=$(( $(date +%s) + 10 ))
  while :; do
    if port_answering "$PORT_MAIN" && port_answering "$PORT_PARTNER"; then
      echo "LISTENING 8811/8812 (pid $SERVER_PID)"
      return 0
    fi
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "server process $SERVER_PID not visible — waiting for ports anyway"
    fi
    if [ "$(date +%s)" -ge "$deadline" ]; then
      echo "ports 8811/8812 did not answer within 10 s"
      return 1
    fi
    sleep 0.3
  done
}

step4_verify_site() {
  local out rc
  out="$(bash scripts/bhkit-run.sh tests/verify_site.py bhkit-site 2>&1)"
  rc=$?
  echo "$out"
  [ "$rc" -eq 0 ] || { echo "verify_site exited $rc"; return "$rc"; }
  echo "$out" | grep -q 'VERIFY_SITE OK' || { echo "missing 'VERIFY_SITE OK'"; return 1; }
  return 0
}

step5_bhkit_e2e() {
  local out rc
  out="$(bash scripts/bhkit-run.sh tests/verify_bhkit_site.py bhkit-e2e 2>&1)"
  rc=$?
  echo "$out"
  [ "$rc" -eq 0 ] || { echo "verify_bhkit_site exited $rc"; return "$rc"; }
  echo "$out" | grep -q 'BHKIT_SITE OK' || { echo "missing 'BHKIT_SITE OK'"; return 1; }
  return 0
}

step6_stop_site() {
  if [ -z "$SERVER_PID" ]; then
    echo "no server PID recorded — nothing to stop"
  else
    echo "stopping server pid=$SERVER_PID"
    kill "$SERVER_PID" 2>/dev/null
    local i
    for i in $(seq 1 10); do
      kill -0 "$SERVER_PID" 2>/dev/null || break
      sleep 0.3
    done
    if kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "pid $SERVER_PID still alive — taskkill //F"
      taskkill /PID "$SERVER_PID" /F >/dev/null 2>&1 || true
      sleep 0.5
    fi
    if kill -0 "$SERVER_PID" 2>/dev/null; then
      echo "server pid $SERVER_PID STILL RUNNING"
      return 1
    fi
    echo "server pid=$SERVER_PID stopped"
  fi
  NETSTAT=""   # fresh snapshot — the old one predates the kill
  local o1 o2
  o1="$(port_owner "$PORT_MAIN")"
  o2="$(port_owner "$PORT_PARTNER")"
  if [ -n "$o1" ] || [ -n "$o2" ]; then
    echo "ports still busy: 8811=${o1:-free} 8812=${o2:-free}"
    return 1
  fi
  echo "ports 8811/8812 free"
  return 0
}

preflight() {
  local o1 o2
  # A resolved-but-wrong interpreter is the failure mode that made the whole
  # suite look broken (2026-11-07): assert the import here, fail fast and loud.
  if ! "$VP" -c 'import browser_harness' >/dev/null 2>&1; then
    echo "regression.sh: resolved python cannot import browser_harness — $VP" >&2
    echo "  fix: set BH_PYTHON to a browser-harness venv, or repair the Hermes install" >&2
    return 1
  fi
  echo "python: $VP (browser_harness importable)"
  o1="$(port_owner "$PORT_MAIN")"
  o2="$(port_owner "$PORT_PARTNER")"
  if [ -n "$o1" ] || [ -n "$o2" ]; then
    echo "regression.sh: ports must be free at start — refusing to run:" >&2
    [ -n "$o1" ] && echo "  8811 owned by PID $o1 ($(pid_name "$o1"))" >&2
    [ -n "$o2" ] && echo "  8812 owned by PID $o2 ($(pid_name "$o2"))" >&2
    echo "  unknown processes are NOT killed — free the ports manually" >&2
    return 1
  fi
  echo "ports 8811/8812 free"
  return 0
}

main() {
  echo "== preflight: ports $PORT_MAIN/$PORT_PARTNER must be free =="
  if ! preflight; then
    echo "REGRESSION ABORTED (preflight) — no step was run"
    exit 1
  fi

  run_step "py_compile kit/bhkit/*.py" step1_py_compile
  run_step "bhkit selftest (N/N, N>=21)" step2_selftest
  run_step "verify_observe (manifest/redaction/inspector)" verify_observe_step
  run_step "verify_pin (tab pin/drift)" verify_pin_step
  run_step "start test site :8811/:8812" step3_start_site
  run_step "verify_site (raw helpers)" step4_verify_site
  run_step "verify_bhkit_site (bhkit E2E)" step5_bhkit_e2e
  run_step "stop test site + port check" step6_stop_site

  echo
  echo "== SUMMARY =="
  local row pass=0 fail=0
  for row in "${ROWS[@]}"; do
    echo "$row"
    case "$row" in *": PASS"*) pass=$((pass + 1));; *) fail=$((fail + 1));; esac
  done
  # Step 9 (card deliverable 2) = this summary + the process exit code.
  # It passes iff every run step passed — i.e. the gate verdict is green.
  if [ "$fail" -eq 0 ]; then
    echo "STEP 9: PASS — summary + exit code (all 8 run steps green)"
    pass=$((pass + 1))
  else
    echo "STEP 9: FAIL — summary + exit code (see failing steps above)"
    fail=$((fail + 1))
  fi
  echo "steps passed: $pass / $((pass + fail))"
  if [ "$fail" -eq 0 ]; then
    echo "REGRESSION OK"
    exit 0
  fi
  echo "REGRESSION FAILED"
  exit 1
}

main "$@"
