# M4 — Reliable Browser Autonomy (plan v1)

**Status:** proposed 2026-10-17, accepted by Hermes (technical owner) after the GPT design round
(thread `6ad314fd-899c-83ec-bc2b-1e96f77a94c8`, reply archived in the session workspace as
`chatgpt_reply_m4.txt`). Supersedes "no milestone queued" in PROJECT_STATE.

**Goal:** turn bhkit from a *browser-control library* into a *verifiable browser execution layer*
for one power user running several Hermes agents against one Chrome — without replacing the engine,
the planner, or adding runtime frameworks.

---

## 1. Verified baseline (what M4 builds on)

- `bhkit 0.5.0` — 8 modules (~3.3k LOC), pure CDP over the browser harness, deployed to
  `%LOCALAPPDATA%\hermes\lib\bhkit`, auto-imported in every agent workspace.
- Capability: wait/resolve/click (clean-point scan) / type + trace; upload, download, popup,
  `frame_eval`, shadow (incl. closed shadow), `canvas_click`, `net_events`/`net_wait`; observe
  (cross-call task lifecycle, redaction, offline inspector, metrics schema v1); bounded Fetch
  interception; session pin (tab-drift detection).
- Regression gate: `scripts/regression.sh` — 8 run steps + summary (9), run twice consecutively:
  selftest 32/32 · verify_site 11/11 · E2E 27/27 · observe n=6 · pin n=5.
- Observation lane: chrome-devtools-mcp 1.11 (32 tools) attached to the same debug Chrome.
- Known failure classes (live): activation steal → silent real-mouse click drop (16/10);
  task_end no-op across browser_exec calls (fixed 0.5.0); overlay-covered click center (fixed 0.5.0).
- **Grep-proven gaps:** no `lease`/`mutex`/lock mechanism anywhere in `kit/`; no `benchmark/`;
  `tests/site` has no reset/oracle endpoints (only `app.js`, `server.py`, pages).

## 2. Decision

1. **Do not adopt** Agent Browser, Browser Use, Stagehand, Steel, or Lightpanda into the runtime.
   They duplicate lanes bhkit already covers; adoption only after a benchmark shows a gap.
2. Build M4 as a **thin safety + verification layer on top of bhkit** — additive APIs, feature
   flags, 0.5.0 stays the production baseline.
3. Borrow two ideas without adopting the products: annotated screenshot + `--if-changed`
   (Agent Browser) → `vision_observe` revision check; observe/act split (Stagehand) → `ActionSpec`.
4. **Out of scope for M4:** second planner, Playwright sidecar (T-206 stays deferred), Browser Use
   runtime, Stagehand runtime, Steel/session infra, Redis/MQ, distributed scheduler, full browser
   replay, vector memory, multi-profile (M5), Lightpanda (conditional, benchmark-gated).

## 3. Execution order

`M4-A Benchmark First → M4-B Concurrency Safety → M4-C Verified Actions → M4-D Visual Fallback →
M4-E Release 0.6.0`

### M4-A — Benchmark First
- Extend `tests/site/server.py` into a **stateful fixture server**: `POST /__reset`, `GET /__state`,
  record CRUD (`POST/GET/DELETE /api/records`), deterministic adversarial behaviours
  (delayed render, stale locator, overlay, redirect, slow/failing responses, auth-gated pages).
  Reuse the same site — no second test server.
- `benchmark/`: `tasks.json` (24 core tasks, 6 groups × 4), `runner.py` (fresh-state per run,
  fixed seed, shuffled order), `oracles.py` (verify on server state / URL / file existence — never
  the agent's own claim), `report.py` (success per task, p50/p95, retries, tokens, paired
  baseline-vs-candidate delta + bootstrap CI).
