"""T-256 rollback honesty — module-surface guard, schema guard, rehearsal.

stdlib unittest only (same style as test_installer_immutability.py). Every
path lives under tempfile.mkdtemp(); nothing touches %LOCALAPPDATA%\\hermes.

Fake releases are assembled by copying real module files out of kit/bhkit --
never by running -Mode Build. All pins use origin='legacy' so the
installer-owned legacy probe verifies them (version + __file__ under the
release + tree hash) without needing a manifest.json or a live lease DB.

Module sets are chosen so `import bhkit` still works on DEGRADED releases:
__init__ hard-imports .core/.ops and fail-soft-imports the M2 modules, so the
missing pair here is action_guard+session (both floor modules, both optional
at package level).
"""
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BHKIT_SRC = os.path.join(REPO, "kit", "bhkit")
PS1 = os.environ.get("BHKIT_INSTALLER_PS1") or os.path.join(
    REPO, "scripts", "install-bhkit.ps1")
PWSH = shutil.which("powershell") or shutil.which("powershell.exe")
REQUIRED = os.environ.get("BHKIT_REQUIRE_INSTALLER_TESTS") == "1"

ALL_MODULES = ["__init__", "action_guard", "core", "intercept", "lease",
               "observe", "ops", "probe", "runtime", "selftest", "session"]
DEGRADED_MISSING = ["action_guard", "session"]
DEGRADED_MODULES = [m for m in ALL_MODULES if m not in DEGRADED_MISSING]

SHIM = '"""bhkit shim -- resolves the active release via current.json.\n\nbhkit shim test double.\n"""\n'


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


def _tree_hash(pkg_dir):
    """Canonical tree hash -- MUST match Get-TreeHash in install-bhkit.ps1."""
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


