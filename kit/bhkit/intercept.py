"""bhkit intercept — M2 bounded network interception (INTERFACES §2.7).

Pure CDP Fetch domain via the harness (``runtime.h()``): ``Fetch.enable``
pauses only the requests matching the enabled patterns at the Request stage —
everything else flows untouched. Paused requests arrive as
``Fetch.requestPaused`` CDP events and are collected from the same daemon
event buffer ``ops.net_events()`` drains, filtered to the session that enabled
interception (a paused request can only exist on the session that enabled
Fetch).

Bounded semantics (the contract's hard rule: nothing may hang a page forever):

- ``max_paused`` — on every public call the pending set is refreshed from the
  event buffer and, when it exceeds the cap, the OLDEST paused requests are
  auto-continued back down to the cap.
- ``net_intercept_disable()`` releases (continues) every pending request
  FIRST, then disables Fetch. Empty-state calls never raise:
  ``{"continued": 0}``, ``[]``, ``{"released": 0}``.

CDP calls go through ``runtime.h()._send`` directly (not ``cdp()``) because
``helpers.cdp()`` collapses daemon-reported errors to ``{}`` — interception
needs the error surface ("Invalid InterceptionId" when a paused request raced
a navigation) to count releases honestly.

Import-safe outside a harness: stdlib imports only; all harness access is lazy.
"""
import base64
import time

from . import runtime
from .core import BhkitError

__all__ = [
    "net_intercept_enable",
    "net_intercept_disable",
    "net_paused",
    "net_continue",
    "net_fulfill",
    "net_fail",
    "net_release_all",
]

_PAUSED = {}  # requestId -> {"requestId","url","method","resourceType","stage","ts"}
_DONE = set()  # requestIds already continued/fulfilled/failed (dedup guard)
_STATE = {"enabled": False, "session": None, "max_paused": 25}


_STORED = object()  # sentinel: use the session that enabled interception


def _cdp(method, _session=_STORED, **params):
    """Raw daemon IPC for a CDP call; returns the FULL response dict.

    _session=_STORED targets the session that enabled interception (daemon
    sessions persist across runs); _session=None means the daemon's current
    session. On daemon/CDP error the dict carries "error" instead of
    "result" — never raises, so callers decide (count vs propagate).
    """
    try:
        return runtime.h()._send({
            "method": method,
            "params": params,
            "session_id": _STATE["session"] if _session is _STORED else _session,
        })
    except Exception as e:
        return {"error": str(e)}


def _active_session():
    try:
        return runtime.h()._send({"meta": "session"}).get("session_id")
    except Exception:
        return None


def _drain():
    """Collect pending Fetch.requestPaused events for our session into _PAUSED.

    Consumes the shared daemon buffer (same semantics as net_events — a drain
    takes everything, we keep only paused rows tagged with the intercepting
    session). Already-handled requestIds (_DONE) are not re-admitted.
    """
    try:
        events = runtime.h().drain_events()
    except Exception:
        events = []
    sid = _STATE["session"] or _active_session()
    for e in events:
        if e.get("method") != "Fetch.requestPaused":
            continue
        if sid is not None and e.get("session_id") != sid:
            continue
        p = e.get("params") or {}
        rid = p.get("requestId")
        if not rid or rid in _DONE or rid in _PAUSED:
            continue
        req = p.get("request") or {}
        _PAUSED[rid] = {
            "requestId": rid,
            "url": req.get("url"),
            "method": req.get("method"),
            "resourceType": p.get("resourceType"),
            "stage": "Response"
            if ("responseStatusCode" in p or "responseErrorReason" in p)
            else "Request",
            "ts": time.time(),
        }


def _dead(rid):
    _PAUSED.pop(rid, None)
    _DONE.add(rid)


def _continue_one(rid):
    """continueRequest one paused id; returns True when Chrome accepted."""
    r = _cdp("Fetch.continueRequest", requestId=rid)
    if "error" in r:
        if "nterception" in r["error"]:  # Invalid InterceptionId — already gone
            _dead(rid)
        return False
    _dead(rid)
    return True


def _enforce_cap():
    """Auto-continue the OLDEST paused beyond max_paused (bounded holds)."""
    cap = max(1, int(_STATE.get("max_paused") or 25))
    over = len(_PAUSED) - cap
    n = 0
    if over > 0:
        oldest = sorted(_PAUSED.values(), key=lambda r: r["ts"])[:over]
        for r in oldest:
            if _continue_one(r["requestId"]):
                n += 1
    return n


