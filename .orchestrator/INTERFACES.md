# INTERFACES — hermes-browser-kit

Contracts between layers. Once a section is marked FROZEN, names/signatures change only via a
DECISIONS entry. Agents must not silently change frozen surfaces.

## 1. Harness run convention (FROZEN — infra, orchestrator-owned)

- `scripts/bhkit-run.sh <code-file> [daemon-name]` executes `<code-file>` inside
  `python -m browser_harness.run` (browser-harness 0.1.13, Hermes' pinned venv) against the shared
  debug Chrome at `http://127.0.0.1:9222`.
- Env it exports: `BU_NAME=<daemon-name|bhkit>` (named daemons own a dedicated tab — the user's
  session daemon "default" is never touched), `BU_CDP_URL=http://127.0.0.1:9222`,
  `BH_AGENT_WORKSPACE=<repo>/.bh-workspace` (override `BH_WORKSPACE=<dir>`),
  `BH_KIT_ROOT=<repo>/kit` (where the `bhkit` package lives; override `BH_KIT_ROOT`), daemon override
  `BH_DAEMON=<name>`, python override `BH_PYTHON=<path>`.
- Exit code: 0 = snippet ran to completion, non-zero = failure. stdout carries the snippet's prints.
- Verified live 2026-10-11: `PAGE_URL=about:blank`, `JS42=42`, `RUN_EXIT=0`.
- Test daemons used by this project: `bhkit-core` (T-201 selftest), `bhkit-site` (T-202 site checks),
  `bhkit` (generic / regression / ops).
- Inside the snippet, browser-harness helpers are pre-imported: `js`, `cdp`, `page_info`, `goto_url`,
  `new_tab`, `click_at_xy`, `fill_input`, `type_text`, `press_key`, `dispatch_key`, `scroll`,
  `upload_file`, `wait_for_load`, `wait_for_element`, `wait_for_network_idle`, `wait`,
  `capture_screenshot`, `ensure_real_tab`, `list_tabs`, `current_tab`, `switch_tab`, `close_tab`,
  `drain_events`, `iframe_target`, `start_recording`, `stop_recording`, `recording_dir`.

## 2. bhkit package (owner T-201 in M0; path `kit/bhkit/` → deploy `%LOCALAPPDATA%\hermes\lib\bhkit\`)

Files:
- `kit/bhkit/__init__.py` — public re-exports; `__version__ = "0.1.0"`.
- `kit/bhkit/runtime.py` — internals: lazy harness access + trace/recorder bridge.
- `kit/bhkit/core.py` — public API (below).
- `kit/bhkit/selftest.py` — `run_selftest() -> {"cases": {name: "PASS"|"FAIL:<why>"}, "ok": bool}`,
  runnable inside the harness (`__main__` prints summary, exits 1 when not ok). Self-contained:
  uses `data:` / `about:blank` pages only.
- `kit/bhkit/ops.py` — M1 only (T-204): upload/download/network/popup/frame/shadow/canvas helpers.

### 2.1 Import & environment contract (critical)

- bhkit is imported ONLY via the workspace bootstrap `agent_helpers.py` (§4), which executes while
  `browser_harness.helpers` is still partially initialized. Therefore:
  - ALL harness access is lazy — resolved at call time through `runtime.h()` (returns the
    `browser_harness.helpers` module object, cached after first call). No harness attribute may be
    read at module-import time.
  - `import bhkit` must never raise even outside a harness context (module import = stdlib only).
- No playwright, no new pip packages, pure CDP via harness primitives + `cdp()`.

### 2.2 Exceptions (FROZEN)

    class BhkitError(Exception)      # base
    class WaitTimeout(BhkitError)    # condition not met in time; message includes url + last value
    class TargetNotFound(BhkitError) # target could not be resolved
    class VerifyFailed(BhkitError)   # post-action verification failed after all attempts

### 2.3 Public API (FROZEN signatures)

    wait_until(condition, timeout=10.0, interval=0.25, message=None) -> value
        condition: JS expression string (truthy → done; JS value returned) or callable() -> bool.
    wait_gone(js_expr, timeout=10.0, interval=0.25) -> None      # js_expr truthy = still present
    wait_stable(js_expr=None, quiet=0.6, timeout=15.0) -> None
        default js_expr: document.body ? (document.body.childElementCount + ':' + document.body.innerText.length) : '0'
    find(text=None, css=None, exact=False, limit=5) -> list[dict]
        dicts: {tag, text, x, y, w, h, visible, disabled, hint}   (viewport CSS px; number|None)
    click(target, verify=None, timeout=8.0, attempts=2, settle=0.12) -> dict
    click_text(text, verify=None, **kw) -> dict                    # click({"text": text}, ...)
        target forms: "<css>" | {"text": str, "tag": optional} | {"css": str, "index": int=0} | {"x": n, "y": n}
        flow: resolve → scrollIntoView → real mouse click at box center (Input.dispatchMouseEvent
        move→press→release) → settle → verify. On resolve/verify failure: fresh re-resolve, retry.
        verify: None = click dispatched cleanly; JS string / callable = waited via wait_until.
        returns {"ok": True, "attempts": n, "box": {x,y,w,h}, "url": str, "via": "mouse"|"js"}
    type_into(target, text, verify=None, clear=True, submit=False, timeout=8.0) -> dict
        real-click focus → clear (select-all + insertText) → Input.insertText (multiline ok) →
        verify default: element value/innerText == text. submit=True: press Enter after verify.
    read_text(target) -> str
    get_state(target) -> dict    # {found, visible, disabled, value, text, box, url}

### 2.4 Trace contract (FROZEN)

- Every public action appends ONE JSON line to `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`:
      {"ts": <epoch float>, "action": "<name>", "target": "<repr>", "ok": bool, "attempts": int,
       "duration": <s>, "url": "<page url>", "verify": "<verify repr|null>", "error": "<str — on failure>"}
  Env `BH_TRACE=0` disables. Failures are traced too.
- Recorder bridge: when a browser-harness recording is active (`recording_dir()` not None),
  successful actions announce via `recorder.observe(name, args, kwargs)` with name ∈ harness ACTIONS
  (click→"click_at_xy", type→"fill_input", press→"press_key", waits→"wait").

## 3. Test site contract (`tests/site/`, owner T-202)

- Start: `<venv-python> tests/site/server.py` (stdlib-only). Ports: 8811 = main site, 8812 = cross-origin partner.
- Main page `http://127.0.0.1:8811/` (IDs FROZEN):
  - `#btn-rerender` — on click the whole `#panel` div is REPLACED (new DOM objects, same IDs),
    then `EV|btn-rerender|ok` appended to `#log`.
  - `#btn-delayed` — NOT in DOM at load; appears ~1.2 s later; click → `EV|btn-delayed|ok`.
  - `#btn-text` — displays exactly the text `Save changes`; click → `EV|btn-text|ok`.
  - `#iframe-same` — src `/frames/child.html` (same origin): child has `#child-input`, `#child-btn`,
    `#child-log`; button click → `EV|child-btn|ok` in child's log.
  - `#iframe-cross` — src `http://127.0.0.1:8812/partner.html`: child has `#partner-input`,
    `#partner-btn`, `#partner-log`; click → `EV|partner-btn|ok`.
  - `#shadow-open-host` — open shadow root containing `<input id="so-input">` + `<button id="so-btn">`;
    click → `EV|so-btn|ok` (page-level log).
  - `#shadow-closed-host` — closed shadow root with inner button (bhkit expected CANNOT pierce it).
  - `#canvas-btn` — `<canvas width=200 height=80>` painting a button labelled `Canvas OK`;
    click inside → `EV|canvas-btn|ok`.
  - `#upload-visible` — file input; `#upload-hidden` — file input with CSS `display:none`;
    on change → `EV|upload|visible:<name>,hidden:<name>` (whichever received).
  - `#link-blob-download` — `<a download="hello.txt">` (blob URL); `#link-server-download` —
    `<a href="/downloads/report.csv" download="report.csv">`.
  - `#btn-popup` — `window.open('/popup.html','popup1')`; popup has `#popup-btn` → `EV|popup-btn|ok`.
  - `#btn-alert` — `alert("confirm me")` → after handling `EV|btn-alert|ok`.
  - `#btn-toast` — after ~300 ms a `.toast-error` div appears with text `Something failed`;
    page logs `EV|btn-toast|ok` on click.
  - `#slow-region` — text `loading…` replaced by `SLOW OK` when `/api/slow` responds (~1.5 s).
  - `#sticky-overlay` — fixed overlay (~50 px tall, top, high z-index) over `#overlay-btn` near the
    top: naive click fails; scroll-then-click succeeds (`EV|overlay-btn|ok`).
  - `#log` — `<ul>` of all `EV|...` lines. `document.body.dataset.ready="1"` set immediately.
- Partner page (8812 `/partner.html`): `#partner-input`, `#partner-btn`, `#partner-log`.
- `/downloads/report.csv` — small text/csv, `Content-Disposition: attachment; filename="report.csv"`.
- `/upload` (POST) — echoes JSON {ok, name, size}. `/api/slow` — ~1.5 s then `SLOW OK`.
- Style: shared `/style.css` from both servers.

## 4. Bootstrap contract (owner T-203)

- `bootstrap/agent_helpers_template.py` (FROZEN content):

```python
"""bhkit bootstrap — generated by hermes-browser-kit. Regenerate via scripts/install-bhkit.ps1."""
import os, sys
try:
    _lib = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "hermes", "lib")
    if _lib not in sys.path:
        sys.path.insert(0, _lib)
    from bhkit import *  # noqa: F401,F403
    print("bhkit ready", getattr(__import__("bhkit"), "__version__", "?"))
except Exception as _e:  # never break a browser_exec call
    print("bhkit bootstrap skipped:", _e)
```

- `scripts/install-bhkit.ps1 [-SourceDir <dir>] [-TargetDir <dir>] [-WorkDir <workspace>]`: copies
  `kit/bhkit` (or `-SourceDir`) → TargetDir (default `%LOCALAPPDATA%\hermes\lib\bhkit`); writes the
  template to `<WorkDir>/agent_helpers.py` when `-WorkDir` is given; idempotent; prints every action.
  Test mode = `-TargetDir`/`-SourceDir` to temp dirs.
- `docs/KIT.md` — usage guide (install, bootstrap, run, API pointer to this file). Root `README.md` —
  purpose + quickstart.

## Freeze record

- 2026-10-11 — §1, §2 (exceptions/API/trace), §3, §4 frozen by Hermes (Round 0, M0) BEFORE worktree
  creation; T-201/T-202/T-203 implement EXACTLY these surfaces.
