"""bhkit live selftest — runs inside browser-harness via scripts/bhkit-run.sh.

    bash scripts/bhkit-run.sh kit/bhkit/selftest.py bhkit-core

Runs as a code snippet exec'd by ``python -m browser_harness.run``; it
bootstraps bhkit onto sys.path itself. Pages are self-contained ``data:`` URLs.
``run_selftest()`` returns {"cases": {name: "PASS"|"FAIL:<why>"}, "ok": bool};
as __main__ it prints a compact table and exits 0/1.
"""
import json
import os
import sys
import urllib.parse

def _bootstrap():
    # BH_KIT_ROOT arrives via a bash `pwd` ("/e/..." on Windows git-bash) —
    # normalize it; fall back to <cwd>/kit as well.
    cands = []
    for c in (os.environ.get("BH_KIT_ROOT"), os.path.abspath("kit")):
        if not c:
            continue
        if os.name == "nt" and len(c) > 3 and c[0] == "/" and c[2] == "/" and c[1].isalpha():
            c = c[1].upper() + ":" + c[2:]
        if c not in cands:
            cands.append(c)
    sys.path[:0] = [c for c in cands if c not in sys.path]


_bootstrap()

import bhkit  # noqa: E402
from bhkit import (  # noqa: E402
    BhkitError,
    VerifyFailed,
    WaitTimeout,
    click,
    click_text,
    find,
    get_state,
    read_text,
    type_into,
    wait_gone,
    wait_stable,
    wait_until,
)
from bhkit import runtime  # noqa: E402


def _h():
    return runtime.h()


def _go(html):
    """Navigate the daemon's tab to a self-contained data: page."""
    url = "data:text/html;charset=utf-8," + urllib.parse.quote(html)
    _h().goto_url(url)
    wait_until("document.readyState==='complete'", timeout=8, interval=0.15)


def _trace_path():
    return os.path.join(runtime._workspace(), "bhkit-actions.jsonl")


def _trace_lines():
    try:
        with open(_trace_path(), "r", encoding="utf-8", errors="replace") as f:
            return f.readlines()
    except OSError:
        return []


_PAGE_BUTTONS = """<!doctype html><html><body style="margin:40px;font:16px sans-serif">
<button id="b1" onclick="window._clicked=(window._clicked||0)+1">Click me</button>
<button id="save" onclick="window._saved=1">Save changes</button>
</body></html>"""

_PAGE_RERENDER = """<!doctype html><html><body style="margin:40px">
<div id="panel"><button id="rb">R</button></div>
<script>
function bind(){var b=document.getElementById('rb');if(b)b.onclick=function(){window._clicks=(window._clicks||0)+1;};}
bind();
setInterval(function(){
  document.getElementById('panel').innerHTML='<button id="rb">R</button>';
  bind();
},150);
</script></body></html>"""

_PAGE_FORM = """<!doctype html><html><body style="margin:40px">
<input id="inp" value="">
<input id="pre" value="OLD">
<form id="f" onsubmit="window._submitted=1;return false">
<input id="f-in" name="q" value=""></form>
</body></html>"""

_PAGE_GONE = """<!doctype html><html><body>
<div id="tmp">transient</div>
<script>setTimeout(function(){var e=document.getElementById('tmp');if(e)e.remove();},400);</script>
</body></html>"""


