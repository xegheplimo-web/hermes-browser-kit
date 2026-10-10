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
| 2026-10-11 | T-202 | cline (longcat-2.5) runs 1-3 + Hermes salvage | live re-run verify_site (11 steps) · server port checks · frozen-ID sweep · layout-fix + activate_tab code check | `VERIFY_SITE OK (n=11)` RUN_EXIT=0 — steps 1-11 all OK (step10 note: 'click_at_xy blocked by the open dialog (expected)'); 8811/8812 → 200; 19 frozen IDs served + partner 3; style.css L61-70 top:150px; verify_site L146 activate_tab | **PASS (salvaged)** — merged `8b2769c`. History: provider death → 25' review-only wall → completion card → provider death after steps 1-9 green; orchestrator finished (result.json provenance noted). Finding: coordinate clicks need `activate_tab` on real sites (D-007 updated) |
| 2026-10-11 | T-203 | opencode (muse-spark-1.3) | PS syntax check · stub install (Source/Target/WorkDir) · idempotent re-run · template guard exec · byte-match generated vs template | `SYNTAX_OK`; `installed 1 file(s) to _vfy_lib\bhkit`; `wrote ..._vfy_ws\agent_helpers.py`; guard: `bhkit bootstrap skipped: No module named 'bhkit'` GUARD_EXIT=0; `MATCH`; scratch cleaned | **PASS** — merged `d3e0851` |

Rows are added below as tasks close (verdict only after Hermes re-runs).
