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
**Current: M3 CLOSED (2026-10-13) — bhkit 0.5.0 live; M2/M1 closed (wave notes below).**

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
- **M4-A COMPLETE (2026-10-17) — gate G4-0 locked** (D-014). Fixture server + 8 pages +
  `tests/verify_fixture.py` (49 checks) merged from T-215; harness (`benchmark/`: 24 tasks /
  6 groups, 8 oracle kinds, schema validator, base/stub/bhkit drivers, runner, report, 19 offline
  tests) merged from T-220. Baseline on bhkit 0.5.0 + Chrome: **72/72 (100 %), 0 silent failures,
  p50 1.43 s, p95 2.62 s** (`docs/M4-A-BASELINE.md`). Regression **9/9 PASS** on the merged tree.
  Next: **M4-B (T-216)** lease + action guard + focus mutex.

**M2 wave (2026-10-12 night) — COMPLETE:** freeze (INTERFACES §2.6–2.8, D-011) → T-210 ✓ (1e1c461,
E2E n=26) · T-209 ✓ (afbd79b; Cline run 2 timed out at the wall with all 4 deliverables already on
disk — Hermes verified + committed) · T-211 ✓ (35fc530, VERIFY_PIN n=5). Integration (Hermes):
regression.sh 9-step gate (verify_observe + verify_pin + count-agnostic selftest assert;
taskkill/tasklist single-slash flags) + stabilizers (retry-once on transient cdp_disconnected in
test runners; c18 skips foreign about:blank tabs — both flake classes reproduced, diagnosed, fixed).
**Full regression 9/9 ×2 consecutive (runs 6–7; selftest 29/29 · observe 5 · pin 5 · site 11 ·
E2E 26).** Deployed **bhkit 0.4.0** to `%LOCALAPPDATA%\hermes\lib` (+ agent_helpers seed);
live acceptance in browser_exec PASS (real-page lifecycle, pin, redact, intercept smoke, manifest +
offline inspector). Skill `browser-control` → v1.8.0. Worktrees T-209/210/211 kept (evidence).

**M3 wave (2026-10-13 morning) — COMPLETE:** freeze (INTERFACES §2.9 click clean-point scan +
§2.10 task persistence + §3 `#btn-part-cover`, D-012) → two lanes in parallel from one freeze
commit (`a3a55ba`): T-212 ✓ OpenCode (`58a4b4e` → merged `1e48b79`; observe pointer + lazy resume
+ supersede + incremental writes; o4/o5; verify n=6) · T-213 ✓ Devin (`34a1b2d` → merged
`d0120da`; `_scan_clean_point` for covered centers + `point`/`scan` result keys; c22; site
`#btn-part-cover` + E2E b27). Integration (Hermes): merges conflict-free (disjoint lanes),
**regression 9/9 ×2** (selftest 32/32 · observe n=6 · pin n=5 · site 11 · E2E 27), **release
0.5.0** `0d08d9c`, installer deploy (8 files) + **live acceptance in browser_exec PASS**:
cross-call task lifecycle (call-1 start+note → fresh-interpreter call-2 note=True + end ok +
pointer removed + disk manifest ok) and click scan (`via='mouse'`, `scan.used=True`, point in
box, real-click JS counter=1). **M3 CLOSED.** Trigger evidence: the 2026-10-13 morning Square
posting flow (task_end no-op across calls; overlay stole a covered-center click).

## Next up
- **M4 — Reliable Browser Autonomy** (plan `docs/M4-PLAN.md`, D-013, D-014, 2026-10-17):
  ~~M4-A benchmark~~ (DONE 2026-10-17, G4-0 locked) → **M4-B lease and action arbitration (T-216,
  deps T-215+T-220 satisfied)** → M4-C verified actions (must absorb the three driver workarounds
  from D-014) → M4-D vision fallback → M4-E release 0.6.0.
  Queued tasks T-215…T-219 (chain order).
- Open item: T-206 (optional backlog) — Playwright sidecar spike, revisit only if a real task needs
  Playwright-only APIs (bhkit covers CDP flows).

## Blocked
- none

## Key decisions (see DECISIONS.md)
- D-002 split/lanes · D-003 pure-CDP, no playwright in bhkit · D-004 bhkit-run.sh convention ·
  D-005 site ports 8811/8812 + trace path `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl` ·
  D-012 M3 agent-loop resilience (§2.9 click scan, §2.10 task persistence).
