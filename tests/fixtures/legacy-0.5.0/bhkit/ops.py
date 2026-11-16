"""bhkit ops — M1 helpers (INTERFACES §2.3 M1 additions).

upload / download / wait_for_tab / frame_eval / shadow_query / shadow_click /
canvas_click / net_events / net_wait. Same lazy contract as core: nothing
touches the harness at import time; all access via ``runtime.h()``.

Design notes (co-designed roadmap, Phase 2 P0 recipes):
- upload: DOM.setFileInputFiles via a RemoteObject (objectId) — no CSS-selector
  round trip, so text targets work; hidden inputs need no visibility.
- download: browser-level Browser.setDownloadBehavior(allow + path + events)
  BEFORE the click, then wait for a new, size-stable file; an HTML error page
  is rejected by default (protocol-level completion alone proves nothing).
- popups: poll Target.getTargets for a new page target (listener-before-action
  without needing the daemon's event stream; drain_events stays for network).
- frames: same-origin via contentDocument; cross-origin via the frame's own
  target (OOPIF) or Page.getFrameTree + an isolated world.
- shadow: open roots via JS; closed roots via CDP DOM.getDocument(pierce=True)
  — the CDP DOM domain models closed shadow roots that page JS cannot see.
- network: passive drain of the daemon's Network.* events (Network is enabled
  by the daemon on attach); net_wait replaces arbitrary sleeps for API calls.
"""
import json
import os
import time

from . import runtime
from .core import (
    _JS_LIB,
    TargetNotFound,
    WaitTimeout,
    _eval,
    _guarded_dispatch,
    _is_point,
    _mouse_click,
    _reactivate,
    _rebox,
    _run_verify,
    _spec,
    _url,
    click,
)


def _PICK_FN():
    """JS snippet declaring `pick(spec)` → the file input element (or null).

    The resolved element itself, else the first file input inside it, else a
    file input inside its wrapping <label> (upload buttons usually wrap a
    hidden input).
    """
    return (
        "const pick=(spec)=>{const e=bhPick(spec);if(!e)return null;"
        "if(e.tagName==='INPUT'&&e.type==='file')return e;"
        "const inner=(e.querySelector&&e.querySelector('input[type=\"file\"]'))||null;"
        "if(inner)return inner;"
        "const lab=e.closest&&e.closest('label');"
        "const lin=lab&&lab.querySelector('input[type=\"file\"]');"
        "return lin||null;};"
    )


def upload(target, path, verify=None, timeout=8.0):
    """Set files on a file input via CDP DOM.setFileInputFiles.

    target resolves like click(): "<css>" | {"text": ...} | {"css": ...}; if
    the resolved element is not itself an <input type=file>, the first file
    input inside it (or inside its <label>) is used. Hidden / zero-size
    inputs work — no visibility is required.
    verify=None → the input's files[0].name equals the file's basename.
    Returns {"ok", "files": [names], "url", "via": "objectId"}.
    Guard-enabled calls route through action_guard._dispatch_input.
    """
    return _guarded_dispatch(
        "upload",
        lambda: _upload_impl(target, path, verify=verify, timeout=timeout),
    )


