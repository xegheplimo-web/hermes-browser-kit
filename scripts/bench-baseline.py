"""Run the M4-A benchmark inside browser-harness (bhkit driver).

    BENCH_ARGS="--config baseline-0.5.0 --runs 3"         bash scripts/bhkit-run.sh scripts/bench-baseline.py bhkit-m4a

browser_harness.run() takes its code from stdin and drops extra argv, so pass
runner flags through the BENCH_ARGS env var. Defaults to a 1-run baseline.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
