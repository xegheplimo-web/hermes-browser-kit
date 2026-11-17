#!/usr/bin/env python3
"""coverage-gate.py — T-248 coverage gate for kit/bhkit.

Runs the repo pytest suite under coverage measurement restricted to
``kit/bhkit``, prints pytest-cov's per-module table, then enforces
minimum-coverage floors:

    kit/bhkit/lease.py         >= 35 %
    kit/bhkit/action_guard.py  >= 35 %
    kit/bhkit total            >= 15 %

Why these numbers — the floors must sit BELOW the coverage the suite
actually produces so the gate is green on day one and only trips on a real
regression, not on noise. Measured 2026-11-17 on this worktree (Windows,
`uv run pytest`, 80 passed): lease.py 40.3 %, action_guard.py 39.8 %,
TOTAL 19.6 %. The floors are ~5 points under those marks. (The original
task draft suggested 45/40/25 — that guess assumed a higher baseline and
is above what the suite really covers, so it would fail immediately.)

Enforcement is Windows-only. The installer/deploy suites (~55 tests)
self-skip on non-Windows hosts, so on Linux the same command measures only
lease.py ~17 %, action_guard.py 0 %, total ~3 % — any absolute floor would
be either red for spurious reasons or so low it is meaningless. On
non-Windows platforms this script still runs the suite and prints the
table (report-only), and still fails if pytest itself fails. Set
CG_ENFORCE=1 to exercise the floor verdicts on any platform (the gate's own
tests do this, so the PASS/FAIL logic is covered in ubuntu CI too).

Exit codes: 0 = suite green and (on Windows) all floors met,
1 = a floor failed, the test run failed, or coverage data is
    missing/unreadable (an infrastructure failure — see below),
2 = no pytest/pytest-cov available and no `uv` fallback on PATH, or bad
    usage.

Data-dir lifetime (T-254): the coverage data dir is created with
``mkdtemp`` and removed in a ``finally`` that first waits a bounded time
for lingering children (bhkit daemons, subprocess coverage writers) to
let go of it, then force-removes with ``ignore_errors=True``. Deleting
the dir while a coverage writer still needs it produced
``INTERNALERROR> coverage.exceptions.DataError ... (SQLITE_CANTOPEN)``
inside pytest (rc=3) on a green suite, and could crash this script in
``TemporaryDirectory.__exit__`` when a child held the dir. A leftover
temp dir is harmless; a torn-down one is a false failure.

Verdict policy: coverage.json missing or unreadable after one 2 s retry
is an INFRASTRUCTURE FAILURE — loud, non-zero, and never reported as a
PASS or an under-floor FAIL.

Runner policy: use the current interpreter's pytest+pytest-cov when both
are importable (CI installs requirements-dev.txt); otherwise delegate to
`uv run --with pytest --with pytest-cov` so a bare `python
scripts/coverage-gate.py` works on a dev machine with only uv installed.
``--pytest-cmd CMD...`` replaces the suite command entirely (used by
tests/test_coverage_gate.py to inject a stub).
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (normalized repo-relative path, or None for the package total, floor %).
# Enforced only where the full suite runs — see module docstring.
GATE_FLOORS = [
    ("kit/bhkit/lease.py", 35.0),
    ("kit/bhkit/action_guard.py", 35.0),
    (None, 15.0),
]
ENFORCE = os.name == "nt" or os.environ.get("CG_ENFORCE") == "1"


def _pytest_cmd():
    """Return the argv prefix that runs pytest with pytest-cov available."""
    if importlib.util.find_spec("pytest") and importlib.util.find_spec("pytest_cov"):
        return [sys.executable, "-m", "pytest"]
    uv = shutil.which("uv")
    if uv:
        return [uv, "run", "--with", "pytest", "--with", "pytest-cov",
                "python", "-m", "pytest"]
    return None


# How long cleanup waits for lingering children to release the data dir
# before it is force-removed. Long enough for a bhkit daemon/coverage
# writer to flush and exit; a dir left after this is simply abandoned.
_CLEANUP_GRACE_S = 15.0
# One retry for a transiently unreadable coverage.json (a late-arriving
# data file, an AV/indexer lock, a torn write).
_READ_RETRY_S = 2.0


def _read_cov_json(cov_json, rc):
    """Return the parsed coverage.json, or None after a loud failure.

    A missing/unreadable file is retried once after 2 s — narrowly, for
    the read-failure class (OSError: missing/locked file; ValueError:
    torn JSON). Anything else still failing is reported as an
    infrastructure error, never as a coverage verdict.
    """
    err = None
    for attempt in range(2):
        try:
            with open(cov_json, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError) as exc:
            err = exc
            if attempt == 0:
                print("coverage-gate: cannot read coverage data at %s "
                      "(%s) — retrying once in %gs"
                      % (cov_json, err, _READ_RETRY_S))
                time.sleep(_READ_RETRY_S)
    print("coverage-gate: INFRASTRUCTURE FAILURE — coverage data "
          "missing/unreadable at %s: %s (pytest rc=%d). This is a "
          "gate/environment error, not an under-floor failure."
          % (cov_json, err, rc), file=sys.stderr)
    return None


def _cleanup_cov_tmp(tmp):
    """Remove the coverage temp dir, waiting for children that still
    hold it (up to _CLEANUP_GRACE_S), then removing best-effort. Never
    raises: a leftover dir is harmless."""
    deadline = time.monotonic() + _CLEANUP_GRACE_S
    while True:
        try:
            shutil.rmtree(tmp)
            return
        except OSError:
            if not os.path.exists(tmp):
                return  # already gone — nothing left to wait for
            if time.monotonic() >= deadline:
                break
            time.sleep(0.25)
    shutil.rmtree(tmp, ignore_errors=True)
    if os.path.exists(tmp):
        print("coverage-gate: warning — could not fully remove %s; a "
              "child may still hold it. Leaving it behind." % tmp,
              file=sys.stderr)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--pytest-cmd"]:
        # Injectable suite command for the gate's own tests: everything after
        # the flag replaces the pytest argv prefix.
        prefix = argv[1:]
        if not prefix:
            print("coverage-gate: --pytest-cmd needs a command after it",
                  file=sys.stderr)
            return 2
    else:
        prefix = _pytest_cmd()
        if prefix is None:
            print("coverage-gate: need pytest + pytest-cov in this interpreter,",
                  file=sys.stderr)
            print("  or `uv` on PATH for the --with fallback.", file=sys.stderr)
            print("  fix: pip install -r requirements-dev.txt", file=sys.stderr)
            return 2

    tmp = tempfile.mkdtemp(prefix="cov-gate-")
    try:
        cov_json = os.path.join(tmp, "coverage.json")
        # COVERAGE_FILE is pinned inside the temp dir so a stray
        # `.coverage.*` can never collide with a developer's checkout —
        # and everything a coverage child writes lives under `tmp`.
        env = dict(os.environ, COVERAGE_FILE=os.path.join(tmp, ".coverage"))
        cmd = prefix + [
            "-q", "-p", "no:cacheprovider",
            "--cov=kit/bhkit",
            "--cov-report=term",
            "--cov-report=json:" + cov_json,
        ]
        print("coverage-gate: %s" % " ".join(cmd))
        rc = subprocess.run(cmd, cwd=REPO, env=env).returncode

        data = _read_cov_json(cov_json, rc)
        if data is None:
            return 1
        files = {k.replace("\\", "/"): v["summary"]["percent_covered"]
                 for k, v in data["files"].items()}
        total = data["totals"]["percent_covered"]
    finally:
        _cleanup_cov_tmp(tmp)

    print()
    if not ENFORCE:
        print("== COVERAGE GATE (report-only: non-Windows suite skips ~55 "
              "installer tests; floors enforced on Windows) ==")
    else:
        print("== COVERAGE GATE ==")
    print("%-32s %8s %8s  %s" % ("module", "cover", "floor", "verdict"))
    failures = []
    for path, floor in GATE_FLOORS:
        label = path if path else "kit/bhkit (total)"
        cov = total if path is None else files.get(path)
        if cov is None:
            verdict = "FAIL (no data)" if ENFORCE else "no data"
            if ENFORCE:
                failures.append(label)
            print("%-32s %8s %7.0f%%  %s" % (label, "n/a", floor, verdict))
            continue
        ok = cov >= floor
        if ENFORCE and not ok:
            failures.append(label)
        verdict = ("PASS" if ok else "FAIL") if ENFORCE else "info"
        print("%-32s %7.1f%% %7.0f%%  %s" % (label, cov, floor, verdict))

    if rc != 0:
        print("coverage-gate: pytest exited %d — suite must be green" % rc)
        return 1
    if failures:
        print("coverage-gate: FAIL — under floor: %s" % ", ".join(failures))
        return 1
    print("coverage-gate: PASS" if ENFORCE else
          "coverage-gate: OK (report-only, suite green)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
