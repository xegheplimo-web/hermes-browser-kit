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

Rows are added below as tasks close (verdict only after Hermes re-runs).
