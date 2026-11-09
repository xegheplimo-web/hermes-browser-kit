# VERIFICATION LOG — hermes-browser-kit

Every task gets a row here once **Hermes** has verified it — never before, never on the agent's
self-report. Evidence must be real output (commands + observed results), not summaries.

Format:

| Date | Task | Agent | What Hermes re-ran | Evidence (real output) | Verdict |

## Log

| Date | Task | Agent | What Hermes re-ran | Evidence (real output) | Verdict |
|---|---|---|---|---|---|

## M0 wave (dispatched 2026-10-11)

| Date | Task | Agent | What Hermes re-ran | Evidence (real output) | Verdict |
|---|---|---|---|---|---|
| 2026-10-11 | T-201 | devin (SWE-2) | live selftest re-run (13 cases) · py_compile · trace JSON audit · bootstrap-import proof · click-impl review | `SELFTEST OK` 13/13 exit 0 · `PY_COMPILE_OK` · trace 92 valid JSON lines (61 at agent's run end) · `bhkit import ok` mid-partial-init + live call · click = press→release only (root cause: mouseMoved hangs on backgrounded tab, x4 probes) | **PASS** — merged `2ebf9f3`; deviation fix: native-path normalization in bhkit-run.sh + leak cleanup (`08386c7`) |
| 2026-10-11 | T-205 | Hermes (live acceptance) | installer deploy ×2 (idempotent) → lib + workspace helpers · real-site run via bhkit-run.sh (example.com + IANA click) · browser_exec auto-import + live bhkit call · template fix + regenerate + re-test | `installed 8 file(s)` → lib; `REAL_SITE_OK` exit 0 (BHKIT_FILE=`...hermes\lib\bhkit\__init__.py`, EX1_P_LEN=195, AFTER_CLICK=`https://www.iana.org/domains`); browser_exec: `bhkit ready 0.1.0` · `bhkit.__version__`=0.1.0 · `wait_until→True`; fix: template now binds module name | **PASS** — kit fix `730ff53`; skill `browser-control` v1.4.0 (§4b). Note: example.com (2026) has only `<p>` — no h1/link; acceptance uses title+p then IANA for the click |
| 2026-10-11 | T-204 | cline (longcat-2.5) runs 1-2 | orchestrator live run of `bash scripts/regression.sh` (7 steps) + scope/status checks | `REGRESSION OK` steps passed: **7/7**, exit 0 — py_compile OK · selftest 13/13 · site 8811/8812 · verify_site 11/11 · verify_bhkit_site 11/11 (trace 345 valid JSON lines, 8 action kinds) · ports freed; run #2 identical (idempotent); git status = 3 deliverables only | **PASS** — merged `ebe42a8`. Findings: `wait_gone` takes a JS expr (card example fixed in test, INTERFACES §2.3 confirmed correct); never run two regressions concurrently (daemon contention, run-3 incident) |
| 2026-10-11 | T-202 | cline (longcat-2.5) runs 1-3 + Hermes salvage | live re-run verify_site (11 steps) · server port checks · frozen-ID sweep · layout-fix + activate_tab code check | `VERIFY_SITE OK (n=11)` RUN_EXIT=0 — steps 1-11 all OK (step10 note: 'click_at_xy blocked by the open dialog (expected)'); 8811/8812 → 200; 19 frozen IDs served + partner 3; style.css L61-70 top:150px; verify_site L146 activate_tab | **PASS (salvaged)** — merged `8b2769c`. History: provider death → 25' review-only wall → completion card → provider death after steps 1-9 green; orchestrator finished (result.json provenance noted). Finding: coordinate clicks need `activate_tab` on real sites (D-007 updated) |
| 2026-10-11 | T-203 | opencode (muse-spark-1.3) | PS syntax check · stub install (Source/Target/WorkDir) · idempotent re-run · template guard exec · byte-match generated vs template | `SYNTAX_OK`; `installed 1 file(s) to _vfy_lib\bhkit`; `wrote ..._vfy_ws\agent_helpers.py`; guard: `bhkit bootstrap skipped: No module named 'bhkit'` GUARD_EXIT=0; `MATCH`; scratch cleaned | **PASS** — merged `d3e0851` |
| 2026-10-12 | T-207 | Hermes (in-house) | full regression ×2 (7 steps) · selftest 21/21 · E2E 21/21 · py_compile · trace audit · INTERFACES §2.5 freeze check | `REGRESSION OK` 7/7 exit 0 run #1 + idempotent run #2: selftest 21/21 (c16–c21 upload/shadow/wait_for_tab/download) · verify_site 11/11 (step10 `r1:ok(blocked=True,handled=True,vis=visible)`) · E2E 21/21 (b12–b21) trace 615 valid JSON lines / 16 action kinds. Two live-found bugs fixed during verification: requestWillBeSent URL is `params.request.url`; frame_eval must bind `document` to the frame. | **PASS** — INTERFACES §2.5 frozen; DECISIONS D-009 |
| 2026-10-12 | T-208 | Hermes (in-house) | installer `-GlobalHelpers` (idempotent) · seed unit-check · browser_exec import check · skill lint | `installed 5 file(s) to ...\lib\bhkit`; `wrote ...\lib\agent_helpers.py (global seed)`; `_workspace_dir('t208-seed-test')` → `SEEDED: True` (dir cleaned); browser_exec → `bhkit ready 0.3.0` + upload/download/net_wait/shadow_click True; skill v1.6.0 (21.8KB) + `references/case-recipes.md` (5.0KB) | **PASS** — DECISIONS D-010 |

## M2 wave (dispatched + closed 2026-10-12 night)

| Date | Task | Agent | What Hermes re-ran | Evidence (real output) | Verdict |
|---|---|---|---|---|---|
| 2026-10-12 | T-210 | devin | artifact review · live selftest re-run (incl x1-x3) · site E2E re-run · ports/procs check | `SELFTEST OK` 24/24 · `BHKIT_SITE OK (n=26)` incl b22-b26 (Fetch events ride the existing drain buffer — no ops.py edits) · ports 8811/8812 freed by Hermes | **PASS** — merged `1e1c461` |
| 2026-10-12 | T-211 | opencode | code review · live selftest (incl s1-s2) · verify_pin standalone re-run | `SELFTEST OK` 23/23 · `VERIFY_PIN OK (n=5)` (atomic pin-file round-trip; agent fixed a real goto-commit race mid-run) | **PASS** — merged `35fc530` |
| 2026-10-12 | T-209 | cline run 2 (hit the 1380s wall; Hermes salvaged) | full code review of 419-line observe.py vs frozen 2.6 · live selftest incl o1-o3 · VERIFY_OBSERVE · docs | `--- 24/24 cases passed ---` · `VERIFY_OBSERVE OK (n=5)` (incl. offline-inspector subprocess case) · redaction probe 9/9 in agent log | **PASS (salvaged)** — merged `afbd79b`; all 4 deliverables were on disk when the wall hit; final selftest re-run cut by the timeout |
| 2026-10-13 | M2 close | Hermes (integration) | regression.sh 9-step gate · full regression runs 6+7 · flake root-cause + fixes | `REGRESSION OK` 9/9 x2 consecutive: selftest 29/29 · verify_observe n=5 · verify_pin n=5 · verify_site 11 · E2E 26. Flakes reproduced + fixed: c18 foreign about:blank horse-tab (scan-loop), vp1 stale-WS `cdp_disconnected` (heal+retry-once in runners); `taskkill //PID`→`/PID` env fix; count-agnostic selftest assert | **PASS** |
| 2026-10-13 | release 0.4.0 | Hermes | installer deploy · lib import check · live acceptance in browser_exec (real page) | lib v0.4.0 · 8 files · 38 exported names; acceptance: banner `bhkit ready 0.4.0`, task lifecycle on example.com (actions=4, artifact sha `443f463e...`), pin/ensure_pinned ok, redact ok, intercept enable/paused/disable ok; offline inspector prints the manifest row cleanly | **PASS** — skill `browser-control` v1.8.0 |

Rows are added below as tasks close (verdict only after Hermes re-runs).

## M3 wave (dispatched + closed 2026-10-13 morning)

| Date | Task | Agent | What Hermes re-ran | Evidence (real output) | Verdict |
|---|---|---|---|---|---|
| 2026-10-13 | T-212 | opencode (muse-spark-1.3) | code review vs frozen §2.10 · live selftest re-run (incl o4/o5) · VERIFY_OBSERVE standalone ×2 · py_compile | `--- 31/31 cases passed ---` (`o4_cross_process PASS` · `o5_supersede PASS`; o1–o3 kept green) · `VERIFY_OBSERVE OK (n=6)` ×2 (incl. v6-cross-process) · `PY_COMPILE_OK_T212` · diff +467/−28 — pointer/resume/supersede/incremental exactly per §2.10, scope = 3 files | **PASS** — merged `1e48b79` (worktree `58a4b4e`) |
| 2026-10-13 | T-213 | devin (SWE-2) | code review vs frozen §2.9 · live selftest re-run (incl c22) · site E2E re-run (agent ×2 + Hermes ×1; +2 in regression) · ports check | `--- 30/30 cases passed ---` (`c22_partial_cover PASS`; c14/c15 unchanged) · `BHKIT_SITE OK (n=27)` exit 0 with live `b27 click result: via='mouse', covered=True, point=(197.11,511.09) in box, scan={'used':True,'candidates':2}` · ports 8811/8812 freed (Hermes reaped leftover child `taskkill /PID 8824`) | **PASS** — merged `d0120da` (worktree `34a1b2d`) |
| 2026-10-13 | M3 close | Hermes (integration) | regression.sh 9-step gate ×2 · release 0.5.0 · installer deploy · live acceptance in browser_exec (cross-call task + click scan) | `REGRESSION OK` 9/9 ×2 (selftest 32/32 · observe n=6 · pin n=5 · site 11 · E2E 27) · `release: bhkit 0.5.0` `0d08d9c` · `installed 8 file(s)` → lib 0.5.0 · acceptance: banner `bhkit ready 0.5.0`; call-1 start+note → call-2 (fresh interpreter) `note2: True` + `end status=ok, notes=[call-1…, call-2…]` + pointer removed + disk manifest ok · click scan `via='mouse', scan.used=True, point in box, attempts=1`, JS counter=1 | **PASS** |

## M4 wave (2026-11-09)

| Date | Task | Agent | What Hermes re-ran | Evidence (real output) | Verdict |
|---|---|---|---|---|---|
| 2026-11-09 | P0 control-plane sync | Hermes (in-house) | freeze-integrity scan §1–§5 vs `09f31fb..a5c7ee8` (removal scan on `kit/bhkit/`) · TASKS.json schema bump · KNOWN_ISSUES K-001→K-002 · T-218 → deferred | Freeze scan: **0 removed `def`/`class` lines — additive only** (new `lease_*` API + 5 guard error classes + private `_impl`/`_guarded_dispatch` internals); frozen §2/§2.5/§2.6/§2.10 signatures untouched → M4-B fixes did not break earlier freezes. TASKS.json `meta.schema_version=1.1`; T-218 `deferred` (no DOM-fail data; revisit after C + K-002). K-001 closed (exit criterion met: 20/20 isolated, both flag sets — T-216 S6); K-002 opened (:9222 contention never re-measured after 0.5.0). | **PASS** |
