# M4-A baseline record — bhkit 0.5.0 (2026-10-17)

Gate **G4-0** (baseline lock). Recorded by Hermes after the T-215/T-220 lanes were
salvaged (see `.orchestrator/RUNS.jsonl`).

## What is locked

| Item | Value |
|---|---|
| Task suite | `benchmark/tasks.json` — 24 tasks, 6 groups × 4, schema 1 (`schema_check.py` exit 0) |
| Oracles | `benchmark/oracles.py` — 8 kinds over observed ctx; actor claims never trusted |
| Fixture determinism | `POST /__reset {"seed":1}` → `state_hash 55603054316ee3ce35f97d22a66097d66e71a5ab1d351fa79935d28612edccfe` (6 rows) |
| Fixture pages | `tests/site/fixtures/*` — ids frozen in `INTERFACES §5.3`; `tests/verify_fixture.py` 48/48 ×2 |
| Driver | `benchmark/drivers/bhkit_driver.py` on bhkit 0.5.0 + browser-harness, Chrome 155.0.8059.84 (debug :9222) |
| Runs | 24 tasks × 3 runs = **72 executions** |

## Result (baseline-0.5.0)

| metric | value |
|---|---|
| success | **72 / 72 (100 %)**, all six groups 12/12 |
| silent failures | **0** |
| p50 | **1.38 s** |
| p95 | **2.47 s** |
| mean | 1.47 s |
| error classes | none |

Measured twice: once on the pre-fix fixture build (p50 1.43 s / p95 2.62 s) and again on the
final merged tree at `ba330df` (**the numbers above**). Raw rows: `benchmark/results/baseline-0.5.0/rows.jsonl` (+ `summary.json`, `report.md`).
These artifacts are gitignored (generated); the numbers above are the record.

## Why this baseline is honest (and where it is not)

The first real Chrome run scored **10/24 with 12 silent failures** — every click
"returned ok" while doing nothing, because the harness tab was backgrounded
(`document.visibilityState === "hidden"` swallows mouse input). Kept as
`benchmark/results/v0-run1-hidden-tab`. That run is the proof that the oracle +
`silent_failure` rule catch the exact failure class this gate exists for; it is also
a real defect class for M4-C (an action that cannot land must not report success).

The driver carries **three harness workarounds** that the benchmark measures as part
of "bhkit 0.5.0 + harness", not as bhkit capability:

1. `Page.bringToFront` on open/click/inject — tab focus is driver-owned.
2. Native `confirm()` — click runs on a worker thread while CDP accepts the dialog
   (bhkit 0.5.0 has no dialog op).
3. Frame targets — `frame_eval` with a URL substring (`/inner`, `partner-inner`)
   because `bhkit.click` cannot cross a frame boundary by itself; the driver falls
   back to a JS click inside the frame.

These three are the concrete gaps M4-C must absorb into `kit/bhkit/` so that a
caller without the benchmark driver gets the same behaviour. Until then, "100 %"
describes the assembled stack under a driver that knows the fixture.

## Reproduce

```bash
python tests/site/server.py --port 8811 --partner-port 8812      # terminal A
BENCH_ARGS="--config baseline-0.5.0 --runs 3 --driver bhkit \
  --out E:/hermes-browser-kit-worktrees/T-220/benchmark/results/baseline-0.5.0" \
  bash scripts/bhkit-run.sh scripts/bench-baseline.py bhkit-m4a   # terminal B
python benchmark/report.py benchmark/results/baseline-0.5.0
```

## Next

- **M4-B (T-216)**: `lease.py` + `action_guard.py` + focus mutex; gates G4-1
  (0 wrong-target writes, crash recovery 100 %) measured against this suite.
- **M4-C (T-217)**: verified actions — absorb the three driver workarounds,
  add PREPARE/EXECUTE/VERIFY + trace schema v2.
