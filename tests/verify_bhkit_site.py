"""T-204 bhkit-API E2E — drives the real adversarial site through bhkit only.

    bash scripts/bhkit-run.sh tests/verify_bhkit_site.py bhkit-e2e

Same site + daemon conventions as tests/verify_site.py (INTERFACES §3), but
every interaction goes through the bhkit public API (INTERFACES §2.3). Raw
harness helpers are used ONLY for the ones the API does not wrap:
goto_url / wait_for_load / activate_tab / current_tab / js / cdp.

Baked-in findings (identical to verify_site.py, D-007/D-008):

- The daemon's dedicated tab is created in the background; coordinate clicks are
  sent but the page does not receive them until the tab is activated. So:
  activate_tab(current_tab()) ONCE after goto, BEFORE any bhkit click.
- D-011: in a shared window the activation itself can be stolen MID-RUN by a
  concurrent session (foreign tab switch/open). A real-mouse click then
  silently no-ops while JS reads keep working. Click steps therefore go
  through _click_rt(): try -> activate_tab(current_tab()) -> retry ONCE.
- Never mouseMoved/mouseWheel — bhkit itself only presses/releases, and this
  snippet scrolls via js("window.scrollTo(...)") (D-007).
- app.js sets NO window.__rerendered flag: #btn-rerender just replaces #panel
  and appends EV|btn-rerender|ok to #log — so b4/b5 verify through #log.
- bhkit's wait_gone returns None on success (§2.3 freezes it as `-> None`);
  the task brief said "returns True" — both are accepted in b9. Note the
  frozen signature takes a JS EXPRESSION (truthy = still present), not a
  selector — a bare `#id` is a JS private-field SyntaxError, so b9 waits on
  `!!document.getElementById(...)` instead.
- b12-b21 exercise the M1 ops (INTERFACES §2.3 M1): upload (visible/hidden),
  download (server + blob), popup (wait_for_tab + switch_tab), shadow (open +
  closed), network (net_events/net_wait), frames (frame_eval, same-origin +
  cross-origin), canvas (canvas_click). The closed shadow inner button now
  logs EV|sc-btn|ok to the page #log (same JS realm), so the CDP-pierced
  click is verifiable end-to-end.

Prints one "OK <id>" / "FAIL <id> <detail>" line per case, then
"BHKIT_SITE OK (n=<N>)" when every case passed. Exit 0 only when ALL pass.
"""
import json
import os
import sys
import time

SITE = "http://127.0.0.1:8811/"


# --- bhkit bootstrap (same recipe as kit/bhkit/selftest.py) -------------------
def _bootstrap():
    cands = []
    for c in (os.environ.get("BH_KIT_ROOT"), os.path.abspath("kit")):
        if not c:
            continue
        # D-008: a git-bash pwd ('/e/...') must be normalized for native python.
        if os.name == "nt" and len(c) > 3 and c[0] == "/" and c[2] == "/" and c[1].isalpha():
            c = c[1].upper() + ":" + c[2:]
        if c not in cands:
            cands.append(c)
    sys.path[:0] = [c for c in cands if c not in sys.path]


_bootstrap()

import bhkit  # noqa: E402


# --- raw-helper conveniences (log inspection) ----------------------------------
def log_text():
    return js("document.getElementById('log').textContent")


def log_count():
    return js("document.querySelectorAll('#log li').length")


def verify_log(event_id):
    """JS verify string: #log contains an EV|<event_id>|ok line."""
    return ("document.getElementById('log').textContent"
            ".indexOf('EV|%s|ok')>=0" % event_id)


def _click_rt(fn):
    """Coordinate-click step with one activation-retry (D-007/D-011: the
    shared window's activation can be stolen mid-run, silently swallowing
    real-mouse input while JS reads keep working)."""
    try:
        return fn()
    except Exception:
        activate_tab(current_tab())
        time.sleep(0.3)
        return fn()


