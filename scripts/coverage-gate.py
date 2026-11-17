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
table (report-only), and still fails if pytest itself fails.

Exit codes: 0 = suite green and (on Windows) all floors met,
1 = a floor failed or the test run failed,
2 = no pytest/pytest-cov available and no `uv` fallback on PATH.

Runner policy: use the current interpreter's pytest+pytest-cov when both
are importable (CI installs requirements-dev.txt); otherwise delegate to
`uv run --with pytest --with pytest-cov` so a bare `python
scripts/coverage-gate.py` works on a dev machine with only uv installed.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (normalized repo-relative path, or None for the package total, floor %).
# Enforced only where the full suite runs — see module docstring.
GATE_FLOORS = [
    ("kit/bhkit/lease.py", 35.0),
    ("kit/bhkit/action_guard.py", 35.0),
    (None, 15.0),
]
ENFORCE = os.name == "nt"


def _pytest_cmd():
    """Return the argv prefix that runs pytest with pytest-cov available."""
    if importlib.util.find_spec("pytest") and importlib.util.find_spec("pytest_cov"):
        return [sys.executable, "-m", "pytest"]
    uv = shutil.which("uv")
    if uv:
        return [uv, "run", "--with", "pytest", "--with", "pytest-cov",
                "python", "-m", "pytest"]
    return None


def main():
    prefix = _pytest_cmd()
    if prefix is None:
        print("coverage-gate: need pytest + pytest-cov in this interpreter,",
              file=sys.stderr)
        print("  or `uv` on PATH for the --with fallback.", file=sys.stderr)
        print("  fix: pip install -r requirements-dev.txt", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="cov-gate-") as tmp:
        cov_json = os.path.join(tmp, "coverage.json")
        env = dict(os.environ, COVERAGE_FILE=os.path.join(tmp, ".coverage"))
        cmd = prefix + [
            "-q", "-p", "no:cacheprovider",
            "--cov=kit/bhkit",
            "--cov-report=term",
            "--cov-report=json:" + cov_json,
        ]
        print("coverage-gate: %s" % " ".join(cmd))
        rc = subprocess.run(cmd, cwd=REPO, env=env).returncode

        if not os.path.isfile(cov_json):
            print("coverage-gate: no coverage data produced "
                  "(pytest rc=%d)" % rc, file=sys.stderr)
            return 1

        data = json.load(open(cov_json, encoding="utf-8"))
        files = {k.replace("\\", "/"): v["summary"]["percent_covered"]
                 for k, v in data["files"].items()}
        total = data["totals"]["percent_covered"]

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
