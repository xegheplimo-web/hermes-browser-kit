# T-202 — adversarial test site + verify_site harness check

A deliberately hostile static site for exercising a browser-automation kit, plus a
harness-runnable verification script. Frozen element IDs/semantics live in
`.orchestrator/INTERFACES.md` §3.

## Layout

- `tests/site/server.py` — stdlib-only dual HTTP server (port 8811 = site root,
  port 8812 = partner server). Loud failure if a port is occupied (no silent
  fallback); prints `LISTENING 8811/8812` once both are bound.
- `tests/site/index.html`, `app.js`, `style.css` — main page + all traps.
- `tests/site/frames/child.html` (+ `child.js`) — same-origin child frame.
- `tests/site/partner.html` — cross-origin partner page (served by 8812).
- `tests/site/popup.html` — popup window page.
- `tests/verify_site.py` — 11-step assertion script, runs inside the harness.
- Frame pages: `#partner-btn` / `#child-btn` are absolutely positioned at
  `top:150px` (clear of the in-flow heading+input) with `#partner-log` /
  `#child-log` kept below them; iframes render 240 px tall.

## Start the server

From the worktree root, using the pinned venv python:

```bash
"C:/Users/atton/AppData/Local/hermes/installs/6e6d900815cdde0a/environments/c8665f59091846f3a5576e2fe8255c49/venv/Scripts/python.exe" tests/site/server.py &
```

Smoke check:

```bash
curl -s http://127.0.0.1:8811/ | grep -c btn-rerender      # >= 1
curl -s http://127.0.0.1:8812/partner.html | grep -c partner-btn  # >= 1
```

Stop the server by killing the captured PID.

## Run verify_site

```bash
bash scripts/bhkit-run.sh tests/verify_site.py bhkit-site
```

Exit code 0 + stdout `VERIFY_SITE OK (n=11)` = all checks passed. Any failure prints
`VERIFY_SITE FAIL: <step>` and exits 1. The script uses only raw harness helpers
(`js`, `cdp`, `goto_url`, `wait_for_load`, `wait_for_element`, `click_at_xy`,
`iframe_target`) with small poll loops — never a bare sleep > 2 s on the assert path.

## What each trap tests

| Step | Element / route | Trap it exercises |
|------|-----------------|-------------------|
| 1 | `GET /` | Page loads; `body.data-ready="1"` is set immediately. |
| 2–3 | `#btn-delayed` | Late-injected DOM (~1.2 s after load): absent at load, appears later. Naive "load → immediately assert" check fails. |
| 4 | `#btn-text` | Plain click-by-box-center via `click_at_xy`; label must read exactly `Save changes`; event lands in `#log`. |
| 5 | `#iframe-same` → `#child-btn` | Same-origin iframe: NO own CDP target — driven from the parent via `iframe.contentDocument` (click + child-log read go straight through the child document). |
| 6 | `#iframe-cross` → `#partner-btn` | Cross-origin iframe on 8812 (OOPIF): `iframe_target("8812")` after `wait_for_network_idle` (short poll — the frame may attach late), then click + log read on that target. |
| 7 | `#shadow-open-host` → `#so-btn` | Open Shadow DOM: must pierce `shadowRoot` via JS (`host.shadowRoot.getElementById`); event goes to the page-level `#log`. |
 8 | `#canvas-btn` | Canvas painted as a button (`Canvas OK`): no DOM button inside — must click by bounding-box coordinates. |
| 9 | `#slow-region`, `/api/slow` | Async fetch (`loading…` → `SLOW OK` after ~1.5 s) without reload: requires polling element text. |
| 10 | `#btn-alert` | Native `alert("confirm me")`: page JS thread freezes until the dialog is handled via CDP `Page.handleJavaScriptDialog`; event is logged only after handling. |
| 11 | `#upload-visible`, `#upload-hidden` | File inputs exist (one `display:none`) — visibility checks must distinguish DOM presence from rendered visibility. File setting itself is M1 territory. |

## Other site traps (not in the 11 steps — M1 targets)

