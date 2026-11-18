"""bhkit session — tab-drift guard for shared/multi-session Chrome (INTERFACES §2.8).

The pinned tab persists across calls/snippets in
``$BH_AGENT_WORKSPACE/bhkit-pin.json``.

Advisory guard, NOT a lock: pinning records a tab id; it cannot stop another
session (or the user) from navigating, switching, or closing that tab. These
helpers only detect drift and switch back on request.

Import-safe: stdlib only at import time; all harness access is lazy via
``runtime.h()`` at call time (INTERFACES §2.1).
"""

import json
import os
import tempfile
import time

from . import runtime
from .core import TargetNotFound

__all__ = ["pin_tab", "pinned", "ensure_pinned", "unpin"]

_PIN_NAME = "bhkit-pin.json"


def _pin_path():
    return os.path.join(runtime._workspace(), _PIN_NAME)


def _write_pin(record):
    """Persist the pin record atomically (temp file + os.replace)."""
    path = _pin_path()
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix="bhkit-pin-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _record(target_id, url, title):
    return {
        "targetId": target_id,
        "url": url or "",
        "title": title or "",
        "ts": time.time(),
    }


def _find_tab(target_id=None, url_substr=None):
    """Resolve a tab from harness data.

    target_id → the page target with that id (list_tabs first, raw
    Target.getTargets as fallback); url_substr → first list_tabs() entry
    whose URL contains the substring. None when nothing matches.
    """
    h = runtime.h()
    try:
        tabs = h.list_tabs()
    except Exception:
        tabs = []
    if target_id is not None:
        for t in tabs:
            if t.get("targetId") == target_id or t.get("target_id") == target_id:
                return _record(target_id, t.get("url"), t.get("title"))
        try:
            infos = h.cdp("Target.getTargets").get("targetInfos", [])
        except Exception:
            infos = []
        for t in infos:
            if t.get("type") == "page" and t.get("targetId") == target_id:
                return _record(target_id, t.get("url"), t.get("title"))
        return None
    if url_substr is not None:
        for t in tabs:
            if url_substr in (t.get("url") or ""):
                tid = t.get("targetId") or t.get("target_id")
                return _record(tid, t.get("url"), t.get("title"))
        return None
    return None


def pin_tab(target_id=None, url_substr=None, activate=False):
    """Pin a tab as this run's home tab and persist it.

    target_id → that tab; url_substr → first list_tabs() match; neither →
    the harness current tab (runtime.h().current_tab()). Persists
    {"targetId","url","title","ts"} and returns it plus {"pinned": True}.
    Raises TargetNotFound when nothing matches. activate=True also makes it
    the visible Chrome tab.
    """
    h = runtime.h()
    if target_id is None and url_substr is None:
        cur = h.current_tab()
        rec = _record(cur.get("targetId"), cur.get("url"), cur.get("title"))
        if not rec["targetId"]:
            raise TargetNotFound("pin_tab: harness current tab has no targetId")
    else:
        rec = _find_tab(target_id=target_id, url_substr=url_substr)
        if rec is None:
            raise TargetNotFound(
                "pin_tab: no tab for "
                + (
                    "target_id=%r" % (target_id,)
                    if target_id is not None
                    else "url_substr=%r" % (url_substr,)
                )
            )
    _write_pin(rec)
    if activate:
        h.activate_tab(rec["targetId"])
    return dict(rec, pinned=True)


