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

# Pinned browser-harness venv (Hermes install). Fallback: first discovered venv.
VP="${BH_PYTHON:-C:/Users/atton/AppData/Local/hermes/installs/6e6d900815cdde0a/environments/c8665f59091846f3a5576e2fe8255c49/venv/Scripts/python.exe}"
if [ ! -f "$VP" ]; then
  ALT="$(ls -d /c/Users/atton/AppData/Local/hermes/installs/*/environments/*/venv/Scripts/python.exe 2>/dev/null | head -1 || true)"
  if [ -n "$ALT" ]; then VP="C:${ALT#/c}"; fi
fi
if [ ! -f "$VP" ]; then
  echo "bhkit-run.sh: cannot locate browser-harness python (set BH_PYTHON)" >&2
  exit 3
fi

export BU_NAME="$NAME"
export BU_CDP_URL="${BH_CDP_URL:-http://127.0.0.1:9222}"
export BH_AGENT_WORKSPACE="${BH_WORKSPACE:-$REPO/.bh-workspace}"
export BH_KIT_ROOT="${BH_KIT_ROOT:-$REPO/kit}"
mkdir -p "$BH_AGENT_WORKSPACE"

exec "$VP" -m browser_harness.run < "$CODE"