def _upload_impl(target, path, verify=None, timeout=8.0):
    t0 = time.time()
    path = os.path.abspath(str(path))
    if not os.path.isfile(path):
        raise TargetNotFound(f"upload: file not found: {path}")
    name = os.path.basename(path)
    spec = _spec(target)
    if _is_point(spec):
        raise TargetNotFound("upload: point targets are not supported")
    pick = _PICK_FN()
    spec_js = json.dumps(spec)
    expr = "(()=>{" + _JS_LIB + pick + "return pick(" + spec_js + ");})()"
    cdp = runtime.h().cdp
    try:
        # returnByValue=False yields a RemoteObject (objectId) for the element;
        # DOM.setFileInputFiles accepts objectId directly.
        r = cdp("Runtime.evaluate", expression=expr, returnByValue=False)
        res = r.get("result", {}) or {}
        obj_id = res.get("objectId")
        if not obj_id:
            raise TargetNotFound(
                f"upload: no file input for target {target!r} at {_url()}"
            )
        try:
            cdp("DOM.setFileInputFiles", files=[path], objectId=obj_id)
        finally:
            try:
                cdp("Runtime.releaseObject", objectId=obj_id)
            except Exception:
                pass
        if verify is None:
            verify_expr = (
                "(()=>{" + _JS_LIB + pick +
                "const i=pick(" + spec_js + ");"
                "return !!(i&&i.files&&i.files.length&&i.files[0].name==="
                + json.dumps(name) + ");})()"
            )
            _run_verify(verify_expr, timeout)
        else:
            _run_verify(verify, timeout)
        files = _eval(
            pick + "const i=pick(" + spec_js + ");"
            "return i?[].slice.call(i.files).map(f=>f.name):null;"
        )
    except Exception as e:
        runtime.trace_event("upload", target, False, 1, time.time() - t0,
                            verify, error=e)
        raise
    runtime.trace_event("upload", target, True, 1, time.time() - t0, verify)
    return {"ok": True, "files": files or [name], "url": _url(), "via": "objectId"}


def _wait_file_stable(path, deadline):
    """Return the final size once the file stops growing, else None."""
    last = -1
    stable = 0
    while time.time() < deadline and stable < 2:
        try:
            sz = os.path.getsize(path)
        except OSError:
            sz = -1
        if sz > 0 and sz == last:
            stable += 1
        else:
            stable = 0
        last = sz
        time.sleep(0.25)
    return last if stable >= 2 else None


def download(target, save_dir=None, timeout=25.0, verify=None):
    """Click `target` and wait for the file to land in `save_dir`.

    Arms the browser-level download behavior first (allow + downloadPath +
    eventsEnabled — browser-wide until changed), clicks, then waits for a NEW
    file to appear and its size to stop changing (the .crdownload temp file is
    ignored; the final rename only happens on completion). Default verify: the
    file is non-empty and not an HTML error page. `verify` (JS expr/callable,
    page context) runs after the file check.
    Returns {"ok", "path", "name", "size", "events", "url"}.
    """
    t0 = time.time()
    save_dir = os.path.abspath(
        save_dir or os.path.join(runtime._workspace(), "bhkit-downloads")
    )
    os.makedirs(save_dir, exist_ok=True)
    h = runtime.h()
    try:
        h.cdp("Browser.setDownloadBehavior", behavior="allow",
              downloadPath=save_dir, eventsEnabled=True)
        before = set(os.listdir(save_dir))
        try:
            h.drain_events()  # flush stale download events
        except Exception:
            pass
        _reactivate()  # D-007: the trigger click is a coordinate click
        click(target)
        deadline = time.time() + timeout
        new_path = None
        events = []
        while time.time() < deadline:
            for e in h.drain_events():
                m = e.get("method", "")
                if m.startswith("Browser.download"):
                    p = e.get("params", {}) or {}
                    events.append({
                        "method": m,
                        "guid": p.get("guid"),
                        "name": p.get("suggestedFilename"),
                        "state": p.get("state"),
                        "receivedBytes": p.get("receivedBytes"),
                        "totalBytes": p.get("totalBytes"),
                    })
            cand = sorted(f for f in (set(os.listdir(save_dir)) - before)
                          if not f.endswith(".crdownload"))
            for f in cand:
                full = os.path.join(save_dir, f)
                if _wait_file_stable(full, deadline):
                    new_path = full
                    break
            if new_path:
                break
            time.sleep(0.2)
        if not new_path:
            raise WaitTimeout(
                f"download: no new file in {save_dir} within {timeout}s "
                f"(events={events[-4:]})"
            )
        with open(new_path, "rb") as fh:
            head = fh.read(512)
        if not head:
            raise WaitTimeout(f"download: {os.path.basename(new_path)} is empty")
        if head.lstrip()[:1] == b"<":
            raise WaitTimeout(
                f"download: {os.path.basename(new_path)} looks like an HTML "
                f"error page (starts with '<')"
            )
        if verify is not None:
            _run_verify(verify, timeout=5.0)
        size = os.path.getsize(new_path)
    except Exception as e:
        runtime.trace_event("download", target, False, 1, time.time() - t0,
                            verify, error=e)
        raise
    result = {
        "ok": True,
        "path": new_path,
        "name": os.path.basename(new_path),
        "size": size,
        "events": events,
        "url": _url(),
    }
    runtime.trace_event("download", target, True, 1, time.time() - t0, verify)
    return result


