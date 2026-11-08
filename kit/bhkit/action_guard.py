"""bhkit action guard — guarded dispatch with typed outcomes (INTERFACES §6.2–§6.4).

Active when env ``BH_GUARD=1`` (default OFF — OFF is byte-for-byte today's
behavior). Test-facing ``enable()`` / ``disable()`` override the env in-process.

When ON, every MUTATING helper (``click``, ``click_text``, ``type_into``,
``upload``, ``shadow_click``, ``canvas_click``) routes through ONE choke point:

    _dispatch_input(kind, fn, *, target_id=None, revision=None) -> result

Per-action flow (§6.2):
  1. resolve target_id (harness current tab by default) + capture ``revision``
     = ``{loader_id, url, nav_count, history_length}`` for the target frame —
     document-identity binding. loader_id/url come from ``Page.getFrameTree``;
     nav_count is a same-document navigation counter installed by a tiny JS
     probe (pushState/replaceState/popstate/hashchange); history_length is the
     §6.2 fallback signal. Best-effort: a field that cannot be captured stays
     None and compares equal on both sides.
  2. acquire lease (auto, ttl 15 s, wait 0) → conflict raises ``LeaseConflict``.
  3. §6.4 TOCTOU pause hook (only when ``BH_GUARD_TEST_PAUSE_DIR`` is set),
     THEN the pre-dispatch re-check: target still in ``Target.getTargets``
     (``TargetDrift``) and revision unchanged (``StaleObservation``).
  4. dispatch the input — under the §6.3 focus mutex for real-input kinds.
  5. post-dispatch re-check: ``lease_renew`` ok AND target alive AND revision
     unchanged → else ``AmbiguousOutcome`` (input may have landed; re-observe).
  6. release lease; result gains ``"lease": {"epoch", "run_id"}``.

Typed errors (§6.2, FROZEN names) — subclasses of ``BhkitError`` with a
class-level ``.outcome`` string. ``js()``/``cdp()`` stay raw: a raw write while
guarded is an external change → caught by the revision re-checks, never
assumed safe.

Trace (§2.4 unchanged): exactly ONE line per action. Guard failures BEFORE
dispatch write ``ok=false, error=<outcome>``; a failure inside ``fn`` is
traced by ``fn`` itself; ``AmbiguousOutcome`` (post-dispatch) raises without a
second line — the action's own ok=true line already records the dispatch.

Import-safe outside a harness (§2.1): stdlib only; harness access is lazy via
``runtime.h()`` at call time.
"""
import contextlib
import json
import os
import time

from . import lease, runtime
from .core import BhkitError


# --- typed outcomes (§6.2, FROZEN names) -------------------------------------
class LeaseConflict(BhkitError):
    """Could not acquire the tab lease within ``wait``."""
    outcome = "LEASE_CONFLICT"


class TargetDrift(BhkitError):
    """Target gone/replaced (Target.getTargets truth)."""
    outcome = "TARGET_DRIFT"


class StaleObservation(BhkitError):
    """Document revision moved between observe and dispatch."""
    outcome = "STALE_OBSERVATION"


class FocusLost(BhkitError):
    """Focus mutex unavailable within focus_timeout — no blind click."""
    outcome = "FOCUS_LOST"


class AmbiguousOutcome(BhkitError):
    """Post-dispatch coherence check failed; caller must re-observe."""
    outcome = "AMBIGUOUS_OUTCOME"


# --- activation ----------------------------------------------------------------
_ENABLED = None  # None -> follow env; True/False -> explicit enable()/disable()


def enable():
    """Force the guard ON for this process (test-facing; overrides env)."""
    global _ENABLED
    _ENABLED = True


def disable():
    """Force the guard OFF for this process (test-facing; overrides env)."""
    global _ENABLED
    _ENABLED = False


def is_enabled():
    """Guard active? Explicit toggle wins; else env ``BH_GUARD=1``."""
    if _ENABLED is not None:
        return _ENABLED
    return os.environ.get("BH_GUARD") == "1"


# kinds whose dispatch is real-input / focus dependent (§6.3). upload uses
# DOM.setFileInputFiles — no OS focus needed — so it is excluded.
_FOCUS_KINDS = frozenset(
    {"click", "click_text", "type_into", "shadow_click", "canvas_click"}
)

