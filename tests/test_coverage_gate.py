"""tests/test_coverage_gate.py — T-254.

Drives scripts/coverage-gate.py as a subprocess against a stub suite
command (injected via ``--pytest-cmd``). The stub stands in for
``python -m pytest``: it parses the ``--cov-report=json:<path>`` arg the
gate appends, writes (or withholds) a valid coverage payload, controls
its own exit code, and can leave detached children behind — which is how
the real failure happened: a coverage-writing process outlived the suite
while the gate had already torn the data dir down, producing
``INTERNALERROR> coverage.exceptions.DataError ... SQLITE_CANTOPEN``
(pytest rc=3) and a "no coverage data produced" verdict on a green suite.

The stub's suite args are the real ones the gate passes; everything not
understood is ignored, like a tolerant pytest.
"""

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GATE = REPO / "scripts" / "coverage-gate.py"

# Floors kept identical to production data (lease 50.4 / action_guard 51.1 /
# total 24.2 >= 35/35/15) so the verdict logic under test is the real one.
STUB = r'''
import json, os, subprocess, sys, time

DATA = {
    "files": {
        "kit/bhkit/lease.py": {"summary": {"percent_covered": 50.4}},
        "kit/bhkit/action_guard.py": {"summary": {"percent_covered": 51.1}},
    },
    "totals": {"percent_covered": 24.2},
}


def _json_out(argv):
    for a in argv:
        if a.startswith("--cov-report=json:"):
            return a[len("--cov-report=json:"):]
    return None


def _write(path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(DATA, f)


mode = os.environ.get("CG_STUB_MODE", "green")
out = _json_out(sys.argv[1:])
cov_dir = os.path.dirname(os.environ["COVERAGE_FILE"])

if mode == "late":
    # Detached child lands coverage.json ~1 s after the suite exits —
    # the way a lingering coverage writer drops data late.
    code = (
        "import json,sys,time;"
        "time.sleep(1.0);"
        "open(sys.argv[1],'w',encoding='utf-8').write(json.dumps(%r))" % (DATA,)
    )
    subprocess.Popen([sys.executable, "-c", code, out],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sys.exit(0)

if mode == "holder":
    # Detached child parks inside the coverage dir past the suite's exit;
    # on Windows a process CWD plus an open file lock the whole directory,
    # so any attempt to delete it before the child is gone raises. The
    # 'ready' marker makes the lock deterministic: the suite only exits
    # once the child is actually holding the dir.
    code = (
        "import os,sys,time;"
        "os.chdir(sys.argv[1]);"
        "h=open('held.tmp','w');"
        "h.write('x');h.flush();"
        "open('ready','w').close();"
        "time.sleep(3.5);"
        "h.close()"
    )
    subprocess.Popen([sys.executable, "-c", code, cov_dir],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _write(out)
    deadline = time.time() + 15
    while not os.path.exists(os.path.join(cov_dir, "ready")):
        if time.time() > deadline:
            sys.exit(2)
        time.sleep(0.05)
    sys.exit(0)

if mode == "green":
    _write(out)
    sys.exit(0)

if mode == "red":
    _write(out)
    sys.exit(1)

if mode == "missing":
    sys.exit(0)

sys.exit(2)
'''


def run_gate(tmp_path, mode):
    stub = tmp_path / "stub_suite.py"
    stub.write_text(STUB, encoding="utf-8")
    env = dict(os.environ, CG_STUB_MODE=mode, CG_ENFORCE="1",
               PYTHONIOENCODING="utf-8")
    r = subprocess.run(
        [sys.executable, str(GATE), "--pytest-cmd", sys.executable, str(stub)],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=90)
    return r, r.stdout + r.stderr


def test_green_suite_valid_json_passes(tmp_path):
    r, out = run_gate(tmp_path, "green")
    assert r.returncode == 0, out
    assert "coverage-gate: PASS" in out


def test_green_suite_missing_json_is_loud_infra_failure(tmp_path):
    r, out = run_gate(tmp_path, "missing")
    assert r.returncode != 0
    assert "infrastructure" in out.lower()
    assert "cov-gate-" in out            # names the path that failed
    assert "coverage-gate: PASS" not in out


def test_late_json_retried_once_then_passes(tmp_path):
    r, out = run_gate(tmp_path, "late")
    assert r.returncode == 0, out
    # exactly one loud retry line before the verdict
    assert sum(1 for ln in out.splitlines() if "retrying once" in ln) == 1, out
    assert "coverage-gate: PASS" in out


def test_red_suite_with_valid_json_fails_with_pytest_rc(tmp_path):
    r, out = run_gate(tmp_path, "red")
    assert r.returncode == 1
    assert "pytest exited 1" in out


def test_child_holding_data_dir_does_not_crash_gate(tmp_path):
    r, out = run_gate(tmp_path, "holder")
    assert r.returncode == 0, out
    assert "Traceback" not in out
    assert "coverage-gate: PASS" in out
