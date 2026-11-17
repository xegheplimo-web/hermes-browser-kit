# T-243 v2 — decision-coverage tests for bhkit gate branches

Oracle-based tests for the gate-branching functions in `kit/bhkit/lease.py` and
`kit/bhkit/action_guard.py`. Tests assert **observable effects** (registry row /
lease row still present, dispatched-fn call count == 0, new owner's expiry
unchanged, release dir kept at caller level), not just return values.
`kit/bhkit/*` is NOT modified — `git diff --stat -- kit/bhkit` is empty.
Oracle-correct tests that FAIL on current code are **bugs found** — recorded
below, not fixed.

Test file: `tests/test_t243_decision.py` (29 tests, 10 branch classes).
Mutation harness: `T243_KIT_DIR=<tmp>/kit` points the suite at a temp copy of
`kit/` with one file edited; the two-process test's children get the mutant
`lease.py` via `T243_LEASE_PATH`. Repo files are never touched by mutants.

## Pinned policy decisions (decided BEFORE writing tests, per card)

- **Branch 8 (`_version_pin_check`)**: policy = the documented one
  (`docs/KIT.md` §7b, `.orchestrator/INTERFACES.md` §6.2, D-016): with a deploy
  context (`active_release()` non-None) — missing `current.json` →
  `VersionSkew`; invalid/unparseable/missing keys → `VersionSkew`;
  `version` != this release's `__version__` → `VersionSkew`. No deploy context
  → pin is a no-op. A mid-run flip X→Y refuses the NEXT action with
  `VERSION_SKEW` and zero side effects.
- **Branch 10 (`is_enabled`)**: `is_enabled()` has NO state file — it reads
  the `_ENABLED` toggle then env `BH_GUARD == "1"`; INTERFACES §6.2 freezes
  "default OFF", so env-absent → OFF is spec, not a bug. The card's "state
  file missing/corrupt/unreadable → guard ON" has no literal mechanism on
  `is_enabled`; nearest oracle-faithful coverage = the fail-closed
  unreadable-state check that DOES exist (`_kill_switch_tripped` → tripped
  when the check cannot run) plus `is_enabled` determinism. Gap recorded.
- **Branch 2 oracle**: registry DB missing / locked / corrupt → "in use"
  (fail closed → deployer keeps the dir). Verified at caller level:
  `release_in_use` result AND `lease.py release-in-use` CLI exit code.
- **Branch 6 oracle**: two real processes racing `lease_acquire` on one free
  target → exactly one `ok`, losers a TYPED non-ok outcome, never a raw
  exception. Card writes `LeaseBusy`; observed losers get `LEASE_CONFLICT`
  (live owner holds the lease — `LEASE_BUSY` is reserved for sqlite lock
  contention). Both are typed; test accepts either, actual = CONFLICT.

## Bugs found (oracle-correct tests FAIL on current code — NOT fixed)

### B1 — `release_in_use` ignores heartbeat; GC precondition is pid-only
`release_in_use` counts a registry row iff `release_dir` matches AND
`_pid_alive(pid)` — the `heartbeat` column is never read. Oracle requires GC
to demand **both** pid-dead AND heartbeat-overdue:

- `test_dead_pid_fresh_heartbeat_still_in_use` **FAILS**: dead pid + fresh
  heartbeat → `in_use=False` (CLI exit 1 → installer GCs the dir). Oracle:
  a just-died owner or a reused pid is ambiguous → keep. Real-world shape:
  pid reuse on Windows makes "dead pid" rows lie; heartbeat freshness is the
  second signal the oracle demands.
- `test_overdue_heartbeat_alive_pid_is_in_use` **PASSES** (the sleep/resume
  leg is safe — pid alive alone already blocks GC).

### B2 — `_registry_release_if_idle` drops the row under unattributable run_id
It counts "pid still owns a live lease" by matching `owner_run_id` against
`host:pid:%` (or exact `BH_RUN_ID`). A lease acquired with a **custom
`run_id`** matches neither pattern → count 0 → registry row deleted while
the process still holds a live lease → its release dir becomes GC-able.
`test_registry_row_kept_when_run_id_not_pid_attributable` **FAILS**
(`count 0 != 1`). Fail-open: cannot prove idle → should keep.

### B3 — registry DB failures are fail-OPEN at the GC decision
`release_in_use` / `_connect` have no fail-closed path: missing DB is
silently created empty → `in_use=False`; corrupt/dir/read-only/locked DB →
exception → CLI exits 1, which the installer reads as "not in use → GC"
(`$LASTEXITCODE -eq 1` → `Remove-Release`). All five
`Branch2RegistryDbFailClosed` tests **FAIL**:

