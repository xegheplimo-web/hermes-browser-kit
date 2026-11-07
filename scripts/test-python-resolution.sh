#!/usr/bin/env bash
# test-python-resolution.sh — the runners must resolve a browser_harness-capable
# python even when (a) BH_PYTHON is unset and (b) the hard-pinned venv path is stale.
#
# Regression guard for the 2026-11-07 defect: the pin pointed at a deleted
# environment and the fallback walked `installs/*/environments/*` in lexical
# order, picking a venv without browser_harness. Every snippet then died with
# "No module named 'browser_harness'" — the kit looked broken while its code
# was fine.
#
# Exit 0 = resolution healthy, 1 = wrong/missing interpreter.
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -W 2>/dev/null || pwd)"
cd "$REPO" || exit 2

SNIP="$(mktemp)"
trap 'rm -f "$SNIP"' EXIT
cat > "$SNIP" <<'PY'
import sys
import browser_harness
print("RESOLVE_OK", browser_harness.__file__)
PY

fail=0
for runner in scripts/bhkit-run.sh; do
  out="$(env -u BH_PYTHON -u BH_CDP_URL bash "$runner" "$SNIP" resolve-probe 2>&1)"
  rc=$?
  if [ "$rc" -ne 0 ] || ! printf '%s' "$out" | grep -q 'RESOLVE_OK'; then
    echo "FAIL  $runner could not resolve a browser_harness python (exit $rc)"
    printf '%s\n' "$out" | sed 's/^/      /' | tail -4
    fail=$((fail + 1))
  else
    echo "PASS  $runner resolved: $(printf '%s' "$out" | grep -o 'RESOLVE_OK .*' | head -1)"
  fi
done

if [ "$fail" -eq 0 ]; then
  echo "PYTHON_RESOLUTION OK"
  exit 0
fi
echo "PYTHON_RESOLUTION FAILED ($fail)"
exit 1
