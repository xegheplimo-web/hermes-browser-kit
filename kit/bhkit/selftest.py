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
import time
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
    download,
    find,
    get_state,
    read_text,
    shadow_click,
    shadow_query,
    type_into,
    upload,
    wait_for_tab,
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

# Covered-center page: #cov is a fixed button sitting under a taller fixed
# overlay (z-index 9 > 1) — elementFromPoint at its center never reaches it and
# scrollIntoView cannot help (both fixed). #s2 is an SVG at 0x0: zero-size box,
# and SVG elements have no .click() — the synthetic pointer path must handle both.
_PAGE_COVERED = """<!doctype html><html><body style="margin:0">
<div style="position:fixed;top:0;left:0;right:0;height:120px;z-index:9;background:rgba(0,0,0,0.02)"></div>
<button id="cov" onclick="window._cov=(window._cov||0)+1"
        style="position:fixed;top:40px;left:30px;z-index:1">Covered me</button>
<svg id="s2" width="0" height="0"></svg>
<script>
document.getElementById('s2').addEventListener('click',function(){window._sfired=1;});
</script>
</body></html>"""

# M1 upload page: a visible input, a hidden input, and a hidden input wrapped
# in a <label> (the classic custom-button pattern). Each change handler records
# the received filename so the case can assert the page really saw it.
_PAGE_UPLOAD = """<!doctype html><html><body style="margin:40px">
<input id="uf" type="file" onchange="window._un=(this.files[0]||{}).name||''">
<input id="uh" type="file" style="display:none" onchange="window._hn=(this.files[0]||{}).name||''">
<label id="lab">pick<input id="ui" type="file" style="display:none"></label>
</body></html>"""

# M1 shadow page (static test fixture — innerHTML carries only literal markup,
# no user input): open + closed roots, each with a button that bumps a page
# global (same JS realm — reachable from inside a closed root too).
_PAGE_SHADOW = """<!doctype html><html><body style="margin:40px">
<div id="so-host"></div><div id="sc-host"></div>
<script>
(function(){
  var so=document.getElementById('so-host').attachShadow({mode:'open'});
  so.innerHTML='<button id="so-b">open btn</button>';
  so.getElementById('so-b').addEventListener('click',function(){window._so=(window._so||0)+1;});
  var sc=document.getElementById('sc-host').attachShadow({mode:'closed'});
  sc.innerHTML='<button id="sc-b">closed btn</button>';
  sc.getElementById('sc-b').addEventListener('click',function(){window._sc=(window._sc||0)+1;});
})();
</script></body></html>"""

# M1 download page: clicking #dl creates a blob URL + a temporary anchor with
# download="hello.txt" and clicks it (the same pattern the T-202 site uses).
_PAGE_DL = """<!doctype html><html><body style="margin:40px">
<a id="dl" href="#" download="hello.txt">blob dl</a>
<script>
document.getElementById('dl').addEventListener('click',function(e){
  e.preventDefault();
  var b=new Blob(['hello from bhkit blob'],{type:'text/plain'});
  var a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='hello.txt';
  document.body.appendChild(a);a.click();
  setTimeout(function(){URL.revokeObjectURL(a.href);a.remove();},1000);
});
</script></body></html>"""

# M3 partially-covered page (§2.9): a SIBLING overlay covers only the
# central region of #pc (x in [20%,80%], y in [25%,75%] of the button) — the
# center hit-test reaches the overlay but edge/corner points reach the
# button, so the clean-point scan must find a real click point.
_PAGE_PART_COVER = """<!doctype html><html><body style="margin:0">
<div style="position:relative;display:inline-block;margin:40px">
  <button id="pc" onclick="window._pc=(window._pc||0)+1" style="width:140px;height:44px">partial</button>
  <div style="position:absolute;left:20%;top:25%;width:60%;height:50%;background:rgba(0,0,0,.06);z-index:5"></div>
</div>
</body></html>"""


