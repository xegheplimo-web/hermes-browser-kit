"""bhkit runtime — lazy harness access, action trace, recorder bridge.

bhkit is imported from the workspace ``agent_helpers.py`` while
``browser_harness.helpers`` is still partially initialized (INTERFACES §2.1),
so nothing in this module may touch harness attributes at import time. All
harness access goes through :func:`h`, resolved on first call.
"""
import json
import os
import time

_HELPERS = None


def h():
    """Return the ``browser_harness.helpers`` module, cached after first call.

    The import happens inside the function on purpose: at bhkit import time the
    helpers module may only exist as a partially initialized sys.modules entry.
    """
    global _HELPERS
    if _HELPERS is None:
        from browser_harness import helpers
        _HELPERS = helpers
    return _HELPERS


def _winpath(p):
    """Normalize a git-bash POSIX path (/e/foo) to Windows form (E:/foo).

    bhkit-run.sh exports env vars built from a bash `pwd`; handed verbatim to a
    Windows python they resolve as <drive>:\\e\\foo — outside the worktree."""
    if os.name == "nt" and len(p) > 3 and p[0] == "/" and p[2] == "/" and p[1].isalpha():
        return p[1].upper() + ":" + p[2:]
    return p


def _workspace():
    raw = os.environ.get("BH_AGENT_WORKSPACE")
    if raw:
        return _winpath(raw)
    return os.path.join(".", ".bh-workspace")


def _current_url():
    try:
        info = h().page_info()
        if isinstance(info, dict):
            return info.get("url")
    except Exception:
        pass
    return None


def trace_event(action, target, ok, attempts, duration, verify, error=None):
    """Append ONE JSON line to ``<BH_AGENT_WORKSPACE>/bhkit-actions.jsonl``.

    Schema (INTERFACES §2.4): ts, action, target(repr), ok, attempts, duration,
    url, verify(repr|None), error(str|None). ``BH_TRACE=0`` disables. Never
    raises — tracing must never break an action.
    """
    if os.environ.get("BH_TRACE") == "0":
        return
    try:
        line = {
            "ts": time.time(),
            "action": str(action),
            "target": repr(target)[:300],
            "ok": bool(ok),
            "attempts": int(attempts),
            "duration": round(float(duration), 4),
            "url": _current_url(),
            "verify": None if verify is None else repr(verify)[:300],
            "error": None if error is None else str(error)[:400],
        }
        path = os.path.join(_workspace(), "bhkit-actions.jsonl")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8", errors="replace") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except Exception:
        pass


def recorder_notify(name, args=(), kwargs=None):
    """Announce a successful action to an active browser-harness recording.

    ``name`` must be a harness ACTIONS name (§2.4 mapping); the recorder ignores
    anything else. No-op when no recording is active. Never raises.
    """
    try:
        from browser_harness import recorder
        if recorder.recording_dir() is not None:
            recorder.observe(name, args, kwargs or {})
    except Exception:
        pass
