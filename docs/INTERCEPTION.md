# INTERCEPTION — bounded network interception via CDP Fetch (bhkit.intercept)

`kit/bhkit/intercept.py` implements INTERFACES §2.7. It pauses **only** the
requests matching the enabled patterns (Chrome `Fetch` domain, `Request`
stage); every other request flows untouched. Paused requests surface through
the same daemon event buffer `net_events()` drains — no extra plumbing.

```python
import bhkit

bhkit.net_intercept_enable(url_substr="/api/gated")
try:
    bhkit.click("#btn-api-gated")          # the page's fetch() pauses
    for r in bhkit.net_paused():           # poll until it shows
        rid = r["requestId"]
    bhkit.net_continue(request_id=rid)     # let it hit the network
finally:
    bhkit.net_intercept_disable()          # ALWAYS: releases anything held
```

Inside a browser-harness snippet the helpers are pre-imported, so this also
works verbatim in `bhkit-run.sh` scripts (see `tests/verify_bhkit_site.py`
b22–b26).

## The 7 hooks (INTERFACES §2.7, frozen)

| Function | Returns | Notes |
|----------|---------|-------|
| `net_intercept_enable(url_substr=None, patterns=None, max_paused=25)` | `{"enabled": True, "patterns": [...]}` | `url_substr` → one `*<substr>*` pattern at `Request` stage. `patterns` = raw CDP pattern dicts (advanced; overrides `url_substr`, may use `Response` stage). |
| `net_intercept_disable()` | `{"enabled": False, "released": n}` | Continues ALL pending requests first, then `Fetch.disable`. Never raises. |
| `net_paused(limit=50)` | `[{"requestId","url","method","resourceType","stage"}, ...]` | Dedup'd pending only; oldest first; `[]` when nothing is held. |
| `net_continue(request_id=None, url_substr=None)` | `{"continued": n}` | One id / all matching substring / all paused. |
| `net_fulfill(request_id, status=200, body="", headers=None, content_type=None)` | `{"ok", "requestId", "status"}` | Answers locally, never hits the network. `content_type` default `text/plain; charset=utf-8`; custom headers merge. `BhkitError` on a stale id. |
| `net_fail(request_id, reason="Failed")` | `{"ok", "requestId", "reason"}` | CDP errorReason: `Failed`/`Aborted`/`TimedOut`/…. `BhkitError` on a stale id. |
| `net_release_all()` | `{"released": n}` | Continue every pending request. Never raises. |

## Bound semantics — a paused request can never hang a page forever

- **`max_paused`** (default 25): on every intercept-module call the pending set
  is refreshed; when it exceeds the cap the OLDEST paused requests are
  auto-continued back down to the cap. A runaway page can't accumulate holds.
- **Release-on-disable**: `net_intercept_disable()` runs `net_release_all()`
  before `Fetch.disable`, so a forgotten request is always freed. Wrap user
  snippets in `try/finally` as above — a failure mid-case must not leave the
  browser stalled.
- **Empty-state safety**: `net_paused()` → `[]`, `net_continue()` →
  `{"continued": 0}`, `net_release_all()` → `{"released": 0}` when nothing is
  held; `net_intercept_disable()` is safe even when never enabled.
- **Session pinning**: interception is bound to the CDP session that enabled
  it (daemon sessions persist across `bhkit-run.sh` runs). Re-enabling starts
  clean: stale holds left on the same session are released first.

## Interaction with net_events / net_wait

`net_paused()` drains the same daemon buffer `ops.net_events()` uses — a drain
**consumes** buffered events for every domain. If you call `net_paused()` and
then `net_events()` in the same snippet, `Fetch.requestPaused` rows are held
in the intercept registry (not re-emitted) and earlier `Network.*` rows may
already be consumed. Treat the buffer as shared and consuming: flush with
`net_events()` before relying on `net_wait()` matching, and keep interception
polling in its own phase (the site E2E does exactly that — `b19` finishes
network asserts before `b22`–`b26` start intercepting).

Do **not** return a `fetch()` promise to `js()`: `js()` awaits promises, so an
expression like `js("fetch('/x')")` blocks while the request is paused (5 s
IPC timeout). Fire-and-forget instead:

```python
js("(function(){fetch('/api/gated').catch(function(){}); return 'fired';})()")
```

## Site-case examples (tests/verify_bhkit_site.py)

- `b22` — continue: enable `/api/gated` → click `#btn-api-gated` → poll
  `net_paused()` → `net_continue(request_id)` → `#gated-result` =
  `GATED|LIVE`.
- `b23` — fulfill (mock): `net_fulfill(rid, body='{"state":"MOCKED","ts":1}',
  content_type="application/json")` → `GATED|MOCKED`.
- `b24` — fail: `net_fail(rid)` → fetch rejects → `GATED|error`.
- `b25` — unmatched flows: enable on `/api/never-match-xyz` → the gated fetch
  still completes normally (`GATED|LIVE`), `net_paused()` stays `[]`.
- `b26` — release-on-disable: pause ≥1 → `net_intercept_disable()` frees it →
  the page completes.

## Troubleshooting

- **Nothing pauses** — wrong substring (the pattern is `*<substr>*` on the
  full URL); a stale daemon session (the tab was switched — re-enable on the
  current tab); or `Fetch` was disabled meanwhile (each daemon attach enables
  only Page/DOM/Runtime/Network — interception must be re-enabled after a
  `switch_tab`-driven session change).
- **`net_paused()` empty but the page is stalled** — the request may belong to
  a different session's `Fetch.enable` (only the enabling session can release
  it); re-enable on your session, or `Target` restart clears all holds.
- **`Invalid InterceptionId`** — the request raced a navigation or was already
  released; `net_continue` counts it as not-continued (`{"continued": 0}`),
  `net_fulfill`/`net_fail` raise `BhkitError`.
- **A request paused but the whole browser seems stuck** — it can't be:
  `max_paused` overflow auto-continues, and `net_intercept_disable()` /
  `Fetch.disable` releases every hold Chrome still tracks.
