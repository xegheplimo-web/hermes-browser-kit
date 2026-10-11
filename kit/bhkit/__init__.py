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

__version__ = "0.3.0"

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
