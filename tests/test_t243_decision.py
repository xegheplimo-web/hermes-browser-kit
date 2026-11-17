"""T-243 v2 — oracle tests for bhkit gate branches (lease.py + action_guard.py).

Tests are written against the ORACLE in the T-243 v2 card, not against the
current implementation. Each test asserts an observable effect (a registry row
/ lease row / release dir still present, the dispatched fn call count == 0,
the new owner's expiry unchanged) rather than a bare return value.

Isolation: every test points all state (BH_LEASE_DB, HERMES_HOME,
BH_AGENT_WORKSPACE, kill-switch, current.json, focus lock) into a fresh
``tempfile.mkdtemp()``; ``BH_CDP_URL`` is a dead port so nothing can touch a
real Chrome. ``kit/bhkit/*`` is never modified.

Mutation harness: ``T243_KIT_DIR`` overrides the ``kit/`` directory inserted
on ``sys.path``. Point it at a temp copy of ``kit/`` with one file edited to
prove a test goes red; ``T243_LEASE_PATH`` does the same for the standalone
``lease.py`` loaded by the two-process test's children.
"""
import contextlib
import ctypes
import importlib.util
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT_DIR = os.environ.get("T243_KIT_DIR") or os.path.join(REPO, "kit")
if KIT_DIR not in sys.path:
    sys.path.insert(0, KIT_DIR)

import bhkit.lease as lease          # noqa: E402
import bhkit.action_guard as ag      # noqa: E402
import bhkit.runtime as rt           # noqa: E402

LEASE_FILE = os.path.join(KIT_DIR, "bhkit", "lease.py")

# env vars that must never leak real state into a test
_CLEAR_ENV = (
    "BH_GUARD", "BH_KILL_SWITCH", "BH_KILL_AUDIT", "BH_CURRENT",
    "BH_FOCUS_LOCK", "BH_LIB_DIR", "BH_VERSION", "BH_RELEASE_DIR",
    "BH_GUARD_TEST_PAUSE_DIR", "BH_GUARD_FOCUS_TIMEOUT", "BH_RUN_ID",
    "BU_CDP_URL", "T243_KIT_DIR", "T243_LEASE_PATH",
)


