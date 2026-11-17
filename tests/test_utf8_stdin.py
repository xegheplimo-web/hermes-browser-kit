"""T-250 regression: non-ASCII literals must survive the bhkit-run.sh stdin pipe.

`browser_harness.run` exec()s the piped script after `sys.stdin.read()`
decodes it with the *locale* codec. On a non-UTF-8 interpreter (stock
Windows CPython without PYTHONUTF8) a literal like "Tiếng Việt" mojibakes
before exec — T-249's CI red. The product fix is `-X utf8` on the
bhkit-run.sh exec line; this test proves the flag is there and works.

Two legs, one test:

  Leg A — separable decode+exec, no Chrome needed. Runs the REAL
  `browser_harness.run` module path (`_read_task` stdin decode → `exec`)
  under the exact interpreter flags extracted from bhkit-run.sh's exec
  line, with only the daemon side effects stubbed. Because the flags come
  from the script text, deleting `-X utf8` makes this leg fail on the
  mojibake, not on a pattern-match technicality.

  Leg B — end-to-end via `bash scripts/bhkit-run.sh`; skipped with an
  explicit reason when bash or a live CDP endpoint is absent.

Both children run with PYTHONUTF8/PYTHONIOENCODING/PYTHONLEGACYWINDOWSSTDIO
removed: ambient UTF-8 vars would decode stdin correctly and mask a missing
`-X utf8` — exactly the "green but broken in production" trap T-249 set.
"""
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BHKIT_RUN = os.path.join(REPO, "scripts", "bhkit-run.sh")

# The literal travels through the stdin pipe as UTF-8 bytes; the assertion
# compares the child's raw stdout BYTES, never a locale-decoded channel.
SNIPPET_TEXT = "Tiếng Việt … 日本語"
SNIPPET = 'print("%s")\n' % SNIPPET_TEXT
EXPECTED = SNIPPET_TEXT.encode("utf-8")

# Interpreter flags are read back out of bhkit-run.sh's exec line so a
# regression (flag dropped, renamed, typo'd) is exercised, not just grepped.
# `.*?-m` lets the flag group be empty — the pre-T-250 line still matches,
# then leg A mojibakes for real.
EXEC_RE = re.compile(
    r'^exec\s+"\$VP"\s+(?P<flags>.*?)-m\s+browser_harness\.run', re.M
)

# Keep the harness off the network during tests (posthog telemetry, daily
# update check); neither touches the stdin decode under test.
_QUIET = {
    "BH_TELEMETRY": "0",
    "BROWSER_HARNESS_TELEMETRY": "0",
    "ANONYMIZED_TELEMETRY": "0",
    "BH_UPDATE_CHECK": "0",
}

# Only Chrome-facing side effects are stubbed; _read_task's sys.stdin.read()
# decode and the final exec() are the real run.py code.
_WRAPPER = (
    "import sys\n"
    "import browser_harness.run as _r\n"
    "_r.ensure_daemon = lambda *a, **k: None\n"
    "_r.require_existing_daemon = lambda *a, **k: None\n"
    "_r.daemon_alive = lambda *a, **k: False\n"
    "_r._cloud_auth_configured = lambda: False\n"
    "_r.print_update_banner = lambda *a, **k: None\n"
    "_r.main()\n"
)


def _clean_env():
    env = dict(os.environ)
    for key in ("PYTHONUTF8", "PYTHONIOENCODING", "PYTHONLEGACYWINDOWSSTDIO"):
        env.pop(key, None)
    env.update(_QUIET)
    return env


