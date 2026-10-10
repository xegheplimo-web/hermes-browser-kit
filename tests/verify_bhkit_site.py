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
- Never mouseMoved/mouseWheel — bhkit itself only presses/releases, and this
  snippet scrolls via js("window.scrollTo(...)") (D-007).
- app.js sets NO window.__rerendered flag: #btn-rerender just replaces #panel
  and appends EV|btn-rerender|ok to #log — so b4/b5 verify through #log.
- bhkit's wait_gone returns None on success (§2.3 freezes it as `-> None`);
  the task brief said "returns True" — both are accepted in b9. Note the
  frozen signature takes a JS EXPRESSION (truthy = still present), not a
  selector — a bare `#id` is a JS private-field SyntaxError, so b9 waits on
  `!!document.getElementById(...)` instead.

Prints one "OK <id>" / "FAIL <id> <detail>" line per case, then
"BHKIT_SITE OK (n=<N>)" when every case passed. Exit 0 only when ALL pass.
"""
import json
import os
import sys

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
    res = bhkit.click_text("Save changes", verify=verify_log("btn-text"))
    if not res.get("ok"):
        raise AssertionError("click_text returned %r" % (res,))
    if res.get("via") != "mouse":
        raise AssertionError("click_text via=%r (expected 'mouse')" % res.get("via"))


def c4_click_css():
    # app.js has no JS flag on rerender -> verify through #log (card-blessed).
    res = bhkit.click("#btn-rerender", verify=verify_log("btn-rerender"))
    if not res.get("ok"):
        raise AssertionError("click returned %r" % (res,))
    if res.get("via") != "mouse":
        raise AssertionError("click via=%r (expected 'mouse')" % res.get("via"))


def c5_storm():
    base = log_count()
    if not isinstance(base, int):
        raise AssertionError("log_count() -> %r (not an int)" % (base,))
    r1 = bhkit.click("#btn-rerender",
                     verify="document.querySelectorAll('#log li').length>%d" % base)
    if not r1.get("ok"):
        raise AssertionError("storm click 1 returned %r" % (r1,))
    r2 = bhkit.click("#btn-rerender",
                     verify="document.querySelectorAll('#log li').length>%d" % (base + 1))
    if not r2.get("ok"):
        raise AssertionError("storm click 2 returned %r" % (r2,))


def c6_overlay():
    js("window.scrollTo(0,600)")  # JS scroll only — never mouseWheel (D-007)
    res = bhkit.click("#overlay-btn", verify=verify_log("overlay-btn"))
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
    res = bhkit.type_into("#t204-q", "x", submit=True)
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
