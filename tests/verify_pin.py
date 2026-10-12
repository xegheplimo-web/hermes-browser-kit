import os, sys; sys.path.insert(0, os.environ.get("BH_KIT_ROOT", os.path.abspath("kit"))); import bhkit
"""tests/verify_pin.py — T-211 session-pin harness verification.

Runner style (INTERFACES §1):

    bash scripts/bhkit-run.sh tests/verify_pin.py bhkit-t211

Shared-Chrome rules: creates ONLY its own data: tabs (background
Target.createTarget), closes ONLY those tabs, never touches tabs it did not
open. Each case prints ``OK <id>`` / ``FAIL <id> <detail>``; exit 0 only if
all pass; final ``VERIFY_PIN OK (n=<N>)``.
"""
import time
import urllib.parse

from bhkit import runtime, wait_until
from bhkit.session import ensure_pinned, pin_tab, pinned, unpin


def _h():
    return runtime.h()


def _data_url(marker):
    html = "<!doctype html><html><body>bhkit-t211 verify " + marker + "</body></html>"
    return "data:text/html;charset=utf-8," + urllib.parse.quote(html)


def _fresh_data_tab(marker):
    """Create a tab we own, attach to it, navigate to a data: page."""
    h = _h()
    tid = h.cdp("Target.createTarget", url="about:blank",
                background=True)["targetId"]
    h.switch_tab(tid)
    h.goto_url(_data_url(marker))
    wait_until("document.readyState==='complete'", timeout=8, interval=0.15)
    return tid


_STATE = {}
_RESULTS = []


def run(cid, fn):
    try:
        fn()
    except RuntimeError as e:
        # Transient daemon WS drop on a reused connection: the first call
        # raises cdp_disconnected once and the daemon reconnects right after.
        # Heal + retry ONCE; a real failure fails both attempts.
        if "cdp_disconnected" not in str(e):
            _RESULTS.append(False)
            print("FAIL %s %s: %s" % (cid, type(e).__name__, e)[:300], flush=True)
        else:
            time.sleep(1.0)
            try:
                _h().js("1")
            except Exception:
                pass
            try:
                fn()
            except Exception as e2:
                _RESULTS.append(False)
                print("FAIL %s %s: %s" % (cid, type(e2).__name__, e2)[:300], flush=True)
            else:
                _RESULTS.append(True)
                print("OK %s (retried after cdp_disconnected)" % cid, flush=True)
    except Exception as e:
        _RESULTS.append(False)
        print("FAIL %s %s: %s" % (cid, type(e).__name__, e)[:300], flush=True)
    else:
        _RESULTS.append(True)
        print("OK %s" % cid, flush=True)


def vp1_pin_current():
    h = _h()
    _STATE["orig"] = h.current_tab()["targetId"]
    tid = _fresh_data_tab("vp1")
    _STATE["tid1"] = tid
    rec = pin_tab()
    assert rec.get("pinned") is True, rec
    assert rec.get("targetId") == tid, (rec, tid)
    back = pinned()
    assert isinstance(back, dict), back
    for key in ("targetId", "url", "ts"):
        assert back.get(key), (key, back)
    assert "data:" in (back.get("url") or ""), back
    st = ensure_pinned()
    assert st.get("ok") is True and st.get("drifted") is False, st
    try:
        with open(os.path.join(runtime._workspace(), "bhkit-pin.json"),
                  "r", encoding="utf-8") as f:
            print("PINFILE " + f.read().strip(), flush=True)
    except OSError as e:
        raise AssertionError("pin file missing after pin_tab: %s" % e)


def vp2_drift():
    h = _h()
    tid1 = _STATE["tid1"]
    tid2 = _fresh_data_tab("vp2")
    _STATE["tid2"] = tid2
    assert h.current_tab()["targetId"] == tid2
    st = ensure_pinned()
    assert st.get("ok") is True and st.get("drifted") is True, st
    assert h.current_tab()["targetId"] == tid1, h.current_tab()
    h.close_tab(tid2)  # ours only


def vp3_url_find():
    h = _h()
    rec = pin_tab(url_substr="data:")
    assert rec.get("pinned") is True, rec
    tabs = h.list_tabs()
    ids = {t.get("targetId") for t in tabs}
    assert rec.get("targetId") in ids, (rec.get("targetId"), len(ids))
    match = next(t for t in tabs if t.get("targetId") == rec["targetId"])
    assert "data:" in (match.get("url") or ""), match
    pin_tab(target_id=_STATE["tid1"])  # restore our own pin for vp4


def vp4_gone():
    h = _h()
    h.close_tab(_STATE["tid1"])  # ONLY the tab this script created
    st = ensure_pinned()
    assert st == {"ok": False, "reason": "gone"}, st


def vp5_unpin():
    r = unpin()
    assert r == {"ok": True, "removed": True}, r
    assert pinned() is None
    st = ensure_pinned()
    assert st == {"ok": False, "reason": "no-pin"}, st
    try:
        _h().switch_tab(_STATE["orig"])  # leave the daemon session at home
    except Exception:
        pass


def main():
    run("vp1-pin-current", vp1_pin_current)
    run("vp2-drift", vp2_drift)
    run("vp3-url-find", vp3_url_find)
    run("vp4-gone", vp4_gone)
    run("vp5-unpin", vp5_unpin)
    n = sum(1 for ok in _RESULTS if ok)
    if n == len(_RESULTS) and _RESULTS:
        print("VERIFY_PIN OK (n=%d)" % n, flush=True)
        return 0
    print("VERIFY_PIN FAILED (%d/%d passed)" % (n, len(_RESULTS)), flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