def wait_for_tab(url_substr=None, exclude=None, timeout=10.0, activate=False):
    """Wait for a NEW page target (popup / window.open) to appear.

    Polls raw Target.getTargets every 0.2 s — NOT list_tabs, which hides
    about:blank startup placeholders: a fresh popup is visible here from its
    first moment, and matches url_substr only once it has navigated there.
    `exclude` = targetIds to ignore (snapshot list_tabs() BEFORE the
    triggering action); the daemon's current tab is always excluded.
    `url_substr=None` matches any new page (including about:blank).
    `activate=True` makes it the visible Chrome tab.
    Returns {"targetId", "url", "title"} or raises WaitTimeout (message lists
    the candidate tabs that were visible).
    """
    t0 = time.time()
    h = runtime.h()
    excl = set(exclude or [])
    try:
        excl.add(h.current_tab().get("targetId"))
    except Exception:
        pass
    deadline = time.time() + timeout
    last = []
    while True:
        try:
            infos = h.cdp("Target.getTargets").get("targetInfos", [])
        except Exception:
            infos = []
        last = [t for t in infos if t.get("type") == "page"]
        for t in last:
            tid = t.get("targetId")
            url = t.get("url") or ""
            if tid in excl:
                continue
            if url_substr:
                if url_substr not in url:
                    continue
            elif url.startswith(("chrome://", "edge://", "devtools://",
                                 "chrome-extension://")):
                continue
            if activate:
                try:
                    h.activate_tab(tid)
                except Exception:
                    pass
            runtime.trace_event("wait_for_tab", url_substr, True, 1,
                                time.time() - t0, None)
            return {"targetId": tid, "url": url, "title": t.get("title", "")}
        if time.time() >= deadline:
            seen = [(t.get("url") or "")[:70] for t in last]
            runtime.trace_event("wait_for_tab", url_substr, False, 1,
                                time.time() - t0, None,
                                error="timeout; tabs=%r" % (seen,))
            raise WaitTimeout(
                f"wait_for_tab: no new tab matching {url_substr!r} within "
                f"{timeout}s; tabs={seen}"
            )
        time.sleep(0.2)


def _find_frame_id(url_substr):
    """Frame id of the subframe whose URL contains url_substr (None if absent)."""
    def walk(node):
        f = node.get("frame", {})
        if url_substr in f.get("url", ""):
            return f.get("id")
        for c in node.get("childFrames", []) or []:
            r = walk(c)
            if r:
                return r
        return None
    try:
        return walk(runtime.h().cdp("Page.getFrameTree")["frameTree"])
    except Exception:
        return None


