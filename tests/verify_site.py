"""T-202 site verification — runs inside the browser-harness runner.

    bash scripts/bhkit-run.sh tests/verify_site.py bhkit-site

Raw harness helpers only (js, cdp, goto_url, wait_for_load,
wait_for_element, wait_for_network_idle, click_at_xy, iframe_target).
Baked-in findings from live probes of the adversarial site:

- #iframe-same has NO CDP target of its own (same process, not OOPIF):
  it is driven from the parent document via contentDocument.
- #iframe-cross IS an OOPIF: iframe_target("8812") after
  wait_for_network_idle, short poll (<=3 s) because the frame may
  attach late.
- Mouse input only via click_at_xy (mouseMoved/mouseWheel never ack on
  the backgrounded tab); the element box is re-read immediately before
  each click, with at most 1 retry per target.
- #btn-alert dialog: up to 3 rounds; each round re-activates the tab
  (D-007), flushes stale events, clicks, tries
  Page.handleJavaScriptDialog(accept), then reads #log — success is the
  EV|btn-alert|ok line, whether the dialog was accepted via CDP or
  auto-dismissed. Never call js() while a dialog may be open (renderer
  blocks, ~5 s hang) — the log is read only after the accept attempt.
  Each round records visibilityState so a hidden-tab swallow is visible.
- #slow-region starts as the truthy string "loading..." -> poll for the
  exact text "SLOW OK", never for truthiness.

Prints "VERIFY_SITE OK (n=11)" and exits 0 on success; on any failure
prints "VERIFY_SITE FAIL: <step> <detail>" and exits 1.
"""
import json
import sys
import time
import traceback

SITE = "http://127.0.0.1:8811/"


def fail(step, why):
    print("VERIFY_SITE FAIL: %s — %s" % (step, why))
    sys.exit(1)


def log_text():
    return js("document.getElementById('log').textContent")


def line_in_log(event_id, text):
    return ("EV|%s|ok" % event_id) in (text or "")


