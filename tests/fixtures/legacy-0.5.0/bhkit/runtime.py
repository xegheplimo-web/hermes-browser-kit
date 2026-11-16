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


# --- deploy awareness (T-219a: release dirs + current.json + version pin) ------
#
# Deploy layout under <lib> (default %LOCALAPPDATA%\hermes\lib):
#   <lib>/bhkit/__init__.py            shim — resolves the active release
#   <lib>/bhkit/current.json           {"version", "release_dir"} — atomic flip
#   <lib>/bhkit-releases/<version>/    release dir: bhkit/ pkg + manifest.json
# A release dir is READ-ONLY after the flip. current.json lives OUTSIDE the
# release dirs so flipping it never mutates running code.


def _package():
    """The imported ``bhkit`` module object, or None (never imports)."""
    import sys
    return sys.modules.get("bhkit")


def release_info():
    """Which release THIS process imported: ``{version, release_dir|None}``.

    ``release_dir`` is set only when the package physically lives in a
    release dir (a ``manifest.json`` sits beside ``bhkit/``) — dev-tree
    imports (``kit/bhkit``) report None. Fixed at import time, so it is
    cached permanently: a mid-process flip changes the ACTIVE release, not
    the code already loaded here.
    """
    info = getattr(release_info, "_cache", None)
    if info is not None:
        return info
    ver = rel = None
    try:
        pkg = _package()
        ver = getattr(pkg, "__version__", None)
        paths = list(getattr(pkg, "__path__", []) or [])
        if paths:
            cand = os.path.dirname(os.path.abspath(paths[0]))
            if os.path.isfile(os.path.join(cand, "manifest.json")):
                rel = cand
    except Exception:
        pass
    info = {"version": ver, "release_dir": rel}
    release_info._cache = info
    return info


def current_json_path():
    """Path of the current.json that governs this process, or None.

    ``BH_CURRENT`` env always wins (tests / exotic layouts). When bhkit was
    imported from a release dir, the pointer is derived from the package's
    own location — a dev-tree import deliberately does NOT read the real
    production current.json (a lane process must not pin itself against a
    deploy it is not part of). ``BH_LIB_DIR`` opts a dev process into a
    deploy context explicitly.
    """
    override = os.environ.get("BH_CURRENT")
    if override:
        return _winpath(override)
    rel = release_info().get("release_dir")
    if rel:
        # <lib>/bhkit-releases/<v> -> <lib>/bhkit/current.json
        lib = os.path.dirname(os.path.dirname(rel))
        return os.path.join(lib, "bhkit", "current.json")
    lib = os.environ.get("BH_LIB_DIR")
    if lib:
        return os.path.join(_winpath(lib), "bhkit", "current.json")
    return None


_CURRENT_CACHE = {}


def active_release():
    """The release current.json currently points at, or None when this
    process has no deploy context (dev tree, no overrides).

    Returns a dict: ``{version, release_dir, path}`` on success,
    ``{"missing"|"invalid": True, "path", ...}`` on unreadable input.
    Parsed results are cached by (mtime, size) so a mid-process flip is
    picked up on the next call while unchanged files cost one stat.
    """
    path = current_json_path()
    if not path:
        return None
    try:
        st = os.stat(path)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        _CURRENT_CACHE.pop(path, None)
        return {"missing": True, "path": path}
    cached = _CURRENT_CACHE.get(path)
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not data.get("version") \
                or not data.get("release_dir"):
            raise ValueError("missing version/release_dir keys")
        res = {
            "version": str(data["version"]),
            "release_dir": data["release_dir"],
            "path": path,
        }
    except Exception as e:
        res = {"invalid": True, "path": path, "error": str(e)[:200]}
    _CURRENT_CACHE[path] = (key, res)
    return res
