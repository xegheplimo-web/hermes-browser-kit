"""T-219a deploy mechanism tests — atomic flip + probe + registry + pin/kill.

stdlib unittest only: no browser, no CDP, no :9222, no fixture ports. Every
runtime path is redirected into a temp dir via env (HERMES_HOME, BH_LEASE_DB,
BH_CURRENT, BH_KILL_SWITCH, BH_KILL_AUDIT, BH_FOCUS_LOCK, BH_AGENT_WORKSPACE)
so NOTHING here touches the real %LOCALAPPDATA%\\hermes install.

Layout under test (mirrors install-bhkit.ps1):
    <lib>/bhkit/__init__.py         shim written by the installer
    <lib>/bhkit/current.json        {"version","release_dir"}
    <lib>/bhkit-releases/<v>/       bhkit/ package copy + manifest.json
"""
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = os.path.join(REPO, "kit")
BHKIT_SRC = os.path.join(KIT, "bhkit")
PS1 = os.path.join(REPO, "scripts", "install-bhkit.ps1")
PROBE = os.path.join(BHKIT_SRC, "probe.py")
LEASE = os.path.join(BHKIT_SRC, "lease.py")
PWSH = shutil.which("powershell") or shutil.which("powershell.exe")
OUT = os.path.join(REPO, "tests", "_out")


def _spec_load(path, name="mod_under_test"):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def build_release(release_dir, version, drop=(), extra=None):
    """Create <release_dir>/bhkit/ from the worktree kit + manifest.json."""
    pkg = os.path.join(release_dir, "bhkit")
    os.makedirs(pkg, exist_ok=True)
    for fn in sorted(os.listdir(BHKIT_SRC)):
        if fn.endswith(".py") and fn not in drop:
            shutil.copy(os.path.join(BHKIT_SRC, fn), os.path.join(pkg, fn))
    for name, content in (extra or {}).items():
        with open(os.path.join(pkg, name), "w") as f:
            f.write(content)
    files = []
    for root, _dirs, fs in os.walk(release_dir):
        for fn in sorted(fs):
            if fn == "manifest.json" or "__pycache__" in root:
                continue
            p = os.path.join(root, fn)
            files.append({
                "path": os.path.relpath(p, release_dir).replace(os.sep, "/"),
                "bytes": os.path.getsize(p),
                "sha256": _sha256(p),
            })
    files.sort(key=lambda e: e["path"])
    manifest = {
        "name": "bhkit-release", "version": version,
        "total_files": len(files),
        "total_bytes": sum(f["bytes"] for f in files),
        "files": files,
    }
    with open(os.path.join(release_dir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)
    return release_dir


def write_current(path, version, release_dir):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    rel = os.path.relpath(release_dir, os.path.dirname(path))
    data = {"schema": 1, "version": version, "release_dir": rel}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return data


class EnvCase(unittest.TestCase):
    """setUp/tearDown env isolation into a per-test temp dir."""

    ENV_KEYS = (
        "HERMES_HOME", "BH_LEASE_DB", "BH_CURRENT", "BH_KILL_SWITCH",
        "BH_KILL_AUDIT", "BH_FOCUS_LOCK", "BH_AGENT_WORKSPACE",
        "BH_GUARD", "BH_RUN_ID", "BH_VERSION", "BH_RELEASE_DIR",
        "BH_LIB_DIR", "BH_TRACE",
    )

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="t219a-")
        self._saved = {k: os.environ.get(k) for k in self.ENV_KEYS}
        home = os.path.join(self.tmp, "hermes")
        os.environ["HERMES_HOME"] = home
        os.environ["BH_LEASE_DB"] = os.path.join(home, "state", "l.sqlite")
        os.environ["BH_AGENT_WORKSPACE"] = os.path.join(self.tmp, "ws")
        for k in ("BH_CURRENT", "BH_KILL_SWITCH", "BH_KILL_AUDIT",
                  "BH_FOCUS_LOCK", "BH_GUARD", "BH_RUN_ID", "BH_VERSION",
                  "BH_RELEASE_DIR", "BH_LIB_DIR"):
            os.environ.pop(k, None)
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **kw):
        e = dict(os.environ)
        e.update({k: v for k, v in kw.items() if v is not None})
        return e

    def run_probe(self, *args, env=None):
        return subprocess.run(
            [sys.executable, PROBE] + list(args),
            capture_output=True, text=True,
            env=env or os.environ.copy())

    def lib(self):
        return os.path.join(self.tmp, "lib")