def _first_environment_key(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "environment" and isinstance(value, str):
                return value
            found = _first_environment_key(value)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _first_environment_key(item)
            if found:
                return found
    return None


def _resolve_bh_python():
    """Mirror scripts/bhkit-run.sh: BH_PYTHON, newest facts.json, import probe."""
    cand = os.environ.get("BH_PYTHON")
    if cand and os.path.isfile(cand):
        return cand
    hermes = os.environ.get("HERMES_HOME") or os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local"),
        "hermes",
    )
    facts = sorted(
        glob.glob(os.path.join(hermes, "installs", "*", "facts.json")),
        key=lambda p: os.path.getmtime(p) if os.path.isfile(p) else 0,
        reverse=True,
    )
    if facts:
        try:
            with open(facts[0], "r", encoding="utf-8") as fh:
                envdir = _first_environment_key(json.load(fh))
            if envdir:
                for py in (
                    os.path.join(envdir, "Scripts", "python.exe"),
                    os.path.join(envdir, "bin", "python"),
                ):
                    if os.path.isfile(py):
                        return py
        except Exception:
            pass
    probes = glob.glob(os.path.join(
        hermes, "installs", "*", "environments", "*", "venv", "Scripts", "python.exe"))
    probes += glob.glob(os.path.join(
        hermes, "installs", "*", "environments", "*", "venv", "bin", "python"))
    for py in probes:
        rc = subprocess.run(
            [py, "-c", "import browser_harness"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode
        if rc == 0:
            return py
    return None


def _cdp_up(url):
    try:
        return urllib.request.urlopen(
            url.rstrip("/") + "/json/version", timeout=2
        ).status == 200
    except Exception:
        return False


class Utf8StdinTests(unittest.TestCase):
    def _snippet_file(self):
        fd, path = tempfile.mkstemp(suffix=".py", prefix="bhkit-utf8-")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(SNIPPET)
        self.addCleanup(os.unlink, path)
        return path

    def test_stdin_decode_is_utf8_regardless_of_locale(self):
        vp = _resolve_bh_python()
        if not vp:
            self.skipTest(
                "no browser_harness-capable python (set BH_PYTHON) — the "
                "test must exercise the same interpreter bhkit-run.sh picks"
            )
        snippet = self._snippet_file()
        env = _clean_env()

        with open(BHKIT_RUN, "r", encoding="utf-8") as fh:
            m = EXEC_RE.search(fh.read())
        self.assertIsNotNone(
            m, "bhkit-run.sh exec line not found — did the script drift?"
        )
        flags = shlex.split(m.group("flags").strip())

        # Leg A: real browser_harness.run stdin decode + exec, no Chrome.
        with open(snippet, "rb") as stdin:
            p = subprocess.run(
                [vp] + flags + ["-c", _WRAPPER],
                stdin=stdin, env=env, capture_output=True, timeout=120,
            )
        self.assertEqual(
            p.returncode, 0,
            "leg A runner rc=%d stderr=%r" % (p.returncode, p.stderr[-500:]),
        )
        self.assertIn(
            EXPECTED, p.stdout,
            "leg A: literal mojibaked through bhkit-run.sh flags %r: %r"
            % (flags, p.stdout[:200]),
        )

        # Leg B: full bhkit-run.sh — needs bash + a live CDP endpoint.
        bash = shutil.which("bash")
        cdp = os.environ.get("BH_CDP_URL", "http://127.0.0.1:9222")
        if not bash or not _cdp_up(cdp):
            self.skipTest(
                "leg A verified stdin decode+exec without Chrome; e2e skipped"
                " — bash=%s, CDP endpoint %s answering: %s"
                % (bash or "missing", cdp, bool(bash) and _cdp_up(cdp))
            )
        p = subprocess.run(
            [bash, "scripts/bhkit-run.sh", snippet.replace(os.sep, "/"), "bhkit-utf8"],
            cwd=REPO, env=env, capture_output=True, timeout=300,
        )
        self.assertEqual(
            p.returncode, 0,
            "leg B bhkit-run.sh rc=%d stderr=%r" % (p.returncode, p.stderr[-500:]),
        )
        self.assertIn(
            EXPECTED, p.stdout,
            "leg B: literal mojibaked through real bhkit-run.sh: %r"
            % (p.stdout[:200],),
        )


if __name__ == "__main__":
    unittest.main()
