# DECISIONS — hermes-browser-kit

One entry per binding decision. Newest at the bottom. Frozen interfaces/names change only via a new entry.

## D-001 (2026-10-11) — Control plane seeded

- Workspace created via `bootstrap-project.sh`; control plane seeded (state, tasks, rules,
  verification, decisions, interfaces).

## D-002 (2026-10-11) — M0 split & lanes

- T-201 bhkit core → Devin (hard); T-202 test site + verify_site → Cline (medium); T-203 bootstrap +
  installer + docs → OpenCode (light). M1: T-204 ops + integrated regression → Cline; T-205 live
  acceptance + skill update → Hermes.

## D-003 (2026-10-11) — pure-CDP, no Playwright inside bhkit

- bhkit builds ONLY on browser_harness primitives via lazy access (`runtime.h()`); no playwright, no
  new pip packages. Playwright sidecar (connect_over_cdp) is explicitly deferred (T-206, optional).

## D-004 (2026-10-11) — harness run convention

- `scripts/bhkit-run.sh` (INTERFACES §1) is the single sanctioned way agents run harness snippets:
  named daemons only; the user's "default" session daemon is never touched.

## D-005 (2026-10-11) — test site ports + trace path frozen

- Test site: 8811 main / 8812 cross-origin partner; trace file `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`
  (INTERFACES §2.4/§3) so M1 regression can assert on both.

## D-006 (2026-10-11) — installer gains optional -SourceDir

- `install-bhkit.ps1` takes additive `-SourceDir <dir>` (default `<repo>/kit`) so its acceptance test
  can run pre-merge against a stub source dir; default behavior unchanged.
