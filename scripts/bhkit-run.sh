#!/usr/bin/env bash
# bhkit-run.sh — execute a python snippet via browser-harness against the shared debug Chrome.
# Usage: scripts/bhkit-run.sh <code-file> [daemon-name]
# Frozen conventions: .orchestrator/INTERFACES.md §1 (hermes-browser-kit).
set -euo pipefail

CODE="${1:?usage: bhkit-run.sh <code-file> [daemon-name]}"
NAME="${BH_DAEMON:-${2:-bhkit}}"
# Normalize to a NATIVE (Windows) path: git-bash pwd returns '/e/...' which native
# Windows python resolves to 'E:\e\...' (stray tree leak, T-201 finding).
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && { pwd -W 2>/dev/null || pwd; })"

# Browser-harness python resolution (order matters — verified 2026-11-07):
#   1. BH_PYTHON        explicit override, always wins
#   2. facts.json       the install's RECORDED active venv (authoritative)
#   3. import probe     first venv that can actually import browser_harness
# A hard-coded venv hash is NOT used: Hermes re-creates environments on update,
# so any pinned path is stale sooner or later. The old lexical `head -1`
# fallback picked a venv WITHOUT browser_harness and every snippet died with
# "No module named 'browser_harness'" while the kit code was fine.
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
  echo "bhkit-run.sh: cannot locate a browser_harness-capable python (set BH_PYTHON)" >&2
  exit 3
fi

export BU_NAME="$NAME"
export BU_CDP_URL="${BH_CDP_URL:-http://127.0.0.1:9222}"
export BH_AGENT_WORKSPACE="${BH_WORKSPACE:-$REPO/.bh-workspace}"
export BH_KIT_ROOT="${BH_KIT_ROOT:-$REPO/kit}"
mkdir -p "$BH_AGENT_WORKSPACE"

exec "$VP" -m browser_harness.run < "$CODE"
