"""T-228 kill tests — hard-kill recovery at the installer's write points.

Drives scripts/install-bhkit.ps1 through real PowerShell invocations in temp
dirs (same style as test_installer_immutability.py). BHKIT_TEST_FAULT_AFTER is
a TEST-ONLY hook inside the installer: set to a named point, the installer
throws there and dies as if the machine lost power. Never set outside tests.

Points (named <mode>.<phase>):
    migrate.after-copy    staging copy done, before Directory.Move
    migrate.before-flip   release sealed + pinned + drained, before pointer
    migrate.after-flip    current.json flipped inside the flat dir, before
                          the flat dir is renamed to bhkit.pre-shim-*
    build.after-seal      staging moved to <v>+<h8>, before seal re-verify
    build.before-flip     candidate probe passed, before Invoke-AtomicFlip
    build.after-flip      flip landed, before the active probe / bootstrap

Every case: kill -> state must still satisfy the single-source-of-truth
invariant (a present current.json parses and points at a complete release;
a shim __init__.py implies a valid current.json; no live .staging-* dirs) ->
re-run WITHOUT the env var converges to the target state.

RECOVERY (migrate.after-flip): a kill between the flat-dir flip and the
pre-shim rename leaves a VALID current.json inside the still-flat install.
MigrateLegacy treats a current.json* under a non-shim __init__.py as an
artifact of the interrupted run -- warns, drops it via Remove-Staging,
then converges on the already-sealed release. A real shim install (init
carries "bhkit shim") is still refused as before.

BHKIT_INSTALLER_PS1 overrides the installer under test (red-check: point it
at the pre-hook script from `git show 34e47d4:scripts/install-bhkit.ps1` --
the env var then has no effect and every case goes RED on the first assert).
BHKIT_REQUIRE_INSTALLER_TESTS=1 turns the non-Windows skip into a failure.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BHKIT_SRC = os.path.join(REPO, "kit", "bhkit")
PS1 = os.environ.get("BHKIT_INSTALLER_PS1") or os.path.join(
    REPO, "scripts", "install-bhkit.ps1")
FIXTURE_PKG = os.path.join(REPO, "tests", "fixtures", "legacy-0.5.0", "bhkit")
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
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _tree_hash(pkg_dir):
    """Canonical tree hash — MUST match Get-TreeHash in install-bhkit.ps1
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


FIXTURE_HASH = _tree_hash(FIXTURE_PKG)
LEGACY_RID = "0.5.0+legacy.%s" % FIXTURE_HASH[:8]
RC1_VERSION = "0.6.0rc1"


def _release_dirs(releases_dir):
    if not os.path.isdir(releases_dir):
        return []
    return [d for d in os.listdir(releases_dir)
            if os.path.isdir(os.path.join(releases_dir, d))
            and not d.startswith(".staging-")]


def _staging_dirs(releases_dir):
    if not os.path.isdir(releases_dir):
        return []
    return [d for d in os.listdir(releases_dir)
            if os.path.isdir(os.path.join(releases_dir, d))
            and d.startswith(".staging-")]


def _current(libdir):
    return json.loads(_read(os.path.join(libdir, "current.json")))


def _resolve_current(libdir):
    cur = _current(libdir)
    rd = cur["release_dir"]
    if not os.path.isabs(rd):
        rd = os.path.normpath(os.path.join(libdir, rd))
    return cur, os.path.abspath(rd)