def net_intercept_enable(url_substr=None, patterns=None, max_paused=25):
    """Enable Fetch interception at the Request stage (INTERFACES §2.7).

    url_substr → one ``*<substr>*`` pattern; ``patterns`` = raw CDP pattern
    dicts (advanced; overrides url_substr). max_paused bounds how many
    requests may stay paused — overflow auto-continues the oldest, checked on
    every intercept-module call. Returns {"enabled": True, "patterns": [...]}.
    """
    t0 = time.time()
    if patterns is None:
        patterns = [
            {"urlPattern": "*" + (url_substr or "") + "*",
             "requestStage": "Request"}
        ]
    else:
        patterns = [dict(p) for p in patterns]
    sid = _active_session()
    r = _cdp("Fetch.enable", _session=None, patterns=patterns)
    if "error" in r:
        e = BhkitError(f"net_intercept_enable: {r['error']}")
        runtime.trace_event("net_intercept_enable", patterns, False, 1,
                            time.time() - t0, None, error=e)
        raise e
    _STATE.update(enabled=True, session=sid, max_paused=max_paused)
    # Fresh start: release stale holds a previous run may have left paused on
    # this same (persistent) daemon session, then start with a clean registry.
    _PAUSED.clear()
    _DONE.clear()
    _drain()
    for rid in list(_PAUSED):
        _continue_one(rid)
    runtime.trace_event("net_intercept_enable", patterns, True, 1,
                        time.time() - t0, None)
    return {"enabled": True, "patterns": patterns}


def net_intercept_disable():
    """Release ALL pending requests first, then Fetch.disable (§2.7).

    Never raises on empty state: returns {"enabled": False, "released": n}.
    """
    t0 = time.time()
    released = net_release_all()["released"]
    r = _cdp("Fetch.disable")
    _STATE.update(enabled=False, session=None)
    _PAUSED.clear()  # disable invalidates anything still held
    err = r.get("error")
    runtime.trace_event("net_intercept_disable", None, "error" not in r, 1,
                        time.time() - t0, None, error=err)
    return {"enabled": False, "released": released}


def net_paused(limit=50):
    """Pending paused requests, dedup'd (already handled ids excluded).

    Rows: {"requestId", "url", "method", "resourceType", "stage"}, oldest
    first, truncated to `limit`. Refreshes from the event buffer and enforces
    the max_paused bound on every call. [] when nothing is paused.
    """
    t0 = time.time()
    _drain()
    _enforce_cap()
    rows = [
        {k: r[k] for k in ("requestId", "url", "method", "resourceType",
                           "stage")}
        for r in _PAUSED.values()
    ][: max(1, int(limit))]
    runtime.trace_event("net_paused", limit, True, 1, time.time() - t0, None)
    return rows


def net_continue(request_id=None, url_substr=None):
    """Continue paused requests: one id, all matching url_substr, or all.

    An explicit request_id is attempted even when it is not in the registry
    (the caller may hold an id we never saw drained). Returns {"continued": n}
    — 0 on empty state or when every attempt was refused (e.g. stale id).
    """
    t0 = time.time()
    _drain()
    _enforce_cap()
    if request_id is not None:
        ids = [request_id]
    elif url_substr is not None:
        ids = [r["requestId"] for r in _PAUSED.values()
               if url_substr in (r.get("url") or "")]
    else:
        ids = list(_PAUSED)
    n = 0
    for rid in ids:
        if _continue_one(rid):
            n += 1
    runtime.trace_event("net_continue", request_id or url_substr, True, 1,
                        time.time() - t0, None)
    return {"continued": n}


