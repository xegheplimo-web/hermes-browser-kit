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
- `kit/bhkit/__init__.py` — public re-exports; `__version__ = "0.5.0"` (0.1.0 core → 0.2.0 click
  hardening + D-007 → 0.3.0 M1 ops → 0.4.0 M2 observe/intercept/session → 0.5.0 M3 click
  clean-point scan + task persistence).
- `kit/bhkit/runtime.py` — internals: lazy harness access + trace/recorder bridge.
- `kit/bhkit/core.py` — public API (below).
- `kit/bhkit/selftest.py` — `run_selftest() -> {"cases": {name: "PASS"|"FAIL:<why>"}, "ok": bool}`,
  runnable inside the harness (`__main__` prints summary, exits 1 when not ok). Self-contained:
  uses `data:` / `about:blank` pages only.
- `kit/bhkit/ops.py` — M1 (T-207): upload/download/wait_for_tab/frame_eval/shadow_query/
  shadow_click/canvas_click/net_events/net_wait helpers. Signatures FROZEN in §2.5.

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

### 2.5 M1 ops API (FROZEN signatures — added 2026-10-12, D-009)

    upload(target, path, verify=None, timeout=8.0) -> dict
        CDP DOM.setFileInputFiles via RemoteObject (text targets OK); a non-input target
        resolves to the first file input inside it or inside its <label>; hidden inputs OK.
        verify=None → files[0].name == basename(path).
        returns {"ok", "files": [names], "url", "via": "objectId"}
    download(target, save_dir=None, timeout=25.0, verify=None) -> dict
        Browser.setDownloadBehavior(allow + path + events, browser-wide) BEFORE the click;
        waits for a NEW size-stable file (.crdownload ignored); rejects empty / HTML-page
        downloads by default. returns {"ok", "path", "name", "size", "events", "url"}
    wait_for_tab(url_substr=None, exclude=None, timeout=10.0, activate=False) -> dict
        polls RAW Target.getTargets (list_tabs hides about:blank placeholders — a fresh
        popup must be visible from its first moment); exclude = snapshot list_tabs()
        BEFORE the trigger; current tab auto-excluded; url_substr matches once navigated.
        returns {"targetId", "url", "title"}
    frame_eval(frame, expr, timeout=5.0) -> value
        frame "#css" → parent contentDocument; expr runs with `document` BOUND to the
        frame's document (frame-relative expressions); errors / not-ready frame retried.
        "url-substr" → OOPIF target else Page.getFrameTree + isolated world.
    shadow_query(host_css, inner_css) -> {"found", "via": "open"|"cdp"|None, "text"?, "nodeId"?}
    shadow_click(host_css, inner_css, verify=None, timeout=8.0) -> {"ok", "via", "url"}
        open root → JS activation; CLOSED root → CDP getDocument(pierce=True) + box-model
        real mouse click (D-009).
    canvas_click(css, x=None, y=None, verify=None, timeout=8.0) -> {"ok", "box", "point", "url"}
        (x, y) = offsets from the canvas top-left, clamped inside; default = center.
    net_events(url_substr=None, limit=200) -> list[dict]
        drains the daemon event buffer → {"kind": request|response|finished|failed,
        "requestId", "url"?, "status"?, "mimeType"?, ...}; ACTIVE session only; consumes.
    net_wait(url_substr, timeout=10.0) -> {"url", "status", "mimeType", "requestId"}
        waits for the RESPONSE of a request whose URL contains url_substr.

### 2.6 M2 observability API (FROZEN signatures — added 2026-10-12, D-011)

