"""T-226 installer immutability — content-hash identity + 3 explicit modes.

stdlib unittest only (same style as test_deploy.py). Every path lives under
tempfile.mkdtemp(); nothing touches %LOCALAPPDATA%\\hermes.

The installer under test is scripts/install-bhkit.ps1; BHKIT_INSTALLER_PS1
overrides the path (point it at `git show main:scripts/install-bhkit.ps1`
output — main has no -Mode parameter, so every case goes RED).

When BHKIT_REQUIRE_INSTALLER_TESTS=1 is set (Windows drill hosts) a skip is a
failure — "skipped" must never masquerade as "tested".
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
    """Canonical tree hash — MUST match Get-TreeHash in install-bhkit.ps1.

    Walk the bhkit package dir; skip __pycache__/ dirs, *.pyc files and
    manifest.json. One line per file "<relpath> <sha256>" (relpath uses '/'),
    lines sorted by path ordinal, joined with '\n', hashed as UTF-8.
    """
    entries = []
    for root, dirs, files in os.walk(pkg_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in files:
            if fn == "manifest.json" or fn.lower().endswith(".pyc"):
                continue
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, pkg_dir).replace(os.sep, "/")
            entries.append((rel, _sha256(p)))
    entries.sort(key=lambda e: e[0])
    blob = "\n".join("%s %s" % e for e in entries)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _release_dirs(releases_dir):
    if not os.path.isdir(releases_dir):
        return []
    return [d for d in os.listdir(releases_dir)
            if os.path.isdir(os.path.join(releases_dir, d))
            and not d.startswith(".staging-")]


def _current(libdir):
    return json.loads(_read(os.path.join(libdir, "current.json")))


def _resolve_current(libdir):
    cur = _current(libdir)
    rd = cur["release_dir"]
    if not os.path.isabs(rd):
        rd = os.path.normpath(os.path.join(libdir, rd))
    return cur, os.path.abspath(rd)


class InstallerCase(unittest.TestCase):
    """Temp-dir lib layout + installer runner."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="t226-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.libdir = os.path.join(self.tmp, "lib", "bhkit")
        self.releases = os.path.join(self.tmp, "lib", "bhkit-releases")
        self.pins = os.path.join(self.tmp, "lib", "bhkit-pins.json")
        if not PWSH or os.name != "nt":
            if REQUIRED:
                self.fail("BHKIT_REQUIRE_INSTALLER_TESTS=1 but "
                          "powershell/Windows is unavailable")
            self.skipTest("requires Windows + powershell")

    def run_install(self, *extra, expect=0):
        env = os.environ.copy()
        env["BH_PYTHON"] = sys.executable
        env["HERMES_HOME"] = os.path.join(self.tmp, "hermes-home")
        env["BH_LEASE_DB"] = os.path.join(env["HERMES_HOME"], "state",
                                          "bhkit-lease.sqlite")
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

    def build(self, *extra, expect=0):
        # -AllowDirty: tests run against a worktree that legitimately has
        # uncommitted files; the dirty-tree refusal itself is out of scope.
        return self.run_install("-Mode", "Build", "-AllowDirty", *extra,
                                expect=expect)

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
        os.makedirs(src)
        for fn in os.listdir(BHKIT_SRC):
            if fn.endswith(".py"):
                shutil.copy(os.path.join(BHKIT_SRC, fn),
                            os.path.join(src, fn))
        init = os.path.join(src, "__init__.py")
        _write(init, re.sub(r'__version__\s*=\s*"[^"]*"',
                            '__version__ = "%s"' % version, _read(init)))
        return os.path.dirname(src)


class MigrateLegacyModeTests(InstallerCase):
    """Mode MigrateLegacy: copy-only archival, byte-exact, hash-pinned."""

    def test_migrate_legacy_preserves_bytes(self):
        self.flat_install()
        want_hash = _tree_hash(FIXTURE_PKG)
        r = self.run_install("-Mode", "MigrateLegacy", "-Force")
        self.assertIn("LEGACY PROBE PASS", r.stdout)

        # release named <version>+legacy.<h8>, content hash == fixture hash
        names = _release_dirs(self.releases)
        self.assertEqual(len(names), 1, names)
        rel_id = names[0]
        self.assertTrue(rel_id.startswith("0.5.0+legacy."), rel_id)
        self.assertEqual(rel_id.rsplit(".", 1)[-1], want_hash[:8])
        rel_pkg = os.path.join(self.releases, rel_id, "bhkit")
        self.assertEqual(_tree_hash(rel_pkg), want_hash)

        # the old flat dir was RENAMED, kept byte-identical
        pre = [d for d in os.listdir(os.path.dirname(self.libdir))
               if d.startswith("bhkit.pre-shim-")]
        self.assertEqual(len(pre), 1)
        pre_dir = os.path.join(os.path.dirname(self.libdir), pre[0])
        for fn in os.listdir(FIXTURE_PKG):
            if fn.endswith(".py"):
                self.assertEqual(_sha256(os.path.join(pre_dir, fn)),
                                 _sha256(os.path.join(FIXTURE_PKG, fn)),
                                 "pre-shim file drifted: %s" % fn)

        # shim + pointer land in the fresh lib/bhkit
        self.assertIn("bhkit shim", _read(os.path.join(self.libdir,
                                                      "__init__.py")))
        cur, active = _resolve_current(self.libdir)
        self.assertEqual(cur["version"], "0.5.0")
        self.assertEqual(active, os.path.abspath(
            os.path.join(self.releases, rel_id)))

        # pin records the measured hash with origin=legacy
        pins = json.loads(_read(self.pins))["pins"]
        pin = [p for p in pins if p["release_id"] == rel_id]
        self.assertEqual(len(pin), 1)
        self.assertEqual(pin[0]["tree_hash"], want_hash)
        self.assertEqual(pin[0]["origin"], "legacy")
        self.assertEqual(pin[0]["version"], "0.5.0")


