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
Exit criteria MET (2026-10-11): `bash scripts/regression.sh` 7/7 all-PASS + idempotent on main;
bhkit deployed (installer) + real-site run + browser_exec auto-import — all live-verified.
**M1 CLOSED.**

**M1.5 wave (2026-10-12) — ops implementation (T-207)**: `kit/bhkit/ops.py` implemented + frozen in
INTERFACES §2.5 — upload / download / wait_for_tab / frame_eval / shadow_query / shadow_click /
canvas_click / net_events / net_wait; bhkit 0.3.0; selftest 21/21 + E2E 21/21 + regression 7/7
(live ×2). T-208 DONE (2026-10-12): deploy lib 0.3.0 + global bootstrap seed (installer
`-GlobalHelpers` + Hermes `_workspace_dir` seed) + skill `browser-control` v1.6.0.

## Completed
- 2026-10-11 — recon: browser_harness 0.1.13 source read (daemon/helpers/recorder/run); standalone
  harness run verified from terminal (`scripts/bhkit-run.sh`; RUN_EXIT=0 on shared Chrome :9222);
  GPT co-design rounds 1–2 archived in the session workspace (gpt_reply_1/2.txt).
- 2026-10-11 — workspace created, control plane seeded, INTERFACES frozen (§1–§4, freeze record).

## In progress
- none — M1 COMPLETE (T-205, 2026-10-11) · T-208 complete (2026-10-12: deploy lib 0.3.0 +
  global bootstrap seed + skill `browser-control` v1.6.0).

**M2 wave (2026-10-12 night) — IN FLIGHT:** surfaces frozen pre-wave (INTERFACES §2.6 observe /
§2.7 interception / §2.8 session pin + §3 M2 site additions; D-011). Prep on main: selftest
module-case hook + `__init__` fail-soft M2 imports (selftest re-verified 21/21 live). Lanes:
T-210 → Devin · T-209 → Cline (run 2 after a provider stream death) · T-211 → OpenCode.
STATUS: **T-210 ✓ verified+merged (1e1c461, E2E n=26) · T-211 ✓ verified+merged (35fc530,
VERIFY_PIN n=5) · T-209 in flight.** Integration wiring + full regression + deploy 0.4.0 = Hermes.

## Next up
- M2 wave IN FLIGHT (2026-10-12 night): T-209 observability · T-210 interception · T-211 session
  pin — surfaces frozen pre-wave (D-011); integration + live acceptance + deploy 0.4.0 after merges.
- T-206 (optional, backlog): Playwright sidecar spike — revisit only if a real task needs
  Playwright-only APIs (bhkit covers CDP flows).

## Blocked
- none

## Key decisions (see DECISIONS.md)
- D-002 split/lanes · D-003 pure-CDP, no playwright in bhkit · D-004 bhkit-run.sh convention ·
  D-005 site ports 8811/8812 + trace path `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`.