def frame_eval(frame, expr, timeout=5.0):
    """Evaluate `expr` inside a frame and return its value.

    frame forms:
      "#css"        — same-origin subframe reached from the parent document via
                      contentDocument (non-OOPIF). e.g. frame_eval("#iframe-x", "document.title")
      "url-substr"  — subframe whose URL contains the substring: uses the
                      frame's own CDP target when exposed (OOPIF), else
                      Page.getFrameTree + an isolated world.

    Waits until the frame is resolvable (timeout), evaluates ONCE, returns the
    value; expression exceptions propagate.
    """
    t0 = time.time()
    h = runtime.h()
    if frame.startswith("#") or frame.startswith("css:"):
        sel = frame[4:] if frame.startswith("css:") else frame
        # The expr runs with `document` BOUND to the frame's document (a
        # function parameter shadows the parent document), so callers write
        # frame-relative expressions: "document.getElementById('x').click()".
        # Expr errors / a not-yet-ready frame are retried until timeout.
        wrapper = (
            "(()=>{const f=document.querySelector(" + json.dumps(sel) + ");"
            "const d=f&&f.contentDocument;"
            "if(!d)return {__bhframe__:false};"
            "try{return {__bhframe__:true,v:(function(document){return ("
            + expr + ");})(d)};}"
            "catch(e){return {__bhframe__:true,__err:String((e&&e.message)||e)};}"
            "})()"
        )
        deadline = time.time() + timeout
        last_err = None
        while True:
            try:
                r = h.js(wrapper)
            except Exception as e:
                r = None
                last_err = e
            if isinstance(r, dict) and r.get("__bhframe__"):
                if "__err" not in r:
                    runtime.trace_event("frame_eval", frame, True, 1,
                                        time.time() - t0, None)
                    return r.get("v")
                last_err = r.get("__err")
            if time.time() >= deadline:
                runtime.trace_event("frame_eval", frame, False, 1,
                                    time.time() - t0, None, error=last_err)
                raise WaitTimeout(
                    f"frame_eval: frame {sel!r} not ready / expr failed within "
                    f"{timeout}s at {_url()} (last={last_err!r})"
                )
            time.sleep(0.2)
    deadline = time.time() + timeout
    last_err = None
    while True:
        try:
            tid = h.iframe_target(frame)
            if tid:
                v = h.js(expr, target_id=tid)
                runtime.trace_event("frame_eval", frame, True, 1,
                                    time.time() - t0, None)
                return v
            fid = _find_frame_id(frame)
            if fid:
                ctx = h.cdp("Page.createIsolatedWorld", frameId=fid,
                            worldName="bhkit-frame")["executionContextId"]
                r = h.cdp("Runtime.evaluate", expression=expr, contextId=ctx,
                          returnByValue=True)
                if r.get("exceptionDetails"):
                    desc = (r.get("result", {}) or {}).get("description") \
                        or r["exceptionDetails"].get("text")
                    raise RuntimeError(f"frame_eval expression failed: {desc}")
                v = (r.get("result", {}) or {}).get("value")
                runtime.trace_event("frame_eval", frame, True, 1,
                                    time.time() - t0, None)
                return v
        except Exception as e:
            last_err = e
        if time.time() >= deadline:
            runtime.trace_event("frame_eval", frame, False, 1,
                                time.time() - t0, None, error=last_err)
            raise WaitTimeout(
                f"frame_eval: frame {frame!r} not resolvable within "
                f"{timeout}s at {_url()} (last={last_err!r})"
            )
        time.sleep(0.25)


def _shadow_node(cdp, host_css, inner_css):
    """nodeId of inner_css inside host_css's shadow root via CDP pierce
    (works for CLOSED roots). None when not found."""
    doc = cdp("DOM.getDocument", depth=-1, pierce=True)
    root_id = doc["root"]["nodeId"]
    host_id = cdp("DOM.querySelector", nodeId=root_id, selector=host_css)["nodeId"]
    if not host_id:
        return None
    node = cdp("DOM.describeNode", nodeId=host_id, depth=1).get("node", {})
    for sr in node.get("shadowRoots", []) or []:
        sr_id = sr.get("nodeId")
        if not sr_id:
            continue
        inner = cdp("DOM.querySelector", nodeId=sr_id, selector=inner_css)["nodeId"]
        if inner:
            return inner
    return None


def shadow_query(host_css, inner_css):
    """Probe a shadow root for `inner_css` under the host element.

    Open root → JS (host.shadowRoot); closed root → CDP DOM.getDocument
    (pierce=True) walk. Returns {found, via: 'open'|'cdp'|None, text?}.
    """
    t0 = time.time()
    h = runtime.h()
    try:
        found = h.js(
            "(()=>{const h=document.querySelector(%s);"
            "const r=h&&h.shadowRoot;if(!r)return null;"
            "const e=r.querySelector(%s);"
            "return e?{text:(e.innerText||'').slice(0,160)}:null;})()"
            % (json.dumps(host_css), json.dumps(inner_css))
        )
    except Exception:
        found = None
    if found:
        runtime.trace_event("shadow_query", (host_css, inner_css), True, 1,
                            time.time() - t0, None)
        return {"found": True, "via": "open", "text": found.get("text")}
    try:
        node_id = _shadow_node(h.cdp, host_css, inner_css)
    except Exception:
        node_id = None
    runtime.trace_event("shadow_query", (host_css, inner_css), True, 1,
                        time.time() - t0, None)
    if node_id:
        return {"found": True, "via": "cdp", "nodeId": node_id}
    return {"found": False, "via": None}