_LEASE_TTL = 15.0
_PAUSE_N = [0]


def _focus_timeout():
    try:
        return float(os.environ.get("BH_GUARD_FOCUS_TIMEOUT") or 5.0)
    except (TypeError, ValueError):
        return 5.0


def _focus_lock_path():
    override = os.environ.get("BH_FOCUS_LOCK")
    if override:
        return override
    return os.path.join(lease._hermes_home(), "state", "bhkit-focus.lock")


# --- focus mutex (§6.3) ---------------------------------------------------------
def _lock_fn():
    if os.name == "nt":
        import msvcrt
        return lambda fd: msvcrt.locking(fd, msvcrt.LK_NBLCK, 1), (
            lambda fd: msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        )
    import fcntl
    return (
        lambda fd: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB),
        lambda fd: fcntl.flock(fd, fcntl.LOCK_UN),
    )


@contextlib.contextmanager
def focus_lock(timeout=None):
    """Hold the cross-process real-input mutex for ONE focus-dependent action.

    ``<HERMES_HOME>/state/bhkit-focus.lock`` (env ``BH_FOCUS_LOCK`` override)
    via ``msvcrt.locking`` on Windows / ``fcntl.flock`` elsewhere. Held only for
    the duration of the wrapped dispatch — never across waits between actions.
    Unavailable within ``timeout`` (default ``BH_GUARD_FOCUS_TIMEOUT`` or 5 s)
    → ``FocusLost`` instead of a blind click.
    """
    timeout = _focus_timeout() if timeout is None else float(timeout)
    path = _focus_lock_path()
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    lock, unlock = _lock_fn()
    deadline = time.time() + timeout
    try:
        while True:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                lock(fd)
                break
            except OSError:
                if time.time() >= deadline:
                    raise FocusLost(
                        "focus mutex %s unavailable within %.1fs"
                        % (path, timeout)
                    )
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                unlock(fd)
            except Exception:
                pass
    finally:
        try:
            os.close(fd)
        except Exception:
            pass


# --- TOCTOU pause hook (§6.4, test-only) ----------------------------------------
def _test_pause():
    """Deterministic check-then-act window for the stress harness.

    When ``BH_GUARD_TEST_PAUSE_DIR`` is set: touch ``<dir>/paused-<n>``
    (n monotonic per process) and wait up to 10 s for ``<dir>/go-<n>``.
    Inert when unset. Runs AFTER lease acquisition and BEFORE the pre-dispatch
    revision check, so a thief acting during the pause is caught by the SAME
    check production uses.
    """
    directory = os.environ.get("BH_GUARD_TEST_PAUSE_DIR")
    if not directory:
        return
    _PAUSE_N[0] += 1
    n = _PAUSE_N[0]
    try:
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, "paused-%d" % n), "w") as f:
            f.write(str(time.time()))
        go = os.path.join(directory, "go-%d" % n)
        deadline = time.time() + 10.0
        while not os.path.exists(go) and time.time() < deadline:
            time.sleep(0.05)
    except Exception:
        pass  # test hook must never break a dispatch


# --- document revision (§6.2 step 1) --------------------------------------------
# Installed once per document; counts same-document navigations (the events
# Page.navigatedWithinDocument reports) without draining the shared daemon
# event buffer that net_events()/net_wait() depend on.
_REV_JS = (
    "(()=>{try{"
    "if(!window.__bhk_navv1){window.__bhk_navv1={n:0};"
    "const w=function(f){return function(){try{window.__bhk_navv1.n++;}"
    "catch(_){}return f.apply(this,arguments);};};"
    "try{history.pushState=w(history.pushState);"
    "history.replaceState=w(history.replaceState);}catch(_){}"
    "try{addEventListener('popstate',function(){window.__bhk_navv1.n++;});"
    "addEventListener('hashchange',function(){window.__bhk_navv1.n++;});}"
    "catch(_){}}"
    "return{url:location.href,nav:window.__bhk_navv1?window.__bhk_navv1.n:0,"
    "hist:history.length};"
    "}catch(e){return null}})()"
)