class KillCase(unittest.TestCase):
    """Temp lib layout + installer runner with the fault-injection env."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="t228-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.libdir = os.path.join(self.tmp, "lib", "bhkit")
        self.releases = os.path.join(self.tmp, "lib", "bhkit-releases")
        self.pins = os.path.join(self.tmp, "lib", "bhkit-pins.json")
        if not PWSH or os.name != "nt":
            if REQUIRED:
                self.fail("BHKIT_REQUIRE_INSTALLER_TESTS=1 but "
                          "powershell/Windows is unavailable")
            self.skipTest("requires Windows + powershell")

    def run_install(self, *extra, expect=0, fault=None):
        env = os.environ.copy()
        env["BH_PYTHON"] = sys.executable
        env["HERMES_HOME"] = os.path.join(self.tmp, "hermes-home")
        env["BH_LEASE_DB"] = os.path.join(env["HERMES_HOME"], "state",
                                          "bhkit-lease.sqlite")
        env.pop("BHKIT_TEST_FAULT_AFTER", None)
        if fault is not None:
            env["BHKIT_TEST_FAULT_AFTER"] = fault
        cmd = [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", PS1,
               "-TargetDir", self.libdir] + list(extra)
        r = subprocess.run(cmd, capture_output=True, text=True, env=env,
                           timeout=180)
        self._last = r
        if expect is not None:
            self.assertEqual(r.returncode, expect,
                             "rc=%d\nOUT:\n%s\nERR:\n%s"
                             % (r.returncode, r.stdout[-3000:],
                                r.stderr[-2000:]))
        return r

    def build(self, *extra, expect=0, fault=None):
        # -AllowDirty: tests run against a worktree that legitimately has
        # uncommitted files; the dirty-tree refusal itself is out of scope.
        return self.run_install("-Mode", "Build", "-AllowDirty", *extra,
                                expect=expect, fault=fault)

    def migrate(self, expect=0, fault=None):
        return self.run_install("-Mode", "MigrateLegacy", "-Force",
                                expect=expect, fault=fault)

    def flat_install(self):
        """Lay the checked-in legacy fixture down as the flat install."""
        os.makedirs(self.libdir, exist_ok=True)
        for fn in os.listdir(FIXTURE_PKG):
            if fn.endswith(".py"):
                shutil.copy(os.path.join(FIXTURE_PKG, fn),
                            os.path.join(self.libdir, fn))

    def _src(self, version):
        """A -SourceDir copy of the repo kit with __version__ overridden."""
        src = os.path.join(self.tmp, "src-%s" % version, "bhkit")
        os.makedirs(src, exist_ok=True)
        for fn in os.listdir(BHKIT_SRC):
            if fn.endswith(".py"):
                shutil.copy(os.path.join(BHKIT_SRC, fn),
                            os.path.join(src, fn))
        init = os.path.join(src, "__init__.py")
        _write(init, re.sub(r'__version__\s*=\s*"[^"]*"',
                            '__version__ = "%s"' % version, _read(init)))
        return os.path.dirname(src)

    # -- shared state assertions --------------------------------------------

    def _flat_files_intact(self):
        """Every fixture .py still sits byte-identical in lib/bhkit."""
        for fn in os.listdir(FIXTURE_PKG):
            if fn.endswith(".py"):
                p = os.path.join(self.libdir, fn)
                self.assertTrue(os.path.isfile(p), "flat file missing: %s" % fn)
                self.assertEqual(_sha256(p),
                                 _sha256(os.path.join(FIXTURE_PKG, fn)),
                                 "flat file drifted: %s" % fn)

    def _flat_pristine(self):
        """Flat install untouched: fixture hash, zero pointer artifacts."""
        self.assertEqual(_tree_hash(self.libdir), FIXTURE_HASH)
        self.assertEqual([f for f in os.listdir(self.libdir)
                          if f.startswith("current.json")], [])

    def _current_points_at(self, rid):
        cur, active = _resolve_current(self.libdir)
        self.assertEqual(cur["release_id"], rid)
        self.assertEqual(active, os.path.abspath(
            os.path.join(self.releases, rid)))
        # the pointed release is complete and honest: bhkit/ tree hash must
        # equal the hash recorded in the pointer
        self.assertEqual(
            _tree_hash(os.path.join(active, "bhkit")), cur["tree_hash"])

    def _legacy_migrated(self):
        """Full post-migrate end state: shim dir + pointer + kept flat."""
        self._current_points_at(LEGACY_RID)
        self.assertIn("bhkit shim", _read(os.path.join(self.libdir,
                                                       "__init__.py")))
        pre = [d for d in os.listdir(os.path.dirname(self.libdir))
               if d.startswith("bhkit.pre-shim-")]
        self.assertEqual(len(pre), 1, os.listdir(
            os.path.dirname(self.libdir)))
        self.assertEqual(_staging_dirs(self.releases), [])

    def _rollback_to_legacy(self):
        r = self.run_install("-Mode", "Rollback", "-ReleaseId", LEGACY_RID)
        self.assertIn("LEGACY PROBE PASS", r.stdout)
        self._current_points_at(LEGACY_RID)

    # -- migrate points ------------------------------------------------------

    def test_kill_migrate_after_copy(self):
        """Kill after the staging copy: flat install must be fully intact,
        the half-made .staging-* dir is scratch the re-run cleans."""
        self.flat_install()
        r = self.migrate(expect=None, fault="migrate.after-copy")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self._flat_pristine()
        # the copy already happened -- exactly one scratch dir is left
        self.assertEqual(len(_staging_dirs(self.releases)), 1,
                         os.listdir(self.releases))
        self.assertEqual(_release_dirs(self.releases), [])

        r = self.migrate()
        self.assertIn("LEGACY PROBE PASS", r.stdout)
        self.assertEqual(_release_dirs(self.releases), [LEGACY_RID])
        self._legacy_migrated()

    def test_kill_migrate_before_flip(self):
        """Kill with the release sealed + pinned but the pointer untouched:
        flat install intact, release reusable by the re-run."""
        self.flat_install()
        r = self.migrate(expect=None, fault="migrate.before-flip")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self._flat_pristine()
        # release already moved + pinned; no flip attempted
        self.assertEqual(_release_dirs(self.releases), [LEGACY_RID])
        self.assertEqual(_tree_hash(os.path.join(
            self.releases, LEGACY_RID, "bhkit")), FIXTURE_HASH)
        pins = json.loads(_read(self.pins))["pins"]
        self.assertEqual([p["release_id"] for p in pins], [LEGACY_RID])
        self.assertEqual(_staging_dirs(self.releases), [])

        r = self.migrate()
        self.assertIn("reusing existing legacy release", r.stdout)
        self.assertIn("LEGACY PROBE PASS", r.stdout)
        self.assertEqual(_release_dirs(self.releases), [LEGACY_RID])
        self._legacy_migrated()

    def test_kill_migrate_after_flip(self):
        """Kill between the flat-dir flip and the pre-shim rename. The
        stranded current.json inside the still-flat dir is an artifact of
        the interrupted migrate, not a shim install: MigrateLegacy drops
        pointer/staging files (warns) and converges -- no manual repair."""
        self.flat_install()
        r = self.migrate(expect=None, fault="migrate.after-flip")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)

        # the flip landed: a VALID pointer lives inside the still-flat dir
        self._current_points_at(LEGACY_RID)
        self._flat_files_intact()
        # ... but nothing else ran: init is still the flat one, no pre-shim
        init = _read(os.path.join(self.libdir, "__init__.py"))
        self.assertNotIn("bhkit shim", init)
        self.assertEqual([d for d in os.listdir(os.path.dirname(self.libdir))
                          if d.startswith("bhkit.pre-shim-")], [])

        # re-run converges: warns, drops the stranded pointer, reuses the
        # already-sealed release (no re-archive, identical release id)
        r = self.migrate()
        self.assertIn("removing stranded migrate pointer",
                      r.stdout + r.stderr)
        self.assertIn("reusing existing legacy release", r.stdout)
        self.assertIn("LEGACY PROBE PASS", r.stdout)
        self.assertEqual(_release_dirs(self.releases), [LEGACY_RID])
        self._legacy_migrated()

        # the way back stays usable right after the kill
        self._rollback_to_legacy()

    def test_migrate_clears_stranded_pointer_only(self):
        """No fault needed: a flat dir holding current.json* under a real
        (non-shim) __init__.py is an interrupted-migrate artifact -- warn +
        clean + migrate. A REAL shim install (shim init + current.json) is
        still refused exactly as before."""
        self.flat_install()
        bogus = os.path.join(self.libdir, "current.json")
        _write(bogus, json.dumps({
            "schema": 1, "version": "9.9.9", "release_id": "gone",
            "release_dir": "..\\bhkit-releases\\gone", "tree_hash": "x"}))
        _write(bogus + ".staged", '{"version": "9.9.9", "release_')
        r = self.migrate()
        self.assertIn("removing stranded migrate pointer",
                      r.stdout + r.stderr)
        self.assertIn("LEGACY PROBE PASS", r.stdout)
        self.assertEqual(_release_dirs(self.releases), [LEGACY_RID])
        self._legacy_migrated()

        # real shim install (shim init + valid current.json): unchanged
        # refusal -- the cleanup never fires on a true shim target.
        r = self.migrate(expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("removing stranded migrate pointer",
                         r.stdout + r.stderr)
        self.assertIn("already a shim install", r.stdout + r.stderr)
        self._current_points_at(LEGACY_RID)

    # -- build points (drill: migrate first, then build rc1) ------------------

    def _migrated_then_killed_build(self, point):
        """Flat -> migrate -> Build rc1 killed at <point>. Returns rc1 rid."""
        self.flat_install()
        self.migrate()
        src = self._src(RC1_VERSION)
        r = self.build("-SourceDir", src, expect=None, fault=point)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        return src

    def _rc1_rid(self):
        names = [d for d in _release_dirs(self.releases)
                 if d.startswith(RC1_VERSION + "+")]
        self.assertEqual(len(names), 1, _release_dirs(self.releases))
        return names[0]

    def test_kill_build_after_seal(self):
        """Kill right after staging moved to <v>+<h8>: the un-pinned release
        exists, current still points at legacy, re-run re-activates it."""
        src = self._migrated_then_killed_build("build.after-seal")
        rid = self._rc1_rid()
        # sealed dir already holds manifest + package; pointer untouched
        self.assertTrue(os.path.isfile(
            os.path.join(self.releases, rid, "manifest.json")))
        self.assertTrue(os.path.isfile(
            os.path.join(self.releases, rid, "bhkit", "probe.py")))
        self._current_points_at(LEGACY_RID)
        self.assertEqual(_staging_dirs(self.releases), [])
        # the seal was killed before Add-ReleasePin -- no rc1 pin yet
        pins = json.loads(_read(self.pins))["pins"]
        self.assertEqual([p["release_id"] for p in pins], [LEGACY_RID])

        r = self.build("-SourceDir", src)
        self.assertIn("reactivating", r.stdout)
        self._current_points_at(rid)
        self.assertEqual(sorted(_release_dirs(self.releases)),
                         sorted([LEGACY_RID, rid]))
        self._rollback_to_legacy()

    def test_kill_build_before_flip(self):
        """Kill after the candidate probe passed: sealed + pinned release,
        staged pointer left behind, current still points at legacy."""
        src = self._migrated_then_killed_build("build.before-flip")
        rid = self._rc1_rid()
        self._current_points_at(LEGACY_RID)
        # the candidate pointer was written and never consumed
        self.assertTrue(os.path.isfile(
            os.path.join(self.libdir, "current.json.staged")))
        pins = json.loads(_read(self.pins))["pins"]
        self.assertIn(rid, [p["release_id"] for p in pins])
        self.assertEqual(_staging_dirs(self.releases), [])

        r = self.build("-SourceDir", src)
        self.assertIn("reactivating", r.stdout)
        self._current_points_at(rid)
        # the successful re-run consumed the leftover staged pointer
        self.assertFalse(os.path.exists(
            os.path.join(self.libdir, "current.json.staged")))
        self._rollback_to_legacy()

    def test_kill_build_after_flip(self):
        """Kill right after the flip: current already points at rc1 -- the
        re-run is a no-op, and rollback to legacy still works."""
        src = self._migrated_then_killed_build("build.after-flip")
        rid = self._rc1_rid()
        self._current_points_at(rid)          # flip already landed
        self.assertIn("bhkit shim", _read(os.path.join(self.libdir,
                                                       "__init__.py")))
        self.assertEqual(sorted(_release_dirs(self.releases)),
                         sorted([LEGACY_RID, rid]))

        r = self.build("-SourceDir", src)
        self.assertIn("no-op: identical content", r.stdout)
        self._current_points_at(rid)
        self._rollback_to_legacy()


if __name__ == "__main__":
    unittest.main()