Module `kit/bhkit/observe.py` (owner T-209). No active task → helpers are no-ops (nested calls
never raise into caller code). Offline-friendly: nothing here requires the harness except where
noted; the inspector runs entirely offline.

    task_start(name, dir=None, meta=None) -> dict
        Create/activate the task log under `$BH_AGENT_WORKSPACE/tasks/<yyyymmdd-hhmmss>-<slug>/`
        (override dir=), seed `manifest.json` {schema:1, task_id, name, started, meta (redacted)}.
        Returns {"task_id","dir","manifest"}. Active task is in-process only.
    task_note(text) -> bool                 # append a redacted note; False when no task
    task_artifact(path, kind=None, note=None) -> dict
        Register an existing file: {"name","path","kind","size","sha256","note"}; {} when no task;
        BhkitError only when a task IS active and `path` does not exist.
    task_end(status="ok", meta=None) -> dict
        Finalize manifest: {ended, duration_s, status, counts:{actions_total, by_action, failures},
        artifacts, notes}. counts derive from the trace-file segment ts∈[started,ended] when
        tracing is on, else zeros. Clears the active task; returns the manifest dict.
    redact_text(text) -> str
        Deterministic masking of secret-looking substrings — rules (module docstring is canonical):
        (a) value following api-key/secret/token/password-style words → first 4 + "…" + last 4;
        (b) standalone `[A-Za-z0-9_\-]{40,}` tokens containing upper+lower+digit;
        (c) `sk-` + `[A-Za-z0-9]{20,}` provider keys.
        Short/edge matches → `<redacted:N>`. Applied automatically to task_start/task_end meta
        and task_note text (recursive over string values).

Selftest convention (M2 modules): a module may expose `selftest_cases() -> {name: callable}`;
names globally unique (prefixes o_/x_/s_); callables run inside the harness and raise on
failure; selftest.py appends them after c21 (hook added 2026-10-12 night, D-011).

### 2.7 M2 network interception API (FROZEN signatures — added 2026-10-12, D-011)

Module `kit/bhkit/intercept.py` (owner T-210). Pure CDP Fetch domain; interception is BOUNDED:
only requests matching the enabled pattern pause — everything else continues untouched.

    net_intercept_enable(url_substr=None, patterns=None, max_paused=25) -> dict
        Fetch.enable (Request stage). url_substr → one `*<substr>*` pattern; patterns → raw CDP
        pattern dicts (advanced, overrides url_substr). max_paused: on overflow the OLDEST paused
        requests are auto-continued (checked on every intercept call in this module).
        Returns {"enabled": True, "patterns": [...]}.
    net_intercept_disable() -> dict          # net_release_all() FIRST, then Fetch.disable()
    net_paused(limit=50) -> list[dict]       # {"requestId","url","method","resourceType","stage"}
    net_continue(request_id=None, url_substr=None) -> dict
        request_id → that one; url_substr → all paused matching; neither → all paused.
        {"continued": n}
    net_fulfill(request_id, status=200, body="", headers=None, content_type=None) -> dict
        body str|bytes; content_type default "text/plain; charset=utf-8"; custom headers merge.
    net_fail(request_id, reason="Failed") -> dict    # CDP errorReason: Failed|Aborted|TimedOut|...
    net_release_all() -> dict                # continue every paused request — {"released": n}

Bound ⚠: any paused request the caller forgets is released by net_intercept_disable /
net_release_all; docs/INTERCEPTION.md instructs try/finally disable in user snippets.

### 2.8 M2 session pin API (FROZEN signatures — added 2026-10-12, D-011)

Module `kit/bhkit/session.py` (owner T-211). Tab-drift guard for shared/multi-session Chrome:
the pinned tab persists across calls/snippets in `$BH_AGENT_WORKSPACE/bhkit-pin.json`.

    pin_tab(target_id=None, url_substr=None, activate=False) -> dict
        target_id → that tab; url_substr → first list_tabs() match; neither → harness current tab.
        Persists {"targetId","url","title","ts"}; returns it + {"pinned": True}.
        TargetNotFound when nothing matches.
    pinned() -> dict | None                  # persisted pin record, or None
    ensure_pinned(activate=False) -> dict
        no pin → {"ok": False, "reason": "no-pin"}; target gone → {"ok": False, "reason": "gone"};
        current tab ≠ pinned → switch_tab (+activate) → {"ok": True, "drifted": True};
        else {"ok": True, "drifted": False}. Never raises on drift — reports it.
    unpin() -> dict                          # {"ok": True, "removed": bool}