# --- cases ---------------------------------------------------------------------
def c1_load():
    goto_url(SITE)
    if not wait_for_load(timeout=10):
        raise AssertionError("readyState != complete within 10 s")
    # D-007: coordinate clicks no-op on the hidden daemon tab until activated.
    activate_tab(current_tab())
    v = bhkit.wait_until("document.body.dataset.ready==='1'", timeout=5,
                         message="body[data-ready] never became '1'")
    if not v:
        raise AssertionError("wait_until returned %r" % (v,))


def c2_delayed():
    # Injected ~1.2 s after load; already-present also counts (see card).
    v = bhkit.wait_until("!!document.getElementById('btn-delayed')", timeout=5,
                         message="#btn-delayed never appeared within 5 s")
    if not v:
        raise AssertionError("wait_until returned %r" % (v,))


def c3_click_text():
    res = _click_rt(lambda: bhkit.click_text("Save changes",
                                             verify=verify_log("btn-text")))
    if not res.get("ok"):
        raise AssertionError("click_text returned %r" % (res,))
    if res.get("via") != "mouse":
        raise AssertionError("click_text via=%r (expected 'mouse')" % res.get("via"))


def c4_click_css():
    # app.js has no JS flag on rerender -> verify through #log (card-blessed).
    res = _click_rt(lambda: bhkit.click("#btn-rerender",
                                        verify=verify_log("btn-rerender")))
    if not res.get("ok"):
        raise AssertionError("click returned %r" % (res,))
    if res.get("via") != "mouse":
        raise AssertionError("click via=%r (expected 'mouse')" % res.get("via"))


def c5_storm():
    base = log_count()
    if not isinstance(base, int):
        raise AssertionError("log_count() -> %r (not an int)" % (base,))
    r1 = _click_rt(lambda: bhkit.click(
        "#btn-rerender",
        verify="document.querySelectorAll('#log li').length>%d" % base))
    if not r1.get("ok"):
        raise AssertionError("storm click 1 returned %r" % (r1,))
    r2 = _click_rt(lambda: bhkit.click(
        "#btn-rerender",
        verify="document.querySelectorAll('#log li').length>%d" % (base + 1)))
    if not r2.get("ok"):
        raise AssertionError("storm click 2 returned %r" % (r2,))


def c6_overlay():
    js("window.scrollTo(0,600)")  # JS scroll only — never mouseWheel (D-007)
    res = _click_rt(lambda: bhkit.click("#overlay-btn",
                                       verify=verify_log("overlay-btn")))
    if not res.get("ok"):
        raise AssertionError("overlay click returned %r" % (res,))


def c7_type():
    js("document.body.appendChild(Object.assign(document.createElement('input'),"
       "{id:'t204-in'}))")
    res = bhkit.type_into("#t204-in", "hello bkit")  # default verify asserts equality
    if not res.get("ok"):
        raise AssertionError("type_into returned %r" % (res,))
    got = bhkit.read_text("#t204-in")
    if got != "hello bkit":
        raise AssertionError("read_text -> %r (expected 'hello bkit')" % (got,))


def c8_type_submit():
    js("(()=>{const f=document.createElement('form');f.id='t204-f';"
       "f.setAttribute('onsubmit','window.__submitted=1;return false');"
       "const i=document.createElement('input');i.name='q';i.id='t204-q';"
       "f.appendChild(i);document.body.appendChild(f);})()")
    res = _click_rt(lambda: bhkit.type_into("#t204-q", "x", submit=True))
    if not res.get("ok"):
        raise AssertionError("type_into returned %r" % (res,))
    if not res.get("submitted"):
        raise AssertionError("type_into submit flag not set: %r" % (res,))
    v = bhkit.wait_until("window.__submitted===1", timeout=5,
                         message="form onsubmit never fired")
    if not v:
        raise AssertionError("wait_until returned %r" % (v,))


