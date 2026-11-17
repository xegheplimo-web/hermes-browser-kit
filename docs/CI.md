# CI

`.github/workflows/ci.yml` — runs on push/PR to `main`.

## Jobs

| Job | Runner | What it does |
|-----|--------|--------------|
| `offline` | ubuntu | Pre-existing gate: `py_compile` over kit/benchmark/tests, `unittest` on `benchmark/tests`, skill-lock + JSON sanity, `shellcheck` on `scripts/*.sh`. |
| `integration-offline` | ubuntu | Real pytest run. `pip install -r requirements-dev.txt`, then `pytest -q` (Windows-only installer/deploy tests self-skip → ~25 pass / ~55 skip), then `python scripts/coverage-gate.py`. No Chrome needed. |
| `integration-chrome` | windows | `pip install browser-harness==0.1.13` (same release the local Hermes venv pins), then `bash scripts/ci-chrome.sh`: headless Chrome on `BH_CDP_PORT` (default **9333**, never 9222 — that's the shared dev Chrome), temp `--user-data-dir`, poll `/json/version`, `scripts/regression.sh` under a watchdog timeout, kill Chrome by recorded PID. |

## Local runs

```bash
# same as the offline job (needs dev deps; `uv run` resolves them ad hoc)
uv run pytest -q                       # 81 passed on Windows, ~25 + skips on Linux

# coverage gate — plain python works: falls back to `uv run --with` when
# pytest/pytest-cov aren't installed in the current interpreter
python scripts/coverage-gate.py

# chrome leg — isolated Chrome, no collision with a running :9222
bash scripts/ci-chrome.sh              # BH_CDP_PORT=9444 to change port
```

`pytest -q` writes nothing outside `.pytest_cache/` (delete it or run
`-p no:cacheprovider` if you need a pristine `git status`; coverage-gate
already passes that flag and keeps `.coverage`/JSON in a tempdir).

## Encoding: why CI can differ from local

`bhkit-run.sh` pipes the verify script into `browser_harness.run`, which
`exec()`s `sys.stdin.read()` decoded with the *locale* codec. On stock
Windows CPython that codec is cp1252-class and UTF-8 mode is off, so
non-ASCII literals (e.g. the `…` redaction mask) mojibake before `exec`
even runs — T-249's red `v1`/`v2` on the `integration-chrome` job's Python
3.12. Local shells that export `PYTHONUTF8=1` never see it, which is why a
run can be green locally and red in CI on encoding alone.

The fix lives in the product, not in CI (T-250): `bhkit-run.sh` execs the
harness python with **`-X utf8`**, pinning UTF-8 stdin/stdout/filesystem
decode in the child regardless of the caller's env (the flag overrides
even an explicit `PYTHONUTF8=0`). `ci-chrome.sh` no longer exports
`PYTHONUTF8` — CI was only where the bug surfaced, and a CI-side env var
would leave production unprotected.

Guards: `tests/test_utf8_stdin.py` proves it twice — the real
`browser_harness.run` stdin-decode+exec path under the exact flags on
bhkit-run.sh's exec line (no Chrome needed), and the full
`bash scripts/bhkit-run.sh` pipe end-to-end when a CDP endpoint answers.
`tests/verify_observe.py` still spells non-ASCII code literals as `\u`
escapes — belt, not the fix.

## Shell test tables

Self-contained bash test tables live in `scripts/tests/test_*.sh` (today:
`test_held_port_sig.sh`, the unit table for `regression.sh`'s held-`.port`
retry matcher). The `offline` job's `shell test tables` step runs every one
of them under `shell: bash` and fails the job on the first non-zero exit —
the glob is deliberately unguarded so a missing/empty `scripts/tests/`
fails loudly instead of silently skipping. Drop a new
`scripts/tests/test_*.sh` in the tree and CI picks it up automatically;
no workflow edits needed. Locally: `bash scripts/tests/test_held_port_sig.sh`.

## Held `.port` files: Windows handle lag

`regression.sh` retries a step **once** when its output carries exactly this
signature and nothing else:

```
PermissionError: [WinError 5] Access is denied: '...browser-harness\runtime\bu-*.port'
```

`browser_harness/_ipc.py::cleanup_endpoint` tolerates a *missing* endpoint
file but not a *held* one: on Windows a daemon that is exiting keeps its
`.port` handle briefly, so the next daemon's `unlink` raises `WinError 5`
inside `ensure_daemon` — before the step's own checks run. The harness lives
in the Hermes install's venv, outside this repo; it cannot be patched or
vendored from here, so `run_step` streams the step to a capture file, retries
only on that signature (3 s later, full second attempt), and marks the row
`PASS/FAIL (retried after held .port)`. Whichever step first touches a dying
daemon used to absorb the flake, which is why the failing step number moved
between runs (T-253).

The retry deliberately does **not** cover anything else: assertion failures,
timeouts, and non-`PermissionError` crashes fail immediately with no retry —
a real failure fails both attempts and stays FAIL.

## Coverage floors

`coverage-gate.py` gates `kit/bhkit` only:

| module | floor | measured 2026-11-17 (Windows, 80 tests) |
|--------|-------|----------------------------------------|
| `lease.py` | 35 % | 40.3 % |
| `action_guard.py` | 35 % | 39.8 % |
| `kit/bhkit` total | 15 % | 19.6 % |

Floors sit ~5 points below the measured marks so the gate is green on day
one and trips only on a real coverage regression — raise them as coverage
grows. (The task draft suggested 45/40/25, which is above the real
baseline and would fail immediately.)

**Enforcement is Windows-only.** On Linux ~55 installer/deploy tests skip,
so the same suite measures lease ~17 %, action_guard 0 %, total ~3 % — no
absolute floor can be meaningful on both platforms. Non-Windows runs of
`coverage-gate.py` are report-only but still fail if the suite itself
fails.