class BuildImmutabilityTests(InstallerCase):
    """Mode Build: release identity is the tree hash, never version."""

    def test_rerun_same_content_is_noop(self):
        src = self._src("0.6.0rc1")
        self.build("-SourceDir", src)
        names = _release_dirs(self.releases)
        self.assertEqual(len(names), 1, names)
        rel = os.path.join(self.releases, names[0])
        ino1 = os.stat(rel).st_ino
        h1 = _tree_hash(os.path.join(rel, "bhkit"))

        r = self.build("-SourceDir", src)
        self.assertIn("no-op: identical content", r.stdout)
        self.assertEqual(os.stat(rel).st_ino, ino1)        # same dir on disk
        self.assertEqual(_tree_hash(os.path.join(rel, "bhkit")), h1)
        self.assertEqual(_release_dirs(self.releases), names)  # nothing added

    def test_rerun_different_content_same_version_fails(self):
        src = self._src("0.6.0rc1")
        self.build("-SourceDir", src)
        names = _release_dirs(self.releases)
        self.assertEqual(len(names), 1, names)
        rel = os.path.join(self.releases, names[0])
        h1 = _tree_hash(os.path.join(rel, "bhkit"))

        with open(os.path.join(src, "bhkit", "core.py"), "a") as f:
            f.write("\n# same version, different bytes\n")
        r = self.build("-SourceDir", src, expect=None)
        self.assertNotEqual(r.returncode, 0)
        # both hashes are listed and the existing release is untouched
        self.assertIn(h1, r.stdout + r.stderr)
        self.assertTrue(os.path.isdir(rel))
        self.assertEqual(_tree_hash(os.path.join(rel, "bhkit")), h1)
        self.assertEqual(_release_dirs(self.releases), names)


class RollbackModeTests(InstallerCase):
    """Mode Rollback: pin-verified re-pointing only — no build, no delete."""

    def _legacy_install(self):
        self.flat_install()
        self.run_install("-Mode", "MigrateLegacy", "-Force")
        (legacy_id,) = _release_dirs(self.releases)
        return legacy_id

    def test_rollback_legacy_after_rc1(self):
        legacy_id = self._legacy_install()
        self.build("-SourceDir", self._src("0.6.0rc1"))
        self.assertEqual(_current(self.libdir)["version"], "0.6.0rc1")

        # -FlipTo is the backward-compat alias for -Mode Rollback -ReleaseId
        r = self.run_install("-FlipTo", legacy_id)
        self.assertIn("LEGACY PROBE PASS", r.stdout)
        cur, active = _resolve_current(self.libdir)
        self.assertEqual(cur["version"], "0.5.0")
        self.assertEqual(active, os.path.abspath(
            os.path.join(self.releases, legacy_id)))
        # the rc1 release was not deleted by the rollback
        names = _release_dirs(self.releases)
        self.assertEqual(len(names), 2, names)
        self.assertIn(legacy_id, names)
        self.assertTrue(any(n.startswith("0.6.0rc1+") for n in names))

    def test_rollback_tampered_release_fails(self):
        legacy_id = self._legacy_install()
        self.build("-SourceDir", self._src("0.6.0rc1"))
        cur_path = os.path.join(self.libdir, "current.json")
        before = _read(cur_path)

        target = os.path.join(self.releases, legacy_id, "bhkit", "core.py")
        with open(target, "ab") as f:
            f.write(b"x")
        r = self.run_install("-Mode", "Rollback", "-ReleaseId", legacy_id,
                             expect=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("hash", (r.stdout + r.stderr).lower())
        self.assertEqual(_read(cur_path), before)  # no flip happened


class StaticSafetyTests(unittest.TestCase):
    """Text-level guard: all deletions live inside Remove-Release/Remove-Staging."""

    def test_no_delete_outside_remove_release(self):
        lines = _read(PS1).splitlines()
        spans = {}
        for name in ("Remove-Release", "Remove-Staging"):
            start = None
            for i, line in enumerate(lines):
                if re.match(r"\s*function\s+%s\b" % re.escape(name), line):
                    start = i
                    break
            self.assertIsNotNone(start,
                                 "installer has no %s function" % name)
            end = None
            for i in range(start + 1, len(lines)):
                if lines[i] == "}":
                    end = i
                    break
            self.assertIsNotNone(end, "%s body never closes" % name)
            spans[name] = (start, end)
        for i, line in enumerate(lines):
            if re.search(r"\bRemove-Item\b", line):
                inside = any(a <= i <= b for a, b in spans.values())
                self.assertTrue(
                    inside,
                    "Remove-Item outside Remove-Release/Remove-Staging "
                    "at line %d: %s" % (i + 1, line.strip()))


if __name__ == "__main__":
    unittest.main()