def _capture_revision():
    """``{loader_id, url, nav_count, history_length}`` for the current frame.

    loader_id/url prefer ``Page.getFrameTree`` (CDP), url falls back to the JS
    probe, nav_count/history_length come from the JS probe. Any field that
    cannot be captured stays None — comparisons stay consistent because both
    sides capture the same way. Returns None only when NOTHING is observable.
    """
    frame = None
    try:
        frame = runtime.h().cdp("Page.getFrameTree")["frameTree"]["frame"]
    except Exception:
        frame = None
    js = None
    try:
        js = runtime.h().js(_REV_JS)
    except Exception:
        js = None
    if not isinstance(js, dict):
        js = None
    if frame is None and js is None:
        return None
    frame = frame or {}
    js = js or {}
    return {
        "loader_id": frame.get("loaderId"),
        "url": js.get("url") or frame.get("url"),
        "nav_count": js.get("nav"),
        "history_length": js.get("hist"),
    }


def _current_target_id():
    info = runtime.h().current_tab()
    tid = info.get("targetId") or info.get("target_id")
    if not tid:
        raise TargetDrift("current_tab() returned no targetId: %r" % (info,))
    return tid


def _target_alive(target_id):
    """True/False from Target.getTargets; None when the check itself fails."""
    try:
        infos = runtime.h().cdp("Target.getTargets").get("targetInfos", [])
    except Exception:
        return None
    for t in infos:
        if t.get("targetId") == target_id:
            return t.get("type") == "page"
    return False


# --- the choke point (§6.2) ------------------------------------------------------
def _trace_guard_fail(kind, target_id, t0, exc):
    """Exactly ONE ok=false trace line for a pre-dispatch guard failure."""
    try:
        runtime.trace_event(
            kind,
            target_id if target_id is not None else "?",
            False,
            1,
            time.time() - t0,
            None,
            error=getattr(exc, "outcome", None) or str(exc),
        )
    except Exception:
        pass


def _dispatch_input(kind, fn, *, target_id=None, revision=None):
    """Guarded dispatch choke point — the seam M4-C safe_* reuses (§6.2).

    ``kind`` is the action name for tracing/focus decisions; ``fn`` is the
    unguarded implementation (called at most once). ``target_id``/``revision``
    may be pre-resolved by the caller; None → resolved here. Always applies
    the guard (callers gate on ``is_enabled()`` / ``guarded()``).
    """
    t0 = time.time()
    # 1. resolve → target_id + document revision (observe phase, pre-lease)
    try:
        if target_id is None:
            target_id = _current_target_id()
    except Exception as e:
        err = TargetDrift("cannot resolve current tab: %s" % e)
        _trace_guard_fail(kind, target_id, t0, err)
        raise err from e
    if revision is None:
        revision = _capture_revision()

    # 2. acquire lease (auto, ttl 15 s, wait 0)
    acq = lease.lease_acquire(target_id, ttl=_LEASE_TTL, wait=0.0)
    if not acq.get("ok"):
        err = LeaseConflict(
            "lease on %s held by %s until %.3f"
            % (target_id, acq.get("owner_run_id"), acq.get("expires_at") or 0)
        )
        _trace_guard_fail(kind, target_id, t0, err)
        raise err
    epoch = acq["epoch"]
    run_id = acq.get("owner_run_id")

    try:
        # §6.4 pause (test-only) runs here — after lease, before the check.
        _test_pause()

        # 3. pre-dispatch re-checks (post-pause when the hook is armed)
        alive = _target_alive(target_id)
        if alive is False:
            raise TargetDrift("target %s gone before dispatch" % target_id)
        rev_now = _capture_revision()
        if revision is not None and rev_now != revision:
            raise StaleObservation(
                "document revision changed between observe and dispatch "
                "(was %r, now %r)" % (revision, rev_now)
            )

        # 4. dispatch the input — focus mutex for real-input kinds (§6.3)
        if kind in _FOCUS_KINDS:
            with focus_lock():
                result = fn()
        else:
            result = fn()

        # 5. post-dispatch re-checks
        renewed = lease.lease_renew(epoch, ttl=_LEASE_TTL)
        alive_after = _target_alive(target_id)
        rev_after = _capture_revision()
        coherent = (
            renewed.get("ok") is True
            and alive_after is not False
            and (revision is None or rev_after == revision)
        )
        if not coherent:
            raise AmbiguousOutcome(
                "post-dispatch check failed for %s on %s "
                "(renew=%r alive=%r rev_match=%r) — re-observe before retrying"
                % (
                    kind,
                    target_id,
                    renewed,
                    alive_after,
                    revision is None or rev_after == revision,
                )
            )

        # 6. additive result key (§6.2)
        if isinstance(result, dict):
            result["lease"] = {"epoch": epoch, "run_id": run_id}
        return result
    except AmbiguousOutcome:
        # fn already wrote its ok=true trace line for the dispatched action;
        # a second ok=false line would break the one-line-per-action invariant.
        raise
    except (TargetDrift, StaleObservation, FocusLost) as e:
        _trace_guard_fail(kind, target_id, t0, e)
        raise
    except Exception:
        # fn's own failure — already traced inside fn; do not double-trace.
        raise
    finally:
        try:
            lease.lease_release(epoch)
        except Exception:
            pass