def wait_log(event_id, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if line_in_log(event_id, log_text()):
            return True
        time.sleep(0.2)
    return False

def box_of(selector):
    """Viewport-space center of selector's box, or None."""
    r = js(
        "(()=>{const e=document.querySelector(%s);if(!e)return null;"
        "const b=e.getBoundingClientRect();"
        "return JSON.stringify({x:b.x+b.width/2,y:b.y+b.height/2,"
        "w:b.width,h:b.height});})()" % json.dumps(selector))
    if not r:
        return None
    try:
        return json.loads(r)
    except ValueError:
        return None


def click_sel(selector, step, verify=None, timeout=3.0):
    """Scroll into view, re-read the box, click its center; <=1 retry
    per target. `verify` (optional) is polled for `timeout` after the
    click; a failed verify triggers one re-read + re-click."""
    for attempt in (0, 1):
        if attempt:
            # D-007: a deactivated tab silently swallows coordinate clicks
            # (sent but never delivered) — activation can be lost mid-run
            # (observed live in regression runs) — re-activate before retry.
            activate_tab(current_tab())
            time.sleep(0.15)
        js("(()=>{const e=document.querySelector(%s);"
           "if(e){e.scrollIntoView({block:'center',inline:'center'});}})()"
           % json.dumps(selector))
        time.sleep(0.1)
        d = box_of(selector)
        if not d or d["w"] <= 0 or d["h"] <= 0 or d["x"] <= 0 or d["y"] <= 0:
            if attempt == 1:
                fail(step, "no visible box for %s" % selector)
            time.sleep(0.2)
            continue
        click_at_xy(d["x"], d["y"])
        if verify is None:
            return
        deadline = time.time() + timeout
        while time.time() < deadline:
            if verify():
                return
            time.sleep(0.2)
    fail(step, "click had no effect on %s" % selector)


def poll(fn, timeout=3.0, interval=0.2):
    """Poll fn() until truthy; returns the value or None."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(interval)
    return None


def frame_line_wait(js_expr, target_id, event_id, timeout=3.0):
    """Poll a frame-target expression for EV|<event_id>|ok."""
    def check():
        kw = {"target_id": target_id} if target_id else {}
        return line_in_log(event_id, js(js_expr, **kw))
    return bool(poll(check, timeout))


def find_frame_id(url_substr):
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
        return walk(cdp("Page.getFrameTree")["frameTree"])
    except Exception:
        return None


def frame_ctx_eval(ctx, expression):
    """Evaluate an expression inside a frame's isolated world; str value."""
    r = cdp("Runtime.evaluate", expression=expression, contextId=ctx,
            returnByValue=True)
    return r.get("result", {}).get("value")


def main():
    # 1. goto + wait_for_load; body.dataset.ready == "1"
    goto_url(SITE)
    # The daemon's dedicated tab is created in the background; CDP mouse
    # events do not register on it until it is active (verified live:
    # click_at_xy no-ops on the hidden tab, lands after activate_tab).
    activate_tab(current_tab())
    if not wait_for_load(timeout=10):
        fail("step1-load", "readyState != complete within 10 s")
    ready = js("document.body.dataset.ready")
    if ready != "1":
        fail("step1-load", "body.dataset.ready=%r" % ready)
    print("OK step1-load")

    # 2. #btn-delayed must NOT be present immediately (~1.2 s injection)
    if js("!!document.getElementById('btn-delayed')"):
        fail("step2-delayed-absent", "#btn-delayed already present at load")
    print("OK step2-delayed-absent")

    # 3. ...and it appears within 3 s
    if not wait_for_element("#btn-delayed", timeout=3.0):
        fail("step3-delayed-present", "#btn-delayed never appeared within 3 s")
    print("OK step3-delayed-present")

    # 4. #btn-text: label exactly 'Save changes'; box-center click; log it
    if js("document.getElementById('btn-text').textContent.trim()") != "Save changes":
        fail("step4-btn-text", "label is not exactly 'Save changes'")
    click_sel("#btn-text", "step4-btn-text",
              lambda: line_in_log("btn-text", log_text()))
    print("OK step4-btn-text")

    # 5. same-origin frame: no CDP target -> drive via parent contentDocument
    child_ready = poll(lambda: js(
        "(()=>{const f=document.getElementById('iframe-same');"
        "const d=f&&f.contentDocument;"
        "return !!(d&&d.getElementById('child-btn')&&d.getElementById('child-log'));})()"),
        timeout=5.0)
    if not child_ready:
        fail("step5-frame-same", "child document never ready inside #iframe-same")
    js("document.getElementById('iframe-same')"
       ".contentDocument.getElementById('child-btn').click()")
    if not frame_line_wait(
            "document.getElementById('iframe-same')"
            ".contentDocument.getElementById('child-log').textContent",
            None, "child-btn"):
        fail("step5-frame-same", "no EV|child-btn|ok in child log")
    print("OK step5-frame-same")

    # 6. cross-origin frame: prefer the OOPIF target; when this Chrome
    #    exposes no iframe target, drive the subframe via an isolated world.
    wait_for_network_idle()
    tid = poll(lambda: iframe_target("8812"), timeout=3.0)
    if tid:
        js("document.getElementById('partner-btn').click()", target_id=tid)
        got = frame_line_wait(
            "document.getElementById('partner-log').textContent", tid, "partner-btn")
    else:
        fid = poll(lambda: find_frame_id("8812"), timeout=3.0)
        if not fid:
            fail("step6-frame-cross", "8812 subframe not found in the frame tree")
        ctx = cdp("Page.createIsolatedWorld", frameId=fid,
                   worldName="t202-verify")["executionContextId"]
        cdp("Runtime.evaluate",
            expression="document.getElementById('partner-btn').click()",
            contextId=ctx, returnByValue=True)
        got = bool(poll(lambda: line_in_log(
            "partner-btn",
            frame_ctx_eval(ctx,
                           "document.getElementById('partner-log').textContent"))))
    if not got:
        fail("step6-frame-cross", "no EV|partner-btn|ok in partner log")
    print("OK step6-frame-cross")

    # 7. open shadow: pierce via js, click #so-btn -> page log EV|so-btn|ok
    if not js("(()=>{const h=document.getElementById('shadow-open-host');"
               "return !!(h&&h.shadowRoot&&h.shadowRoot.getElementById('so-btn'));})()"):
        fail("step7-shadow", "#so-btn not reachable via open shadowRoot")
    js("document.getElementById('shadow-open-host')"
       ".shadowRoot.getElementById('so-btn').click()")
    if not wait_log("so-btn", timeout=3.0):
        fail("step7-shadow", "no EV|so-btn|ok in #log")
    print("OK step7-shadow")

    # 8. canvas: click center of #canvas-btn rect -> EV|canvas-btn|ok
    click_sel("#canvas-btn", "step8-canvas",
              lambda: line_in_log("canvas-btn", log_text()))
    print("OK step8-canvas")

    # 9. #slow-region becomes exactly 'SLOW OK' within 5 s (no reload)
    def slow_text():
        t = js("document.getElementById('slow-region').textContent")
        return t.strip() if isinstance(t, str) else None
    text = poll(lambda: "SLOW OK" if slow_text() == "SLOW OK" else None,
                timeout=5.0)
    if text != "SLOW OK":
        fail("step9-slow-region", "text=%r" % text)
    print("OK step9-slow-region")

    # 10. alert: click; an open dialog blocks the renderer, so the release
    #     half of click_at_xy can time out — that itself proves the click
    #     landed. The page logs EV|btn-alert|ok only after alert() returns,
    #     so success is the LOG LINE, whether the dialog was accepted via CDP
    #     or auto-dismissed. Rounds (max 3): re-activate (D-007 — a
    #     deactivated tab silently swallows coordinate clicks), flush stale
    #     events, click, try accept, then read #log (safe: no dialog can be
    #     open after the accept attempt). Round diagnostics
    #     (blocked/handled/visibilityState) are printed so a hidden-tab
    #     swallow is visible in the output.
    rounds = []
    ok10 = False
    for rnd in (1, 2, 3):
        activate_tab(current_tab())
        time.sleep(0.2)
        vis = js("document.visibilityState")
        drain_events()  # round-local: drop stale dialog/network events
        blocked = False
        try:
            click_sel("#btn-alert", "step10-alert")
        except Exception as e:
            if "Input.dispatchMouseEvent" not in str(e):
                raise
            blocked = True
            print("note: click_at_xy blocked by the open dialog (expected)")
        time.sleep(0.35)
        handled = False
        try:
            cdp("Page.handleJavaScriptDialog", accept=True)
            handled = True
        except Exception as e:
            if "No dialog is showing" not in str(e):
                raise
        if handled:
            time.sleep(0.3)
        if line_in_log("btn-alert", log_text()):
            rounds.append("r%d:ok(blocked=%s,handled=%s,vis=%s)"
                          % (rnd, blocked, handled, vis))
            ok10 = True
            break
        rounds.append("r%d:no-log(blocked=%s,handled=%s,vis=%s)"
                      % (rnd, blocked, handled, vis))
    if not ok10:
        fail("step10-alert", "no EV|btn-alert|ok after 3 rounds: "
             + "; ".join(rounds))
    print("OK step10-alert (%s)" % "; ".join(rounds))

    # 11. upload presence: both file inputs exist; hidden one is not rendered
    if not js("!!document.getElementById('upload-visible')"):
        fail("step11-upload", "#upload-visible missing")
    if not js("!!document.getElementById('upload-hidden')"):
        fail("step11-upload", "#upload-hidden missing")
    if not js("(()=>{const e=document.getElementById('upload-hidden');"
               "const cs=getComputedStyle(e);"
               "return cs.display==='none'||cs.visibility==='hidden'||!e.offsetParent;})()"):
        fail("step11-upload", "#upload-hidden is rendered despite display:none CSS")
    print("OK step11-upload")

    print("VERIFY_SITE OK (n=11)")
    sys.exit(0)


try:
    main()
except SystemExit:
    raise
except Exception:
    traceback.print_exc()
    fail("exception", traceback.format_exc().strip().splitlines()[-1])


