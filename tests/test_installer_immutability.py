"""T-226 installer immutability — content-hash identity + 3 explicit modes.

stdlib unittest only (same style as test_deploy.py). Every path lives under
tempfile.mkdtemp(); nothing touches %LOCALAPPDATA%\\hermes.

The installer under test is scripts/install-bhkit.ps1; BHKIT_INSTALLER_PS1
overrides the path (point it at `git show main:scripts/install-bhkit.ps1`
output — main has no -Mode parameter, so every case goes RED).

BHKIT_TEST_FAIL_MIGRATE is a TEST-ONLY hook inside the installer:
"after-flip" / "probe" force the two MigrateLegacy post-flip failure
branches so the flat-restore path can be asserted. Never set outside tests.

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
GIT = shutil.which("git")
REQUIRED = os.environ.get("BHKIT_REQUIRE_INSTALLER_TESTS") == "1"


def _git(repo, *args):
    subprocess.run([GIT, "-C", repo] + list(args), check=True,
                   capture_output=True, text=True, timeout=60)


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

    Walk the bhkit package dir; skip __pycache__/ dirs, *.pyc files and the
    ROOT manifest.json (nested manifests are extension content and ARE
    hashed). One line per file "<relpath> <sha256>" (relpath uses '/'),
    lines sorted by path ordinal, joined with '\n', hashed as UTF-8.
    """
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

    def run_install(self, *extra, expect=0, extra_env=None):
        env = os.environ.copy()
        env["BH_PYTHON"] = sys.executable
        env["HERMES_HOME"] = os.path.join(self.tmp, "hermes-home")
        env["BH_LEASE_DB"] = os.path.join(env["HERMES_HOME"], "state",
                                          "bhkit-lease.sqlite")
        if extra_env:
            env.update(extra_env)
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
        os.makedirs(src, exist_ok=True)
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

    def test_migrate_failure_leaves_flat_clean(self):
        """Post-flip failure restores a CLEAN flat install (no current.json),
        so a re-run is not refused as 'already a shim install'."""
        self.flat_install()
        r = self.run_install("-Mode", "MigrateLegacy", "-Force", expect=None,
                             extra_env={"BHKIT_TEST_FAIL_MIGRATE": "after-flip"})
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)

        # flat install is back: real __init__.py, zero pointer artifacts
        self.assertIn('__version__ = "0.5.0"',
                      _read(os.path.join(self.libdir, "__init__.py")))
        self.assertEqual([f for f in os.listdir(self.libdir)
                          if f.startswith("current.json")], [])

        # the abandoned shim dir carries no live pointer
        parent = os.path.dirname(self.libdir)
        failed = [d for d in os.listdir(parent)
                  if d.startswith("bhkit.failed-shim-")]
        self.assertEqual(len(failed), 1, os.listdir(parent))
        self.assertEqual([f for f in os.listdir(
            os.path.join(parent, failed[0]))
            if f.startswith("current.json")], [])

        # a second migrate is not refused and completes the migration
        r2 = self.run_install("-Mode", "MigrateLegacy", "-Force")
        self.assertIn("LEGACY PROBE PASS", r2.stdout)
        cur, active = _resolve_current(self.libdir)
        self.assertEqual(cur["version"], "0.5.0")
        self.assertTrue(os.path.basename(active).startswith("0.5.0+legacy."))

    def test_migrate_archives_untracked_files_from_disk(self):
        """The legacy archive copies the LIVE install from disk -- git
        ls-files must never drop untracked modules when the flat dir
        happens to sit inside a work tree."""
        if not GIT:
            if REQUIRED:
                self.fail("BHKIT_REQUIRE_INSTALLER_TESTS=1 but git is "
                          "unavailable")
            self.skipTest("requires git")
        self.flat_install()
        lib_root = os.path.dirname(self.libdir)      # repo beside the pkg,
        _git(lib_root, "init", "-q")                 # so .git is never in it
        _git(lib_root, "add", "-A")
        extra = os.path.join(self.libdir, "extra_mod.py")
        _write(extra, "EXTRA = 1\n")                 # stays untracked
        r = self.run_install("-Mode", "MigrateLegacy", "-Force")
        self.assertIn("LEGACY PROBE PASS", r.stdout)
        (rid,) = _release_dirs(self.releases)
        self.assertTrue(os.path.isfile(
            os.path.join(self.releases, rid, "bhkit", "extra_mod.py")))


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

    def test_build_rejects_missing_probe(self):
        """A build release must verify/drain itself: a release missing
        probe.py/lease.py/core.py fails the candidate gate before the flip;
        the legacy probe is never a fallback."""
        src = self._src("0.6.0rc1")
        os.remove(os.path.join(src, "bhkit", "probe.py"))
        os.remove(os.path.join(src, "bhkit", "lease.py"))
        r = self.build("-SourceDir", src, expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("probe.py", r.stdout + r.stderr)
        # the pointer was never flipped at the broken candidate
        self.assertFalse(os.path.exists(
            os.path.join(self.libdir, "current.json")))

    def test_build_reactivates_after_rollback(self):
        """Build A, Build B, rollback A, Build B again -> B is re-activated,
        not silently no-op'd while current.json still points at A."""
        self.build("-SourceDir", self._src("0.6.0rc1"))
        self.build("-SourceDir", self._src("0.7.0-rc1"))
        (id_a,) = [n for n in _release_dirs(self.releases)
                   if n.startswith("0.6.0rc1+")]
        (id_b,) = [n for n in _release_dirs(self.releases)
                   if n.startswith("0.7.0-rc1+")]
        self.assertEqual(_current(self.libdir)["release_id"], id_b)

        self.run_install("-Mode", "Rollback", "-ReleaseId", id_a)
        self.assertEqual(_current(self.libdir)["release_id"], id_a)

        r = self.build("-SourceDir", self._src("0.7.0-rc1"))
        self.assertNotIn("no-op", r.stdout)
        self.assertEqual(_current(self.libdir)["release_id"], id_b)
        self.assertEqual(sorted(_release_dirs(self.releases)),
                         sorted([id_a, id_b]))  # nothing rebuilt or deleted

    def test_global_helpers_writes_content(self):
        """-GlobalHelpers must write the real bootstrap, not an empty file."""
        self.build("-SourceDir", self._src("0.6.0rc1"), "-GlobalHelpers")
        seed = os.path.join(os.path.dirname(self.libdir), "agent_helpers.py")
        self.assertTrue(os.path.isfile(seed), seed)
        got = _read(seed)
        want = _read(os.path.join(REPO, "bootstrap",
                                  "agent_helpers_template.py"))
        self.assertTrue(got.strip(), "global seed is empty")
        self.assertEqual(got, want)

    def test_nested_manifest_is_copied_and_hashed(self):
        """ext/manifest.json is extension content, not an installer artifact:
        it is sealed into the release and contributes to the tree hash, so
        mutating it is a content change (same-version build refuses)."""
        src = self._src("0.6.0rc1")
        ext = os.path.join(src, "bhkit", "ext")
        os.makedirs(ext)
        mf = os.path.join(ext, "manifest.json")
        _write(mf, '{"ext": "one"}\n')
        self.build("-SourceDir", src)
        (name,) = _release_dirs(self.releases)
        rel_pkg = os.path.join(self.releases, name, "bhkit")
        rel_mf = os.path.join(rel_pkg, "ext", "manifest.json")
        self.assertTrue(os.path.isfile(rel_mf),
                        "nested manifest.json was not sealed into the release")
        h1 = _tree_hash(rel_pkg)
        b1 = _sha256(rel_mf)

        _write(mf, '{"ext": "two"}\n')
        r = self.build("-SourceDir", src, expect=None)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(h1, r.stdout + r.stderr)
        self.assertEqual(_sha256(rel_mf), b1)          # sealed bytes untouched
        self.assertEqual(_tree_hash(rel_pkg), h1)
        self.assertEqual(_release_dirs(self.releases), [name])

    def test_root_manifest_not_hashed(self):
        """<pkg>/manifest.json is the installer's own artifact name: it is
        neither sealed nor hashed, while a nested manifest still counts."""
        src = self._src("0.6.0rc1")
        pkg = os.path.join(src, "bhkit")
        os.makedirs(os.path.join(pkg, "ext"))
        _write(os.path.join(pkg, "ext", "manifest.json"), '{"ext": 1}\n')
        h_want = _tree_hash(pkg)
        _write(os.path.join(pkg, "manifest.json"),
               '{"name": "installer-artifact"}\n')
        self.assertEqual(_tree_hash(pkg), h_want)      # root artifact ignored
        self.build("-SourceDir", src)
        (name,) = _release_dirs(self.releases)
        self.assertEqual(name, "0.6.0rc1+%s" % h_want[:8])
        pins = json.loads(_read(self.pins))["pins"]
        self.assertEqual([p["tree_hash"] for p in pins], [h_want])
        self.assertFalse(os.path.exists(
            os.path.join(self.releases, name, "bhkit", "manifest.json")))

    def test_build_ignores_gitignored_files(self):
        """Inside a git work tree only tracked files are sealed: an ignored
        .secret never reaches the release and does not perturb the id."""
        if not GIT:
            if REQUIRED:
                self.fail("BHKIT_REQUIRE_INSTALLER_TESTS=1 but git is "
                          "unavailable")
            self.skipTest("requires git")
        src = self._src("0.6.0rc1")
        _write(os.path.join(src, ".gitignore"), ".secret\n")
        _git(src, "init", "-q")
        _git(src, "add", "-A")
        secret = os.path.join(src, "bhkit", ".secret")
        _write(secret, "hunter2\n")
        self.build("-SourceDir", src)
        (name,) = _release_dirs(self.releases)
        self.assertFalse(os.path.exists(
            os.path.join(self.releases, name, "bhkit", ".secret")))
        # a build without the ignored file produces the very same release
        os.remove(secret)
        r = self.build("-SourceDir", src)
        self.assertIn("no-op: identical content", r.stdout)
        self.assertEqual(_release_dirs(self.releases), [name])

    def test_build_without_git_warns_fallback(self):
        """A SourceDir outside any git work tree still builds but announces
        the all-files fallback copy."""
        src = self._src("0.6.0rc1")
        r = self.build("-SourceDir", src)
        self.assertIn("not a git work tree", r.stdout + r.stderr)
        self.assertEqual(len(_release_dirs(self.releases)), 1)

    def test_build_refuses_unverifiable_tracked_list(self):
        """Inside a git work tree an empty/failed tracked-file list is
        unverifiable: the Build refuses rather than silently sealing
        ignored bytes. -AllowAllFiles is the explicit, loud override."""
        if not GIT:
            if REQUIRED:
                self.fail("BHKIT_REQUIRE_INSTALLER_TESTS=1 but git is "
                          "unavailable")
            self.skipTest("requires git")
        src = self._src("0.6.0rc1")
        _write(os.path.join(src, "tracked.txt"), "x\n")
        _git(src, "init", "-q")
        _git(src, "add", "tracked.txt")       # bhkit/ stays untracked
        r = self.build("-SourceDir", src, expect=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("tracked file list could not be verified",
                      r.stdout + r.stderr)
        self.assertIn("-AllowAllFiles", r.stdout + r.stderr)
        self.assertEqual(_release_dirs(self.releases), [])
        # the explicit override builds anyway and says so loudly
        r = self.build("-SourceDir", src, "-AllowAllFiles")
        self.assertIn("tracked-file verification failed",
                      r.stdout + r.stderr)
        (name,) = _release_dirs(self.releases)
        self.assertTrue(os.path.isfile(os.path.join(
            self.releases, name, "bhkit", "__init__.py")))

    def test_build_seals_non_ascii_tracked_files(self):
        """git ls-files -z emits UTF-8: a tracked non-ASCII filename must
        decode correctly and be sealed (PS 5.1 code-page decoding garbles
        it into a path Test-Path silently drops)."""
        if not GIT:
            if REQUIRED:
                self.fail("BHKIT_REQUIRE_INSTALLER_TESTS=1 but git is "
                          "unavailable")
            self.skipTest("requires git")
        src = self._src("0.6.0rc1")
        _git(src, "init", "-q")
        fname = "mô-đun-ưu.py"
        _write(os.path.join(src, "bhkit", fname), "X = 1\n")
        _git(src, "add", "-A")
        self.build("-SourceDir", src)
        (rid,) = _release_dirs(self.releases)
        rel_pkg = os.path.join(self.releases, rid, "bhkit")
        self.assertTrue(os.path.isfile(os.path.join(rel_pkg, fname)))
        pins = json.loads(_read(self.pins))["pins"]
        self.assertEqual(pins[0]["tree_hash"], _tree_hash(rel_pkg))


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

    def test_rollback_legacy_with_probe_py(self):
        """A legacy archive that ships probe.py but no manifest.json must
        still be probed by the installer-owned legacy probe on rollback."""
        self.flat_install()
        shutil.copy(os.path.join(BHKIT_SRC, "probe.py"),
                    os.path.join(self.libdir, "probe.py"))
        self.run_install("-Mode", "MigrateLegacy", "-Force")
        (legacy_id,) = _release_dirs(self.releases)
        # sanity: the archive really has probe.py and no manifest
        rel = os.path.join(self.releases, legacy_id)
        self.assertTrue(os.path.isfile(
            os.path.join(rel, "bhkit", "probe.py")))
        self.assertFalse(os.path.exists(os.path.join(rel, "manifest.json")))

        self.build("-SourceDir", self._src("0.6.0rc1"))
        r = self.run_install("-Mode", "Rollback", "-ReleaseId", legacy_id)
        self.assertIn("LEGACY PROBE PASS", r.stdout)
        self.assertEqual(_current(self.libdir)["release_id"], legacy_id)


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