### 2.9 M3 click hardening — clean-point scan (FROZEN — added 2026-10-13, D-012; amends §2.3)

Amendment to the §2.3 `click` flow. Signatures unchanged; the result dict gains additive keys.

- Covered center (box has area, hitOk=False): BEFORE the synthetic-JS fallback, scan for a clean
  click point inside the target box ∩ viewport — bounded candidate set (≤16 points; exact
  candidate list/order is an implementation detail), first candidate whose
  `document.elementFromPoint` lands in the target subtree wins → real mouse press/release there.
  No clean point → existing JS fallback (unchanged, `via="js"`).
- Uncovered center → unchanged (real mouse at center). `{x,y}` targets → unchanged.
- Result additions: `"point": {"x","y"}` = the actually clicked point on mouse-backed paths
  (plain center, scan, `{x,y}` targets); absent on JS-fallback paths. `"scan":
  {"used": bool, "candidates": n}` present ONLY when the covered-center branch ran
  (`used=False` = no clean point found, JS fallback followed). `"covered"`: True = the center
  was NOT reachable (regardless of the mechanism used); `"via"` reports the mechanism.
- Retry/verify/reactivate/settle semantics and the trace contract (§2.4 — still exactly one
  line per click) are UNCHANGED (D-007 re-activation included).

### 2.10 M3 task persistence across calls (FROZEN — added 2026-10-13, D-012; amends §2.6)

Amends §2.6 — the "Active task is in-process only" clause is SUPERSEDED. Signatures unchanged.

- Pointer file `<workspace>/bhkit-task.json` (same pattern as §2.8 pin):
  `{"schema":1,"task_id","dir","name","started","ts"}` — written by `task_start`, removed by
  `task_end`.
- Lazy resume: `task_note` / `task_artifact` / `task_end`, when no in-process active task
  (fresh interpreter — the browser_exec agent loop), resume from the pointer: read pointer →
  load `<dir>/manifest.json` → proceed. Missing/unreadable pointer, missing dir/manifest →
  behave EXACTLY as "no active task" (`False` / `{}` / `{}`); resume never raises.
- Incremental persistence: `task_note` / `task_artifact` write the updated `manifest.json`
  immediately (notes/artifacts arrays present on disk before `task_end`).
- `task_start` supersedes: a previous task — in-process active OR on-disk pointer — is finalized
  first with `status="superseded"` (+ended/duration_s/counts, notes/artifacts kept); then the
  new task starts. The manifest stays valid JSON at all times; supersede never raises.
- `task_end`: resume if needed → finalize as §2.6 (ended, duration_s, status, counts, artifacts,
  notes, meta_end) → write → remove pointer (missing pointer OK) → return the manifest. No task
  anywhere → `{}`.
- Concurrency: single-writer assumption (no locking) — unchanged in spirit from §2.6.
- Selftest: `o4_*` proves cross-process persistence (two fresh subprocesses, isolated
  BH_AGENT_WORKSPACE: start+note → note+end, disk read-back, pointer removed); `o5_*` proves
  supersede (in-process and stale-pointer variants). verify_observe gains a cross-process case.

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
  - `#shadow-closed-host` — closed shadow root with inner button; the inner button logs
    `EV|sc-btn|ok` to the page `#log` (same JS realm). bhkit pierces it via the CDP DOM domain
    (`shadow_click` via="cdp", D-009) — the old "cannot pierce" note is superseded.
  - `#canvas-btn` — `<canvas width=200 height=80>` painting a button labelled `Canvas OK`;
    click inside → `EV|canvas-btn|ok`.
  - `#upload-visible` — file input; `#upload-hidden` — file input with CSS `display:none`;
    on change → `EV|upload|visible:<name>` / `EV|upload|hidden:<name>` (one line per input
    that received a file).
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
- M2 additions (T-210, added 2026-10-12 night): `#btn-api-gated` — button labelled `API gated`;
  click → `fetch('/api/gated')`; success → text `GATED|<state>` into `#gated-result` +
  `EV|api-gated|<state>|ok`; any failure (rejected fetch, non-2xx, bad JSON) → text `GATED|error` +
  `EV|api-gated|error`. `GET /api/gated` → JSON `{"state":"LIVE","ts":<epoch_ms>}` (immediate).
  Existing frozen IDs/behaviour unchanged.