- **Right-sized run plan** (adjustment to GPT's 36×5×6 = 1080 runs):
  - 24 tasks × 3 runs × 3 configs (`0.5.0` baseline · `0.6.0` flags off · `0.6.0` flags on) = 216.
  - External sanity only for a decision we would act on: Agent Browser as action-driver on 12
    signature tasks × 1 run. Browser Use / Stagehand end-to-end measured only if a decision depends
    on it — currently not planned.
- Reproducible **tab-steal test**: second daemon + injected `activate_tab` mid-flow; must FAIL
  pre-lease and PASS post-lease.

### M4-B — Concurrency Safety
- `kit/bhkit/lease.py`: SQLite (stdlib `sqlite3`, no service) lease store keyed by
  `(browser_instance_id, target_id)` with `owner_run_id`, monotonic `epoch` (fencing token),
  `expires_at`; atomic acquire/renew/release; expired lease ≠ exclusive — epoch checked at action.
- `kit/bhkit/action_guard.py`: all mutating helpers route through the guard — verify target alive,
  expected origin/account, lease epoch; typed outcomes (`LEASE_CONFLICT`, `TARGET_DRIFT`,
  `STALE_OBSERVATION`, `FOCUS_LOST`, `ACTION_TIMEOUT`, `POSTCONDITION_FAILED`,
  `AMBIGUOUS_OUTCOME`).
- Focus mutex: stdlib `msvcrt.locking` file lock, held only for a single focus-dependent action
  (coordinate click / UIA), **never across LLM waits**.
- Enforcement boundary: `js()` / `cdp()` stay raw for diagnostics; write helpers go through the
  guard; chrome-devtools-mcp is observation-first during multi-agent runs. A bypass counts as an
  external change → re-observe, never assume control.
- Stress gate: 3 simulated agents × 100 writes on a shared tab + injected tab theft → 0
  wrong-target writes, all conflicts explicit, crash/restart recovery 100%.

### M4-C — Verified Actions + scoped State-Diff
- `ActionSpec(target_id, kind, locator, observation_revision, expected_state, timeout_ms,
  idempotent)`; `safe_click` / `safe_type` / `safe_upload` = PREPARE → EXECUTE → VERIFY.
- Postcondition sources in order: server/fixture oracle → network completion → DOM/a11y state.
  A toast is not proof. Non-idempotent + `AMBIGUOUS_OUTCOME` ⇒ verify from an independent source
  before any retry.
- `state_diff.py`: scoped evidence diff → `UNCHANGED | TARGET_CHANGED | NAVIGATION |
  VISUAL_CHANGED | STALE | UNKNOWN`; no page-wide MutationObserver.
- Trace schema v2 (additive): `action_spec`, `observation_revision`, `lease_epoch`,
  `precondition`, `postcondition`, `outcome`.

### M4-D — Vision Fallback
- `vision.py`: `visual_observe(target_id)` (scoped screenshot + crop + revision),
  `visual_ground(instruction, image)` → candidate box + confidence (low confidence ⇒ `AMBIGUOUS`),
  `visual_act(action, expect)` bounded loop with re-observe.
- Trigger rule: DOM/a11y-first; vision only when resolve or verification fails; never guess
  coordinates.
- Coordinate normalization (CSS px ↔ device px ↔ Windows DPI) with a calibration fixture page
  (1px grid) as a regression test.
- Uses the already-available vision model lane — no second computer-use model/planner.

### M4-E — Release 0.6.0
- Atomic deploy (keeps the existing auto-import working): `lib/bhkit/` remains the import path but
  becomes a thin shim reading `current.json`; releases live in `lib/bhkit-releases/<version>/`;
  rollback = pointer flip.
- `probe.py` capability gate (run after every Chrome upgrade; writes only on an isolated profile):
  CDP protocol metadata, Target attach/activate, DOM/Runtime/Input/Page, screenshot + viewport
  metrics, Network/Fetch interception, upload/download/popup/frame/shadow, pin + lease.
- Release manifest: version, commit SHA, artifact sha256, trace schema version, verified Chrome
  build, default flags.

## 4. Acceptance gates

| Gate | Condition |
|---|---|
| G4-0 Baseline | task suite + oracles + seed data locked and hashed |
| G4-1 Arbitration | 0 wrong-target writes in stress suite; crash recovery 100%; conflicts typed |
| G4-2 Verified actions | postcondition / ambiguous / retry policy pass on the 24 tasks |
| G4-3 Visual | visual group ≥ 90% success |
| G4-4 Performance | deterministic success ≥ 95%; p95 ≤ +15% vs baseline; tokens ≤ +10%; retries down on the failing groups |
| G4-5 Release | existing 9-step regression green ×2; canary + rollback pass |

`Silent failure count = 0` across every group (oracle-confirmed). Existing verification gates are
kept as-is — M4 gates are added, not substituted.

## 5. Lanes (assign at dispatch per evidence)

| Wave | Scope | Candidate lane |
|---|---|---|
| M4-A | fixture server + oracles; runner/report | Cline (medium) + OpenCode (scaffolding) |
| M4-B | lease + action guard + stress harness | Devin (concurrency/core) |
| M4-C | ActionSpec + state-diff + trace v2 | Devin |
| M4-D | vision module + DPI calibration | Devin |
| M4-E | deploy shim + probe + release | Hermes (integration) |

## 6. Risks / mitigations

- **Benchmark creep** → 24 tasks, 3 runs, hard runtime cap; suite is a gate, not a product.
- **Guard overhead** → one SQLite read per action; cache epoch within a single action.
- **Guard bypass via raw tools** → documented diagnostics-only path; helpers enforce in code; raw
  changes are treated as external and force re-observe.
- **Vision cost** → crop, only-when-needed, revision checks, `AMBIGUOUS` instead of guessing.
- **Chrome upgrade breakage** → `probe.py` on an isolated profile; read-only smoke on the live one.

## 7. Effort / dependencies

- No new third-party dependencies (stdlib `sqlite3`, `msvcrt`).
- 4 implementation waves + 1 release wave; each wave = frozen interfaces → lanes → Hermes
  verification → merge → regression ×2.
- Repo layout correction vs the GPT sketch: modules live in `kit/bhkit/` (not `bhkit/`), tests in
  `tests/`, benchmark in `benchmark/`.