def c9_notfound():
    st = bhkit.get_state("#does-not-exist-xyz")
    if st.get("found") is not False:
        raise AssertionError("get_state(found=%r) for a missing id" % st.get("found"))
    # wait_gone takes a JS EXPRESSION, not a selector (INTERFACES §2.3):
    # truthy = still present. The id never exists, so this is always falsy.
    gone = bhkit.wait_gone("!!document.getElementById('does-not-exist-xyz')",
                            timeout=2)
    if gone not in (True, None):
        raise AssertionError("wait_gone returned %r (expected True/None)" % (gone,))


def c10_trace():
    path = os.path.join(os.environ.get("BH_AGENT_WORKSPACE", ".bh-workspace"),
                        "bhkit-actions.jsonl")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = [ln for ln in f.read().splitlines() if ln.strip()]
    except OSError as e:
        raise AssertionError("cannot read trace %s: %s" % (path, e))
    if len(lines) < 10:
        raise AssertionError("only %d trace lines (<10)" % len(lines))
    actions = set()
    for i, ln in enumerate(lines):
        try:
            row = json.loads(ln)
        except ValueError as e:
            raise AssertionError("trace line %d is not JSON: %s" % (i + 1, e))
        if not isinstance(row, dict) or "action" not in row:
            raise AssertionError("trace line %d lacks 'action': %s" % (i + 1, ln[:80]))
        actions.add(row["action"])
    missing = {"wait_until", "click", "type_into"} - actions
    if missing:
        raise AssertionError("trace lacks actions: %s" % sorted(missing))
    print("     trace: %d valid JSON lines; actions=%s" % (len(lines), sorted(actions)))


def c11_find():
    metas = bhkit.find(text="Save changes")
    if not metas:
        raise AssertionError("find(text='Save changes') returned []")
    m = metas[0]
    if m.get("visible") is not True:
        raise AssertionError("first hit not visible: %r" % (m,))
    for k in ("x", "y"):
        if k not in m:
            raise AssertionError("dict lacks %r key: %r" % (k, m))
    if m.get("text") != "Save changes":
        raise AssertionError("text=%r (expected 'Save changes')" % (m.get("text"),))


