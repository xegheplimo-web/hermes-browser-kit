"""bhkit — pure-CDP browser helpers layered on browser-harness.

Public API (INTERFACES §2.3): wait_until, wait_gone, wait_stable, find, click,
click_text, type_into, read_text, get_state. Exceptions (§2.2): BhkitError,
WaitTimeout, TargetNotFound, VerifyFailed.

Import-safe outside a harness: importing this module touches only stdlib. All
browser access is lazy via ``bhkit.runtime.h()``.
"""
from .core import (
    BhkitError,
    TargetNotFound,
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
from .ops import (
    canvas_click,
    download,
    frame_eval,
    net_events,
    net_wait,
    shadow_click,
    shadow_query,
    upload,
    wait_for_tab,
)

__version__ = "0.6.0rc1"

__all__ = [
    "BhkitError",
    "WaitTimeout",
    "TargetNotFound",
    "VerifyFailed",
    "wait_until",
    "wait_gone",
    "wait_stable",
    "find",
    "click",
    "click_text",
    "type_into",
    "read_text",
    "get_state",
    "upload",
    "download",
    "wait_for_tab",
    "frame_eval",
    "shadow_query",
    "shadow_click",
    "canvas_click",
    "net_events",
    "net_wait",
]


def _load_m2_modules():
    """Fail-soft import of M2 modules (INTERFACES §2.6–§2.8) — optional until they land.

    Each module exposes ``__all__``; present modules add their names to the package
    surface AND to ``__all__`` so ``from bhkit import *`` (workspace bootstrap) picks
    them up. Missing modules are skipped silently — import safety is a hard rule (§2.1).
    """
    import importlib
    g = globals()
    for name in ("observe", "intercept", "session", "lease", "action_guard"):
        try:
            mod = importlib.import_module("." + name, __name__)
        except ImportError:
            continue
        exported = list(getattr(mod, "__all__", ()) or ())
        g.update({n: getattr(mod, n) for n in exported})
        g["__all__"] += [n for n in exported if n not in g["__all__"]]


_load_m2_modules()
del _load_m2_modules
