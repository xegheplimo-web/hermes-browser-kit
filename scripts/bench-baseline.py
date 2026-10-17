"""Run the M4-A benchmark inside browser-harness (bhkit driver).

    bash scripts/bhkit-run.sh scripts/bench-baseline.py bhkit-m4a -- <runner args>

Defaults to a 1-run baseline of all 24 tasks. Everything after `--` is passed
through to benchmark/runner.py.
"""
import os
import sys

REPO = r"E:/hermes-browser-kit-worktrees/T-220"
sys.path.insert(0, REPO)

from benchmark import runner  # noqa: E402

import shlex
argv = sys.argv[1:]
if "--" in argv:
    argv = argv[argv.index("--") + 1:]
if not argv:
    argv = shlex.split(os.environ.get("BENCH_ARGS", ""))
if not argv:
    argv = ["--config", "baseline-0.5.0", "--runs", "1", "--driver", "bhkit",
            "--out", os.path.join(REPO, "benchmark", "results", "baseline-0.5.0")]

raise SystemExit(runner.main(argv))