def shadow_click(host_css, inner_css, verify=None, timeout=8.0):
    """Click an element inside a shadow root.

    Open root → synthetic activation on the inner element (JS). Closed root →
    CDP pierce: resolve the inner node, scroll it into view, real-mouse click
    at its box center. `verify` (JS expr/callable, page context) is polled
    after the click. Returns {"ok", "via": "open"|"cdp", "url"}.
    Guard-enabled calls route through action_guard._dispatch_input.
    """
    return _guarded_dispatch(
        "shadow_click",
        lambda: _shadow_click_impl(
            host_css, inner_css, verify=verify, timeout=timeout
        ),
    )


def _shadow_click_impl(host_css, inner_css, verify=None, timeout=8.0):
    t0 = time.time()
    h = runtime.h()
    try:
        dispatched = h.js(
            "(()=>{" + _JS_LIB +
            "const h=document.querySelector(%s);"
            "const r=h&&h.shadowRoot;if(!r)return null;"
            "const e=r.querySelector(%s);if(!e)return null;"
            "return bhActivate(e);})()"
            % (json.dumps(host_css), json.dumps(inner_css))
        )
        via = "open" if dispatched else None
        if via is None:
            node_id = _shadow_node(h.cdp, host_css, inner_css)
            if not node_id:
                raise TargetNotFound(
                    f"shadow_click: {inner_css!r} not found under "
                    f"{host_css!r} at {_url()}"
                )
            h.cdp("DOM.scrollIntoViewIfNeeded", nodeId=node_id)
            q = h.cdp("DOM.getBoxModel", nodeId=node_id)["model"]["content"]
            cx = (q[0] + q[2] + q[4] + q[6]) / 4.0
            cy = (q[1] + q[3] + q[5] + q[7]) / 4.0
            _reactivate()  # D-007
            _mouse_click(cx, cy)
            via = "cdp"
        time.sleep(0.15)
        if verify is not None:
            _run_verify(verify, timeout)
    except Exception as e:
        runtime.trace_event("shadow_click", (host_css, inner_css), False, 1,
                            time.time() - t0, verify, error=e)
        raise
    runtime.trace_event("shadow_click", (host_css, inner_css), True, 1,
                        time.time() - t0, verify)
    return {"ok": True, "via": via, "url": _url()}


def canvas_click(css, x=None, y=None, verify=None, timeout=8.0):
    """Click inside a canvas: (x, y) are offsets from the canvas top-left
    (default: center), clamped inside the box. Real-mouse click.
    `verify` (JS expr/callable) is polled after the click.
    Returns {"ok", "box", "point", "url"}.
    Guard-enabled calls route through action_guard._dispatch_input.
    """
    return _guarded_dispatch(
        "canvas_click",
        lambda: _canvas_click_impl(css, x=x, y=y, verify=verify, timeout=timeout),
    )


def _canvas_click_impl(css, x=None, y=None, verify=None, timeout=8.0):
    t0 = time.time()
    spec = _spec(css)
    box = _rebox(spec)
    if box is None or box["w"] <= 0 or box["h"] <= 0:
        raise TargetNotFound(f"canvas_click: no box for {css!r} at {_url()}")
    px = box["x"] + (box["w"] / 2.0 if x is None else float(x))
    py = box["y"] + (box["h"] / 2.0 if y is None else float(y))
    px = max(box["x"] + 0.5, min(px, box["x"] + box["w"] - 0.5))
    py = max(box["y"] + 0.5, min(py, box["y"] + box["h"] - 0.5))
    try:
        _mouse_click(px, py)
        time.sleep(0.15)
        if verify is not None:
            _run_verify(verify, timeout)
    except Exception as e:
        runtime.trace_event("canvas_click", css, False, 1, time.time() - t0,
                            verify, error=e)
        raise
    runtime.trace_event("canvas_click", css, True, 1, time.time() - t0, verify)
    return {
        "ok": True,
        "box": {"x": box["x"], "y": box["y"], "w": box["w"], "h": box["h"]},
        "point": {"x": px, "y": py},
        "url": _url(),
    }


