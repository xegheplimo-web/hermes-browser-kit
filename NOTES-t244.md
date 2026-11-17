# T-244 — registry fail-closed: GC must not delete a release dir it cannot prove idle

Single question: *"is this release dir in use?"* — when the answer cannot be
determined, the system must answer **in use**, never raise, and never exit 1
(the installer maps `release-in-use` exit 1 → `Remove-Release`,
`scripts/install-bhkit.ps1:466-473`).

## The fix (all in `kit/bhkit/lease.py`)

- **`release_in_use(release_dir)`** — now fully fail-closed and never raises:
  - `BH_LEASE_DB` missing / not a file → `{"in_use": True}` (a GC probe no
    longer auto-creates an empty DB and reports "idle").
  - any error opening/reading the registry (corrupt, locked, read-only,
    dir-as-path, unexpected row data) → `{"in_use": True}`.
  - liveness rule is now **pid-alive OR heartbeat-fresh**: GC may delete only
    when the pid is dead AND the heartbeat is older than
    `_REGISTRY_HB_FRESH = 120.0`s (dead+fresh is ambiguous — just-died owner
    or reused pid — so keep; laptop sleep/resume is still covered by the
    pid-alive leg). Rows with impossible pids (`_pid_plausible`) earn no
    heartbeat trust — a forged row must not pin a release dir forever.
- **`_registry_release_if_idle(con, pid)`** — drops the registry row only
  when NO live lease can be attributed to the pid. Attribution is now
  parse-based (`_run_id_pid` → `host:pid:tail`): a live lease whose
  `owner_run_id` does not parse (custom run ids) is unattributable → may
  still be ours → **keep the row** and refresh the heartbeat. Leases
  provably owned by another pid/host still don't block.
- New helpers: `_pid_plausible(pid)` (Windows pids even & > 0; POSIX
  `pid <= pid_max`), `_run_id_pid(owner_run_id)`, constant
  `_REGISTRY_HB_FRESH = 120.0`.
- `tests/test_t243_decision.py` — the 7 `@unittest.expectedFailure`
  markers removed (comments updated): the oracle bugs B1–B3 from
  `NOTES-t243.md` are fixed, so the tests are now normal regression
  coverage. `tests/README.md` updated to match.

## Proof milestones (real output)

### 1. Before the fix — 7 expected failures (base `ba32fe4`)

```
$ python -m unittest tests.test_t243_decision -v
...
test_dead_pid_fresh_heartbeat_still_in_use ...................... expected failure
test_registry_row_kept_when_run_id_not_pid_attributable ......... expected failure
test_corrupt_db_is_in_use ....................................... expected failure
test_db_path_is_directory_is_in_use ............................. expected failure
test_locked_db_is_in_use ........................................ expected failure
test_missing_db_is_in_use ....................................... expected failure
test_unwritable_db_is_in_use .................................... expected failure
Ran 29 tests in 78.671s
OK (expected failures=7)
```

The 7 oracle-bug tests: `test_dead_pid_fresh_heartbeat_still_in_use`,
`test_registry_row_kept_when_run_id_not_pid_attributable` (Branch1), and
`test_{missing,corrupt,db_path_is_directory,unwritable,locked}_db_is_in_use`
(Branch2).

### 2. After the fix — all 7 flip to unexpected success

```
$ python -m unittest tests.test_t243_decision.Branch1RegistryGc \
    tests.test_t243_decision.Branch2RegistryDbFailClosed -v
...
FAILED (unexpected successes=7)          # all 7 oracle tests now pass
```

Decorators then removed →

```
$ python -m unittest tests.test_t243_decision
Ran 29 tests in 78.530s
OK

$ python -m unittest discover -s tests
Ran 90 tests in 153.503s
OK
```

(Note: the card's literal `discover -s tests -t .` fails at loader discovery
— `ImportError: Start directory is not importable: '...\tests'` — a
pre-existing quirk: `tests/` has no `__init__.py`. `discover -s tests` is the
form used in `NOTES-t243.md` and exercises the same 90 tests.)

CLI spot-check (`python kit/bhkit/lease.py --db <db> release-in-use <dir>`):

| case | before (card evidence) | after |
|---|---|---|
| corrupt DB | exit 1 (traceback) | `{"in_use": true}` exit **0** |
| DB path is a directory | exit 1 | `{"in_use": true}` exit **0** |
| missing DB | exit 1 | `{"in_use": true}` exit **0** |
| truly idle (readable empty DB) | exit 1 | `{"in_use": false}` exit **1** — GC still allowed |

### 3. Mutation proof — reverse mutation goes red, restore goes green

Mutated the fail-closed path: `unreadable = {"in_use": False, ...}` →

```
$ python -m unittest tests.test_t243_decision.Branch2RegistryDbFailClosed
FAILED (failures=5)    # all five group-A tests red again
```

Restored byte-identical via `cp /tmp/lease_t244_fixed.py kit/bhkit/lease.py`:

```
$ md5sum kit/bhkit/lease.py /tmp/lease_t244_fixed.py
78bf5123d7310192eb8a4006b6be8b32 *kit/bhkit/lease.py
78bf5123d7310192eb8a4006b6be8b32 */tmp/lease_t244_fixed.py

$ python -m unittest tests.test_t243_decision.Branch2RegistryDbFailClosed \
    tests.test_t243_decision.Branch1RegistryGc
Ran 10 tests in 7.149s
OK
```

## What did NOT change

- `scripts/install-bhkit.ps1` — untouched (`git diff --stat -- scripts/` is
  empty). The fail-closed contract is kept entirely inside `lease.py`'s
  exit code: 0 = keep (in use or undeterminable), 1 = collectable.
- Other `kit/bhkit/*` files, `pyproject.toml`, CI — untouched.
- `tests/test_deploy.py` and all other pre-existing tests — untouched and
  still green (the heartbeat-fresh clause only grants trust to plausible
  pids, so `test_release_in_use_live_vs_dead_pid`'s impossible-pid row
  still reports not-in-use).
- `registry_snapshot`, `lease_acquire`, `lease_renew`, `lease_gc`,
  `_connect`, `_pid_alive`, `_orphaned`, `_main` — unchanged semantics.
- "Never delete" was NOT introduced: a dead pid with an overdue heartbeat
  (and no live leases) is still collectable (exit 1).
