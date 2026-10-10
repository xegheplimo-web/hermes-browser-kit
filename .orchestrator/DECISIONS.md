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

## D-007 (2026-10-11) — mouse input on backgrounded tabs (T-201 + T-202 findings)

- `Input.dispatchMouseEvent` type=mouseMoved/mouseWheel NEVER ack on Chrome 154 + the daemon's
  backgrounded dedicated tab (~5s IPC timeout). mousePressed/mouseReleased (`button="left"`,
  `clickCount=1`) answer ~20ms — press→release only; harness `scroll()` (mouseWheel) likewise
  unusable → JS `scrollIntoView`/`scrollTo` everywhere (T-204 guidance).
- T-202 live A/B/C on the real site (http://127.0.0.1:8811): coordinate press→release on the
  hidden daemon tab is sent but the page does NOT receive the click; after
  `activate_tab(current_tab())` the identical click lands. `tests/verify_site.py` activates the tab
  once after goto. (T-201's data:-URL selftest passed clicks while hidden — divergence not
  isolated; **activate-before-click is the sanctioned practice for real-site runs**.)
  Note: activate_tab only switches the active tab inside the debug Chrome window — it does not
  steal OS focus.

## D-008 (2026-10-11) — native paths for BH_* env vars

- `scripts/bhkit-run.sh` normalizes the repo path via `pwd -W` (native `E:/...`). bhkit normalizes
  internally too, but browser_harness internals do NOT — always pass native paths (never `/e/...`)
  in BH_AGENT_WORKSPACE / BH_KIT_ROOT / BH_WORKSPACE or harness workspace resolution leaks to
  `E:\e\...` (observed; cleaned).