def guarded(kind, fn):
    """Flag-aware entry used by core/ops wiring: guard when enabled, else fn()."""
    if is_enabled():
        return _dispatch_input(kind, fn)
    return fn()


__all__ = [
    "LeaseConflict",
    "TargetDrift",
    "StaleObservation",
    "FocusLost",
    "AmbiguousOutcome",
    "enable",
    "disable",
    "is_enabled",
    "focus_lock",
    "guarded",
]


def selftest_cases():
    """g1..g4 guard cases — live, data:/about:blank pages only."""
    import tempfile
    import threading
    import urllib.parse

    from .core import click, wait_until

    def _go(html):
        url = "data:text/html;charset=utf-8," + urllib.parse.quote(html)
        runtime.h().goto_url(url)
        wait_until("document.readyState==='complete'", timeout=8, interval=0.15)

    def _tmpenv():
        d = tempfile.mkdtemp(prefix="bhkit-guard-test-")
        old_db = os.environ.get("BH_LEASE_DB")
        os.environ["BH_LEASE_DB"] = os.path.join(d, "lease.sqlite")
        return d, old_db

    def _restore_db(old_db):
        if old_db is None:
            os.environ.pop("BH_LEASE_DB", None)
        else:
            os.environ["BH_LEASE_DB"] = old_db

    _PAGE = (
        "<!doctype html><html><body>"
        "<button id=\"gb\" onclick=\"window._g=(window._g||0)+1\">go</button>"
        "</body></html>"
    )

    def g1_guarded_click_lease_result():
        d, old_db = _tmpenv()
        enable()
        try:
            _go(_PAGE)
            res = click("#gb", verify="window._g>=1")
            assert res["ok"], res
            lk = res.get("lease")
            assert isinstance(lk, dict), res
            assert isinstance(lk.get("epoch"), int), lk
            assert lk.get("run_id"), lk
            assert runtime.h().js("window._g||0") >= 1
            # per-action auto-lease is released afterwards
            assert lease.lease_status()["count"] == 0, lease.lease_status()
        finally:
            disable()
            _restore_db(old_db)

    def g2_lease_conflict_typed():
        d, old_db = _tmpenv()
        enable()
        try:
            _go(_PAGE)
            tid = runtime.h().current_tab()["targetId"]
            held = lease.lease_acquire(tid, run_id="g2-other", ttl=15)
            assert held["ok"], held
            try:
                try:
                    click("#gb", verify="window._g>=1", timeout=2)
                except LeaseConflict as e:
                    assert e.outcome == "LEASE_CONFLICT", e.outcome
                    assert "g2-other" in str(e), str(e)
                else:
                    raise AssertionError("LeaseConflict not raised")
                assert runtime.h().js("window._g||0") == 0, "dispatched under conflict"
            finally:
                lease.lease_release(held["epoch"])
        finally:
            disable()
            _restore_db(old_db)

    def g3_stale_observation_toctou():
        d, old_db = _tmpenv()
        old_pause = os.environ.get("BH_GUARD_TEST_PAUSE_DIR")
        pause_dir = os.path.join(d, "pause")
        os.environ["BH_GUARD_TEST_PAUSE_DIR"] = pause_dir
        enable()
        outcome = {}

        def _click():
            try:
                click("#g3b", verify="window._g3>=1", timeout=3)
                outcome["result"] = "ok"
            except Exception as e:
                outcome["result"] = getattr(e, "outcome", None) or (
                    type(e).__name__ + ":" + str(e)[:120]
                )

        try:
            # window.__mutate is triggered by the TEST while the guard sits in
            # its §6.4 pause — deterministic, no timing races. data: URLs are
            # opaque origins so pushState may throw; __mutate tries the real
            # navigations and the test ALSO bumps the nav counter directly as
            # a deterministic fallback (it IS the document-identity signal).
            _go(
                "<!doctype html><html><body>"
                "<button id=\"g3b\" onclick=\"window._g3=(window._g3||0)+1\">x</button>"
                "<script>window.__mutate=function(){"
                "try{history.pushState({},'','?moved=1');return'push'}catch(e){}"
                "try{history.replaceState({},'','?moved=2');return'replace'}catch(e){}"
                "try{location.hash='moved';return'hash'}catch(e){}"
                "return'none'}"
                "</script></body></html>"
            )
            t = threading.Thread(target=_click, daemon=True)
            t.start()
            # wait for the guard's paused-<n> marker, mutate the document
            # identity, confirm the revision signal moved, then release.
            deadline = time.time() + 8
            marker = None
            while time.time() < deadline and marker is None:
                try:
                    for name in os.listdir(pause_dir):
                        if name.startswith("paused-"):
                            marker = name
                            break
                except OSError:
                    pass
                time.sleep(0.05)
            assert marker, "guard never paused (BH_GUARD_TEST_PAUSE_DIR)"
            how = runtime.h().js(
                "window.__mutate();"
                "try{if(window.__bhk_navv1){window.__bhk_navv1.n++;}}catch(_){}"
                "window.__bhk_navv1?window.__bhk_navv1.n:-1"
            )
            assert isinstance(how, int) and how >= 1, (
                "mutation did not move the nav counter: %r" % (how,))
            n = marker.split("-", 1)[1]
            with open(os.path.join(pause_dir, "go-" + n), "w") as f:
                f.write("go")
            t.join(15)
            assert not t.is_alive(), "guarded click did not finish"
            assert outcome.get("result") == "STALE_OBSERVATION", outcome
            assert runtime.h().js("window._g3||0") == 0, "dispatched anyway"
        finally:
            disable()
            _restore_db(old_db)
            if old_pause is None:
                os.environ.pop("BH_GUARD_TEST_PAUSE_DIR", None)
            else:
                os.environ["BH_GUARD_TEST_PAUSE_DIR"] = old_pause

    def g4_focus_mutex_and_toggle():
        # env semantics: BH_GUARD=1 -> enabled without enable()
        old_guard = os.environ.get("BH_GUARD")
        os.environ["BH_GUARD"] = "1"
        global _ENABLED
        _ENABLED = None
        try:
            assert is_enabled() is True
            os.environ.pop("BH_GUARD", None)
            assert is_enabled() is False
        finally:
            if old_guard is None:
                os.environ.pop("BH_GUARD", None)
            else:
                os.environ["BH_GUARD"] = old_guard
            _ENABLED = None
        # mutex: a held lock makes a second acquire time out as FocusLost
        with focus_lock(timeout=2.0):
            try:
                with focus_lock(timeout=0.4):
                    raise AssertionError("nested focus_lock succeeded")
            except FocusLost as e:
                assert e.outcome == "FOCUS_LOST", e.outcome
        with focus_lock(timeout=2.0):
            pass  # released -> acquirable again

    return {
        "g1_guarded_click_lease": g1_guarded_click_lease_result,
        "g2_guard_lease_conflict": g2_lease_conflict_typed,
        "g3_guard_stale_observation": g3_stale_observation_toctou,
        "g4_focus_mutex_toggle": g4_focus_mutex_and_toggle,
    }