class RollbackHonestyCase(unittest.TestCase):
    """Temp-dir lib layout + installer runner (never the live install)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="t256-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.libdir = os.path.join(self.tmp, "lib", "bhkit")
        self.releases = os.path.join(self.tmp, "lib", "bhkit-releases")
        self.pins = os.path.join(self.tmp, "lib", "bhkit-pins.json")
        self.hermes_home = os.path.join(self.tmp, "hermes-home")
        self.lease_db = os.path.join(self.hermes_home, "state",
                                     "bhkit-lease.sqlite")
        if not PWSH or os.name != "nt":
            if REQUIRED:
                self.fail("BHKIT_REQUIRE_INSTALLER_TESTS=1 but "
                          "powershell/Windows is unavailable")
            self.skipTest("requires Windows + powershell")

    def run_install(self, *extra, expect=0, extra_env=None):
        env = os.environ.copy()
        env["BH_PYTHON"] = sys.executable
        env["HERMES_HOME"] = self.hermes_home
        env["BH_LEASE_DB"] = self.lease_db
        if extra_env:
            env.update(extra_env)
        cmd = [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", PS1,
               "-TargetDir", self.libdir] + list(extra)
        r = subprocess.run(cmd, capture_output=True, text=True, env=env,
                           timeout=300)
        self._last = r
        if expect is not None:
            self.assertEqual(r.returncode, expect,
                             "rc=%d\nOUT:\n%s\nERR:\n%s"
                             % (r.returncode, r.stdout[-3000:],
                                r.stderr[-2000:]))
        return r

    # -- fixture builders -------------------------------------------------

    def make_release(self, rid, modules):
        """Seal a fake release dir by copying real kit module files."""
        pkg = os.path.join(self.releases, rid, "bhkit")
        os.makedirs(pkg, exist_ok=True)
        for m in modules:
            shutil.copy(os.path.join(BHKIT_SRC, m + ".py"),
                        os.path.join(pkg, m + ".py"))
        return _tree_hash(pkg)

    def write_pins(self, entries):
        """entries: {rid: (version, tree_hash)} -- origin is always legacy."""
        pins = []
        for rid, (ver, th) in entries.items():
            pins.append({"release_id": rid, "version": ver,
                         "tree_hash": th, "source_commit": "",
                         "origin": "legacy",
                         "created_at": "2026-11-18T00:00:00+00:00"})
        _write(self.pins, json.dumps({"schema": 1, "pins": pins}))

    def write_install(self, rid, ver, tree_hash):
        """Shim __init__.py + current.json pointing at rid."""
        os.makedirs(self.libdir, exist_ok=True)
        _write(os.path.join(self.libdir, "__init__.py"), SHIM)
        rel = os.path.relpath(os.path.join(self.releases, rid), self.libdir)
        cur = {"schema": 1, "version": ver, "release_id": rid,
               "release_dir": rel, "tree_hash": tree_hash,
               "flipped_at": "2026-11-18T00:00:00+00:00",
               "flipped_by": "test"}
        _write(os.path.join(self.libdir, "current.json"),
               json.dumps(cur, indent=1))

    def healthy_pair(self):
        """current=FULL pinned release; returns (current_rid, current_hash)."""
        rid = "0.6.0rc1+aaaa0001"
        th = self.make_release(rid, ALL_MODULES)
        self.write_pins({rid: ("0.6.0rc1", th)})
        self.write_install(rid, "0.6.0rc1", th)
        return rid, th

    def add_release(self, rid, modules, pin=True):
        th = self.make_release(rid, modules)
        if pin:
            pins = json.loads(_read(self.pins))["pins"]
            pins.append({"release_id": rid, "version": "0.6.0rc1",
                         "tree_hash": th, "source_commit": "",
                         "origin": "legacy",
                         "created_at": "2026-11-18T00:00:00+00:00"})
            _write(self.pins, json.dumps({"schema": 1, "pins": pins}))
        return th

    def current_json_text(self):
        return _read(os.path.join(self.libdir, "current.json"))


class ModuleSurfaceGuardTests(RollbackHonestyCase):
    """Rollback to a release missing required modules."""

    def _setup_degraded(self):
        self.healthy_pair()
        rid = "0.5.0+bbbb0002"
        self.add_release(rid, DEGRADED_MODULES)
        return rid

    def test_rollback_missing_modules_refused(self):
        rid = self._setup_degraded()
        before = self.current_json_text()
        r = self.run_install("-Mode", "Rollback", "-ReleaseId", rid,
                             expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        self.assertIn("module-surface", out.lower())
        self.assertIn("action_guard", out)
        self.assertIn("session", out)
        self.assertIn("-AllowModuleLoss", out)
        self.assertEqual(self.current_json_text(), before)

    def test_rollback_missing_modules_allowed(self):
        rid = self._setup_degraded()
        r = self.run_install("-Mode", "Rollback", "-ReleaseId", rid,
                             "-AllowModuleLoss")
        self.assertIn("DEGRADED", r.stdout)
        self.assertIn("missing", r.stdout)
        self.assertIn("action_guard", r.stdout)
        self.assertIn("session", r.stdout)
        cur = json.loads(self.current_json_text())
        self.assertEqual(cur["release_id"], rid)


class RehearseRollbackTests(RollbackHonestyCase):
    """-Mode RehearseRollback: full rollback on a temp copy, live untouched."""

    def test_rehearse_rollback_live_root_unchanged(self):
        self.healthy_pair()
        rid = "0.5.0+bbbb0002"
        self.add_release(rid, ALL_MODULES)

        roots = (self.libdir, self.releases, self.pins)
        before_files = {}
        for root in roots:
            for r, _d, files in os.walk(root):
                for fn in files:
                    p = os.path.join(r, fn)
                    before_files[os.path.relpath(p, self.tmp)] = _sha256(p)
        before_hash = _root_hash(*roots)
        cur_before = self.current_json_text()
        tmpdir = tempfile.gettempdir()
        rehearse_before = set(glob.glob(os.path.join(tmpdir,
                                                     "bhkit-rehearse-*")))

        r = self.run_install("-Mode", "RehearseRollback", "-ReleaseId", rid)
        self.assertIn("rehearsal live-root hash (before):", r.stdout)
        self.assertIn("rehearsal live-root hash (after):", r.stdout)
        self.assertIn("PASS", r.stdout)
        self.assertIn("rolled back to %s" % rid, r.stdout)

        # live install byte-identical
        for rel, sha in before_files.items():
            self.assertEqual(_sha256(os.path.join(self.tmp, rel)), sha,
                             "live file changed: %s" % rel)
        after_files = set()
        for root in roots:
            for r2, _d, files in os.walk(root):
                for fn in files:
                    after_files.add(os.path.relpath(
                        os.path.join(r2, fn), self.tmp))
        self.assertEqual(set(before_files), after_files)
        self.assertEqual(_root_hash(*roots), before_hash)
        self.assertEqual(self.current_json_text(), cur_before)

        # temp rehearsal root removed -- scoped to dirs this run could
        # have created; foreign bhkit-rehearse-* dirs may come and go
        rehearse_after = set(glob.glob(os.path.join(tmpdir,
                                                    "bhkit-rehearse-*")))
        self.assertEqual(rehearse_after - rehearse_before, set())

    def test_rehearse_rollback_preserves_foreign_rehearse_dirs(self):
        """A foreign bhkit-rehearse-* dir (another run's scratch) must
        still be present after this rehearsal -- the installer only ever
        removes the dir it created itself."""
        self.healthy_pair()
        rid = "0.5.0+bbbb0002"
        self.add_release(rid, ALL_MODULES)
        foreign = os.path.join(tempfile.gettempdir(),
                               "bhkit-rehearse-19990101-000000000-999999")
        _write(os.path.join(foreign, "marker.txt"), "foreign\n")
        self.addCleanup(shutil.rmtree, foreign, True)

        r = self.run_install("-Mode", "RehearseRollback", "-ReleaseId", rid)
        self.assertIn("PASS", r.stdout)
        self.assertIn("rolled back to %s" % rid, r.stdout)
        self.assertEqual(_read(os.path.join(foreign, "marker.txt")),
                         "foreign\n")

    def test_manifest_release_with_broken_import_refused(self):
        """A manifest-bearing release must satisfy its own imports, not just
        resolution: a sealed module that raises on import is DEGRADED (PR #7).
        """
        self.healthy_pair()
        rid = "0.6.0rc1+dddd0004"
        pkg = os.path.join(self.releases, rid, "bhkit")
        os.makedirs(pkg, exist_ok=True)
        for m in ALL_MODULES:
            shutil.copy(os.path.join(BHKIT_SRC, m + ".py"),
                        os.path.join(pkg, m + ".py"))
        _write(os.path.join(pkg, "boom.py"),
               "import definitely_not_installed_dep\n")
        _write(os.path.join(self.releases, rid, "manifest.json"), json.dumps({
            "schema": 1, "version": "0.6.0rc1",
            "files": [{"path": "bhkit/%s.py" % m}
                      for m in list(ALL_MODULES) + ["boom"]],
        }))
        th = _tree_hash(pkg)
        self.write_pins({rid: ("0.6.0rc1", th)})

        r = self.run_install("-Mode", "RehearseRollback", "-ReleaseId", rid,
                             expect=1)
        out = (r.stdout or "") + (r.stderr or "")
        self.assertIn("missing required module(s)", out)
        self.assertIn("boom", out)

        # -AllowModuleLoss accepts it, but says DEGRADED out loud
        r2 = self.run_install("-Mode", "RehearseRollback", "-ReleaseId", rid,
                              "-AllowModuleLoss")
        out2 = (r2.stdout or "") + (r2.stderr or "")
        self.assertIn("DEGRADED", out2)
        self.assertIn("boom", out2)


class RollbackRefusalTests(RollbackHonestyCase):
    """Existing refusal behaviour must not regress."""

    def test_rollback_unpinned_release_refused(self):
        self.healthy_pair()
        rid = "0.5.0+bbbb0002"
        self.add_release(rid, ALL_MODULES, pin=False)  # on disk, no pin
        before = self.current_json_text()
        r = self.run_install("-Mode", "Rollback", "-ReleaseId", rid,
                             expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no pin", r.stdout + r.stderr)
        self.assertEqual(self.current_json_text(), before)


class SchemaGuardTests(RollbackHonestyCase):
    """Forward-looking schema guard on Rollback."""

    def _fake_live_db(self, user_version):
        os.makedirs(os.path.dirname(self.lease_db), exist_ok=True)
        con = sqlite3.connect(self.lease_db)
        try:
            con.execute("PRAGMA user_version=%d" % user_version)
            con.commit()
        finally:
            con.close()

    def test_schema_downgrade_refused_and_allowed(self):
        self.healthy_pair()
        rid = "0.5.0+bbbb0002"
        self.add_release(rid, ALL_MODULES)  # ships real lease.py (v3)
        self._fake_live_db(9)               # live DB is NEWER than target
        before = self.current_json_text()

        r = self.run_install("-Mode", "Rollback", "-ReleaseId", rid,
                             expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        out = r.stdout + r.stderr
        self.assertIn("schema guard", out.lower())
        self.assertIn("SCHEMA_VERSION 3", out)
        self.assertIn("user_version 9", out)
        self.assertIn("AllowSchemaDowngrade", out)
        self.assertEqual(self.current_json_text(), before)

        r2 = self.run_install("-Mode", "Rollback", "-ReleaseId", rid,
                              "-AllowSchemaDowngrade")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        out2 = r2.stdout + r2.stderr
        self.assertIn("user_version 9", out2)
        self.assertIn("SCHEMA_VERSION 3", out2)
        cur = json.loads(self.current_json_text())
        self.assertEqual(cur["release_id"], rid)


if __name__ == "__main__":
    unittest.main()