def net_fulfill(request_id, status=200, body="", headers=None,
                content_type=None):
    """Answer a paused request locally instead of letting it hit the network.

    body str|bytes (base64-encoded for the wire). content_type defaults to
    "text/plain; charset=utf-8"; custom `headers` merge over it
    (case-insensitive). Returns {"ok", "requestId", "status"}; BhkitError on
    a CDP refusal (e.g. an already-released requestId).
    """
    t0 = time.time()
    _drain()
    _enforce_cap()
    hdrs = {"Content-Type": content_type or "text/plain; charset=utf-8"}
    for k, v in (headers or {}).items():
        for ek in [k2 for k2 in hdrs if k2.lower() == str(k).lower()]:
            del hdrs[ek]
        hdrs[str(k)] = str(v)
    raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    r = _cdp("Fetch.fulfillRequest", requestId=request_id,
             responseCode=int(status),
             responseHeaders=[{"name": k, "value": v}
                              for k, v in hdrs.items()],
             body=base64.b64encode(raw).decode("ascii"))
    if "error" in r:
        e = BhkitError(f"net_fulfill: {r['error']}")
        runtime.trace_event("net_fulfill", request_id, False, 1,
                            time.time() - t0, None, error=e)
        raise e
    _dead(request_id)
    runtime.trace_event("net_fulfill", request_id, True, 1,
                        time.time() - t0, None)
    return {"ok": True, "requestId": request_id, "status": int(status)}


def net_fail(request_id, reason="Failed"):
    """Fail a paused request (CDP errorReason: Failed|Aborted|TimedOut|...).

    Returns {"ok", "requestId", "reason"}; BhkitError on a CDP refusal.
    """
    t0 = time.time()
    _drain()
    _enforce_cap()
    r = _cdp("Fetch.failRequest", requestId=request_id, errorReason=reason)
    if "error" in r:
        e = BhkitError(f"net_fail: {r['error']}")
        runtime.trace_event("net_fail", request_id, False, 1,
                            time.time() - t0, None, error=e)
        raise e
    _dead(request_id)
    runtime.trace_event("net_fail", request_id, True, 1,
                        time.time() - t0, None)
    return {"ok": True, "requestId": request_id, "reason": reason}


def net_release_all():
    """Continue every pending paused request. {"released": n} — never raises."""
    t0 = time.time()
    _drain()  # admit stragglers first; cap is moot when releasing everything
    n = 0
    for rid in list(_PAUSED):
        if _continue_one(rid):
            n += 1
    runtime.trace_event("net_release_all", None, True, 1,
                        time.time() - t0, None)
    return {"released": n}


# --- selftest hook (INTERFACES §2.6 convention; names globally unique, x_*) ---
def selftest_cases():
    """Live cases run inside the harness by kit/bhkit/selftest.py."""

    def x1_enable_disable_roundtrip():
        r = net_intercept_enable(url_substr="t210-self-x1")
        assert r.get("enabled") is True, r
        pats = r.get("patterns")
        assert isinstance(pats, list) and pats, r
        assert pats[0].get("urlPattern") == "*t210-self-x1*", pats
        assert pats[0].get("requestStage") == "Request", pats
        d = net_intercept_disable()
        assert d.get("enabled") is False and d.get("released") == 0, d
        assert net_paused() == []

    def x2_empty_state():
        net_intercept_disable()  # clean slate — safe even when never enabled
        assert net_paused() == []
        assert net_continue() == {"continued": 0}
        assert net_release_all() == {"released": 0}
        assert net_intercept_disable().get("released") == 0

    def x3_disable_releases_pending():
        h = runtime.h()
        h.goto_url("data:text/html,<html><body>x3</body></html>")
        time.sleep(0.3)
        r = net_intercept_enable(url_substr="t210-x3", max_paused=1)
        assert r.get("enabled"), r
        try:
            # Requests pause at Request stage even though CORS would block
            # them later (data: page -> http fetch). Do NOT return the fetch
            # promise to js() — it awaitPromises and would block on the pause.
            h.js("(function(){"
                 "fetch('http://127.0.0.1:9/t210-x3-a').catch(function(){});"
                 "fetch('http://127.0.0.1:9/t210-x3-b').catch(function(){});"
                 "return 'fired';})()")
            deadline = time.time() + 5
            seen = []
            while time.time() < deadline:
                seen = net_paused()
                if seen:
                    break
                time.sleep(0.2)
            assert seen, "no Fetch.requestPaused surfaced within 5s"
            assert len(seen) <= 1, ("max_paused=1 violated: %r" % (seen,))
        finally:
            d = net_intercept_disable()
        assert d.get("released", 0) >= 1, d
        assert net_paused() == []

    return {
        "x1_enable_disable_roundtrip": x1_enable_disable_roundtrip,
        "x2_empty_state": x2_empty_state,
        "x3_disable_releases_pending": x3_disable_releases_pending,
    }