def run_selftest():
    cases = {}
    trace_base = len(_trace_lines())

    def run(name, fn):
        def _attempt():
            fn()
        try:
            _attempt()
        except RuntimeError as e:
            # Transient daemon WS drop: a reused daemon can meet a stale
            # connection whose FIRST call raises cdp_disconnected; the daemon
            # reconnects right after. Heal + retry ONCE (a real failure fails
            # both attempts, so the gate stays meaningful).
            if "cdp_disconnected" not in str(e):
                cases[name] = "FAIL:" + f"{type(e).__name__}: {e}"[:170]
            else:
                time.sleep(1.0)
                try:
                    _h().js("1")
                except Exception:
                    pass
                try:
                    _attempt()
                except Exception as e2:
                    cases[name] = "FAIL:" + f"{type(e2).__name__}: {e2}"[:170]
                else:
                    cases[name] = "PASS"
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
        clicks = _h().js("window._clicks||0")
        if clicks < 1:
            # T-271: name selector, rect, elementFromPoint at center, attempts
            diag = _h().js(
                "(()=>{const e=document.getElementById('rb');"
                "const r=e?e.getBoundingClientRect():null;"
                "const cx=r?r.x+r.width/2:-1,cy=r?r.y+r.height/2:-1;"
                "const h=(cx>=0&&cy>=0)?document.elementFromPoint(cx,cy):null;"
                "const d=function(el){if(!el)return null;"
                "let s=(el.tagName||'?').toLowerCase();"
                "if(el.id)s+='#'+el.id;return s;};"
                "return JSON.stringify({sel:'#rb',"
                "rect:r?{x:r.x,y:r.y,w:r.width,h:r.height}:null,"
                "efp_at_center:d(h),clicks:window._clicks||0});})()"
            )
            raise AssertionError(
                "click never landed: selector=#rb attempts=%s via=%s "
                "diag=%s" % (res.get("attempts"), res.get("via"), diag))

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

    def c14_covered_fallback():
        # Old behavior: the real mouse click landed on the overlay (no handler)
        # and the verify never became true -> VerifyFailed. New behavior: the
        # covered center is detected via elementFromPoint and the click is
        # synthesized on the target (via="js", covered=True).
        _go(_PAGE_COVERED)
        res = click("#cov", verify="window._cov>=1")
        assert res["ok"], res
        assert res["via"] == "js", res
        assert res.get("covered") is True, res
        assert _h().js("window._cov||0") >= 1

    def c15_svg_zero_box():
        # Zero-size SVG: no box for a mouse click and no .click() method —
        # bhActivate must dispatch the synthetic pointer/mouse sequence
        # without raising (old code: TypeError "e.click is not a function").
        _go(_PAGE_COVERED)
        res = click("#s2", verify="window._sfired===1")
        assert res["ok"], res
        assert res.get("via") == "js", res

    def c16_upload_visible():
        import tempfile
        _go(_PAGE_UPLOAD)
        d = tempfile.mkdtemp(prefix="bhkit-selftest-")
        p = os.path.join(d, "bhkit-up.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("hello upload")
        res = upload("#uf", p)
        assert res["ok"] and res["files"] == ["bhkit-up.txt"], res
        # the page's change handler must have run with the same name
        assert _h().js("window._un") == "bhkit-up.txt"

    def c17_upload_label_hidden():
        import tempfile
        _go(_PAGE_UPLOAD)
        d = tempfile.mkdtemp(prefix="bhkit-selftest-")
        p = os.path.join(d, "bhkit-lab.txt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("hello label")
        # target = the wrapping <label>; the hidden input inside it must
        # receive the file (custom upload-button pattern)
        res = upload("#lab", p)
        assert res["ok"] and res["files"] == ["bhkit-lab.txt"], res
        # direct hidden input too — no visibility required
        res2 = upload("#uh", p)
        assert res2["ok"], res2
        assert _h().js("window._hn") == "bhkit-lab.txt"

    def c18_wait_for_tab():
        _go(_PAGE_BUTTONS)
        before = [t["targetId"] for t in _h().list_tabs(include_chrome=False)]
        # background=True so the daemon's session stays on the data: page
        tid = _h().cdp("Target.createTarget", url="about:blank",
                       background=True)["targetId"]
        try:
            # A daemon-held about:blank tab can surface as "new" (reconnect,
            # foreign session) — keep scanning, skipping strangers, until OUR
            # targetId appears (bounded by the same 6 s budget).
            seen = list(before)
            deadline = time.time() + 6
            found = None
            while time.time() < deadline:
                t = wait_for_tab(exclude=seen,
                                 timeout=max(1, int(deadline - time.time())))
                if t["targetId"] == tid:
                    found = t
                    break
                if t["targetId"] not in seen:
                    seen.append(t["targetId"])
            assert found is not None,                 "our new tab never matched (%d other new tab(s) seen)" % (
                    len(seen) - len(before))
        finally:
            _h().cdp("Target.closeTarget", targetId=tid)

    def c19_shadow_open():
        _go(_PAGE_SHADOW)
        q = shadow_query("#so-host", "#so-b")
        assert q["found"] and q["via"] == "open", q
        res = shadow_click("#so-host", "#so-b", verify="window._so>=1")
        assert res["ok"] and res["via"] == "open", res

    def c20_shadow_closed():
        # Closed root: page JS sees host.shadowRoot === null; the CDP DOM
        # domain (getDocument pierce=True) still models the root, so the
        # inner node is resolvable and clickable via its box.
        _go(_PAGE_SHADOW)
        q = shadow_query("#sc-host", "#sc-b")
        assert q["found"] and q["via"] == "cdp", q
        res = shadow_click("#sc-host", "#sc-b", verify="window._sc>=1")
        assert res["ok"] and res["via"] == "cdp", res

    def c21_download_blob():
        import tempfile
        _go(_PAGE_DL)
        d = tempfile.mkdtemp(prefix="bhkit-selftest-dl-")
        res = download("#dl", save_dir=d, timeout=15)
        assert res["ok"], res
        assert res["name"] == "hello.txt", res
        with open(res["path"], "r", encoding="utf-8") as f:
            body = f.read()
        assert "hello from bhkit blob" in body, body

    def c22_partial_cover():
        # Center covered, edges clean: the scan must find a real click point
        # inside the button (via="mouse", scan.used=True, point inside box).
        _go(_PAGE_PART_COVER)
        res = click("#pc", verify="window._pc>=1")
        assert res["ok"], res
        assert res["via"] == "mouse", res
        assert res.get("covered") is True, res
        assert res["scan"]["used"] is True, res
        assert res["scan"]["candidates"] >= 1, res
        p = res["point"]
        b = res["box"]
        assert b["x"] <= p["x"] <= b["x"] + b["w"], res
        assert b["y"] <= p["y"] <= b["y"] + b["h"], res
        assert _h().js("window._pc||0") >= 1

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
    run("c14_covered_fallback", c14_covered_fallback)
    run("c15_svg_zero_box", c15_svg_zero_box)
    run("c16_upload_visible", c16_upload_visible)
    run("c17_upload_label_hidden", c17_upload_label_hidden)
    run("c18_wait_for_tab", c18_wait_for_tab)
    run("c19_shadow_open", c19_shadow_open)
    run("c20_shadow_closed", c20_shadow_closed)
    run("c21_download_blob", c21_download_blob)
    run("c22_partial_cover", c22_partial_cover)

    # M2 module cases (§2.6–§2.8 convention): each module may expose
    # selftest_cases() -> {name: callable}; callables run inside the harness and
    # raise on failure. Names must be globally unique (prefixes o_/x_/s_).
    import importlib as _il
    for _mod_name in ("bhkit.observe", "bhkit.intercept", "bhkit.session",
                      "bhkit.lease", "bhkit.action_guard"):
        try:
            _mod = _il.import_module(_mod_name)
        except ImportError:
            continue
        _hook = getattr(_mod, "selftest_cases", None)
        if not callable(_hook):
            continue
        try:
            _extra = _hook() or {}
        except Exception as _e:  # a broken hook must not kill the whole run
            _nm = "module:" + _mod_name
            cases[_nm] = "FAIL:" + f"{type(_e).__name__}: {_e}"[:150]
            print(f"{_nm:<28}{cases[_nm]}", flush=True)
            continue
        for _cn, _cf in _extra.items():  # pyright: ignore[reportAttributeAccessIssue]
            run(_cn, _cf)

    return {"cases": cases, "ok": all(v == "PASS" for v in cases.values())}


if __name__ == "__main__":
    result = run_selftest()
    passed = sum(1 for v in result["cases"].values() if v == "PASS")
    print(f"--- {passed}/{len(result['cases'])} cases passed ---")
    print("SELFTEST OK" if result["ok"] else "SELFTEST FAILED")
    sys.exit(0 if result["ok"] else 1)