- M3 additions (T-213, added 2026-10-13, D-012): `#btn-part-cover` — button labelled `Part
  covered`; a SIBLING overlay div `#part-cover-overlay` (NOT a descendant of the button)
  positioned over ONLY the button's central region (~60% width × ~50% height, z-index above it,
  low-opacity background, default pointer events — it MUST intercept `elementFromPoint` at the
  center; no `pointer-events:none`). Center hit-test reaches the overlay; edge/corner points
  reach the button. A real click on a clean point → `EV|part-cover|ok`. (E2E b27 asserts the
  event AND that bhkit `click` returned `via="mouse"` with `scan.used=true`.)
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

## 5. M4-A benchmark contract (FROZEN — added 2026-10-17, D-013)

Baseline measurement for M4. The baseline loop is **deterministic**: each task carries a declarative
`actor` (no LLM in the loop), so baseline-vs-candidate differences come from the library, not from
model variance. LLM-driven autonomy measurement is out of M4-A scope.

### 5.1 Fixture server API (`tests/site/server.py`, owner T-215) — schema 1, additive

JSON everywhere. State is in-memory and deterministic: no wall-clock or RNG in canonical state;
`POST /__reset` is the only reset path.

- `POST /__reset` body `{"seed": 1}` (optional) → `{"ok": true, "seed": 1, "state_hash": "<sha256>"}`.
  Clears records/uploads/downloads/counters/flags and re-seeds defaults.
- `GET /__state` → `{"seed", "records": [...], "uploads": [...], "downloads": [...],
  "counters": {...}, "flags": {...}, "state_hash"}` (canonical: sorted keys, no timestamps).
- `GET /__health` → `{"ok": true, "port": <int>}`.
- Records: `GET /api/records?q=&sort=&limit=` → `{"items": [...], "total": n}` ·
  `POST /api/records` (JSON `title`, `amount`, `status`) → 201 `{"id", "record"}` / 422
  `{"errors": [...]}` · `PATCH /api/records/<id>` → `{"id", "record"}` / 404 ·
  `DELETE /api/records/<id>` → `{"deleted": true, "id"}`.
- Upload: `POST /api/upload` multipart field `file` → 201 `{"id", "name", "bytes", "sha256"}`,
  recorded in `state.uploads`.
- Download: `GET /api/report.csv` → deterministic CSV from seed rows +
  `Content-Disposition: attachment; filename="report-<seed>.csv"`; increments `counters.download`.
- Adversarial, deterministic per seed: `/api/slow?ms=N` · `/api/flaky?fail_times=N` (fails the first
  N calls, counted) · `/api/gated` (401 until `POST /api/unlock` `{"token":"letmein"}`) ·
  `/api/redirect?to=<path>` (302) · `/?fixture=stale-list` (list re-renders after 800 ms replacing
  the node) · existing `#btn-part-cover` overlay and the upload/download pages stay unchanged.
- Ports: contract ports are 8811 (site) / 8812 (partner). A worktree lane that needs a live site runs
  `SITE_PORT=8813 PARTNER_PORT=8814`; **no lane drives the shared debug Chrome (:9222)**.

### 5.2 Benchmark harness (`benchmark/`, owner T-220) — schema 1

- `tasks.json`: `{schema, suite: "hermes-browser-bench-v1", base_url, partner_url,
  groups: [dom_form, dynamic, frame_shadow, browser_ops, visual, concurrency],
  tasks: [{id, group, title, start, goal, actor: [...], oracle: {...}, timeout_ms,
  adversarial: [...]}]}` — **24 tasks, 4 per group**.
