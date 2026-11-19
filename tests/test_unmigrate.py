"""T-272 un-migrate — standalone rescue path back to a flat install.

stdlib unittest only (same style as test_install_rollback.py). Every path
lives under tempfile.mkdtemp(); nothing touches %LOCALAPPDATA%\\hermes.

The sandbox install is built by the REAL installer (-Mode Build -AllowDirty)
into a temp lib dir; the script under test is scripts/unmigrate-bhkit.ps1 --
a SEPARATE rescue script, not an installer mode (D-055). BHKIT_UNMIGRATE_PS1
overrides the path under test: point it at a nonexistent file and every test
goes RED (the base-commit proof for this task, run in NOTES-t272.md).

BHKIT_TEST_FAIL_UNMIGRATE is a TEST-ONLY hook inside the script: "smoke"
forces the post-swap import to fail so the snapshot-restore path can be
asserted. Never set outside tests.

When BHKIT_REQUIRE_INSTALLER_TESTS=1 a skip is a failure.
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BHKIT_SRC = os.path.join(REPO, "kit", "bhkit")
INSTALLER_PS1 = os.path.join(REPO, "scripts", "install-bhkit.ps1")
UNMIGRATE_PS1 = os.environ.get("BHKIT_UNMIGRATE_PS1") or os.path.join(
    REPO, "scripts", "unmigrate-bhkit.ps1")
PWSH = shutil.which("powershell") or shutil.which("powershell.exe")
REQUIRED = os.environ.get("BHKIT_REQUIRE_INSTALLER_TESTS") == "1"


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
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _spec_load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tree_hash(pkg_dir):
    """Canonical tree hash -- MUST match Get-TreeHash in install-bhkit.ps1
    (same implementation as test_installer_immutability.py)."""
    entries = []
    for root, dirs, files in os.walk(pkg_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in files:
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, pkg_dir).replace(os.sep, "/")
            if rel == "manifest.json" or fn.lower().endswith(".pyc"):
                continue
            entries.append((rel, _sha256(p)))
    entries.sort(key=lambda e: e[0])
    blob = "\n".join("%s %s" % e for e in entries)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _root_hash(*roots):
    """Mirror of Get-InstallRootHash: every file, no exclusions."""
    lines = []
    idx = 0
    for root in roots:
        if not os.path.exists(root):
            continue
        idx += 1
        leaf = os.path.basename(os.path.normpath(root))
        if os.path.isdir(root):
            rroot = os.path.normpath(root)
            for r, _dirs, files in os.walk(rroot):
                for fn in files:
                    p = os.path.join(r, fn)
                    rel = os.path.relpath(p, rroot).replace(os.sep, "/")
                    lines.append("%d/%s/%s %s" % (idx, leaf, rel, _sha256(p)))
        else:
            lines.append("%d/%s %s" % (idx, leaf, _sha256(root)))
    lines.sort()
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _file_set(root):
    out = set()
    for r, _dirs, files in os.walk(root):
        for fn in files:
            out.add(os.path.relpath(os.path.join(r, fn), root))
    return out


class UnmigrateCase(unittest.TestCase):
    """Temp lib layout + installer/unmigrate runners (never the live install)."""

    ENV_KEYS = ("HERMES_HOME", "BH_LEASE_DB", "BH_CURRENT", "BH_VERSION",
                "BH_RELEASE_DIR", "BHKIT_TEST_FAIL_UNMIGRATE")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="t272-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.libdir = os.path.join(self.tmp, "lib", "bhkit")
        self.releases = os.path.join(self.tmp, "lib", "bhkit-releases")
        self.pins = os.path.join(self.tmp, "lib", "bhkit-pins.json")
        self.hermes_home = os.path.join(self.tmp, "hermes-home")
        self.lease_db = os.path.join(self.hermes_home, "state",
                                     "bhkit-lease.sqlite")
        self._saved = {k: os.environ.get(k) for k in self.ENV_KEYS}
        self.addCleanup(self._restore_env)
        os.environ["HERMES_HOME"] = self.hermes_home
        os.environ["BH_LEASE_DB"] = self.lease_db
        for k in ("BH_CURRENT", "BH_VERSION", "BH_RELEASE_DIR",
                  "BHKIT_TEST_FAIL_UNMIGRATE"):
            os.environ.pop(k, None)
        if not PWSH or os.name != "nt":
            if REQUIRED:
                self.fail("BHKIT_REQUIRE_INSTALLER_TESTS=1 but "
                          "powershell/Windows is unavailable")
            self.skipTest("requires Windows + powershell")

    def _restore_env(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _env(self, extra=None):
        env = os.environ.copy()
        env["BH_PYTHON"] = sys.executable
        env["HERMES_HOME"] = self.hermes_home
        env["BH_LEASE_DB"] = self.lease_db
        if extra:
            env.update(extra)
        return env

    def run_install(self, *extra, expect=0):
        cmd = [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               INSTALLER_PS1, "-TargetDir", self.libdir] + list(extra)
        r = subprocess.run(cmd, capture_output=True, text=True,
                           env=self._env(), timeout=300)
        self._last_install = r
        if expect is not None:
            self.assertEqual(r.returncode, expect,
                             "rc=%d\nOUT:\n%s\nERR:\n%s"
                             % (r.returncode, r.stdout[-3000:],
                                r.stderr[-2000:]))
        return r

    def run_unmigrate(self, *extra, expect=0, extra_env=None):
        cmd = [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               UNMIGRATE_PS1, "-TargetDir", self.libdir] + list(extra)
        r = subprocess.run(cmd, capture_output=True, text=True,
                           env=self._env(extra_env), timeout=300)
        self._last = r
        if expect is not None:
            self.assertEqual(r.returncode, expect,
                             "rc=%d\nOUT:\n%s\nERR:\n%s"
                             % (r.returncode, r.stdout[-3000:],
                                r.stderr[-2000:]))
        return r

    # -- fixture helpers ----------------------------------------------------

    def build_sandbox(self):
        """Real installer Build into the temp lib dir -> (rid, tree_hash)."""
        self.run_install("-Mode", "Build", "-AllowDirty")
        cur = json.loads(_read(os.path.join(self.libdir, "current.json")))
        active = cur["release_dir"]
        if not os.path.isabs(active):
            active = os.path.normpath(os.path.join(self.libdir, active))
        self.active_dir = os.path.abspath(active)
        self.active_rid = cur["release_id"]
        self.active_hash = cur["tree_hash"]
        return self.active_rid, self.active_hash

    def unmigrated_dirs(self):
        """bhkit-releases-unmigrated-* siblings of the releases dir."""
        parent = os.path.dirname(self.releases)
        if not os.path.isdir(parent):
            return []
        return [d for d in os.listdir(parent)
                if d.startswith("bhkit-releases-unmigrated-")
                and os.path.isdir(os.path.join(parent, d))]

    def lib_state(self):
        """(file set, root hash) over the whole lib dir for drift checks."""
        lib = os.path.dirname(self.libdir)
        return _file_set(lib), _root_hash(lib)

    def staging_dirs(self):
        return [d for d in os.listdir(self.libdir)
                if d.startswith("unmigrate-staging-")]


class ScriptExistsTest(unittest.TestCase):
    """The rescue script must exist -- a missing script can never pass."""

    def test_unmigrate_script_exists(self):
        self.assertTrue(os.path.isfile(UNMIGRATE_PS1),
                        "un-migrate script missing: %s" % UNMIGRATE_PS1)


class HappyPathTests(UnmigrateCase):
    """(a) happy path on a real sandbox install."""

    def test_happy_path_flat_layout_restored(self):
        rid, th = self.build_sandbox()
        r = self.run_unmigrate()
        out = r.stdout + r.stderr
        self.assertIn("SMOKE PASS", out)

        # flat layout: real __init__.py (no shim marker), no pointer files
        init = _read(os.path.join(self.libdir, "__init__.py"))
        self.assertNotIn("bhkit shim", init)
        self.assertIn('__version__ = "0.6.0rc1"', init)
        self.assertEqual([f for f in os.listdir(self.libdir)
                          if f.startswith("current.json")], [])
        # flat tree hash equals the hash the installer recorded
        self.assertEqual(_tree_hash(self.libdir), th)
        # manifest state gone: no pins file, no releases dir, no staging
        self.assertFalse(os.path.exists(self.pins))
        self.assertFalse(os.path.isdir(self.releases))
        self.assertEqual(self.staging_dirs(), [])
        # releases renamed (kept), never deleted
        kept = self.unmigrated_dirs()
        self.assertEqual(len(kept), 1)
        kept_rel = os.path.join(os.path.dirname(self.releases),
                                kept[0], rid)
        self.assertTrue(os.path.isfile(
            os.path.join(kept_rel, "manifest.json")))
        self.assertTrue(os.path.isfile(
            os.path.join(kept_rel, "bhkit", "core.py")))
        # smoke import resolves to the flat dir
        code = ("import sys;sys.path.insert(0,%r);import bhkit;"
                "print(bhkit.__version__);print(bhkit.__file__)"
                % os.path.dirname(self.libdir))
        ri = subprocess.run([sys.executable, "-c", code],
                            capture_output=True, text=True)
        self.assertEqual(ri.returncode, 0, ri.stderr)
        lines = ri.stdout.strip().splitlines()
        self.assertEqual(lines[0], "0.6.0rc1")
        self.assertTrue(os.path.normcase(os.path.abspath(lines[1])).startswith(
            os.path.normcase(self.libdir) + os.sep), lines[1])


class RefusalTests(UnmigrateCase):
    """(b)-(d) every refusal exits non-zero and changes nothing."""

    def test_in_use_release_refused(self):
        """(b) a live registered pid on the active release -> refuse."""
        rid, _th = self.build_sandbox()
        lease = _spec_load(os.path.join(BHKIT_SRC, "lease.py"),
                           "lease_t272_inuse")
        reg = lease.registry_register(version="0.6.0rc1",
                                      release_dir=self.active_dir)
        self.assertTrue(reg["ok"], reg)
        self.addCleanup(lease.registry_deregister)
        files_before, hash_before = self.lib_state()

        r = self.run_unmigrate(expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        self.assertIn("idle", out.lower())
        # nothing mutated: shim + pointer intact, releases dir untouched
        files_after, hash_after = self.lib_state()
        self.assertEqual(files_before, files_after)
        self.assertEqual(hash_before, hash_after)
        self.assertEqual(self.staging_dirs(), [])

    def test_missing_or_corrupt_current_refused(self):
        """(c) missing then corrupt current.json -> refuse, no mutation."""
        self.build_sandbox()
        cur = os.path.join(self.libdir, "current.json")
        good = _read(cur)

        os.remove(cur)
        files_before, hash_before = self.lib_state()
        r = self.run_unmigrate(expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("current.json", (r.stdout + r.stderr).lower())
        self.assertEqual(self.lib_state(), (files_before, hash_before))
        self.assertFalse(os.path.exists(cur))

        _write(cur, "{oops not json")
        files_before, hash_before = self.lib_state()
        r = self.run_unmigrate(expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("current.json", (r.stdout + r.stderr).lower())
        self.assertEqual(self.lib_state(), (files_before, hash_before))
        self.assertEqual(_read(cur), "{oops not json")

        # a corrupt run leaves the install fixable: restore + it unmigrates
        _write(cur, good)
        self.run_unmigrate()
        self.assertEqual(self.staging_dirs(), [])

    def test_tree_hash_mismatch_refused(self):
        """(d) staged flat hash != current.json tree_hash -> refuse."""
        rid, th = self.build_sandbox()
        with open(os.path.join(self.active_dir, "bhkit", "core.py"),
                  "a", encoding="utf-8") as f:
            f.write("\n# tampered after seal\n")
        files_before, hash_before = self.lib_state()

        r = self.run_unmigrate(expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        self.assertIn("hash", out.lower())
        # shim + pointer intact; the tampered release is the only change and
        # it was made by the test, not the script
        files_after, hash_after = self.lib_state()
        self.assertEqual(files_before, files_after)
        self.assertEqual(hash_before, hash_after)
        self.assertIn("bhkit shim",
                      _read(os.path.join(self.libdir, "__init__.py")))
        self.assertEqual(self.staging_dirs(), [])


class PlanAndCleanupTests(UnmigrateCase):
    """(e) -DryRun plans only; (f) releases renamed (kept), never deleted."""

    def test_dry_run_prints_plan_zero_writes(self):
        rid, th = self.build_sandbox()
        files_before, hash_before = self.lib_state()
        db_before = _sha256(self.lease_db) if os.path.isfile(
            self.lease_db) else None

        r = self.run_unmigrate("-DryRun")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        self.assertIn("DRY", out.upper())
        self.assertIn("unmigrate-staging-", out)
        self.assertIn("bhkit-releases-unmigrated-", out)
        self.assertIn(rid, out)
        # zero file changes, including no lease-DB write
        files_after, hash_after = self.lib_state()
        self.assertEqual(files_before, files_after)
        self.assertEqual(hash_before, hash_after)
        if db_before:
            self.assertEqual(_sha256(self.lease_db), db_before)
        self.assertEqual(self.staging_dirs(), [])

    def test_releases_renamed_kept_not_deleted(self):
        rid, th = self.build_sandbox()
        rel_core = os.path.join(self.active_dir, "bhkit", "core.py")
        core_hash = _sha256(rel_core)

        self.run_unmigrate()
        self.assertFalse(os.path.isdir(self.releases),
                         "bhkit-releases must be renamed away")
        kept = self.unmigrated_dirs()
        self.assertEqual(len(kept), 1, os.listdir(
            os.path.dirname(self.releases)))
        kept_rel = os.path.join(os.path.dirname(self.releases),
                                kept[0], rid)
        # the versioned release is fully kept: dir + manifest + bytes
        self.assertTrue(os.path.isdir(os.path.join(kept_rel, "bhkit")))
        self.assertTrue(os.path.isfile(
            os.path.join(kept_rel, "manifest.json")))
        self.assertEqual(_sha256(os.path.join(kept_rel, "bhkit", "core.py")),
                         core_hash)
        man = json.loads(_read(os.path.join(kept_rel, "manifest.json")))
        self.assertEqual(man["release_id"], rid)
        self.assertEqual(man["tree_hash"], th)


class LockAndRestoreTests(UnmigrateCase):
    """Registry lock mutual exclusion + smoke-failure snapshot restore."""

    def _hold_registry_lock(self):
        """Own a BEGIN IMMEDIATE write lock on the sandbox lease DB."""
        code = ("import sqlite3,sys\n"
                "con = sqlite3.connect(%r, timeout=10.0)\n"
                "con.execute('BEGIN IMMEDIATE')\n"
                "print('LOCKED', flush=True)\n"
                "sys.stdin.read()\n" % self.lease_db)
        p = subprocess.Popen([sys.executable, "-u", "-c", code],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        line = p.stdout.readline().strip()
        self.assertEqual(line, "LOCKED", "lock helper failed to start")
        self.addCleanup(self._drop_lock, p)
        return p

    def _drop_lock(self, p):
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            p.wait(timeout=15)
        except Exception:
            try:
                p.terminate()
            except Exception:
                pass
            try:
                p.wait(timeout=15)
            except Exception:
                pass
        for stream in (p.stdout, p.stderr):
            try:
                stream.close()
            except Exception:
                pass

    def test_registry_lock_refuses_second_run(self):
        """A held registry write lock = another un-migrate mid-flight."""
        self.build_sandbox()
        files_before, hash_before = self.lib_state()
        self._hold_registry_lock()

        r = self.run_unmigrate(expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("lock", (r.stdout + r.stderr).lower())
        self.assertEqual(self.lib_state(), (files_before, hash_before))

    def test_smoke_failure_restores_snapshot(self):
        """BHKIT_TEST_FAIL_UNMIGRATE=smoke: post-swap import fails -> the
        pre-swap state is restored byte-identical."""
        self.build_sandbox()
        files_before, hash_before = self.lib_state()
        cur_text = _read(os.path.join(self.libdir, "current.json"))
        init_text = _read(os.path.join(self.libdir, "__init__.py"))

        r = self.run_unmigrate(expect=None,
                               extra_env={"BHKIT_TEST_FAIL_UNMIGRATE":
                                          "smoke"})
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("smoke", (r.stdout + r.stderr).lower())
        # shim install restored: same files, same bytes, pointer intact
        files_after, hash_after = self.lib_state()
        self.assertEqual(files_before, files_after)
        self.assertEqual(hash_before, hash_after)
        self.assertEqual(_read(os.path.join(self.libdir, "current.json")),
                         cur_text)
        self.assertEqual(_read(os.path.join(self.libdir, "__init__.py")),
                         init_text)
        self.assertEqual(self.staging_dirs(), [])

        # the failed run left no lock behind: a clean re-run un-migrates
        self.run_unmigrate()
        self.assertFalse(os.path.exists(
            os.path.join(self.libdir, "current.json")))


if __name__ == "__main__":
    unittest.main()