class T243Case(unittest.TestCase):
    """Tempdir state + env restore for every oracle test."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="t243-")
        self._saved = {}
        base = {
            "BH_LEASE_DB": os.path.join(self.tmp, "state", "lease.sqlite"),
            "HERMES_HOME": os.path.join(self.tmp, "hermes"),
            "BH_CDP_URL": "http://127.0.0.1:9",   # dead: never a real Chrome
            "BH_AGENT_WORKSPACE": os.path.join(self.tmp, "ws"),
            "BH_TRACE": "0",
        }
        for k in _CLEAR_ENV:
            base[k] = None
        for k, v in base.items():
            self._saved[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        ag._ENABLED = None
        rt._CURRENT_CACHE.clear()

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        ag._ENABLED = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    @contextlib.contextmanager
    def _env(self, **kw):
        old = {k: os.environ.get(k) for k in kw}
        for k, v in kw.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        try:
            yield
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    # -- helpers -------------------------------------------------------------
    def _registry_row(self, pid, release_dir, heartbeat=None, version="t243"):
        """Insert a registry row directly (full control over heartbeat/pid)."""
        con = lease._connect()
        try:
            con.execute(
                "INSERT OR REPLACE INTO registry"
                "(pid,version,release_dir,heartbeat,started_at)"
                " VALUES(?,?,?,?,?)",
                (int(pid), version, release_dir,
                 time.time() if heartbeat is None else float(heartbeat),
                 time.time()),
            )
            con.commit()
        finally:
            con.close()

    def _dead_pid(self):
        """A pid that _pid_alive reports dead (spawn + reap a trivial proc)."""
        try:
            p = subprocess.Popen(
                [sys.executable, "-c", "pass"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            p.wait(timeout=15)
            if not lease._pid_alive(p.pid):
                return p.pid
        except Exception:
            pass
        return 0x7FFFFFFF  # invalid pid -> certainly dead

    def _dead_plausible_pid(self):
        """A pid _pid_alive reports dead AND _pid_plausible accepts."""
        p = self._dead_pid()
        if lease._pid_plausible(p):
            return p
        # _dead_pid()'s 0x7FFFFFFF fallback is implausible on nt; use an
        # even pid beyond any real allocation instead.
        return 0x7FFFFFFE if os.name == "nt" else 4194302

    def _attributed(self, pid, tag):
        return "%s:%d:%s" % (socket.gethostname(), int(pid), tag)

    def _release_dir(self, name="rel"):
        d = os.path.join(self.tmp, name)
        os.makedirs(d, exist_ok=True)
        return d

    def _cli_release_in_use(self, db, release_dir, timeout=90):
        """Caller-level check: `lease.py --db <db> release-in-use <dir>`.

        Returns (exit_code, stdout, stderr). The installer treats 0 as
        'in use -> keep', 1 as 'gc', anything else as 'keep (fail closed)'.
        """
        env = dict(os.environ)
        env["T243_LEASE_PATH"] = LEASE_FILE
        p = subprocess.run(
            [sys.executable, LEASE_FILE, "--db", db,
             "release-in-use", release_dir],
            capture_output=True, text=True, env=env, timeout=timeout)
        return p.returncode, p.stdout, p.stderr

    def _dispatch(self, kind="click", fn=None, target_id="t243-tab"):
        fn = fn if fn is not None else (lambda: {"ok": True})
        return ag._dispatch_input(kind, fn, target_id=target_id,
                                  revision=None)


# --- branch 1: release_in_use / _registry_release_if_idle ---------------------
# Oracle: heartbeat overdue BUT pid alive -> still "in use" (laptop
# sleep/resume makes every heartbeat stale at once). GC may delete a release
# ONLY when BOTH pid is dead AND heartbeat is overdue.
class Branch1RegistryGc(T243Case):

    def test_overdue_heartbeat_alive_pid_is_in_use(self):
        rel = self._release_dir("rel-b1a")
        self._registry_row(os.getpid(), rel, heartbeat=time.time() - 86400)
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)
        self.assertIn(os.getpid(), res["pids"])
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        self.assertEqual(code, 0, "caller-level: dir must be kept")
        self.assertTrue(os.path.isdir(rel))

    def test_dead_pid_overdue_heartbeat_is_collectable(self):
        rel = self._release_dir("rel-b1b")
        self._registry_row(self._dead_pid(), rel,
                           heartbeat=time.time() - 86400)
        res = lease.release_in_use(rel)
        self.assertFalse(res["in_use"], res)
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        self.assertEqual(code, 1, "both dead+overdue -> GC allowed")

    # B1: fixed in T-244 — dead pid + fresh heartbeat -> in-use (heartbeat freshness is the second GC signal)
    def test_dead_pid_fresh_heartbeat_still_in_use(self):
        # Oracle: GC requires BOTH conditions; a fresh heartbeat means the row
        # may be a just-died owner or a reused pid -> keep (fail closed).
        rel = self._release_dir("rel-b1c")
        self._registry_row(self._dead_pid(), rel, heartbeat=time.time())
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"],
                        "dead pid + fresh heartbeat must still block GC")
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        self.assertEqual(code, 0)

    def test_registry_row_kept_while_default_run_id_holds_live_lease(self):
        # _registry_release_if_idle: row dropped only when the pid owns NO
        # live lease; a live lease -> row stays AND heartbeat refreshes,
        # even if the heartbeat was overdue moments ago.
        a = lease.lease_acquire("b1d-a", ttl=30)          # default run_id
        b = lease.lease_acquire("b1d-b", ttl=30)
        self.assertTrue(a["ok"] and b["ok"], (a, b))
        con = lease._connect()
        try:
            con.execute("UPDATE registry SET heartbeat=? WHERE pid=?",
                        (time.time() - 86400, os.getpid()))
            con.commit()
        finally:
            con.close()
        lease.lease_release(a["epoch"])                  # A gone, B live
        snap = lease.registry_snapshot()
        self.assertEqual(snap["count"], 1, snap)
        row = snap["registry"][0]
        self.assertEqual(row["pid"], os.getpid())
        self.assertGreater(row["heartbeat"], time.time() - 60,
                           "heartbeat must refresh while a lease lives")
        lease.lease_release(b["epoch"])
        self.assertEqual(lease.registry_snapshot()["count"], 0)

    # B2: fixed in T-244 — unattributable run_id keeps the registry row while a live lease remains
    def test_registry_row_kept_when_run_id_not_pid_attributable(self):
        # Oracle fail-closed: _registry_release_if_idle counts live leases by
        # owner_run_id pattern host:pid:*. A custom run_id cannot be
        # attributed to a pid -> the function cannot prove the pid idle ->
        # the registry row (and thus the release dir) must be kept.
        a = lease.lease_acquire("b1e-a", run_id="custom-run-x", ttl=30)
        b = lease.lease_acquire("b1e-b", run_id="custom-run-x", ttl=30)
        self.assertTrue(a["ok"] and b["ok"], (a, b))
        lease.lease_release(a["epoch"])   # B still live under custom run_id
        snap = lease.registry_snapshot()
        self.assertEqual(snap["count"], 1,
                         "live lease under unattributable run_id -> keep row")
        lease.lease_release(b["epoch"])


# --- branch 2: registry DB missing/locked/corrupt -> "in use" ------------------
# Oracle: when the registry cannot prove a release is idle, the caller keeps
# the dir. Checked at caller level (release_in_use + CLI exit code).
class Branch2RegistryDbFailClosed(T243Case):

    def _assert_in_use(self, db, rel, label):
        with self._env(BH_LEASE_DB=db):
            try:
                res = lease.release_in_use(rel)
                fn_ok = res.get("in_use") is True
            except Exception as e:                       # noqa: BLE001
                fn_ok = False
                res = {"raised": repr(e)}
        code, _out, err = self._cli_release_in_use(db, rel)
        self.assertTrue(fn_ok,
                        "%s: release_in_use must report in-use, got %r"
                        % (label, res))
        self.assertEqual(code, 0,
                         "%s: CLI must exit 0 (keep), got %d stderr=%r"
                         % (label, code, err[-300:]))

    # B3: fixed in T-244 — missing registry DB -> in-use (fail closed), CLI exit 0
    def test_missing_db_is_in_use(self):
        db = os.path.join(self.tmp, "no", "such", "dir", "lease.sqlite")
        self._assert_in_use(db, self._release_dir("rel-b2a"), "missing db")

    # B3: fixed in T-244 — corrupt registry DB -> in-use (fail closed), CLI exit 0
    def test_corrupt_db_is_in_use(self):
        db = os.path.join(self.tmp, "state", "lease.sqlite")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        with open(db, "wb") as f:
            f.write(b"this is not a sqlite database" * 4)
        self._assert_in_use(db, self._release_dir("rel-b2b"), "corrupt db")

    # B3: fixed in T-244 — DB path is a directory -> in-use (fail closed), CLI exit 0
    def test_db_path_is_directory_is_in_use(self):
        db = self._release_dir("db-as-dir")     # a directory, not a file
        self._assert_in_use(db, self._release_dir("rel-b2c"),
                            "db path is a directory")

    # B3: fixed in T-244 — read-only DB file -> in-use (fail closed), CLI exit 0
    def test_unwritable_db_is_in_use(self):
        db = os.path.join(self.tmp, "state", "lease.sqlite")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        # a read-only file: sqlite can open it but the schema/user_version
        # writes _connect() performs must fail -> cannot prove idle
        with open(db, "wb") as f:
            f.write(b"")
        os.chmod(db, 0o444)
        try:
            self._assert_in_use(db, self._release_dir("rel-b2d"),
                                "read-only db file")
        finally:
            os.chmod(db, 0o666)

    # B3: fixed in T-244 — locked registry DB (migration write blocked) -> in-use (fail closed), CLI exit 0
    def test_locked_db_is_in_use(self):
        # Old-schema DB (user_version 0 -> _connect must WRITE the v2 stamp)
        # holding a committed registry row for a LIVE pid, plus a second
        # connection parked in BEGIN IMMEDIATE. The migration write blocks
        # on busy_timeout -> error. Oracle: cannot prove idle -> in use.
        db = os.path.join(self.tmp, "state", "lease.sqlite")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        live = subprocess.Popen(
            [sys.executable, "-c", "import time;time.sleep(30)"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        rel = self._release_dir("rel-b2e")
        con = sqlite3.connect(db)
        try:
            con.execute(
                "CREATE TABLE registry(pid INTEGER PRIMARY KEY,"
                " version TEXT, release_dir TEXT,"
                " heartbeat REAL NOT NULL, started_at REAL NOT NULL)")
            con.execute(
                "INSERT INTO registry VALUES(?,?,?,?,?)",
                (live.pid, "t", rel, time.time(), time.time()))
            con.commit()          # user_version stays 0 -> migration write due
            con.execute("BEGIN IMMEDIATE")
            con.execute("UPDATE registry SET heartbeat=heartbeat")
            self._assert_in_use(db, rel, "locked db (migration write blocked)")
        finally:
            try:
                con.rollback()
            finally:
                con.close()
            live.kill()
            live.wait(timeout=10)


# --- branch 3: kill switch while DB unusable -> KillSwitch, 0 inputs -----------
class Branch3KillSwitch(T243Case):

    def _flag(self, name="killswitch.flag"):
        p = os.path.join(self.tmp, name)
        with open(p, "w") as f:
            f.write("stop\n")
        return p

    def test_kill_switch_beats_unusable_db_zero_inputs(self):
        flag = self._flag()
        audit = os.path.join(self.tmp, "audit.jsonl")
        calls = []

        def fn():
            calls.append(1)
            return {"ok": True}

        # BH_LEASE_DB points at a DIRECTORY: any sqlite touch explodes.
        # Kill-switch is checked first -> KillSwitch, never a DB error.
        with self._env(BH_KILL_SWITCH=flag, BH_KILL_AUDIT=audit,
                       BH_LEASE_DB=self.tmp):
            with self.assertRaises(ag.KillSwitch) as cm:
                self._dispatch(fn=fn)
        self.assertEqual(cm.exception.outcome, "KILL_SWITCH")
        self.assertEqual(calls, [], "input fn must never run")
        # write-ahead audit line exists
        with open(audit, encoding="utf-8") as f:
            lines = [json.loads(x) for x in f if x.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["outcome"], "KILL_SWITCH")
        self.assertEqual(lines[0]["action"], "click")

    def test_audit_failure_does_not_block_the_stop(self):
        flag = self._flag()
        calls = []

        def fn():
            calls.append(1)
            return {"ok": True}

        # BH_KILL_AUDIT is a DIRECTORY -> every audit write raises; the
        # refusal must still propagate as KillSwitch.
        with self._env(BH_KILL_SWITCH=flag, BH_KILL_AUDIT=self.tmp):
            with self.assertRaises(ag.KillSwitch):
                self._dispatch(fn=fn)
        self.assertEqual(calls, [])

    def test_control_dispatch_reaches_fn_without_flag(self):
        # Same shape, no flag: proves fn WOULD run (and the offline dispatch
        # path itself works) so the zero-count asserts above are meaningful.
        calls = []

        def fn():
            calls.append(1)
            return {"ok": True}

        res = self._dispatch(fn=fn)
        self.assertEqual(calls, [1])
        self.assertTrue(res["ok"])
        self.assertIsInstance(res["lease"]["epoch"], int)
        self.assertEqual(lease.lease_status("t243-tab")["count"], 0,
                         "auto-lease released after dispatch")


# --- branch 4: lease_release(stale epoch) must not kill the new owner ---------
class Branch4StaleRelease(T243Case):

    def test_stale_epoch_release_preserves_new_owner_lease(self):
        a = lease.lease_acquire("b4-tab", run_id="b4-a", ttl=0.3)
        self.assertTrue(a["ok"], a)
        time.sleep(0.45)                               # A's lease expires
        b = lease.lease_acquire("b4-tab", run_id="b4-b", ttl=30)
        self.assertTrue(b["ok"], b)
        self.assertNotEqual(b["epoch"], a["epoch"],
                            "takeover must fence with a new epoch")

        rel = lease.lease_release(a["epoch"])          # stale release
        self.assertFalse(rel["released"], rel)

        st = lease.lease_status("b4-tab")
        self.assertEqual(st["count"], 1, st)
        row = st["leases"][0]
        self.assertEqual(row["epoch"], b["epoch"], st)
        self.assertEqual(row["owner_run_id"], "b4-b", st)
        # the new owner's lease is fully functional, not just present
        rn = lease.lease_renew(b["epoch"], ttl=30)
        self.assertTrue(rn["ok"], rn)
        lease.lease_release(b["epoch"])
        self.assertEqual(lease.lease_status("b4-tab")["count"], 0)


# --- branch 5: epoch lost mid-flight -> LeaseConflict, 0 inputs ----------------
class Branch5LostLeaseDispatch(T243Case):

    def test_dispatch_after_takeover_is_lease_conflict_zero_inputs(self):
        # Agent A holds the lease, loses it to expiry; agent B takes over.
        a = lease.lease_acquire("b5-tab", run_id="b5-a", ttl=0.3)
        self.assertTrue(a["ok"], a)
        time.sleep(0.45)
        b = lease.lease_acquire("b5-tab", run_id="b5-b", ttl=30)
        self.assertTrue(b["ok"], b)
        # A's epoch is dead to A
        lost = lease.lease_renew(a["epoch"], ttl=30)
        self.assertFalse(lost["ok"])
        self.assertEqual(lost.get("outcome"), "LEASE_LOST")

        calls = []

        def fn():
            calls.append(1)
            return {"ok": True}

        with self.assertRaises(ag.LeaseConflict) as cm:
            self._dispatch(fn=fn, target_id="b5-tab")
        self.assertEqual(cm.exception.outcome, "LEASE_CONFLICT")
        self.assertEqual(calls, [], "input fn must never run")
        # B's lease is untouched by the refused dispatch
        st = lease.lease_status("b5-tab")
        self.assertEqual(st["count"], 1, st)
        self.assertEqual(st["leases"][0]["owner_run_id"], "b5-b", st)
        lease.lease_release(b["epoch"])


# --- branch 6: two REAL processes race one free target ------------------------
class Branch6TwoProcessAcquire(T243Case):

    _CHILD = (
        "import importlib.util,sys,json,os\n"
        "spec=importlib.util.spec_from_file_location('l',"
        " os.environ['T243_LEASE_PATH'])\n"
        "m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)\n"
        "r=m.lease_acquire('b6-tab',run_id=os.environ['R'],ttl=30,wait=0)\n"
        "print(json.dumps(r))\n"
    )

    def test_exactly_one_owner_typed_outcome_for_losers(self):
        n = 4
        procs = []
        for i in range(n):
            env = dict(os.environ)
            env["T243_LEASE_PATH"] = LEASE_FILE
            env["R"] = "b6-worker-%d" % i
            procs.append(subprocess.Popen(
                [sys.executable, "-c", self._CHILD],
                env=env, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True))
        results = []
        for p in procs:
            out, err = p.communicate(timeout=90)
            self.assertEqual(p.returncode, 0,
                             "child crashed: %s" % err[-400:])
            line = [x for x in out.strip().splitlines() if x.strip()][-1]
            results.append(json.loads(line))

        winners = [r for r in results if r.get("ok")]
        losers = [r for r in results if not r.get("ok")]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(losers), n - 1, results)
        for r in losers:
            # typed outcome only — NEVER a raw sqlite OperationalError
            self.assertIn(r.get("outcome"),
                          ("LEASE_CONFLICT", "LEASE_BUSY"), r)
        st = lease.lease_status("b6-tab")
        self.assertEqual(st["count"], 1, st)
        self.assertEqual(st["leases"][0]["owner_run_id"],
                         winners[0]["owner_run_id"], st)
        lease.lease_release(winners[0]["epoch"])


# --- branch 7: lease_renew(stale epoch) rejected AND new expiry untouched -----
class Branch7StaleRenew(T243Case):

    def test_stale_renew_rejected_new_owner_expiry_unchanged(self):
        a = lease.lease_acquire("b7-tab", run_id="b7-a", ttl=0.3)
        self.assertTrue(a["ok"], a)
        time.sleep(0.45)
        b = lease.lease_acquire("b7-tab", run_id="b7-b", ttl=30)
        self.assertTrue(b["ok"], b)
        exp_b = lease.lease_status("b7-tab")["leases"][0]["expires_at"]

        rn = lease.lease_renew(a["epoch"], ttl=9999)   # stale, huge ttl
        self.assertFalse(rn["ok"], rn)
        self.assertEqual(rn.get("outcome"), "LEASE_LOST", rn)

        row = lease.lease_status("b7-tab")["leases"][0]
        self.assertEqual(row["epoch"], b["epoch"], row)
        self.assertEqual(row["expires_at"], exp_b,
                         "stale renew must not move the new owner's expiry")
        # and the new owner can still renew its own epoch
        rn2 = lease.lease_renew(b["epoch"], ttl=30)
        self.assertTrue(rn2["ok"], rn2)
        self.assertGreater(rn2["expires_at"], exp_b)
        lease.lease_release(b["epoch"])


# --- branch 8: _version_pin_check (policy pinned in NOTES-t243.md) ------------
class Branch8VersionPin(T243Case):

    def _current(self, name, payload):
        p = os.path.join(self.tmp, name)
        text = payload if isinstance(payload, str) else json.dumps(payload)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def _pin_env(self, path):
        return self._env(BH_CURRENT=path)

    def test_pin_noop_without_deploy_context(self):
        # no BH_CURRENT/BH_LIB_DIR and dev-tree import -> pin is a no-op
        ag._version_pin_check()
        res = self._dispatch(fn=lambda: {"ok": True})
        self.assertTrue(res["ok"])

    def test_matching_current_json_passes_pin(self):
        cur = self._current("current-match.json", {
            "version": "0.6.0rc1",
            "release_dir": os.path.join(self.tmp, "rel-x")})
        with self._pin_env(cur):
            ag._version_pin_check()                    # must not raise
            calls = []
            res = self._dispatch(fn=lambda: calls.append(1) or {"ok": True})
        self.assertEqual(calls, [1])
        self.assertTrue(res["ok"])

    def test_flipped_current_json_refuses_next_action(self):
        # Start pinned to OUR version, then flip current.json to another
        # release (mid-run flip) -> next guarded action gets VERSION_SKEW,
        # zero inputs.
        cur = self._current("current-flip.json", {
            "version": "0.6.0rc1",
            "release_dir": os.path.join(self.tmp, "rel-a")})
        with self._pin_env(cur):
            ag._version_pin_check()                    # matches -> ok
            # flip: different version AND different payload size; bump mtime
            # so active_release()'s (mtime,size) cache cannot serve stale.
            self._current("current-flip.json", {
                "version": "9.9.9-other",
                "release_dir": os.path.join(self.tmp, "rel-b" + "x" * 30)})
            ns = time.time_ns()
            os.utime(cur, ns=(ns, ns))
            calls = []

            def fn():
                calls.append(1)
                return {"ok": True}

            with self.assertRaises(ag.VersionSkew) as cm:
                self._dispatch(fn=fn)
            self.assertEqual(cm.exception.outcome, "VERSION_SKEW")
            self.assertEqual(calls, [])

    def test_mismatched_version_is_version_skew(self):
        cur = self._current("current-mismatch.json", {
            "version": "0.0.0-not-us",
            "release_dir": os.path.join(self.tmp, "rel-y")})
        with self._pin_env(cur):
            with self.assertRaises(ag.VersionSkew):
                ag._version_pin_check()
            calls = []
            with self.assertRaises(ag.VersionSkew):
                self._dispatch(fn=lambda: calls.append(1) or {"ok": True})
            self.assertEqual(calls, [])

    def test_missing_current_json_is_version_skew(self):
        cur = os.path.join(self.tmp, "does-not-exist.json")
        with self._pin_env(cur):
            with self.assertRaises(ag.VersionSkew):
                ag._version_pin_check()
            calls = []
            with self.assertRaises(ag.VersionSkew):
                self._dispatch(fn=lambda: calls.append(1) or {"ok": True})
            self.assertEqual(calls, [])

    def test_invalid_current_json_is_version_skew(self):
        cur = self._current("current-bad.json", "{not json at all")
        with self._pin_env(cur):
            with self.assertRaises(ag.VersionSkew):
                ag._version_pin_check()

    def test_current_json_missing_keys_is_version_skew(self):
        cur = self._current("current-keys.json", {"version": "0.6.0rc1"})
        with self._pin_env(cur):
            with self.assertRaises(ag.VersionSkew):
                ag._version_pin_check()


# --- branch 9: _pid_alive ERROR_ACCESS_DENIED -> alive -------------------------
class Branch9PidAliveAccessDenied(T243Case):

    @unittest.skipUnless(os.name == "nt", "Windows OpenProcess semantics")
    def test_access_denied_openprocess_counts_as_alive(self):
        kernel32 = ctypes.windll.kernel32
        pid = 4321                       # arbitrary; never really opened
        with mock.patch.object(kernel32, "OpenProcess", return_value=0), \
                mock.patch.object(kernel32, "GetLastError", return_value=5):
            self.assertTrue(lease._pid_alive(pid))

    @unittest.skipUnless(os.name == "nt", "Windows OpenProcess semantics")
    def test_access_denied_pid_blocks_gc_of_its_release(self):
        # Observable level: a registry row whose pid answers
        # ERROR_ACCESS_DENIED must count as alive -> release kept. The pid
        # must be even so _pid_plausible admits it and the decision really
        # reaches _pid_alive (an odd pid is 'unknown-pid' -> kept WITHOUT
        # consulting the mock — the previous version of this test proved
        # nothing about the branch it names).
        kernel32 = ctypes.windll.kernel32
        rel = self._release_dir("rel-b9")
        self._registry_row(4322, rel, heartbeat=time.time() - 86400)
        with mock.patch.object(kernel32, "OpenProcess", return_value=0), \
                mock.patch.object(kernel32, "GetLastError", return_value=5):
            res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)
        self.assertEqual(res["pids"], [4322])
        self.assertEqual(res.get("reason"), "alive", res)
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        # NOTE: the CLI child is a separate process — the mock does not reach
        # it, so only the in-process assertion above is meaningful here.
        self.assertIn(code, (0, 1))

    @unittest.skipUnless(os.name == "nt", "Windows OpenProcess semantics")
    def test_other_openprocess_error_is_dead(self):
        kernel32 = ctypes.windll.kernel32
        with mock.patch.object(kernel32, "OpenProcess", return_value=0), \
                mock.patch.object(kernel32, "GetLastError", return_value=87):
            self.assertFalse(lease._pid_alive(4321))


# --- branch 10: guard enable/state fail-closed ---------------------------------
class Branch10GuardStateFailClosed(T243Case):

    def test_kill_switch_check_error_is_fail_closed(self):
        # If the tripped-check itself cannot run, the answer must be
        # "tripped" — a kill switch errs on the side of stopping.
        with mock.patch("os.path.exists",
                        side_effect=OSError("cannot stat")):
            self.assertTrue(ag._kill_switch_tripped("any-path"))

    def test_is_enabled_env_and_toggle_contract(self):
        # is_enabled has no state file: explicit toggle wins, else
        # BH_GUARD == "1" exactly. Env absent/other -> OFF (frozen spec).
        ag._ENABLED = None
        with self._env(BH_GUARD=None):
            self.assertFalse(ag.is_enabled())
        with self._env(BH_GUARD="1"):
            self.assertTrue(ag.is_enabled())
        with self._env(BH_GUARD="0"):
            self.assertFalse(ag.is_enabled())
        with self._env(BH_GUARD="yes"):
            self.assertFalse(ag.is_enabled())
        # toggle beats env both ways
        ag.enable()
        with self._env(BH_GUARD=None):
            self.assertTrue(ag.is_enabled())
        ag.disable()
        with self._env(BH_GUARD="1"):
            self.assertFalse(ag.is_enabled())
        ag._ENABLED = None


# --- T-245: positive collectable verdict (exit 10), exit 1 never deletes ------
# Oracle: the installer deletes a release dir ONLY on a positive collectable
# signal -- `lease.py --verdict-token release-in-use` exit 10 AND a verdict
# JSON naming that dir. Every other exit/output keeps the dir. The legacy
# 0/1 contract is unchanged for other callers. A4/A5/B1 run at real
# PowerShell level through tests/gc_contract_probe.ps1, which extracts the
# REAL Invoke-ReleaseGC from scripts/install-bhkit.ps1 (no mocks inside the
# GC decision).
PWSH = shutil.which("powershell") or shutil.which("pwsh")
PS1 = os.path.join(REPO, "scripts", "install-bhkit.ps1")
GC_PROBE = os.path.join(REPO, "tests", "gc_contract_probe.ps1")


class T245VerdictToken(T243Case):
    """`lease.py --verdict-token release-in-use` verdict contract."""

    def _make_db(self):
        """A real, readable sqlite DB with an EMPTY registry table."""
        db = os.path.join(self.tmp, "state", "lease.sqlite")
        os.makedirs(os.path.dirname(db), exist_ok=True)
        con = sqlite3.connect(db)
        try:
            con.execute(
                "CREATE TABLE IF NOT EXISTS registry(pid INTEGER PRIMARY KEY,"
                " version TEXT, release_dir TEXT,"
                " heartbeat REAL NOT NULL, started_at REAL NOT NULL)")
            con.commit()
        finally:
            con.close()
        return db

    def _cli_verdict(self, db, release_dir, lease_file=LEASE_FILE,
                     timeout=90):
        """`lease.py [--db db] --verdict-token release-in-use <dir>`.

        Returns (exit_code, verdict_json_or_None, stdout, stderr)."""
        cmd = [sys.executable, lease_file]
        if db:
            cmd += ["--db", db]
        cmd += ["--verdict-token", "release-in-use", release_dir]
        env = dict(os.environ)
        env["T243_LEASE_PATH"] = lease_file
        p = subprocess.run(cmd, capture_output=True, text=True, env=env,
                           timeout=timeout)
        vj = None
        for line in p.stdout.splitlines():
            try:
                j = json.loads(line)
            except ValueError:
                continue
            if isinstance(j, dict) and "verdict" in j:
                vj = j
        return p.returncode, vj, p.stdout, p.stderr

    def _gc_probe(self, name):
        return subprocess.run(
            [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             GC_PROBE, "-Scenario", name, "-Python", sys.executable,
             "-Installer", PS1],
            capture_output=True, text=True, env=dict(os.environ),
            timeout=180)

    # A1: registry DB corrupt -> exit 0, verdict keep, dir stays
    def test_a1_corrupt_db_verdict_keep(self):
        db = self._make_db()
        with open(db, "wb") as f:
            f.write(b"this is not a sqlite database" * 4)
        rel = self._release_dir("rel-t245-a1")
        code, vj, out, err = self._cli_verdict(db, rel)
        self.assertEqual(code, 0, (code, out, err))
        self.assertIsNotNone(vj, out)
        self.assertEqual(vj["verdict"], "keep", vj)
        self.assertTrue(os.path.isdir(rel))

    # A2: DB path is a directory -> exit 0, verdict keep
    def test_a2_db_path_is_directory_verdict_keep(self):
        db = self._release_dir("t245-db-as-dir")     # a dir, not a file
        rel = self._release_dir("rel-t245-a2")
        code, vj, out, err = self._cli_verdict(db, rel)
        self.assertEqual(code, 0, (code, out, err))
        self.assertIsNotNone(vj, out)
        self.assertEqual(vj["verdict"], "keep", vj)
        self.assertTrue(os.path.isdir(rel))

    # A3: DB missing + parent read-only -> exit 0, verdict keep
    def test_a3_missing_db_verdict_keep(self):
        parent = os.path.join(self.tmp, "ro-db")
        os.makedirs(parent)
        db = os.path.join(parent, "lease.sqlite")   # never created
        rel = self._release_dir("rel-t245-a3")
        try:
            os.chmod(parent, 0o555)
        except OSError:
            pass                                    # best effort on Windows
        try:
            code, vj, out, err = self._cli_verdict(db, rel)
        finally:
            os.chmod(parent, 0o755)
        self.assertEqual(code, 0, (code, out, err))
        self.assertIsNotNone(vj, out)
        self.assertEqual(vj["verdict"], "keep", vj)
        self.assertEqual(vj.get("reason"), "registry-unreadable", vj)
        self.assertTrue(os.path.isdir(rel))

    # A4: python cannot run -> installer keeps (never Remove-Release)
    @unittest.skipUnless(os.name == "nt" and PWSH,
                         "requires Windows + powershell")
    def test_a4_python_unrunnable_installer_keeps(self):
        r = self._gc_probe("a4-bad-python")
        self.assertEqual(r.returncode, 0,
                         "OUT:\n%s\nERR:\n%s" % (r.stdout, r.stderr))
        self.assertIn("SCENARIO a4-bad-python: PASS", r.stdout)

    # A5: stale $LASTEXITCODE=1 -> influences NEITHER keep NOR delete
    @unittest.skipUnless(os.name == "nt" and PWSH,
                         "requires Windows + powershell")
    def test_a5_stale_lastexitcode_ignored(self):
        r = self._gc_probe("a5-stale-exit")
        self.assertEqual(r.returncode, 0,
                         "OUT:\n%s\nERR:\n%s" % (r.stdout, r.stderr))
        self.assertIn("SCENARIO a5-stale-exit: PASS", r.stdout)

    # B1 pwsh level: release with a pre-T-245 lease.py -> keep + "old lease.py"
    @unittest.skipUnless(os.name == "nt" and PWSH,
                         "requires Windows + powershell")
    def test_b1_old_lease_py_installer_keeps(self):
        r = self._gc_probe("b1-old-lease")
        self.assertEqual(r.returncode, 0,
                         "OUT:\n%s\nERR:\n%s" % (r.stdout, r.stderr))
        self.assertIn("SCENARIO b1-old-lease: PASS", r.stdout)
        self.assertIn("old lease.py", r.stdout)

    # B1 python level: a pre-T-245 lease.py can never emit a verdict token
    def test_b1_old_lease_py_emits_no_verdict(self):
        stub = os.path.join(self.tmp, "old-lease.py")
        with open(stub, "w", encoding="utf-8") as f:
            f.write(
                'import argparse, json, sys\n'
                'ap = argparse.ArgumentParser(prog="bhkit.lease")\n'
                'ap.add_argument("--db", default=None)\n'
                'sub = ap.add_subparsers(dest="cmd", required=True)\n'
                'riu = sub.add_parser("release-in-use")\n'
                'riu.add_argument("release_dir")\n'
                'args = ap.parse_args()\n'
                'print(json.dumps({"in_use": False, "pids": [],'
                ' "release_dir": args.release_dir}))\n'
                'sys.exit(1)\n')
        code, vj, out, err = self._cli_verdict(None, self.tmp,
                                              lease_file=stub)
        self.assertNotEqual(code, 10, (code, out, err))
        self.assertIsNone(vj, "old lease.py must emit no verdict JSON")
        self.assertEqual(code, 2, "argparse rejects --verdict-token")

    # C1: truly idle (no rows, no leases) -> exit 10 + collectable verdict
    def test_c1_idle_release_verdict_collectable(self):
        db = self._make_db()
        rel = self._release_dir("rel-t245-c1")
        code, vj, out, err = self._cli_verdict(db, rel)
        self.assertEqual(code, 10, (code, out, err))
        self.assertIsNotNone(vj, out)
        self.assertEqual(vj["verdict"], "collectable", vj)
        self.assertEqual(
            os.path.normcase(os.path.normpath(vj["release_dir"])),
            os.path.normcase(os.path.normpath(os.path.abspath(rel))), vj)

    # C1 installer level: positive verdict -> the GC actually deletes
    @unittest.skipUnless(os.name == "nt" and PWSH,
                         "requires Windows + powershell")
    def test_c1_collectable_installer_deletes(self):
        r = self._gc_probe("c1-collectable")
        self.assertEqual(r.returncode, 0,
                         "OUT:\n%s\nERR:\n%s" % (r.stdout, r.stderr))
        self.assertIn("SCENARIO c1-collectable: PASS", r.stdout)

    # C2: registry row, dead pid, overdue heartbeat -> exit 10 (may delete)
    def test_c2_dead_pid_overdue_row_verdict_collectable(self):
        db = self._make_db()
        rel = self._release_dir("rel-t245-c2")
        con = sqlite3.connect(db)
        try:
            con.execute("INSERT INTO registry VALUES(?,?,?,?,?)",
                        (self._dead_pid(), "t245", rel, 0.0, 0.0))
            con.commit()
        finally:
            con.close()
        code, vj, out, err = self._cli_verdict(db, rel)
        self.assertEqual(code, 10, (code, out, err))
        self.assertIsNotNone(vj, out)
        self.assertEqual(vj["verdict"], "collectable", vj)

    # C3: a live lease (real holder process, registry row live) -> keep
    def test_c3_live_lease_verdict_keep(self):
        db = self._make_db()
        rel = self._release_dir("rel-t245-c3")
        ready = os.path.join(self.tmp, "child-ready")
        env = dict(os.environ)
        env.update({
            "T243_LEASE_PATH": LEASE_FILE,
            "T245_READY": ready,
            "BH_LEASE_DB": db,
            "BH_RELEASE_DIR": rel,          # registers the holder against rel
            "BH_CDP_URL": "http://127.0.0.1:9",
        })
        child = subprocess.Popen(
            [sys.executable, "-c",
             "import importlib.util,os,sys,time\n"
             "spec=importlib.util.spec_from_file_location("
             "'l',os.environ['T243_LEASE_PATH'])\n"
             "m=importlib.util.module_from_spec(spec)\n"
             "spec.loader.exec_module(m)\n"
             "r=m.lease_acquire('t245-tab',ttl=60)\n"
             "assert r.get('ok'), r\n"
             "open(os.environ['T245_READY'],'w').write('1')\n"
             "time.sleep(60)\n"],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 20
            while not os.path.exists(ready) and time.time() < deadline:
                self.assertIsNone(child.poll(), "lease-holder child died")
                time.sleep(0.05)
            self.assertTrue(os.path.exists(ready),
                            "child never acquired its lease")
            code, vj, out, err = self._cli_verdict(db, rel)
        finally:
            child.kill()
            child.wait(timeout=15)
        self.assertEqual(code, 0, (code, out, err))
        self.assertIsNotNone(vj, out)
        self.assertEqual(vj["verdict"], "keep", vj)
        self.assertEqual(vj.get("reason"), "in-use", vj)
        # the holder registers its own os.getpid(); a venv python.exe can
        # re-exec, so Popen.pid is the launcher and the holder a grandchild
        self.assertTrue(vj.get("pids"), vj)

    # regression guard: the legacy 0/1 contract must survive unchanged --
    # other callers (pre-T-245 installers) still read exit 0/1, never 10
    def test_legacy_release_in_use_contract_unchanged(self):
        db = self._make_db()
        rel = self._release_dir("rel-t245-legacy")
        p = subprocess.run(
            [sys.executable, LEASE_FILE, "--db", db,
             "release-in-use", rel],
            capture_output=True, text=True, timeout=90)
        self.assertEqual(p.returncode, 1,
                         "legacy not-in-use still exits 1 (other callers)")
        live = subprocess.Popen(
            [sys.executable, "-c", "import time;time.sleep(30)"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self._registry_row(live.pid, rel)
            p2 = subprocess.run(
                [sys.executable, LEASE_FILE, "--db", db,
                 "release-in-use", rel],
                capture_output=True, text=True, timeout=90)
            self.assertEqual(p2.returncode, 0, "legacy in-use still exits 0")
        finally:
            live.kill()
            live.wait(timeout=15)


# --- T-246: lease-TTL-derived liveness, clock-skew guard, invalid pid --------
# Oracle rows A1-A2, B1-B2, C1-C2, D1-D2 + the (b) live-lease proof. The old
# _REGISTRY_HB_FRESH=120s constant is gone: a dead pid's row is "over" only
# when now > heartbeat + _CLOCK_SKEW AND now > every lease expiry attributable
# to that pid (clamped to the _TTL_MAX ceiling). Every unknown -> keep.
class T246Liveness(T243Case):

    def _lease_row(self, owner_run_id, expires_at, created_at, epoch=1):
        """Insert a lease row directly (full control over times/run_id)."""
        con = lease._connect()
        try:
            con.execute(
                "INSERT OR REPLACE INTO leases"
                "(instance,target_id,epoch,owner_run_id,expires_at,depth,"
                "created_at) VALUES(?,?,?,?,?,1,?)",
                ("t246-inst", "t246-tab", epoch, owner_run_id,
                 float(expires_at), float(created_at)))
            con.commit()
        finally:
            con.close()

    # A1: live lease (TTL=600) keeps a dead pid's row even with a heartbeat
    # older than both the removed 120s constant and the 300s skew bound.
    # "pid sống" is modelled as the lease owner still inside its TTL: a
    # literally-live pid is kept by _pid_alive under BOTH versions and can
    # never show the red->green delta (see NOTES-t246.md).
    def test_a1_live_lease_ttl_keeps_row_in_use(self):
        rel = self._release_dir("rel-t246-a1")
        pid = self._dead_plausible_pid()
        now = time.time()
        self._registry_row(pid, rel, heartbeat=now - 599)
        self._lease_row(self._attributed(pid, "t246a1"),
                        expires_at=now + 600, created_at=now - 1)
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        self.assertEqual(code, 0, "caller-level: dir must be kept")

    # A2: same shape, TTL=30 already 40s past -> expired -> collectable.
    def test_a2_expired_attributed_lease_is_collectable(self):
        rel = self._release_dir("rel-t246-a2")
        pid = self._dead_plausible_pid()
        now = time.time()
        self._registry_row(pid, rel, heartbeat=now - 599)
        self._lease_row(self._attributed(pid, "t246a2"),
                        expires_at=now - 10, created_at=now - 40)
        res = lease.release_in_use(rel)
        self.assertFalse(res["in_use"], res)
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        self.assertEqual(code, 1, "expired lease -> GC allowed")

    # B1: heartbeat in the future is corrupt data -> keep, reason clock_skew.
    def test_b1_future_heartbeat_is_clock_skew_keep(self):
        rel = self._release_dir("rel-t246-b1")
        pid = self._dead_plausible_pid()
        self._registry_row(pid, rel, heartbeat=time.time() + 7200)
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)
        self.assertEqual(res.get("reason"), "clock_skew", res)
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        self.assertEqual(code, 0)

    # B2: dead pid + no lease + heartbeat beyond the skew bound -> collectable.
    # NOTE: the card's literal "now - 10" sits INSIDE the 300s skew window —
    # req1's own formula keeps such rows (see test_b2_oracle_literal and
    # NOTES-t246.md). This test exercises the collectable path the row means.
    def test_b2_dead_pid_overdue_data_collectable(self):
        rel = self._release_dir("rel-t246-b2")
        pid = self._dead_plausible_pid()
        self._registry_row(
            pid, rel,
            heartbeat=time.time() - (lease._CLOCK_SKEW + 60))
        res = lease.release_in_use(rel)
        self.assertFalse(res["in_use"], res)
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        self.assertEqual(code, 1)

    # B2 literal: heartbeat = now - 10 is still inside heartbeat+SKEW, so
    # req1 keeps the row. Pins the implemented contract for the card's exact
    # input (card-internal inconsistency documented in NOTES-t246.md).
    def test_b2_oracle_literal_recent_hb_kept(self):
        rel = self._release_dir("rel-t246-b2lit")
        pid = self._dead_plausible_pid()
        self._registry_row(pid, rel, heartbeat=time.time() - 10)
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)

    # C1: pid that cannot exist on this platform -> unknown -> keep.
    # Invalid pid never speeds GC and never concludes "dead".
    def test_c1_implausible_pid_is_unknown_keep(self):
        rel = self._release_dir("rel-t246-c1")
        odd = 12345 if os.name == "nt" else 99999999
        with mock.patch.object(os, "name", "nt"):
            self._registry_row(odd, rel, heartbeat=time.time() - 86400)
            res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)
        self.assertIn("unknown", res.get("reason") or "", res)
        code, _out, _err = self._cli_release_in_use(
            os.environ["BH_LEASE_DB"], rel)
        self.assertEqual(code, 0)

    # C2: pid 4 (System) is valid AND alive all boot -> forged row pins until
    # reboot. KNOWN LIMITATION, not a bug — documented in NOTES-t246.md.
    @unittest.skipUnless(os.name == "nt", "pid 4 is the Windows System pid")
    def test_c2_pid4_alive_known_limitation(self):
        rel = self._release_dir("rel-t246-c2")
        self._registry_row(4, rel, heartbeat=time.time() - 86400)
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)
        self.assertIn(4, res["pids"])

    # D1: lease_acquire refuses ttl > _TTL_MAX without creating a lease row.
    def test_d1_lease_acquire_rejects_ttl_above_max(self):
        res = lease.lease_acquire("t246-d1", run_id="t246-d1", ttl=99999)
        self.assertEqual(res, {"ok": False, "outcome": "TTL_TOO_LARGE"})
        self.assertEqual(lease.lease_status("t246-d1")["count"], 0, res)
        # boundary: exactly _TTL_MAX is still allowed
        ok = lease.lease_acquire("t246-d1b", run_id="t246-d1b",
                                 ttl=lease._TTL_MAX)
        self.assertTrue(ok["ok"], ok)
        lease.lease_release(ok["epoch"])

    # D2: expires_at forged to now + 10*_TTL_MAX is clamped to
    # min(created_at, now) + _TTL_MAX before comparison — the clamp bound
    # equals the acquire ceiling so it cannot cut a valid lease.
    def test_d2_gc_clamps_tampered_expires_at(self):
        rel = self._release_dir("rel-t246-d2")
        pid = self._dead_plausible_pid()
        now = time.time()
        self._registry_row(pid, rel, heartbeat=now - 599)
        # created 100s ago -> clamp = now-100+3600 = now+3500 -> still live
        self._lease_row(self._attributed(pid, "t246d2a"),
                        expires_at=now + 10 * lease._TTL_MAX,
                        created_at=now - 100)
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)
        # created 4000s ago -> clamp = now-4000+3600 = now-400 -> past ->
        # the forged expiry no longer counts -> collectable
        rel2 = self._release_dir("rel-t246-d2b")
        pid2 = self._dead_plausible_pid()
        self._registry_row(pid2, rel2, heartbeat=now - 599)
        self._lease_row(self._attributed(pid2, "t246d2b"),
                        expires_at=now + 10 * lease._TTL_MAX,
                        created_at=now - 4000)
        res2 = lease.release_in_use(rel2)
        self.assertFalse(res2["in_use"], res2)

    # (b) a still-valid lease that could belong to a live pid blocks GC even
    # with no registry row proving the pid idle (e.g. register() failed).
    def test_live_lease_without_registry_row_keeps_dir(self):
        rel = self._release_dir("rel-t246-g1")
        now = time.time()
        self._lease_row(self._attributed(os.getpid(), "t246g1"),
                        expires_at=now + 300, created_at=now)
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)

    # ...but a live lease whose owner is registered to a DIFFERENT release
    # is provably not using this dir -> collectable.
    def test_live_lease_registered_elsewhere_does_not_block(self):
        rel = self._release_dir("rel-t246-g2")
        other = self._release_dir("rel-t246-g2-other")
        now = time.time()
        self._registry_row(os.getpid(), other, heartbeat=now)
        self._lease_row(self._attributed(os.getpid(), "t246g2"),
                        expires_at=now + 300, created_at=now)
        res = lease.release_in_use(rel)
        self.assertFalse(res["in_use"], res)

    # a live lease whose run_id cannot be attributed to any pid could belong
    # to anyone -> cannot prove idle -> keep.
    def test_unattributed_live_lease_keeps_dir(self):
        rel = self._release_dir("rel-t246-g3")
        now = time.time()
        self._lease_row("custom-run-id-no-pid",
                        expires_at=now + 300, created_at=now)
        res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)


# --- T-252: PR #4 review fixes --------------------------------------------------
# BUG1: ``_run_id_pid`` must parse ``host:pid:tail`` LEFT to right — the host
# component can never contain a colon but the tail may. With ``rsplit``,
# ``h:1234:17:worker`` yielded host="h:1234", pid=17: the row read as
# "attributable to a pid that is not ours", so _registry_release_if_idle
# DELETED a live process's registry row and GC could quarantine the release
# dir it runs from.
# BUG2: ``_lease_horizon`` anchored at ``created_at`` only — ``lease_renew``
# never touched it, so a lease acquired more than ``_TTL_MAX`` ago and then
# renewed had its clamp land in the past: a live owner read collectable and
# its release dir was quarantined underneath it. ``renewed_at`` now records
# the last proven-live instant (stamped on acquire, refreshed on renew and
# same-owner re-acquire, backfilled to ``created_at`` on migration).
class T252ReviewFixes(T243Case):

    def _frozen_lease_time(self, value):
        """lease.py sees time.time() == value; every other attr passes
        through to the real time module (no process-wide patching)."""
        fake = mock.Mock(wraps=time)
        fake.time.return_value = value
        return mock.patch.object(lease, "time", fake)

    # BUG1 — run ids with a colon inside the tail still resolve the real pid.
    def test_run_id_pid_parses_pid_from_the_left(self):
        host = socket.gethostname()
        pid = os.getpid()
        rid = "%s:%d:17:worker" % (host, pid)   # colon inside the tail
        self.assertEqual(lease._run_id_pid(rid), (host.lower(), pid))
        # malformed / unattributable shapes still parse to None
        for bad in ("custom-run-id",
                    "%s:notapid:x" % host,
                    "%s:-5:x" % host,
                    "%s:0:x" % host,
                    "a:b:%d:tail" % pid,
                    ":%d:x" % pid):
            self.assertIsNone(lease._run_id_pid(bad), bad)

    # BUG1 — end to end: a live lease under a colon-tail run id keeps the
    # owner's registry row when a different lease releases.
    def test_registry_row_kept_for_colon_tail_run_id(self):
        rid = "%s:%d:17:worker" % (socket.gethostname(), os.getpid())
        a = lease.lease_acquire("t252a-a", run_id=rid, ttl=30)
        b = lease.lease_acquire("t252a-b", run_id=rid, ttl=30)
        self.assertTrue(a["ok"] and b["ok"], (a, b))
        lease.lease_release(b["epoch"])   # A still live -> row must stay
        snap = lease.registry_snapshot()
        self.assertEqual(snap["count"], 1, snap)
        self.assertEqual(snap["registry"][0]["pid"], os.getpid())
        lease.lease_release(a["epoch"])
        self.assertEqual(lease.registry_snapshot()["count"], 0)

    # BUG2 — the card's required shape: acquire, advance past _TTL_MAX,
    # renew, then release_in_use must still report in use. The clock is
    # faked inside lease.py only: acquire at t0, renew at t0+3500 (inside
    # the first TTL), evaluate at t0+3700 — beyond created_at+_TTL_MAX but
    # inside renewed_at+_TTL_MAX.
    def test_renewed_lease_stays_in_use_past_ttl_max(self):
        rel = self._release_dir("rel-t252-renew")
        pid = self._dead_plausible_pid()
        t0 = time.time()
        rid = self._attributed(pid, "t252r")
        with self._frozen_lease_time(t0):
            a = lease.lease_acquire("t252-renew", run_id=rid,
                                    ttl=lease._TTL_MAX)
            self.assertTrue(a["ok"], a)
        # the (dead) owner's heartbeat went overdue long before t0+3700
        self._registry_row(pid, rel, heartbeat=t0)
        with self._frozen_lease_time(t0 + 3500):
            rn = lease.lease_renew(a["epoch"], ttl=lease._TTL_MAX)
            self.assertTrue(rn["ok"], rn)
        with self._frozen_lease_time(t0 + 3700):
            res = lease.release_in_use(rel)
        self.assertTrue(res["in_use"], res)
        # the renew stamped the lease's last-live proof
        con = lease._connect()
        try:
            row = con.execute(
                "SELECT created_at, renewed_at FROM leases WHERE epoch=?",
                (a["epoch"],)).fetchone()
        finally:
            con.close()
        self.assertAlmostEqual(row[0], t0, delta=1.0, msg=row)
        self.assertAlmostEqual(row[1], t0 + 3500, delta=1.0, msg=row)

    # BUG2 — migration: a pre-T-252 leases table gains renewed_at on
    # _connect, backfilled to created_at (never a failure, never a lease
    # made artificially younger/older than the data proves).
    def test_renewed_at_column_migrates_and_backfills(self):
        db = os.environ["BH_LEASE_DB"]
        os.makedirs(os.path.dirname(db), exist_ok=True)
        con = sqlite3.connect(db)
        try:
            con.execute(
                "CREATE TABLE leases(instance TEXT, target_id TEXT,"
                " epoch INTEGER, owner_run_id TEXT, expires_at REAL,"
                " depth INTEGER, created_at REAL,"
                " PRIMARY KEY(instance,target_id))")
            con.execute(
                "INSERT INTO leases VALUES('i','t',7,'r',?,1,?)",
                (time.time() + 600, time.time() - 100))
            con.execute("PRAGMA user_version=2")
            con.commit()
        finally:
            con.close()
        con = lease._connect()
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(leases)")}
            self.assertIn("renewed_at", cols)
            row = con.execute(
                "SELECT created_at, renewed_at FROM leases").fetchone()
            self.assertIsNotNone(row[1], row)
            self.assertEqual(row[1], row[0], "backfill must copy created_at")
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