- `actor` steps (v1): `goto{url}` · `click{target, expect?}` · `type{target, text}` ·
  `select{target, value}` · `upload{target, path}` · `download{target, save}` ·
  `visual_click{instruction, expect}` · `wait{ms}` · `wait_visible{target, timeout_ms}`.
  `target` = `{"css": "..."}` | `{"text": "..."}`. Actor runs through the driver adapter.
- `inject` steps (v1, concurrency group only): `{"op": "tab_steal", "at_step": N}` — the runner opens
  and activates a second tab at that step (simulating another agent stealing the active tab), then
  restores the task tab. Multi-agent write stress is **not** part of M4-A (it is gate G4-1, M4-B).
- Oracles (v1): `state_records_contains` (subset match + count) · `state_records_count` ·
  `state_field_equals` · `url_matches` (regex) · `file_downloaded` (glob + min bytes + optional CSV
  row assert) · `upload_recorded` (name + sha256) · `page_text_contains` · `element_visible`.
  Oracles read server state / filesystem — **never** the actor's self-report.
- `runner.py`: per (task, config, run): `POST /__reset` → new driver session → execute actor
  (per-step trace) → evaluate oracle → append row to `benchmark/results/<stamp>/runs.jsonl`.
  Row fields: `task_id, group, config, run, success, silent_failure, error_class, duration_s,
  action_count, retries, trace_path`.
- Drivers: `bhkit` only (`bhkit-0.5.0` today, `0.6.0` in M4-E). Adapter surface: `open(config) /
  close() / step(step) / observe(target)`.
- `report.py`: `summary.json` + `report.md` — success per task and group, p50/p95, retries,
  silent failures, paired baseline-vs-candidate delta with bootstrap CI (≥1000 resamples); metrics
  that are uninstrumented stay `null`, never 0.
- `benchmark/fixtures/` generated deterministically + `SHA256SUMS`.
- Run plan: 24 × 3 runs × 3 configs = **216 runs** (`bhkit-0.5.0`, `0.6.0-flag-off`,
  `0.6.0-flag-on`); config `0.6.0` runs only in M4-E.

### 5.3 Fixture pages + stable element IDs (owner T-215)

Same server/origin; existing site behaviour (M0–M3 checks) must stay intact. These IDs are the
contract T-220's `tasks.json` binds to — do not rename.

| Path | Stable elements | Behaviour |
|---|---|---|
| `/forms` | `#f-title`, `#f-amount`, `#f-status`, `#f-save`, `#records`; rows `[data-record-id]` with `.rec-title`, `.rec-amount`, `.rec-status`, `button.rec-delete`, `button.rec-edit` | save → `POST /api/records`; edit → PATCH; delete → DELETE; list renders server state |
| `/forms?fixture=stale-list` | same | 800 ms after load the list re-renders with NEW nodes (stale locator) |
| `/forms?fixture=overlay` | same + `#save-overlay` | overlay covers only `#f-save`'s centre; a clean edge point is clickable |
| `/dynamic` | `#load-panel`, `#delayed-panel`, `#delayed-btn`, `#flaky-btn`, `#redirect-btn` | `/api/slow` (1.2 s panel), `/api/flaky?fail_times=2`, `/api/redirect` |
| `/frames` | `#f-same` (same-origin `/inner`), `#f-cross` (partner origin `/partner-inner`), `#shadow-open` (open shadow root, inner `#shadow-btn`), `#shadow-closed` (closed shadow root, inner `#shadow-btn`), `#frame-log` | each inner button appends a record or writes `EV|frame|ok` to `#frame-log` |
| `/ops` | `#up-file`, `#up-submit`, `#dl-report`, `#open-popup`, `#ask-confirm`, `#ops-log` | upload → `/api/upload`; download → `/api/report.csv`; popup → `/popup.html`; confirm dialog |
| `/visual` | `canvas#cv` with `data-cx` / `data-cy` (drawn button centre), `#vstate` (state signalled only by colour/border), `#visual-log` | canvas hit inside the button rect writes `EV|canvas|ok`; `#vstate` toggles |
| `/concurrency` | `#conc-field`, `#conc-save`, `#conc-log` | save appends a record; page reacts to `visibilitychange` |