class ProbeTests(EnvCase):
    """The probe: PASS on good candidates, FAIL (non-zero) on broken ones."""

    def _layout(self, version="0.6.0rc1", drop=()):
        lib = self.lib()
        rel = os.path.join(lib, "bhkit-releases", version)
        build_release(rel, version, drop=drop)
        cur = os.path.join(lib, "bhkit", "current.json")
        write_current(cur, version, rel)
        return lib, rel, cur

    def test_probe_pass_on_good_release(self):
        lib, rel, cur = self._layout()
        r = self.run_probe("--release-dir", rel, "--current", cur)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PROBE PASS bhkit 0.6.0rc1", r.stdout)

    def test_probe_derives_current_from_own_location(self):
        lib, rel, cur = self._layout()
        probe = os.path.join(rel, "bhkit", "probe.py")
        r = subprocess.run([sys.executable, probe], capture_output=True,
                           text=True, env=os.environ.copy())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PROBE PASS", r.stdout)

    def test_probe_module_invocation(self):
        lib, rel, cur = self._layout()
        env = self.env(PYTHONPATH=KIT)
        r = subprocess.run(
            [sys.executable, "-m", "bhkit.probe", "--release-dir", rel,
             "--current", cur],
            capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_probe_fail_manifest_drift(self):
        lib, rel, cur = self._layout()
        with open(os.path.join(rel, "bhkit", "core.py"), "a") as f:
            f.write("# drift")
        r = self.run_probe("--release-dir", rel, "--current", cur)
        self.assertEqual(r.returncode, 1)
        self.assertIn("DRIFT bhkit/core.py", r.stdout)

    def test_probe_fail_missing_current(self):
        missing = os.path.join(self.lib(), "bhkit", "current.json")
        r = self.run_probe("--current", missing)
        self.assertEqual(r.returncode, 1)
        self.assertIn("current.json missing", r.stdout)

    def test_probe_fail_invalid_current(self):
        cur = os.path.join(self.lib(), "bhkit", "current.json")
        os.makedirs(os.path.dirname(cur))
        with open(cur, "w", encoding="utf-8") as f:
            f.write("{not json")
        r = self.run_probe("--current", cur)
        self.assertEqual(r.returncode, 1)
        self.assertIn("invalid JSON", r.stdout)

    def test_probe_fail_missing_release_dir(self):
        cur = os.path.join(self.lib(), "bhkit", "current.json")
        write_current(cur, "9.9.9", os.path.join(self.lib(),
                                                 "bhkit-releases", "9.9.9"))
        r = self.run_probe("--current", cur)
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing release dir", r.stdout)

    def test_probe_fail_version_mismatch(self):
        lib, rel, cur = self._layout(version="0.6.0rc1")
        # keep manifest+current consistent so check 3 (release __version__)
        # is what fires
        man = os.path.join(rel, "manifest.json")
        m = json.loads(_read(man))
        m["version"] = "0.0.0-other"
        _write(man, json.dumps(m))
        write_current(cur, "0.0.0-other", rel)
        r = self.run_probe("--release-dir", rel, "--current", cur)
        self.assertEqual(r.returncode, 1)
        self.assertIn("__version__", r.stdout)

    def test_probe_fail_release_dir_disagrees(self):
        lib, rel, cur = self._layout(version="0.6.0rc1")
        other = os.path.join(lib, "bhkit-releases", "0.9.9")
        build_release(other, "0.9.9")
        r = self.run_probe("--release-dir", other, "--current", cur)
        self.assertEqual(r.returncode, 1)
        self.assertIn("disagrees", r.stdout)

    def test_probe_fail_missing_lease_module(self):
        lib, rel, cur = self._layout(drop=("lease.py",))
        r = self.run_probe("--release-dir", rel, "--current", cur)
        self.assertEqual(r.returncode, 1)
        self.assertIn("lease", r.stdout.lower())

    def test_probe_kill_flag_set_still_passes(self):
        lib, rel, cur = self._layout()
        flag = os.path.join(self.tmp, "ks.flag")
        with open(flag, "w", encoding="utf-8") as f:
            f.write("stop")
        r = self.run_probe("--release-dir", rel, "--current", cur,
                           "--kill-flag", flag)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("SET", r.stdout)

    def test_probe_migrates_old_lease_db(self):
        lib, rel, cur = self._layout()
        db = os.path.join(self.tmp, "old.sqlite")
        con = sqlite3.connect(db)
        con.executescript(
            "CREATE TABLE leases(instance TEXT, target_id TEXT, epoch INTEGER,"
            " owner_run_id TEXT, expires_at REAL, depth INTEGER,"
            " created_at REAL, PRIMARY KEY(instance,target_id));"
            "CREATE TABLE lease_epochs(id INTEGER PRIMARY KEY AUTOINCREMENT);")
        con.commit()
        con.close()
        r = self.run_probe("--release-dir", rel, "--current", cur, "--db", db)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        con = sqlite3.connect(db)
        try:
            uv = con.execute("PRAGMA user_version").fetchone()[0]
            tables = {r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            con.close()
        self.assertGreaterEqual(int(uv), 2)
        self.assertIn("registry", tables)


class GuardSafetyTests(EnvCase):
    """Kill-switch + version pin at the _dispatch_input choke point."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, KIT)
        import bhkit.action_guard as ag
        cls.ag = ag

    def setUp(self):
        super().setUp()
        self.ag.disable()
        self.ag.runtime._CURRENT_CACHE.clear()
        self.addCleanup(self.ag.disable)

    def test_kill_switch_typed_outcome_zero_side_effects(self):
        flag = os.path.join(self.tmp, "ks.flag")
        audit = os.path.join(self.tmp, "audit.jsonl")
        _write(flag, "x")
        os.environ["BH_KILL_SWITCH"] = flag
        os.environ["BH_KILL_AUDIT"] = audit
        called = []
        self.ag.enable()
        with self.assertRaises(self.ag.KillSwitch) as cm:
            self.ag._dispatch_input("click", lambda: called.append(1))
        self.assertEqual(cm.exception.outcome, "KILL_SWITCH")
        self.assertEqual(called, [])
        # zero side effects: no lease DB file was ever created
        self.assertFalse(os.path.exists(os.environ["BH_LEASE_DB"]))
        # write-ahead audit line present with the frozen fields
        lines = _read(audit).strip().splitlines()
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual(rec["outcome"], "KILL_SWITCH")
        self.assertEqual(rec["action"], "click")
        self.assertEqual(rec["pid"], os.getpid())
        self.assertIn("version", rec)
        self.assertIn("ts", rec)
        # one ok=false trace line (§2.4 convention for guard failures)
        trace = os.path.join(os.environ["BH_AGENT_WORKSPACE"],
                             "bhkit-actions.jsonl")
        tl = [json.loads(l) for l in _read(trace).splitlines()]
        self.assertEqual(len(tl), 1)
        self.assertFalse(tl[0]["ok"])
        self.assertEqual(tl[0]["error"], "KILL_SWITCH")

    def test_version_skew_typed_outcome_zero_side_effects(self):
        cur = os.path.join(self.tmp, "current.json")
        write_current(cur, "9.9.9-other",
                      os.path.join(self.tmp, "rel", "9.9.9"))
        os.environ["BH_CURRENT"] = cur
        called = []
        self.ag.enable()
        with self.assertRaises(self.ag.VersionSkew) as cm:
            self.ag._dispatch_input("click", lambda: called.append(1))
        self.assertEqual(cm.exception.outcome, "VERSION_SKEW")
        self.assertEqual(called, [])
        self.assertFalse(os.path.exists(os.environ["BH_LEASE_DB"]))
        trace = os.path.join(os.environ["BH_AGENT_WORKSPACE"],
                             "bhkit-actions.jsonl")
        tl = [json.loads(l) for l in _read(trace).splitlines()]
        self.assertEqual(tl[0]["error"], "VERSION_SKEW")

    def test_invalid_current_in_deploy_context_skews(self):
        cur = os.path.join(self.tmp, "current.json")
        with open(cur, "w", encoding="utf-8") as f:
            f.write("{broken")
        os.environ["BH_CURRENT"] = cur
        self.ag.enable()
        with self.assertRaises(self.ag.VersionSkew):
            self.ag._dispatch_input("click", lambda: None)

    def test_checks_noop_when_guard_disabled(self):
        flag = os.path.join(self.tmp, "ks.flag")
        _write(flag, "x")
        os.environ["BH_KILL_SWITCH"] = flag
        cur = os.path.join(self.tmp, "current.json")
        write_current(cur, "9.9.9", os.path.join(self.tmp, "r"))
        os.environ["BH_CURRENT"] = cur
        called = []
        # disabled -> guarded() never reaches the choke point
        self.ag.guarded("click", lambda: called.append(1))
        self.assertEqual(called, [1])

    def test_matching_version_dispatch_proceeds(self):
        cur = os.path.join(self.tmp, "current.json")
        import bhkit
        write_current(cur, bhkit.__version__,
                      os.path.join(self.tmp, "rel", bhkit.__version__))
        os.environ["BH_CURRENT"] = cur
        os.environ["BH_FOCUS_LOCK"] = os.path.join(self.tmp, "focus.lock")
        called = []
        self.ag.enable()
        # offline dispatch: target resolution patched, revision capture
        # degrades to None (no harness), lease works against the temp DB.
        orig = self.ag._current_target_id
        self.ag._current_target_id = lambda: "tab-1"
        try:
            res = self.ag._dispatch_input(
                "upload", lambda: {"ok": True, "x": called.append(1)})
        finally:
            self.ag._current_target_id = orig
        self.assertTrue(res["ok"])
        self.assertEqual(called, [1])
        self.assertIsInstance(res["lease"]["epoch"], int)


class RegistryTests(EnvCase):
    """lease.py registry: additive migration + lifecycle + GC signals."""

    def setUp(self):
        super().setUp()
        self.lease = _spec_load(LEASE, "lease_mod_%d" % id(self))

    def test_old_db_migration_additive(self):
        db = os.environ["BH_LEASE_DB"]
        os.makedirs(os.path.dirname(db), exist_ok=True)
        con = sqlite3.connect(db)  # simulate a pre-registry install
        con.executescript(
            "CREATE TABLE leases(instance TEXT, target_id TEXT, epoch INTEGER,"
            " owner_run_id TEXT, expires_at REAL, depth INTEGER,"
            " created_at REAL, PRIMARY KEY(instance,target_id));"
            "CREATE TABLE lease_epochs(id INTEGER PRIMARY KEY AUTOINCREMENT);")
        con.execute("INSERT INTO leases VALUES('i','t',7,'old-owner',1e12,1,1)")
        con.commit()
        con.close()
        r = self.lease.lease_acquire("t2", run_id="mig:1:a", ttl=30)
        self.assertTrue(r["ok"], r)
        con = sqlite3.connect(db)
        uv = con.execute("PRAGMA user_version").fetchone()[0]
        rows = con.execute("SELECT COUNT(*) FROM leases").fetchone()[0]
        tables = {x[0] for x in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        self.assertGreaterEqual(uv, self.lease.SCHEMA_VERSION)
        self.assertIn("registry", tables)
        self.assertGreaterEqual(rows, 1)  # old lease row survived migration

    def test_acquire_registers_release_deregisters(self):
        os.environ["BH_VERSION"] = "0.6.0-rc1"
        os.environ["BH_RELEASE_DIR"] = os.path.join(self.tmp, "rel", "rc1")
        self.assertEqual(self.lease.registry_snapshot()["count"], 0)
        r = self.lease.lease_acquire("t", run_id="h:%d:a" % os.getpid(), ttl=30)
        self.assertTrue(r["ok"])
        snap = self.lease.registry_snapshot()
        self.assertEqual(snap["count"], 1)
        row = snap["registry"][0]
        self.assertEqual(row["pid"], os.getpid())
        self.assertEqual(row["version"], "0.6.0-rc1")
        self.assertTrue(row["alive"])
        self.lease.lease_release(r["epoch"])
        self.assertEqual(self.lease.registry_snapshot()["count"], 0)

    def test_release_in_use_live_vs_dead_pid(self):
        rel = os.path.join(self.tmp, "rel", "rc1")
        self.lease.registry_register(version="v", release_dir=rel)
        res = self.lease.release_in_use(rel)
        self.assertTrue(res["in_use"])
        self.assertEqual(res["pids"], [os.getpid()])
        # T-246: a provably dead pid stops blocking GC once its heartbeat is
        # past the clock-skew bound and no live lease is attributable to it.
        # (An impossible pid is 'unknown' -> keep, so the dead pid must be
        # plausible; the heartbeat is backdated past _CLOCK_SKEW.)
        self.lease.registry_deregister()
        dead = 0x7FFFFFFE if os.name == "nt" else 4194302
        self.lease.registry_register(version="v", release_dir=rel, pid=dead)
        con = sqlite3.connect(os.environ["BH_LEASE_DB"])
        try:
            con.execute("UPDATE registry SET heartbeat=? WHERE pid=?",
                        (self.lease.time.time()
                         - self.lease._CLOCK_SKEW - 60, dead))
            con.commit()
        finally:
            con.close()
        self.assertFalse(self.lease.release_in_use(rel)["in_use"])

    def test_registry_survives_lease_expiry_takeover(self):
        # Drill-c shape: B on rc1' holds a lease; rollback happens; B's lease
        # TTL expires; C (rc1) acquires and both registry rows attribute the
        # right release to the right pid.
        rel_old = os.path.join(self.tmp, "rel", "rc1")
        rel_new = os.path.join(self.tmp, "rel", "rc1p")
        self.lease.registry_register(version="rc1p", release_dir=rel_new,
                                     pid=os.getpid())
        b = self.lease.lease_acquire("tab", run_id="b:1:x", ttl=0.15)
        self.assertTrue(b["ok"])
        import time as _t
        _t.sleep(0.3)  # TTL expiry -> C can take over
        c = self.lease.lease_acquire("tab", run_id="c:1:y", ttl=30)
        self.assertTrue(c["ok"])
        self.assertGreater(c["epoch"], b["epoch"])
        in_use = self.lease.release_in_use(rel_new)
        self.assertTrue(in_use["in_use"])  # our pid still registered on rc1'
        self.lease.lease_release(c["epoch"])


@unittest.skipUnless(PWSH, "powershell not available")
@unittest.skipUnless(os.name == "nt", "installer is Windows-only")
class InstallerTests(EnvCase):
    """End-to-end install-bhkit.ps1 runs into temp lib dirs."""

    def setUp(self):
        super().setUp()
        self.libdir = os.path.join(self.lib(), "bhkit")
        self.releases = os.path.join(self.lib(), "bhkit-releases")

    def run_install(self, *extra, expect=0):
        env = os.environ.copy()
        env["BH_PYTHON"] = sys.executable
        cmd = [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", PS1,
               "-TargetDir", self.libdir, "-AllowDirty"] + list(extra)
        r = subprocess.run(cmd, capture_output=True, text=True, env=env,
                           timeout=180)
        self._last = r
        if expect is not None:
            self.assertEqual(r.returncode, expect,
                             "rc=%d\nOUT:\n%s\nERR:\n%s"
                             % (r.returncode, r.stdout[-3000:], r.stderr[-2000:]))
        return r

    def _src(self, version):
        src = os.path.join(self.tmp, "src-%s" % version, "bhkit")
        os.makedirs(src)
        for fn in os.listdir(BHKIT_SRC):
            if fn.endswith(".py"):
                shutil.copy(os.path.join(BHKIT_SRC, fn), os.path.join(src, fn))
        init = os.path.join(src, "__init__.py")
        content = _read(init).replace(
            '__version__ = "0.6.0rc1"', '__version__ = "%s"' % version)
        with open(init, "w", encoding="utf-8") as f:
            f.write(content)
        return os.path.dirname(src)

    def _imported_version(self):
        code = ("import sys;sys.path.insert(0,%r);import bhkit;"
                "print(bhkit.__version__)" % self.lib())
        r = subprocess.run([sys.executable, "-c", code],
                           capture_output=True, text=True)
        return r

    def _release_named(self, prefix):
        return [d for d in os.listdir(self.releases) if d.startswith(prefix)]

    def test_install_happy_path_and_shim_import(self):
        r = self.run_install()
        cur = json.loads(_read(os.path.join(self.libdir, "current.json")))
        self.assertEqual(cur["version"], "0.6.0rc1")
        # T-226: release dirs are named <version>+<hash-prefix>
        rels = self._release_named("0.6.0rc1+")
        self.assertEqual(len(rels), 1, os.listdir(self.releases))
        rel = os.path.join(self.releases, rels[0])
        self.assertTrue(os.path.isfile(os.path.join(rel, "manifest.json")))
        self.assertTrue(os.path.isfile(os.path.join(rel, "bhkit", "probe.py")))
        shim = _read(os.path.join(self.libdir, "__init__.py"))
        self.assertIn("bhkit shim", shim)
        # candidate + active probe both ran
        self.assertIn("probe[candidate]: PROBE PASS", r.stdout)
        self.assertIn("probe[active]: PROBE PASS", r.stdout)
        # the shim resolves the release
        ri = self._imported_version()
        self.assertEqual(ri.stdout.strip(), "0.6.0rc1", ri.stderr)

    def test_second_deploy_flip_and_old_release_kept(self):
        self.run_install()
        self.run_install("-SourceDir", self._src("0.7.0-rc1"))
        cur = json.loads(_read(os.path.join(self.libdir, "current.json")))
        self.assertEqual(cur["version"], "0.7.0-rc1")
        ri = self._imported_version()
        self.assertEqual(ri.stdout.strip(), "0.7.0-rc1", ri.stderr)
        self.assertEqual(len(self._release_named("0.6.0rc1+")), 1)
        self.assertEqual(len(self._release_named("0.7.0-rc1+")), 1)

    def test_candidate_probe_failure_blocks_flip(self):
        self.run_install()  # v1 live
        bad_src = os.path.join(self.tmp, "bad-src", "bhkit")
        os.makedirs(bad_src)
        for fn in os.listdir(BHKIT_SRC):
            if fn.endswith(".py") and fn != "lease.py":  # registry check dies
                shutil.copy(os.path.join(BHKIT_SRC, fn), os.path.join(bad_src, fn))
        init = os.path.join(bad_src, "__init__.py")
        with open(init, "w", encoding="utf-8") as f:
            f.write(_read(os.path.join(BHKIT_SRC, "__init__.py")).replace(
                '__version__ = "0.6.0rc1"', '__version__ = "9.9.9-bad"'))
        r = self.run_install("-SourceDir", os.path.dirname(bad_src), expect=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("CANDIDATE PROBE FAILED", r.stdout + r.stderr)
        # the flip never happened
        cur = json.loads(_read(os.path.join(self.libdir, "current.json")))
        self.assertEqual(cur["version"], "0.6.0rc1")

    def test_midflip_garbage_staged_isolated(self):
        self.run_install()
        cur = os.path.join(self.libdir, "current.json")
        before = _read(cur)
        # simulate a writer killed after writing a partial staged file
        with open(cur + ".staged", "w", encoding="utf-8") as f:
            f.write('{"version": "0.0.0-corrupt", "release_')
        # readers see only the intact pointer
        r = self.run_probe("--current", cur)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(_read(cur), before)
        # and the next deploy overwrites the garbage staged file cleanly
        self.run_install("-SourceDir", self._src("0.7.0-rc1"))
        self.assertEqual(json.loads(_read(cur))["version"], "0.7.0-rc1")

    def test_locked_reader_flip_fails_current_stays_valid(self):
        self.run_install()
        cur = os.path.join(self.libdir, "current.json")
        before = _read(cur)
        # a reader holding current.json open WITHOUT delete-sharing blocks
        # the rename -> bounded retries -> FAIL without flipping.
        GENERIC_READ = 0x80000000
        FILE_SHARE_RW = 0x3  # read|write, NOT delete
        import ctypes
        h = ctypes.windll.kernel32.CreateFileW(
            str(cur), GENERIC_READ, FILE_SHARE_RW, None, 3, 0, None)
        self.assertNotEqual(h, -1)
        try:
            r = self.run_install("-SourceDir", self._src("0.7.0-rc1"),
                                 expect=None)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("atomic flip FAILED", r.stdout + r.stderr)
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
        self.assertEqual(_read(cur), before)

    def test_gc_refuses_release_with_live_pid(self):
        # T-226: installer-created releases are pinned and never GC'd; the GC
        # only ever removes UNPINNED foreign dirs, and even those only when no
        # live pid uses them. Simulate two unpinned releases (e.g. left by the
        # old installer): one with a live pid, one without.
        self.run_install()                                        # 0.6.0rc1+hh
        rel_old = os.path.join(self.releases, "0.5.0")
        rel_dead = os.path.join(self.releases, "0.5.1-t")
        build_release(rel_old, "0.5.0")
        build_release(rel_dead, "0.5.1-t")
        # register OUR (live) pid on the oldest release via its lease.py
        lease_mod = _spec_load(
            os.path.join(rel_old, "bhkit", "lease.py"), "lease_gc_test")
        old = lease_mod.registry_register(version="0.5.0",
                                          release_dir=rel_old)
        self.assertTrue(old["ok"])
        self.run_install("-SourceDir", self._src("0.5.2-t"))
        left = sorted(os.listdir(self.releases))
        self.assertIn("0.5.0", left)   # live pid -> protected
        self.assertEqual(len(self._release_named("0.5.2-t+")), 1)  # active+pinned
        self.assertEqual(len(self._release_named("0.6.0rc1+")), 1)  # pinned
        self.assertNotIn("0.5.1-t", left)  # unpinned, no live pid -> gc'd
        self.assertIn("keep release 0.5.0", self._last.stdout)

    def test_gc_refuses_release_with_garbage_pid(self):
        # T-259 regression: a registry row whose pid can never be a live
        # process is UNKNOWN, not dead -- GC must keep the release
        # (fail closed), exactly like the live-pid case above. pid=-1 is
        # implausible on every platform (_pid_plausible rejects it), so
        # release_in_use reports unknown-pid -> in_use.
        self.run_install()                                        # 0.6.0rc1+hh
        rel_old = os.path.join(self.releases, "0.5.0")
        rel_dead = os.path.join(self.releases, "0.5.1-t")
        build_release(rel_old, "0.5.0")
        build_release(rel_dead, "0.5.1-t")
        lease_mod = _spec_load(
            os.path.join(rel_old, "bhkit", "lease.py"), "lease_gc_garbage")
        old = lease_mod.registry_register(version="0.5.0",
                                          release_dir=rel_old, pid=-1)
        self.assertTrue(old["ok"])
        self.run_install("-SourceDir", self._src("0.5.2-t"))
        left = sorted(os.listdir(self.releases))
        self.assertIn("0.5.0", left)   # unknown pid -> protected
        self.assertNotIn("0.5.1-t", left)  # unpinned, provably idle -> gc'd
        self.assertIn("keep release 0.5.0", self._last.stdout)

    def test_legacy_flat_install_archived(self):
        # simulate the production pre-T-219a layout: flat package, no shim,
        # and (like the real 0.5.0 install) no lease/guard/probe modules.
        legacy_only = {"__init__.py", "core.py", "ops.py", "runtime.py",
                       "selftest.py", "observe.py", "intercept.py",
                       "session.py"}
        for fn in os.listdir(BHKIT_SRC):
            if fn.endswith(".py") and fn in legacy_only:
                os.makedirs(self.libdir, exist_ok=True)
                shutil.copy(os.path.join(BHKIT_SRC, fn),
                            os.path.join(self.libdir, fn))
        init = os.path.join(self.libdir, "__init__.py")
        _write(init, _read(init).replace(
            '__version__ = "0.6.0rc1"', '__version__ = "0.5.0"'))
        # T-226: archiving a flat install is an explicit mode, not a side
        # effect of Build; with no lease registry to drain-check, -Force is
        # required.
        self.run_install("-Mode", "MigrateLegacy", "-Force")
        cur = json.loads(_read(os.path.join(self.libdir, "current.json")))
        self.assertEqual(cur["version"], "0.5.0")
        # old flat package was archived as a legacy release
        legacy = self._release_named("0.5.0+legacy.")
        self.assertEqual(len(legacy), 1, os.listdir(self.releases))
        old_rel = os.path.join(self.releases, legacy[0])
        self.assertTrue(os.path.isfile(
            os.path.join(old_rel, "bhkit", "__init__.py")))
        # the flat dir was renamed aside, not deleted
        pre = [d for d in os.listdir(os.path.dirname(self.libdir))
               if d.startswith("bhkit.pre-shim-")]
        self.assertEqual(len(pre), 1)
        # a normal Build now deploys the next release on top
        self.run_install("-SourceDir", self._src("0.7.0-rc1"))
        cur = json.loads(_read(os.path.join(self.libdir, "current.json")))
        self.assertEqual(cur["version"], "0.7.0-rc1")
        # lib/bhkit now holds ONLY shim + current.json
        left = set(os.listdir(self.libdir))
        self.assertEqual(left, {"__init__.py", "current.json"})
        ri = self._imported_version()
        self.assertEqual(ri.stdout.strip(), "0.7.0-rc1", ri.stderr)

    def test_shim_refuses_missing_and_invalid_current(self):
        self.run_install()
        cur = os.path.join(self.libdir, "current.json")
        code = ("import sys;sys.path.insert(0,%r);import bhkit" % self.lib())
        # missing current.json -> ImportError, non-zero, no fallback
        os.remove(cur)
        r = subprocess.run([sys.executable, "-c", code],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("bhkit shim", r.stderr)
        # invalid JSON -> same refusal
        with open(cur, "w", encoding="utf-8") as f:
            f.write("{oops")
        r = subprocess.run([sys.executable, "-c", code],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ImportError", r.stderr)


if __name__ == "__main__":
    unittest.main()