| state | `release_in_use` | CLI exit | oracle wants |
|---|---|---|---|
| missing | `{in_use: False}` (auto-created!) | 1 | in-use → 0 |
| corrupt | raises `DatabaseError` | 1 (traceback) | in-use → 0 |
| path is dir | raises `OperationalError` | 1 | in-use → 0 |
| read-only file | raises `OperationalError` | 1 | in-use → 0 |
| locked (v0 schema, write-blocked) | raises `OperationalError('database is locked')` | 1 | in-use → 0 |

Note the exception→exit-1 collision: `lease.py release-in-use` uses exit 1
for BOTH "not in use" and any unhandled error — the installer cannot
distinguish them (`-ne 1` is the fail-closed branch, but exceptions also
land on 1). That is the sharpest form of B3.

## Branch → oracle → result → mutation table

| # | Branch (function) | Oracle | Result on current code | Mutation → test FAIL? |
|---|---|---|---|---|
| 1 | `release_in_use` / `_registry_release_if_idle` | overdue heartbeat + live pid → keep; GC needs dead AND overdue | **3 green / 2 red** — B1 (heartbeat ignored), B2 (custom run_id drops row) | M1a `release_in_use` requires fresh heartbeat → RED; M1b `_registry_release_if_idle` always deletes → RED |
| 2 | `release_in_use` (DB state) | missing/locked/corrupt DB → "in use" | **0 green / 5 red** — B3 fail-open | n/a — oracle tests already red on base (bug B3); a mutant cannot improve on red |
| 3 | `_pre_dispatch_safety` / kill switch | flag on + DB unusable → `KillSwitch`, 0 inputs; audit failure doesn't block | **3 green** | M3 kill-switch moved after `lease_acquire` → RED (`OperationalError` escapes instead of `KillSwitch`) |
| 4 | `lease_release(epoch)` | stale epoch release must not delete new owner's lease | **1 green** | M4 takeover reuses epoch (fencing removed) → RED (`released: True` kills new row) |
| 5 | `_dispatch_input` pre-lease | epoch lost mid-flight → `LeaseConflict`, 0 inputs | **1 green** | M5 conflict returns `ok` → RED (`LeaseConflict` not raised, fn ran) |
| 6 | `_acquire_once` 2-process race | exactly one owner; losers typed, never `OperationalError` | **1 green** (1 winner + 3 `LEASE_CONFLICT`) | M6 conflict returns `ok` → RED (4 winners) |
| 7 | `lease_renew(epoch)` | stale renew rejected AND new owner's expiry unchanged | **1 green** | M7 `WHERE epoch=?` → `epoch>=?` → RED (stale renew ok, expiry moved) |
| 8 | `_version_pin_check` | missing/invalid/mismatch `current.json` → `VersionSkew` (policy above) | **7 green** | M8 ignore mismatch → RED; M8b ignore missing/invalid → **GREEN — equivalent mutant**: missing/invalid `current.json` carries no `version` key, so the mismatch check raises `VersionSkew` anyway; observable outcome identical |
| 9 | `_pid_alive` | `OpenProcess` ERROR_ACCESS_DENIED(5) → alive | **3 green** | M9 `GetLastError()==5 → return False` → RED (`in_use` False) |
| 10 | `is_enabled` / `_kill_switch_tripped` | unreadable state → fail closed | **2 green** (see policy note — literal file-state oracle has no mechanism on `is_enabled`) | M10 `_kill_switch_tripped` except → `False` → RED |

## Verification output

```
$ python -m unittest discover -s tests -q
Ran 90 tests in 152.957s
FAILED (failures=7)          # all 7 = oracle bugs B1/B2/B3 above; 61 old tests green

$ python -m unittest tests.test_t243_decision -v
Ran 29 tests in 78.661s
FAILED (failures=7)          # 22 ok + 7 bug-reproductions

$ git diff --stat -- kit/bhkit
(empty)

$ uv run --quiet --with coverage python -m coverage run --branch \
    --source=kit/bhkit -m unittest discover -s tests
Ran 90 tests in 79.664s / FAILED (failures=7)   # coverage data still recorded

$ uv run --quiet --with coverage python -m coverage report --show-missing \
    | grep -E "lease.py|action_guard.py"
kit\bhkit\action_guard.py   354  173  68  14  50%   (missing mostly = selftest
                                                     g1-g4 live-harness bodies,
                                                     POSIX branches, _main)
kit\bhkit\lease.py          521  289  88  19  45%   (missing mostly = selftest
                                                     l1-l7 bodies, lease_gc,
                                                     CLI _main, POSIX _pid_alive)
```

Note: system `python` has no `coverage` module, so the report step was run
through `uv run --with coverage` (same interpreter env as the run step).

## Out-of-scope extras

`focus_lock`, `lease_status`, `registry_snapshot`, `lease_gc`, `lease_hold`
were optional ("chỉ làm nếu còn thời gian"). All 10 card branches are covered
with mutation proofs; extras skipped — existing selftest l5/l6/g4 already pin
`lease_gc`/`lease_hold`/`focus_lock` basics, and time went to mutation runs.