### 5.4 Lane ownership (M4-A)

| Lane | Writes | Runs | Must not |
|---|---|---|---|
| T-215 (Cline) | `tests/site/**` | dev site on 8813/8814 | touch `benchmark/`, `kit/`, Chrome |
| T-220 (OpenCode) | `benchmark/**` | stub driver + fake HTTP fixture only | touch `tests/site/`, `kit/`, Chrome, real ports |
| Hermes | integration, baseline run | 8811/8812 + shared debug Chrome | — |

## 6. M4-B concurrency safety contract (FROZEN — added 2026-11-09, D-016)

Amends the M4 plan (D-013) with round-1 counter-analysis corrections: a lease is mutual
exclusion among COOPERATING agents (those going through bhkit) only — it cannot stop the page
itself (reload/redirect/pushState), the user, or non-bhkit clients. Correctness of a write
therefore also rests on DOCUMENT-IDENTITY binding and post-dispatch re-checks. T-216 implements
EXACTLY these surfaces. `js()`/`cdp()` stay raw (diagnostics path); a raw write while guarded is
an external change ⇒ re-observe, never assume control.

### 6.1 lease.py — exclusive per-tab leases (stdlib sqlite3, no service)

Store: `<HERMES_HOME>/state/bhkit-lease.sqlite` (override env `BH_LEASE_DB` for tests). GLOBAL by
design — agents run in different workspaces, but the arbitration point is the shared Chrome.

    lease_acquire(target_id, run_id=None, ttl=15.0, wait=0.0) -> dict
        ok: {ok: True, epoch, owner_run_id, expires_at}. Held by a live owner and wait exhausted:
        {ok: False, outcome: "LEASE_CONFLICT", owner_run_id, expires_at}. run_id defaults to the
        process run id: env BH_RUN_ID else f"{hostname}:{pid}:{uuid4().hex[:8]}" (stable per process).
    lease_renew(epoch, ttl=15.0) -> dict     # {ok, expires_at}; {ok: False, outcome: "LEASE_LOST"} if expired/replaced
    lease_release(epoch) -> dict             # idempotent; {ok: bool, released: bool}
    lease_status(target_id=None) -> dict     # diagnostic listing
    lease_gc() -> dict                       # drop expired leases + orphans of dead same-host pid; {dropped: n}
    lease_hold(target_id, ttl=15.0, wait=0.0)  # context manager: acquire → yield epoch → release in finally

