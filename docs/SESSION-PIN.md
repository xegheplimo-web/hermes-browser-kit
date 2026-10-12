# Session pin — tab-drift guard (`bhkit.session`, T-211)

## What tab drift is

The debug Chrome at `http://127.0.0.1:9222` is **shared**: several agent
daemons plus the human user have tabs in the same window at the same time.
Each daemon is *attached* to one tab (its session). Whenever a snippet calls
`switch_tab` / `new_tab`, or another session's work moves the attachment, the
daemon's current tab is no longer the tab the run started on — that is **tab
drift**. A later step then reads or clicks the wrong page, and the failure
looks like a flaky selector instead of what it really is: the run is on the
wrong tab.

The session pin is an **advisory guard, NOT a lock**. Pinning records a tab id
in a file; it cannot prevent another session (or the user) from navigating,
switching away from, or closing that tab. It only lets a run detect drift and
switch back on request.

## Usage

Pin once at run start; re-assert before critical steps; unpin at the end:

```python
from bhkit.session import pin_tab, ensure_pinned, unpin

pin_tab()  # pin this run's home tab (harness current tab)

# ... other work, possibly other tabs ...

st = ensure_pinned(activate=True)  # before a critical click/verify block
if st == {"ok": False, "reason": "gone"}:
    raise RuntimeError("home tab was closed; aborting run")
# {"ok": True, "drifted": True}  -> we drifted and switched back, carry on
# {"ok": True, "drifted": False} -> still home, carry on

unpin()  # end of run: remove the pin file
```

Variants of `pin_tab`:

```python
pin_tab()                        # harness current tab
pin_tab(target_id="<targetId>")  # that tab (TargetNotFound when absent)
pin_tab(url_substr="data:")      # first list_tabs() match (TargetNotFound when none)
pin_tab(activate=True)           # additionally make it the visible Chrome tab
```

`pinned()` returns the persisted record
`{"targetId","url","title","ts"}` or `None` when no pin exists.

## Pin file location

`$BH_AGENT_WORKSPACE/bhkit-pin.json` (overridable via `BH_WORKSPACE`;
see INTERFACES §1 for how `bhkit-run.sh` sets the workspace). The parent
directory is created on demand and the file is written atomically (temp file
in the same directory + `os.replace`), so a concurrent reader never sees a
half-written record.

## Failure modes and recommended handling

| `ensure_pinned()` result | Meaning | Recommended handling |
|---|---|---|
| `{"ok": True, "drifted": False}` | still on the pinned tab | carry on |
| `{"ok": True, "drifted": True}` | was elsewhere, switched back | carry on (log it; drift on a shared window is normal) |
| `{"ok": False, "reason": "no-pin"}` | nothing pinned (fresh workspace, or `unpin()` already ran) | `pin_tab()` first, then retry the step |
| `{"ok": False, "reason": "gone"}` | the pinned tab was closed | abort the run (or re-create the tab and `pin_tab()` again) — never silently continue on whatever tab happens to be current |

`ensure_pinned` never raises for drift/gone — it reports. Unexpected harness
errors (CDP unreachable, …) still raise, because the tab state could not be
determined at all.

`unpin()` returns `{"ok": True, "removed": bool}` (`removed=True` when a pin
existed); a missing file is not an error. `pinned()` returns `None` for a
missing or corrupt file — treat it the same as no pin and re-pin.
