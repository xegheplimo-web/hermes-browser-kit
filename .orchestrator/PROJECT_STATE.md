# PROJECT STATE — hermes-browser-kit

**Project**: hermes-browser-kit — upgrade Hermes' personal browser + computer control: a pure-CDP
helper library (bhkit) over browser-harness, an adversarial local test site + regression suite, and a
one-shot workspace bootstrap — from the GPT co-designed plan (2 discussion rounds) + live recon of
browser_harness 0.1.13. Single-user machine: capability/speed/reliability over enterprise hardening.
**Repo**: `E:\hermes-browser-kit` · **Worktrees**: `E:\hermes-browser-kit-worktrees\<TASK-ID>`

## Current milestone
**M1 — integrated regression + ops** (2026-10-11). M0 CLOSED: all 3 tasks verified by Hermes with
live runs + merged (T-201 `2ebf9f3` · T-202 `8b2769c` salvaged · T-203 `d3e0851`).
M1 scope: bhkit-API E2E on the test site + a single ops runner (`scripts/regression.sh`) → T-204;
then T-205 Hermes live acceptance (installer deploy + real-site run + skill `browser-control` update).
Exit criteria: `bash scripts/regression.sh` all-PASS + idempotent on main; bhkit deployed + used in a
real task end-to-end.

## Completed
- 2026-10-11 — recon: browser_harness 0.1.13 source read (daemon/helpers/recorder/run); standalone
  harness run verified from terminal (`scripts/bhkit-run.sh`; RUN_EXIT=0 on shared Chrome :9222);
  GPT co-design rounds 1–2 archived in the session workspace (gpt_reply_1/2.txt).
- 2026-10-11 — workspace created, control plane seeded, INTERFACES frozen (§1–§4, freeze record).

## In progress
- T-204 (cline): integrated regression — bhkit-API E2E (`tests/verify_bhkit_site.py`) + ops runner
  (`scripts/regression.sh`) on the merged M0 main — dispatched 2026-10-11.

## Next up
- T-205 (M1): Hermes live acceptance (installer deploy to %LOCALAPPDATA%\hermes\lib + agent_helpers
  bootstrap in a workspace + real-site run) + skill `browser-control` update.
- Optional T-206: Playwright sidecar spike — decision deferred to M1 close.

## Blocked
- none

## Key decisions (see DECISIONS.md)
- D-002 split/lanes · D-003 pure-CDP, no playwright in bhkit · D-004 bhkit-run.sh convention ·
  D-005 site ports 8811/8812 + trace path `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`.