# --- M1 ops (INTERFACES §2.3 M1): upload / download / popup / frame / shadow /
# --- canvas / network -----------------------------------------------------------
def b12_upload_visible():
    import tempfile
    d = tempfile.mkdtemp(prefix="bhkit-site-up-")
    p = os.path.join(d, "bhkit-upload.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write("hello upload")
    res = bhkit.upload("#upload-visible", p)
    if not res.get("ok"):
        raise AssertionError("upload returned %r" % (res,))
    v = bhkit.wait_until(verify_log("upload|visible:bhkit-upload.txt"), timeout=5,
                         message="no EV|upload|visible line")
    if not v:
        raise AssertionError("upload visible log line missing")


def b13_upload_hidden():
    import tempfile
    d = tempfile.mkdtemp(prefix="bhkit-site-up-")
    p = os.path.join(d, "bhkit-hidden.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write("hello hidden")
    res = bhkit.upload("#upload-hidden", p)
    if not res.get("ok"):
        raise AssertionError("upload returned %r" % (res,))
    v = bhkit.wait_until(verify_log("upload|hidden:bhkit-hidden.txt"), timeout=5,
                         message="no EV|upload|hidden line")
    if not v:
        raise AssertionError("upload hidden log line missing")


def b14_download_server():
    import tempfile
    d = tempfile.mkdtemp(prefix="bhkit-site-dl-")
    res = bhkit.download("#link-server-download", save_dir=d, timeout=20)
    if not res.get("ok"):
        raise AssertionError("download returned %r" % (res,))
    if res.get("name") != "report.csv":
        raise AssertionError("name=%r (expected report.csv)" % res.get("name"))
    with open(res["path"], "r", encoding="utf-8", errors="replace") as f:
        body = f.read(200)
    if not body.startswith("id,name,value"):
        raise AssertionError("report.csv content=%r" % body[:60])


def b15_download_blob():
    import tempfile
    d = tempfile.mkdtemp(prefix="bhkit-site-dl-")
    res = bhkit.download("#link-blob-download", save_dir=d, timeout=20)
    if not res.get("ok"):
        raise AssertionError("download returned %r" % (res,))
    if res.get("name") != "hello.txt":
        raise AssertionError("name=%r (expected hello.txt)" % res.get("name"))
    with open(res["path"], "r", encoding="utf-8", errors="replace") as f:
        body = f.read()
    if "hello from blob" not in body:
        raise AssertionError("blob content=%r" % body[:60])


def b16_popup():
    main = current_tab()
    before = [t["targetId"] for t in list_tabs(include_chrome=False)]
    res = _click_rt(lambda: bhkit.click("#btn-popup"))
    if not res.get("ok"):
        raise AssertionError("popup trigger click returned %r" % (res,))
    tab = bhkit.wait_for_tab("popup.html", exclude=before, timeout=8)
    try:
        switch_tab(tab["targetId"], activate=True)
        activate_tab(current_tab())
        r2 = bhkit.click(
            "#popup-btn",
            verify="document.getElementById('popup-log').textContent"
                   ".indexOf('EV|popup-btn|ok')>=0")
        if not r2.get("ok"):
            raise AssertionError("popup click returned %r" % (r2,))
    finally:
        cdp("Target.closeTarget", targetId=tab["targetId"])
        time.sleep(0.3)
        switch_tab(main["targetId"], activate=True)
        activate_tab(current_tab())


def b17_shadow_closed():
    res = bhkit.shadow_click("#shadow-closed-host", "#sc-btn",
                             verify=verify_log("sc-btn"))
    if not res.get("ok"):
        raise AssertionError("shadow_click returned %r" % (res,))
    if res.get("via") != "cdp":
        raise AssertionError("via=%r (expected 'cdp')" % res.get("via"))


def b18_shadow_open():
    res = bhkit.shadow_click("#shadow-open-host", "#so-btn",
                             verify=verify_log("so-btn"))
    if not res.get("ok"):
        raise AssertionError("shadow_click returned %r" % (res,))
    if res.get("via") != "open":
        raise AssertionError("via=%r (expected 'open')" % res.get("via"))


def b19_net_wait():
    bhkit.net_events()  # flush buffered traffic so net_wait sees only the new fetch
    js("fetch('/api/slow').then(function(r){return r.text();}).catch(function(){})")
    res = bhkit.net_wait("/api/slow", timeout=10)
    if res.get("status") != 200:
        raise AssertionError("net_wait -> %r" % (res,))
    if not (res.get("mimeType") or "").startswith("text/plain"):
        raise AssertionError("mimeType=%r" % res.get("mimeType"))


def b20_frame_eval():
    bhkit.frame_eval("#iframe-same",
                     "document.getElementById('child-btn').click()")
    v = bhkit.wait_until(
        lambda: "EV|child-btn|ok" in (
            bhkit.frame_eval(
                "#iframe-same",
                "document.getElementById('child-log').textContent") or ""),
        timeout=6)
    if not v:
        raise AssertionError("same-origin frame log missing EV|child-btn|ok")
    bhkit.frame_eval("8812", "document.getElementById('partner-btn').click()")
    v2 = bhkit.wait_until(
        lambda: "EV|partner-btn|ok" in (
            bhkit.frame_eval(
                "8812",
                "document.getElementById('partner-log').textContent") or ""),
        timeout=6)
    if not v2:
        raise AssertionError("cross-origin frame log missing EV|partner-btn|ok")


def b21_canvas_offset():
    res = _click_rt(lambda: bhkit.canvas_click("#canvas-btn", 30, 30,
                                               verify=verify_log("canvas-btn")))
    if not res.get("ok"):
        raise AssertionError("canvas_click returned %r" % (res,))


# --- M2 (INTERFACES §2.7): bounded network interception via CDP Fetch ---------
def _gated_click():
    """Real click on #btn-api-gated; on failure re-activate the tab and retry
    ONCE (D-007/D-011: the shared window's activation can be stolen mid-run)."""
    try:
        return bhkit.click("#btn-api-gated")
    except Exception:
        activate_tab(current_tab())
        return bhkit.click("#btn-api-gated")


def _gated_wait_paused(url_substr="/api/gated", timeout=5.0):
    """Poll net_paused() until a paused request whose URL contains url_substr
    shows; returns its requestId (None on timeout)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for r in bhkit.net_paused():
            if url_substr in (r.get("url") or ""):
                return r["requestId"]
        time.sleep(0.2)
    return None


def _gated_wait_result(text, timeout=8.0):
    return bhkit.wait_until(
        "document.getElementById('gated-result').textContent==='%s'" % text,
        timeout=timeout, message="gated-result != %s" % text)


def b22_intercept_continue():
    st = bhkit.net_intercept_enable(url_substr="/api/gated")
    if not st.get("enabled"):
        raise AssertionError("net_intercept_enable -> %r" % (st,))
    try:
        _gated_click()
        rid = _gated_wait_paused()
        if not rid:
            raise AssertionError("no paused /api/gated request within 5s")
        res = bhkit.net_continue(request_id=rid)
        if res.get("continued") != 1:
            raise AssertionError("net_continue -> %r" % (res,))
        if not _gated_wait_result("GATED|LIVE"):
            raise AssertionError("wait_until returned falsy for GATED|LIVE")
    finally:
        bhkit.net_intercept_disable()  # a stuck pause must never hang the run
    if bhkit.net_paused() != []:
        raise AssertionError("net_paused() not empty after disable")


def b23_intercept_fulfill():
    st = bhkit.net_intercept_enable(url_substr="/api/gated")
    if not st.get("enabled"):
        raise AssertionError("net_intercept_enable -> %r" % (st,))
    try:
        _gated_click()
        rid = _gated_wait_paused()
        if not rid:
            raise AssertionError("no paused /api/gated request within 5s")
        res = bhkit.net_fulfill(rid, body='{"state":"MOCKED","ts":1}',
                                content_type="application/json")
        if not res.get("ok"):
            raise AssertionError("net_fulfill -> %r" % (res,))
        if not _gated_wait_result("GATED|MOCKED"):
            raise AssertionError("wait_until returned falsy for GATED|MOCKED")
    finally:
        bhkit.net_intercept_disable()


def b24_intercept_fail():
    st = bhkit.net_intercept_enable(url_substr="/api/gated")
    if not st.get("enabled"):
        raise AssertionError("net_intercept_enable -> %r" % (st,))
    try:
        _gated_click()
        rid = _gated_wait_paused()
        if not rid:
            raise AssertionError("no paused /api/gated request within 5s")
        res = bhkit.net_fail(rid)
        if not res.get("ok"):
            raise AssertionError("net_fail -> %r" % (res,))
        if not _gated_wait_result("GATED|error"):
            raise AssertionError("wait_until returned falsy for GATED|error")
    finally:
        bhkit.net_intercept_disable()


def b25_unmatched_continues():
    st = bhkit.net_intercept_enable(url_substr="/api/never-match-xyz")
    if not st.get("enabled"):
        raise AssertionError("net_intercept_enable -> %r" % (st,))
    try:
        _gated_click()
        if not _gated_wait_result("GATED|LIVE"):
            raise AssertionError("unmatched request did not complete normally")
        if bhkit.net_paused() != []:
            raise AssertionError("unmatched request was paused")
    finally:
        bhkit.net_intercept_disable()


def b26_release_on_disable():
    st = bhkit.net_intercept_enable(url_substr="/api/gated")
    if not st.get("enabled"):
        raise AssertionError("net_intercept_enable -> %r" % (st,))
    try:
        _gated_click()
        rid = _gated_wait_paused()
        if not rid:
            raise AssertionError("no paused /api/gated request within 5s")
        d = bhkit.net_intercept_disable()  # must release the pending hold
        if d.get("released", 0) < 1:
            raise AssertionError("disable released %r (expected >=1)" % d)
        if not _gated_wait_result("GATED|LIVE"):
            raise AssertionError("released request did not complete")
    finally:
        bhkit.net_intercept_disable()
    if bhkit.net_paused() != []:
        raise AssertionError("net_paused() not empty after disable")


# --- M3 (INTERFACES §2.9): clean-point scan on a partially covered target ---
def b27_click_part_cover():
    res = _click_rt(lambda: bhkit.click("#btn-part-cover"))
    if not res.get("ok"):
        raise AssertionError("click returned %r" % (res,))
    if res.get("via") != "mouse":
        raise AssertionError("via=%r (expected 'mouse')" % res.get("via"))
    if res.get("covered") is not True:
        raise AssertionError("covered=%r (expected True)" % res.get("covered"))
    scan = res.get("scan")
    if not isinstance(scan, dict) or scan.get("used") is not True:
        raise AssertionError("scan=%r (expected used=True)" % (scan,))
    p = res.get("point")
    b = res.get("box") or {}
    if not (isinstance(p, dict) and
            b.get("x", 0) <= p.get("x", -1) <= b.get("x", 0) + b.get("w", 0) and
            b.get("y", 0) <= p.get("y", -1) <= b.get("y", 0) + b.get("h", 0)):
        raise AssertionError("point %r not inside box %r" % (p, b))
    v = bhkit.wait_until(verify_log("part-cover"), timeout=5,
                         message="no EV|part-cover|ok line")
    if not v:
        raise AssertionError("wait_until returned %r" % (v,))
    print("     b27 click result: %r" % (res,))


CASES = [
    ("b1-load", c1_load),
    ("b2-delayed", c2_delayed),
    ("b3-click-text", c3_click_text),
    ("b4-click-css", c4_click_css),
    ("b5-storm", c5_storm),
    ("b6-overlay", c6_overlay),
    ("b7-type", c7_type),
    ("b8-type-submit", c8_type_submit),
    ("b9-notfound", c9_notfound),
    ("b10-trace", c10_trace),
    ("b11-find", c11_find),
    ("b12-upload-visible", b12_upload_visible),
    ("b13-upload-hidden", b13_upload_hidden),
    ("b14-download-server", b14_download_server),
    ("b15-download-blob", b15_download_blob),
    ("b16-popup", b16_popup),
    ("b17-shadow-closed", b17_shadow_closed),
    ("b18-shadow-open", b18_shadow_open),
    ("b19-net-wait", b19_net_wait),
    ("b20-frame-eval", b20_frame_eval),
    ("b21-canvas-offset", b21_canvas_offset),
    ("b22-intercept-continue", b22_intercept_continue),
    ("b23-intercept-fulfill", b23_intercept_fulfill),
    ("b24-intercept-fail", b24_intercept_fail),
    ("b25-unmatched-continues", b25_unmatched_continues),
    ("b26-release-on-disable", b26_release_on_disable),
    ("b27-click-part-cover", b27_click_part_cover),
]


def main():
    npass = 0
    for cid, fn in CASES:
        try:
            fn()
        except Exception as e:
            print("FAIL %s %s: %s" % (cid, type(e).__name__, e))
        else:
            npass += 1
            print("OK %s" % cid, flush=True)
    n = len(CASES)
    if npass == n:
        print("BHKIT_SITE OK (n=%d)" % n)
        sys.exit(0)
    print("BHKIT_SITE FAIL (%d/%d passed)" % (npass, n))
    sys.exit(1)


if __name__ == "__main__":
    main()