def net_events(url_substr=None, limit=200):
    """Drain the daemon's CDP event buffer → compact Network.* rows for the
    ACTIVE session (passive capture; the daemon enables Network on attach).

    Rows: {"kind": "request"|"response"|"finished"|"failed", "requestId",
           "url"?, "status"?, "mimeType"?, "type"?, "errorText"?}.
    `url_substr` keeps rows whose URL matches plus the lifecycle rows
    (finished/failed) of the matched requests. DRAINS — events are consumed.
    """
    t0 = time.time()
    h = runtime.h()
    try:
        active = h._send({"meta": "session"}).get("session_id")
    except Exception:
        active = None
    rows = []
    try:
        raw = h.drain_events()
    except Exception:
        raw = []
    for e in raw:
        if active is not None and e.get("session_id") != active:
            continue
        m = e.get("method", "")
        p = e.get("params", {}) or {}
        if m == "Network.requestWillBeSent":
            reqd = p.get("request", {}) or {}
            rows.append({"kind": "request", "requestId": p.get("requestId"),
                         "url": reqd.get("url"), "type": p.get("type") or ""})
        elif m == "Network.responseReceived":
            resp = p.get("response", {}) or {}
            rows.append({"kind": "response", "requestId": p.get("requestId"),
                         "url": resp.get("url"), "status": resp.get("status"),
                         "mimeType": resp.get("mimeType")})
        elif m == "Network.loadingFinished":
            rows.append({"kind": "finished", "requestId": p.get("requestId")})
        elif m == "Network.loadingFailed":
            rows.append({"kind": "failed", "requestId": p.get("requestId"),
                         "errorText": p.get("errorText")})
        else:
            continue
        if len(rows) >= limit:
            break
    if url_substr:
        matched = {r["requestId"] for r in rows
                   if r.get("url") and url_substr in r["url"]}
        rows = [r for r in rows
                if (r.get("url") and url_substr in r["url"])
                or r["requestId"] in matched]
    runtime.trace_event("net_events", url_substr, True, 1, time.time() - t0, None)
    return rows


def net_wait(url_substr, timeout=10.0):
    """Wait until a RESPONSE for a request whose URL contains `url_substr` is
    observed. Returns {"url", "status", "mimeType", "requestId"}.
    Uses drain_events — call net_events() first to flush if the buffer may
    hold older traffic you do not want matched.
    """
    t0 = time.time()
    deadline = time.time() + timeout
    rows = []
    while True:
        rows.extend(net_events())
        req = next((r for r in rows if r["kind"] == "request"
                    and url_substr in (r.get("url") or "")), None)
        if req:
            resp = next((r for r in rows if r["kind"] == "response"
                         and r["requestId"] == req["requestId"]), None)
            if resp:
                runtime.trace_event("net_wait", url_substr, True, 1,
                                    time.time() - t0, None)
                return {"url": resp.get("url") or req.get("url"),
                        "status": resp.get("status"),
                        "mimeType": resp.get("mimeType"),
                        "requestId": req["requestId"]}
        if time.time() >= deadline:
            seen = [(r.get("kind"), (r.get("url") or "")[-60:])
                    for r in rows[-12:]]
            runtime.trace_event("net_wait", url_substr, False, 1,
                                time.time() - t0, None, error="timeout")
            raise WaitTimeout(
                f"net_wait: no response for {url_substr!r} within {timeout}s; "
                f"last rows={seen}"
            )
        time.sleep(0.2)