def run_selftest():
    cases = {}
    trace_base = len(_trace_lines())

    def run(name, fn):
        try:
            fn()
        except Exception as e:
            cases[name] = "FAIL:" + f"{type(e).__name__}: {e}"[:170]
        else:
            cases[name] = "PASS"
        print(f"{name:<28}{cases[name]}", flush=True)

    def c1_wait_truthy():
        _go(_PAGE_BUTTONS)
        v = wait_until("40+2", timeout=3)
        assert v == 42, f"expected 42, got {v!r}"
        v2 = wait_until(lambda: True, timeout=2)
        assert v2 is True

    def c2_wait_timeout():
        assert issubclass(WaitTimeout, BhkitError)
        _h().goto_url("about:blank")
        try:
            wait_until("false", timeout=0.6, interval=0.1, message="never-true")
        except WaitTimeout as e:
            msg = str(e)
            assert "never-true" in msg and "last=" in msg and "at " in msg, msg
        else:
            raise AssertionError("WaitTimeout not raised")

    def c3_gone_and_stable():
        _go(_PAGE_GONE)
        wait_gone("!!document.getElementById('tmp')", timeout=5, interval=0.1)
        assert _h().js("!document.getElementById('tmp')") is True
        wait_stable(quiet=0.5, timeout=6)

    def c4_find():
        _go(_PAGE_BUTTONS)
        by_css = find(css="#b1")
        assert len(by_css) == 1 and by_css[0]["tag"] == "button", by_css
        for k in ("tag", "text", "x", "y", "w", "h", "visible", "disabled", "hint"):
            assert k in by_css[0], f"missing key {k}"
        by_text = find(text="Click me")
        assert by_text and by_text[0]["hint"] == "#b1", by_text
        assert by_text[0]["visible"] is True
        assert find(text="Click me", exact=True)
        assert not find(text="Click m", exact=True)

    def c5_click_mouse():
        _go(_PAGE_BUTTONS)
        res = click("#b1", verify="window._clicked>=1")
        assert res["ok"] and res["via"] == "mouse", res
        assert res["attempts"] >= 1 and set(res["box"]) == {"x", "y", "w", "h"}
        assert _h().js("window._clicked") >= 1

    def c6_rerender_storm():
        _go(_PAGE_RERENDER)
        res = click("#rb", attempts=8, settle=0.05)
        assert res["ok"], res
        assert _h().js("window._clicks||0") >= 1, "click never landed"

    def c7_click_text():
        _go(_PAGE_BUTTONS)
        assert read_text("#save") == "Save changes"
        res = click_text("Save changes", verify="window._saved===1")
        assert res["ok"], res
        assert _h().js("window._saved") == 1

    def c8_type_into():
        _go(_PAGE_FORM)
        res = type_into("#inp", "hello bhkit")
        assert res["ok"], res
        assert _h().js("document.getElementById('inp').value") == "hello bhkit"

    def c9_clear_replaces():
        _go(_PAGE_FORM)
        type_into("#pre", "NEW")
        assert _h().js("document.getElementById('pre').value") == "NEW"

    def c10_submit():
        _go(_PAGE_FORM)
        type_into("#f-in", "x", submit=True)
        ok = wait_until("window._submitted===1", timeout=4)
        assert ok is True

    def c11_verify_failed():
        _go(_PAGE_BUTTONS)
        try:
            click("#b1", verify="window._never===1", attempts=2, timeout=0.5,
                  settle=0.05)
        except VerifyFailed:
            pass
        else:
            raise AssertionError("VerifyFailed not raised")

    def c12_get_state_missing():
        _go(_PAGE_BUTTONS)
        st = get_state("#nope")
        assert st["found"] is False and st["box"] is None, st
        st2 = get_state("#b1")
        assert st2["found"] is True and st2["visible"] is True, st2

    def c13_trace_lines():
        new = _trace_lines()[trace_base:]
        assert len(new) >= 8, f"only {len(new)} new trace lines"
        need = {"ts", "action", "target", "ok", "attempts", "duration", "url",
                "verify"}
        for ln in new:
            row = json.loads(ln)
            missing = need - set(row)
            assert not missing, f"{missing} in {ln[:120]}"

    run("c1_wait_until_truthy", c1_wait_truthy)
    run("c2_wait_timeout", c2_wait_timeout)
    run("c3_wait_gone_stable", c3_gone_and_stable)
    run("c4_find", c4_find)
    run("c5_click_mouse", c5_click_mouse)
    run("c6_rerender_storm", c6_rerender_storm)
    run("c7_click_text", c7_click_text)
    run("c8_type_into", c8_type_into)
    run("c9_clear_replaces", c9_clear_replaces)
    run("c10_submit_enter", c10_submit)
    run("c11_verify_failed", c11_verify_failed)
    run("c12_get_state_missing", c12_get_state_missing)
    run("c13_trace_jsonl", c13_trace_lines)

    return {"cases": cases, "ok": all(v == "PASS" for v in cases.values())}


if __name__ == "__main__":
    result = run_selftest()
    passed = sum(1 for v in result["cases"].values() if v == "PASS")
    print(f"--- {passed}/{len(result['cases'])} cases passed ---")
    print("SELFTEST OK" if result["ok"] else "SELFTEST FAILED")
    sys.exit(0 if result["ok"] else 1)
