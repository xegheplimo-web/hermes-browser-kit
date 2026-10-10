# PROJECT STATE — hermes-browser-kit

**Project**: hermes-browser-kit — upgrade Hermes' personal browser + computer control: a pure-CDP
helper library (bhkit) over browser-harness, an adversarial local test site + regression suite, and a
one-shot workspace bootstrap — from the GPT co-designed plan (2 discussion rounds) + live recon of
browser_harness 0.1.13. Single-user machine: capability/speed/reliability over enterprise hardening.
**Repo**: `E:\hermes-browser-kit` · **Worktrees**: `E:\hermes-browser-kit-worktrees\<TASK-ID>`

## Current milestone
**M0 — kit skeleton** (seeded 2026-10-11): bhkit core (frozen API §2) + test site (§3) + bootstrap
installer (§4) implemented, each verified by Hermes with live harness runs.
Exit criteria: T-201 selftest all-PASS live · T-202 site served + verify_site green · T-203 installer
idempotent + template import-safe; all merged to main.

## Completed
- 2026-10-11 — recon: browser_harness 0.1.13 source read (daemon/helpers/recorder/run); standalone
  harness run verified from terminal (`scripts/bhkit-run.sh`; RUN_EXIT=0 on shared Chrome :9222);
  GPT co-design rounds 1–2 archived in the session workspace (gpt_reply_1/2.txt).
- 2026-10-11 — workspace created, control plane seeded, INTERFACES frozen (§1–§4, freeze record).

## In progress
- M0 wave: T-201 (devin) ∥ T-202 (cline) ∥ T-203 (opencode) — dispatched 2026-10-11.

## Next up
- T-204 (M1): bhkit ops (upload/download/network/popup/frame/shadow/canvas) + integrated regression.
- T-205 (M1): Hermes live acceptance (deploy + real-site run) + skill browser-control update.
- Optional T-206: Playwright sidecar spike — decision deferred to M1.

## Blocked
- none

## Key decisions (see DECISIONS.md)
- D-002 split/lanes · D-003 pure-CDP, no playwright in bhkit · D-004 bhkit-run.sh convention ·
  D-005 site ports 8811/8812 + trace path `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`.
