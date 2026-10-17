# benchmark — M4-A reliable-browser baseline (INTERFACES §5.2)

Declarative, **LLM-free** benchmark: a fixed actor script per task drives a page,
then an oracle checks *observed* ground truth (fixture server state, URL, page
text, files). The actor's own claim of success is never trusted — a step that
"completes" while the oracle fails is recorded as a **silent failure**, the
metric gate G4-0 exists to protect.

## Layout

| Path | What |
|---|---|
| `tasks.json` | 24 tasks, 6 groups × 4 (`df` dom_form, `dy` dynamic, `fs` frame_shadow, `bo` browser_ops, `vi` visual, `cn` concurrency), schema 1 |
| `schema_check.py` | validates tasks.json against §5.2 (ids, groups, actor ops, oracle kinds, inject) |
| `oracles.py` | `evaluate(oracle, ctx) -> {"passed", "detail"}` for the 8 oracle kinds |
| `drivers/base.py` | `Driver` protocol + `DriverError(error_class)` |
| `drivers/stub.py` | fake browser talking to the real fixture server (no Chrome) |
| `drivers/bhkit_driver.py` | real Chrome through bhkit 0.5.0 + browser-harness |
| `runner.py` | reset → actor → oracle → `rows.jsonl` |
| `report.py` | summary + paired delta vs baseline with bootstrap CI |
| `fixtures/make_fixtures.py` | deterministic upload fixture + SHA256SUMS |
| `tests/` | 19 offline tests (schema, oracles, runner+stub, report) |

## Run the baseline

```bash
python tests/site/server.py --port 8811 --partner-port 8812     # fixture server
python benchmark/runner.py --config baseline-0.5.0 --runs 3 --driver bhkit \
    --out benchmark/results/baseline-0.5.0
python benchmark/report.py benchmark/results/baseline-0.5.0
```

`--runs 3` × 24 tasks = 72 executions per config. Compare two configs:

```bash
python benchmark/report.py benchmark/results/candidate \
    --baseline benchmark/results/baseline-0.5.0
```

Offline sanity (no Chrome):

```bash
python benchmark/runner.py --driver stub --runs 1 --only dom_form \
    --out benchmark/results/_selftest
python -m unittest discover -s benchmark/tests -t .
```

## Row schema (`rows.jsonl`)

`{task_id, group, config, run, success, silent_failure, error_class, duration_s,
action_count, retries, trace, oracle_detail, ts}`

- `success` — oracle passed (never the actor's claim).
- `silent_failure` — actor finished without raising **and** the oracle failed.
- `error_class` — `driver_error | target_not_found | timeout | verify_failed |
  unsupported_op | unsupported_inject | oracle_error | injected`.

## Metric definitions

- **success_rate** = passed / runs.
- **p50/p95** = percentile of `duration_s` (linear interpolation).
- **retries** = re-attempts inside a driver step (bhkit `attempts`), 0 in v1.
- With `--baseline`: per-task paired delta of success rate and p50, mean delta with
  a 95 % bootstrap CI (2000 resamples, fixed seed), tasks present on one side
  listed explicitly, metrics without data `null` — never 0.

## Adding a task

1. Add an entry to `tasks.json` with an id matching its group prefix (`df-01`…`cn-04`).
2. Bind only to ids frozen in INTERFACES §5.3; never invent selectors.
3. Run `python benchmark/schema_check.py` — it must exit 0.
4. Prove the oracle can fail: flip a value and watch `success=false`.

## Rules

- **No LLM in the loop.** The baseline actor is a fixed script; autonomy is measured
  by re-running the same scripts under a weaker driver, not by asking a model.
- One reset per task (`POST /__reset {"seed":1}`) so every run starts identical.
- A driver must never decide success; only `oracles.evaluate` does.
- `--allow-failures` exists so a benchmark run reports instead of aborting; CI uses
  the exit code without it.