def pinned():
    """Return the persisted pin record, or None when no pin exists.

    A missing or unreadable/corrupt pin file reads as None — never raises.
    """
    try:
        with open(_pin_path(), "r", encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or not rec.get("targetId"):
        return None
    return rec


def _target_gone(h, target_id):
    """True when no page target with target_id exists (raw CDP view)."""
    try:
        infos = h.cdp("Target.getTargets").get("targetInfos", [])
    except Exception:
        try:
            tabs = h.list_tabs()
        except Exception:
            raise
        return all(
            t.get("targetId") != target_id and t.get("target_id") != target_id
            for t in tabs
        )
    return all(
        not (t.get("type") == "page" and t.get("targetId") == target_id)
        for t in infos
    )


def ensure_pinned(activate=False):
    """Switch back to the pinned tab when drifted; never raises on drift/gone.

    No pin → {"ok": False, "reason": "no-pin"}; pinned target gone →
    {"ok": False, "reason": "gone"}; current tab ≠ pinned → switch_tab
    (+activate) → {"ok": True, "drifted": True}; already there →
    {"ok": True, "drifted": False}.
    """
    rec = pinned()
    if rec is None:
        return {"ok": False, "reason": "no-pin"}
    tid = rec.get("targetId")
    if not tid:
        return {"ok": False, "reason": "no-pin"}
    h = runtime.h()
    if _target_gone(h, tid):
        return {"ok": False, "reason": "gone"}
    try:
        cur = h.current_tab()
    except Exception:
        cur = {}
    cur_id = cur.get("targetId") if isinstance(cur, dict) else None
    if cur_id == tid:
        return {"ok": True, "drifted": False}
    try:
        h.switch_tab(tid, activate=activate)
    except Exception:
        if _target_gone(h, tid):
            return {"ok": False, "reason": "gone"}
        raise
    return {"ok": True, "drifted": True}


def unpin():
    """Remove the persisted pin. {"ok": True, "removed": bool}.

    A missing pin file is not an error (removed=False).
    """
    try:
        os.remove(_pin_path())
    except FileNotFoundError:
        return {"ok": True, "removed": False}
    return {"ok": True, "removed": True}


def selftest_cases():
    """Harness selftest hook (INTERFACES §2.6 convention): s_* cases.

    s1: pin/ensure round-trip on the daemon's own data: tab.
    s2: drift + gone/unpin flow on a tab this module creates (and closes).
    Lower-bound tolerant: structural asserts only, no timing thresholds.
    """
    import urllib.parse

    def _data_url(marker):
        html = "<!doctype html><html><body>bhkit-t211 selftest " + marker + "</body></html>"
        return "data:text/html;charset=utf-8," + urllib.parse.quote(html)

    def _wait_until(pred, timeout=2.0, interval=0.05):
        """Poll pred() until truthy or the deadline; True on convergence.

        Tab switches and closes settle asynchronously over CDP, so a state
        read right after one can still observe the pre-change world. Bounded:
        deadline + interval, never an open-ended sleep.
        """
        deadline = time.time() + timeout
        while True:
            try:
                if pred():
                    return True
            except Exception:
                pass
            if time.time() >= deadline:
                return False
            time.sleep(interval)

    def _cur_tab(h):
        """h.current_tab() that never raises; None on any failure."""
        try:
            cur = h.current_tab()
        except Exception:
            return None
        return cur if isinstance(cur, dict) else None

    def _current_is(h, tid):
        cur = _cur_tab(h)
        return cur is not None and cur.get("targetId") == tid

    def s1_pin_roundtrip():
        h = runtime.h()
        h.goto_url(_data_url("s1"))
        # goto_url returns after Page.navigate is issued, not after the
        # navigation commits — wait until the page is ready AND the daemon
        # reports its URL, so pin_tab() records the data: tab (not "").
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                ready = h.js("document.readyState") == "complete"
                url = (h.current_tab().get("url") or "")
                if ready and url:
                    break
            except Exception:
                pass
            time.sleep(0.15)
        rec = pin_tab()
        assert rec.get("pinned") is True, rec
        cur = h.current_tab()
        assert rec.get("targetId") == cur.get("targetId"), (rec, cur)
        assert rec.get("url"), rec
        assert isinstance(rec.get("ts"), (int, float)), rec
        back = pinned()
        assert isinstance(back, dict), back
        assert back.get("targetId") == rec["targetId"], back
        assert back.get("url"), back
        assert isinstance(back.get("ts"), (int, float)), back
        assert ensure_pinned() == {"ok": True, "drifted": False}
        assert unpin() == {"ok": True, "removed": True}
        assert pinned() is None

    def s2_gone_unpin():
        h = runtime.h()
        cur0 = _cur_tab(h)
        assert cur0 and cur0.get("targetId"), \
            "s2 start: harness has no current tab: %r" % (cur0,)
        orig = cur0["targetId"]
        tid = h.cdp("Target.createTarget", url="about:blank",
                    background=True)["targetId"]
        try:
            h.switch_tab(tid)
            assert _wait_until(lambda: _current_is(h, tid)), \
                "switch_tab(%s) never became current: %r" % (tid, _cur_tab(h))
            h.goto_url(_data_url("s2"))
            rec = pin_tab()
            assert rec["targetId"] == tid, (rec, tid)
            h.switch_tab(orig)
            assert _wait_until(lambda: _current_is(h, orig)), \
                "switch_tab(%s) never became current: %r" % (orig, _cur_tab(h))
            got = ensure_pinned()
            assert got == {"ok": True, "drifted": True}, \
                "ensure_pinned on drift: got=%r rec=%r tid=%r current=%r" % (
                    got, rec, tid, _cur_tab(h))
            assert _wait_until(lambda: _current_is(h, tid)), \
                "ensure_pinned never re-attached to %s: %r" % (tid, _cur_tab(h))
            h.switch_tab(orig)
            assert _wait_until(lambda: _current_is(h, orig)), \
                "switch_tab(%s) never became current: %r" % (orig, _cur_tab(h))
            h.close_tab(tid)
            closed = tid
            assert _wait_until(lambda: _target_gone(h, closed)), \
                "target %s still in Target.getTargets 2s after close_tab" % closed
            tid = None
            got = ensure_pinned()
            assert got == {"ok": False, "reason": "gone"}, \
                "ensure_pinned after close_tab(%s): got=%r pinned=%r current=%r" % (
                    closed, got, pinned(), _cur_tab(h))
            res = unpin()
            assert res == {"ok": True, "removed": True}, \
                "unpin after gone: res=%r pinned=%r" % (res, pinned())
            assert pinned() is None, \
                "pin file still present after unpin: %r" % (pinned(),)
            got = ensure_pinned()
            assert got == {"ok": False, "reason": "no-pin"}, \
                "ensure_pinned after unpin: got=%r" % (got,)
        finally:
            if tid is not None:
                try:
                    h.close_tab(tid)
                except Exception:
                    pass
            try:
                h.switch_tab(orig)
            except Exception:
                pass

    return {"s1_pin_roundtrip": s1_pin_roundtrip, "s2_gone_unpin": s2_gone_unpin}