- `#btn-rerender` — replaces the whole `#panel` div on click (stale-element / re-query trap).
- `#shadow-closed-host` — closed shadow root; expected NOT pierceable from outside.
- `#upload-visible` / `#upload-hidden` change events log `EV|upload|visible:<name>,hidden:<name>`.
- `#link-blob-download` / `#link-server-download` — blob and server (`/downloads/report.csv`) downloads.
- `#btn-popup` — opens `/popup.html`; popup logs `EV|popup-btn|ok` in its own `#popup-log`.
- `#btn-toast` — click logs `EV|btn-toast|ok`; ~300 ms later a `.toast-error` div (`Something failed`) appears.
- `#sticky-overlay` — fixed 50 px overlay (z-index 9999) deliberately covering `#overlay-btn` (~30 px from top): naive click hits the overlay; scroll-then-click succeeds.
- `POST /upload` — echoes `{"ok":true,"name":<file name>,"size":<bytes>}`.
- `GET /downloads/report.csv` — `text/csv` with `Content-Disposition: attachment; filename="report.csv"`.
- `#btn-api-gated` + `#gated-result` (M2, T-210) — click fetches `GET /api/gated`
  (immediate `{"state":"LIVE","ts":<ms>}`); success → `GATED|LIVE` +
  `EV|api-gated|LIVE|ok`, any failure → `GATED|error` + `EV|api-gated|error`.
  Exercised by `verify_bhkit_site.py` cases `b22`–`b26` (intercept continue /
  fulfill / fail / unmatched-passthrough / release-on-disable).

## Regression (T-204)

`scripts/regression.sh` (run from the repo root) is the M1 gate: it runs the
whole chain in order, prints one `== STEP n: <name> ==` banner per step, keeps
going after a failure, and ends with a `STEP n: PASS/FAIL` table plus
`REGRESSION OK` / `REGRESSION FAILED`. The exit code is 0 only when every step
passes.

| Step | What it runs | Pass criteria |
|------|--------------|---------------|
| 1 | `py_compile kit/bhkit/*.py` (pinned venv python) | `PY_COMPILE_OK` |
| 2 | `bash scripts/bhkit-run.sh kit/bhkit/selftest.py bhkit-core` | exit 0 + `SELFTEST OK` + `--- 13/13 cases passed ---` |
| 3 | starts `tests/site/server.py` in the background, polls both ports (curl, ≤10 s) | `LISTENING 8811/8812` |
| 4 | `bash scripts/bhkit-run.sh tests/verify_site.py bhkit-site` | exit 0 + `VERIFY_SITE OK (n=11)` |
| 5 | `bash scripts/bhkit-run.sh tests/verify_bhkit_site.py bhkit-e2e` | exit 0 + `BHKIT_SITE OK (n=11)` |
| 6 | kills the exact server PID (an EXIT `trap` is the safety net) and re-checks both ports | `ports 8811/8812 free` |
| 7 | summary table + exit code | `REGRESSION OK` |

Expected output of a green run (abridged):

```bash
== preflight: ports 8811/8812 must be free ==
ports 8811/8812 free

== STEP 1: py_compile kit/bhkit/*.py ==
PY_COMPILE_OK

== STEP 2: bhkit selftest (expect 13/13) ==
c1_wait_until_truthy        PASS
... (13 case lines) ...
--- 13/13 cases passed ---
SELFTEST OK

== STEP 3: start test site :8811/:8812 ==
server pid=12345
LISTENING 8811/8812 (pid 12345)

== STEP 4: verify_site (raw helpers) ==
OK step1-load
... (11 step lines) ...
VERIFY_SITE OK (n=11)

== STEP 5: verify_bhkit_site (bhkit E2E) ==
OK b1-load
... (11 case lines) ...
     trace: 40 valid JSON lines; actions=['click', 'find', 'get_state', ...]
BHKIT_SITE OK (n=11)

== STEP 6: stop test site + port check ==
server pid=12345 stopped
ports 8811/8812 free

== SUMMARY ==
STEP 1: PASS — py_compile kit/bhkit/*.py (exit 0)
STEP 2: PASS — bhkit selftest (expect 13/13) (exit 0)
STEP 3: PASS — start test site :8811/:8812 (exit 0)
STEP 4: PASS — verify_site (raw helpers) (exit 0)
STEP 5: PASS — verify_bhkit_site (bhkit E2E) (exit 0)
STEP 6: PASS — stop test site + port check (exit 0)
STEP 7: PASS — summary + exit code (all 6 run steps green)
steps passed: 7 / 7
REGRESSION OK
```