- Key = `(browser_instance, target_id)`, where `target_id` = the browser TAB target (defaults to the
  harness current tab; snippets on other tabs pass it explicitly). `browser_instance` = the UUID from
  `GET http://<cdp>/json/version` `webSocketDebuggerUrl` (stable per Chrome process; a new Chrome
  process = new instance ⇒ old leases are GC'd, never honored).
- `epoch` = monotonically increasing INTEGER per (instance, target); it is a COOPERATIVE fencing
  token (Chrome itself checks nothing): every guarded action re-verifies it before AND after
  dispatch (§6.2). Expired lease ≠ exclusive.
- Expiry is TTL-based; there is no heartbeat daemon. `lease_hold` spans a multi-action critical
  section in ONE process run; per-action auto-leases are the default.

### 6.2 action_guard.py — guarded dispatch with typed outcomes

Module `kit/bhkit/action_guard.py`, active when env `BH_GUARD=1` (default OFF; 0.6.0 flag-on/off
configs). When ON, every MUTATING helper (`click`, `click_text`, `type_into`, `upload`,
`shadow_click`, `canvas_click`) routes through ONE choke point:

    _dispatch_input(kind, fn, *, target_id, revision) -> result

so M4-C's `safe_*` EXECUTE step reuses the SAME seam (no stacked wrappers). Per-action flow:
1. resolve → target_id + capture `revision` = `{loader_id, url, nav_count}` for the target frame:
   loader_id from `Page.getFrameTree`; nav_count = count of `Page.navigatedWithinDocument` events
   for that frame drained since enable (SPA navigations). Best-effort fallback when CDP events are
   unavailable: `{url, history.length}`. Exact source is implementation detail; semantics are frozen.
2. acquire lease (auto, ttl 15 s, wait 0) → epoch. Conflict → `LeaseConflict`.
3. re-check revision == captured (pre-dispatch). Mismatch → `StaleObservation` (nothing dispatched).
   When `BH_GUARD_TEST_PAUSE_DIR` is set, the §6.4 pause runs after step 2 and this check runs
   only AFTER the pause releases — a thief acting during the pause is therefore caught by the
   SAME check production uses (deterministic, not sampled).
4. dispatch the input.
5. post-dispatch re-check: `lease_renew(epoch)` still ok AND revision unchanged → else
   `AmbiguousOutcome` (input landed but coherence is no longer provable; caller must re-observe).
6. release lease. Result gains additive `"lease": {"epoch": n, "run_id": ...}`.

Typed errors — subclasses of `BhkitError`, each with `.outcome` string (names FROZEN):

    LeaseConflict     → "LEASE_CONFLICT"     # could not acquire within `wait`
    TargetDrift       → "TARGET_DRIFT"       # target_id gone/replaced (Target.getTargets truth)
    StaleObservation  → "STALE_OBSERVATION"  # revision moved between observe and dispatch
    FocusLost         → "FOCUS_LOST"         # focus mutex unavailable within focus_timeout
    AmbiguousOutcome  → "AMBIGUOUS_OUTCOME"  # post-dispatch check failed

Trace (§2.4 unchanged): guard failures still write exactly ONE line per action (ok=false,
error=<outcome>). POSTCONDITION_FAILED / retry policy are M4-C, not here.

### 6.3 Focus mutex (real-input only)

`<HERMES_HOME>/state/bhkit-focus.lock` via stdlib `msvcrt.locking`, held for the duration of ONE
focus-dependent action (coordinate/real-mouse click, activate) and NEVER across waits/LLM steps.
Unavailable within `focus_timeout` (default 5 s) → `FocusLost` instead of a blind click. Scope is
documented: it serializes real-input across this OS user's processes (coarse by design; measure
p50/p95 of focused actions under 3 agents, don't assume).

### 6.4 Test-only TOCTOU pause hook (deterministic races)

Env `BH_GUARD_TEST_PAUSE_DIR=<dir>`: between step 3 and step 4 of §6.2 the guard touches
`<dir>/paused-<n>` (n monotonic) and waits (bounded 10 s) for `<dir>/go-<n>` before dispatching.
Inert when unset. This makes the check-then-act window DETERMINISTIC for the stress harness — a
thief acts exactly during the pause, proving the guard's bounds instead of sampling them.

### 6.5 Fixture server write log (schema 1, additive — amends §5.1)

Server-side oracle for wrong-target counting (counting from the client is self-assessment):
- Every mutating request (`POST/PATCH/DELETE /api/records`, `POST /api/upload`) appends one row:
  `{"seq": n, "agent": <X-Agent-Id header | "?">, "method", "path", "target": <record/upload id|null>, "status": <http code>}`.
  Deterministic: seq only, no timestamps.
- `GET /__writes` → `{"writes": [...], "count": n}` · `POST /__writes/clear` → `{"ok": true}` ·
  `POST /__reset` clears the log too.
- Fixture pages `/concurrency` and `/forms` propagate `?agent=<name>` as the `X-Agent-Id` header
  on their API fetches, so multi-process stress can attribute writes to an agent.

### 6.6 Concurrency stress harness (`tests/stress_concurrency.py`, owner T-216)

Gate G4-1 as a runnable test. Default: 3 sim agents × 100 writes on the SAME fixture tab +
injected disturbances. Assertions counted from the SERVER write log (§6.5):
- 0 wrong-target writes (each write attributed to the agent that owned the lease at that moment);
- every conflict is a typed outcome (no silent drop, no blind retry);
- crash/restart recovery: kill an agent mid-hold → TTL/`lease_gc` → successor acquires; 100%;
- tab theft mid-action → typed outcome, never a wrong-target write.
Deterministic races via §6.4 + benchmark `inject{tab_steal}`. The harness launches its OWN
isolated Chrome (`--headless=new --remote-debugging-port=<free> --user-data-dir=<tmp>`); it NEVER
uses the production :9222 and never the contract ports (§5.1's lane shorthand `SITE_PORT=8813
PARTNER_PORT=8814` == the real mechanism `tests/site/server.py --port 8813 --partner-port 8814`).
Exit 0 = all assertions hold + printed table. Includes a 20-consecutive-run
stability pass for the K-001 scenario (serialised profile); if K-001 disappears under
`--disable-background-timer-throttling --disable-renderer-backgrounding`, record THAT as its fix
(lease is not K-001's cure) and propose a KNOWN_ISSUES update to Hermes.

### 6.7 Lane ownership (M4-B)

| Lane | Writes | Runs | Must not |
|---|---|---|---|
| T-216 (Devin) | `kit/bhkit/lease.py`, `kit/bhkit/action_guard.py`, `kit/bhkit/core.py` + `kit/bhkit/ops.py` (guard wiring ONLY — early-delegation into `_dispatch_input` when `BH_GUARD=1`, no behavior change when OFF), `kit/bhkit/selftest.py`, `kit/bhkit/__init__.py`, `tests/**`, `docs/KIT.md` (lease/guard note), `agent_logs/T-216_result.json` | isolated Chrome (own port/profile) + site on 8813/8814 + harness venv | touch `benchmark/`, drive :9222, commit/push, write outside the worktree |

Selftest extensions (globally-unique prefixes): `l_*` (lease; offline-testable with a temp
`BH_LEASE_DB`), `g_*` (guard; live, uses data:/about:blank pages only).

## Freeze record

- 2026-10-11 — §1, §2 (exceptions/API/trace), §3, §4 frozen by Hermes (Round 0, M0) BEFORE worktree
  creation; T-201/T-202/T-203 implement EXACTLY these surfaces.
- 2026-10-12 — §2.5 added (M1 ops signatures frozen) + §2 version note + §3 closed-shadow/upload
  log notes updated by Hermes after live T-207 verification (selftest 21/21, E2E 21/21).
- 2026-10-12 (night) — §2.6 (observe), §2.7 (interception), §2.8 (session pin) + §3 M2 additions
  + selftest_cases convention note frozen by Hermes BEFORE M2 worktrees (D-011); T-209/T-210/T-211
  implement EXACTLY these surfaces.
- 2026-10-13 — §2.9 (click clean-point scan), §2.10 (task persistence) + §3 M3 addition
  (`#btn-part-cover`) frozen by Hermes BEFORE M3 worktrees (D-012); T-212/T-213 implement
  EXACTLY these surfaces. T-213 owns `selftest.py` (c22) this wave.
- 2026-10-17 — §5 (M4-A benchmark contract: fixture API §5.1, harness schema §5.2, lane ownership
  §5.3) frozen by Hermes BEFORE M4-A worktrees (D-013); T-215 implements §5.1 only, T-220
  implements §5.2 only. No lane touches `kit/` or drives Chrome :9222 this wave.
- 2026-11-09 — §6 (M4-B concurrency safety: lease §6.1, guard §6.2, focus mutex §6.3, TOCTOU
  pause hook §6.4, write log §6.5, stress harness §6.6, lane ownership §6.7) frozen by Hermes
  BEFORE the T-216 worktree (D-016), incorporating the claude.ai round-1 corrections (document
  identity, post-dispatch re-check, server-side oracle counting, deterministic races). T-216
  implements EXACTLY these surfaces.