Notes:

- The bhkit action trace (`$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`, one JSON
  line per public action) grows during step 5; case `b10-trace` asserts ≥10
  valid JSON lines including the `wait_until` / `click` / `type_into` actions.
- **Ports busy:** the preflight refuses to run when 8811/8812 are already
  occupied — it reports the owning PID (and process name) and exits 1 WITHOUT
  starting the server and WITHOUT killing the unknown process:

  ```bash
  regression.sh: ports must be free at start — refusing to run:
    8811 owned by PID 12345 (python.exe)
    unknown processes are NOT killed — free the ports manually
  REGRESSION ABORTED (preflight) — no step was run
  ```

- **Idempotent:** a second `bash scripts/regression.sh` right after a green run
  produces the same result — step 6 kills the exact PID it started and verifies
  both ports are free again, so nothing leaks between runs.

## Decision-coverage tests (T-243)

`tests/test_t243_decision.py` exercises the gate branches of `kit/bhkit/lease.py`
and `kit/bhkit/action_guard.py` against the oracle in the T-243 v2 card —
observable effects only (registry/lease rows, dispatched-fn call counts,
caller-level CLI exit codes), all state in `tempfile.mkdtemp()`, `kit/bhkit/*`
never modified. Several tests were EXPECTED to fail on pre-T-244 code: each
failure was a reproduced oracle violation recorded in `NOTES-t243.md` (bugs
B1–B3), not a test bug. T-244 fixed `lease.py` (registry fail-closed), the
`@unittest.expectedFailure` markers were removed, and the tests now pass as
normal regression coverage — see `NOTES-t244.md`.

Mutation proof: copy `kit/` to a temp dir, edit one file, and run
`T243_KIT_DIR=<tmp>/kit python -m unittest tests.test_t243_decision.<Class>.<test>`
— the suite then imports the mutated package (`T243_LEASE_PATH` does the same
for the standalone `lease.py` used by the two-process children).

`T245VerdictToken` (T-245) covers the positive collectable verdict —
`lease.py --verdict-token release-in-use` exit 10 only when provably idle —
and drives `tests/gc_contract_probe.ps1`, a PowerShell harness that extracts
the REAL `Invoke-ReleaseGC` from `scripts/install-bhkit.ps1` and runs it
against synthetic release dirs (bad `PyExe`, stale `$LASTEXITCODE`,
pre-T-245 `lease.py` stub, live registry rows). Windows + powershell only;
skipped elsewhere. See `NOTES-t245.md`.

## Installer tests (Windows-only)

`tests/test_deploy.py` (installer cases) and `tests/test_installer_immutability.py`
drive `scripts/install-bhkit.ps1` through real PowerShell invocations in temp
dirs (Build / MigrateLegacy / Rollback modes, pins, GC, atomic flips). They
require Windows + `powershell.exe` and therefore **skip on non-Windows hosts** —
a Linux CI run does not exercise the three modes at all. On Windows set
`BHKIT_REQUIRE_INSTALLER_TESTS=1` so a skip counts as a failure instead of
silently passing. `BHKIT_INSTALLER_PS1=<path>` overrides the installer under
test (used to prove the suite goes red against the pre-T-226 installer).

`tests/test_installer_kill.py` (T-228) is the hard-kill suite: the installer
carries a TEST-ONLY `Invoke-FaultPoint` hook — `BHKIT_TEST_FAULT_AFTER=<name>`
makes it die mid-write as if the machine lost power. Six named points cover
every write boundary (`migrate.after-copy|before-flip|after-flip`,
`build.after-seal|before-flip|after-flip`); each case asserts the
single-source-of-truth invariant after the kill, then re-runs without the
env var and asserts convergence. `migrate.after-flip` is the one window
where a rerun used to dead-end (a stranded `current.json` inside the flat
dir made every mode refuse): MigrateLegacy now treats `current.json*`
under a non-shim `__init__.py` as an interrupted-run artifact — warns and
drops it via `Remove-Staging`, then converges on the sealed release; a
real shim install is still refused as before. To see the suite go red,
point `BHKIT_INSTALLER_PS1` at the pre-hook script
(`git show 34e47d4:scripts/install-bhkit.ps1`) — the env var is then a no-op
and every case fails its "must die" assert.
