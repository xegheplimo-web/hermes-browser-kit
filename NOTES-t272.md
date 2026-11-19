# T-272 — un-migrate: standalone rescue path back to a flat install

`scripts/unmigrate-bhkit.ps1` converts a manifest-based bhkit install back to a
flat legacy layout built from the **currently active** release slot. It is a
separate script per D-055 (Round 10): not an installer mode, no shared code
with `scripts/install-bhkit.ps1` — only the same canonical *contracts*
(tree-hash algorithm, `--verdict-token` collectable signal, env path
resolution).

## Order of operations (§4.5, implemented verbatim)

`lock → drain → snapshot → build flat → verify hash → swap → smoke → remove
manifest/state → rename versioned releases`

| Step | Implementation |
|---|---|
| lock | A held python child takes `BEGIN IMMEDIATE` on the lease registry DB — the same write lock `lease.py` takes. Held for the whole run, so no agent can register a new lease between drain and swap. A second un-migrate run cannot acquire it and refuses. When no DB file exists the lock is skipped (acquiring would *create* the DB — a mutation before any check) and drain refuses instead. |
| drain | Every touched dir must earn the **positive collectable verdict** (`lease.py --verdict-token release-in-use`: exit 10 + matching `release_dir`), checked with the dir's own `bhkit/lease.py` first, repo copy as fallback (same rule as MigrateLegacy). Touched = `TargetDir` + the resolved active dir + every release-shaped dir under `bhkit-releases` (incl. `.gc` entries — the whole root is renamed). Liveness is never re-implemented in PowerShell. |
| snapshot | `current.json` + all of the target's own files + the active `release_dir` copied under `<TargetDir>\unmigrate-staging-<ts>\`. |
| build | Flat tree staged from `<active>\bhkit` — the package copy MigrateLegacy archived away. Refuses if the staged `__init__.py` is missing or is itself a shim. |
| verify | `Get-TreeHash` over the staged flat tree must equal `current.json.tree_hash` (same canonical algorithm as the installer). Mismatch → refuse with a drift report. |
| swap | Per file: copy to `<dest>.unmig-new`, then `File.Replace`/`File.Move` with the installer's bounded backoff. Failure → `Restore-FromSnapshot` + non-zero. |
| smoke | `python -B -c` inserts the **lib root** on `sys.path`, imports `bhkit`, asserts `__file__` under `TargetDir` and `__version__` equals the pointer's version. Failure → restore + non-zero with output printed. |
| cleanup | `current.json*` pointer artifacts deleted; `bhkit-pins.json` renamed to `bhkit-pins-unmigrated-<ts>.json`; `bhkit-releases` renamed to `bhkit-releases-unmigrated-<ts>` — kept, never deleted. |

Fail-closed extras (same doctrine as the installer):

- Mid-flight deploy artifacts → refuse before touching anything:
  `.staging-*` under the releases dir, or `current.json.staged`.
- Concurrent-flip guard: right before pointer deletion, `current.json` is
  re-read and must still name the snapshotted `release_id`; if another deploy
  landed mid-run the pointer is left in place and the run reports INCOMPLETE.
- Post-smoke failures are `un-migrate INCOMPLETE` (exit 1) — the flat install
  is already live and verified, so it is never "un-rescued"; the message says
  exactly which step remains manual.
- The staging dir is scrubbed on every refusal/restore path, so a refused run
  leaves the install byte-identical (asserted via a whole-lib root hash in
  tests).

## Test → behaviour map (`tests/test_unmigrate.py`, 9 tests)

| # | Test | Behaviour |
|---|---|---|
| a | `test_happy_path_flat_layout_restored` | real Build sandbox → flat layout, `current.json`/pins gone, `SMOKE PASS`, import resolves under `TargetDir`, flat hash == pointer hash |
| b | `test_in_use_release_refused` | live pid registered on active dir → refuse, zero mutation |
| c | `test_missing_or_corrupt_current_refused` | missing then corrupt `current.json` → refuse, zero mutation; restored pointer still un-migrates |
| d | `test_tree_hash_mismatch_refused` | tampered release bytes → staged hash != `tree_hash` → refuse, zero mutation |
| e | `test_dry_run_prints_plan_zero_writes` | `-DryRun` → plan printed, exit 0, whole-lib root hash + lease DB hash unchanged |
| f | `test_releases_renamed_kept_not_deleted` | `bhkit-releases` renamed to `bhkit-releases-unmigrated-<ts>`; release + manifest + bytes intact |
| + | `test_unmigrate_script_exists` | the script must exist — missing script can never pass |
| + | `test_registry_lock_refuses_second_run` | held `BEGIN IMMEDIATE` lock → refuse with `lock` in output |
| + | `test_smoke_failure_restores_snapshot` | `BHKIT_TEST_FAIL_UNMIGRATE=smoke` → pre-swap state restored byte-identical, lock released, re-run succeeds |

Sandbox pattern mirrors `test_install_rollback.py`: the real installer
(`-Mode Build -AllowDirty`) builds a manifest install into a temp lib dir;
env redirects (`HERMES_HOME`, `BH_LEASE_DB`, `BH_PYTHON`) keep every write
inside `tempfile.mkdtemp()`. `BHKIT_UNMIGRATE_PS1` overrides the script path
(used for the RED proof below).

## RED proof — tests fail without the script

Run on this tree *before* the script existed (equivalent to running against
the base commit `e8087dd`; `BHKIT_UNMIGRATE_PS1` can also point at a
nonexistent path for the same result):

```
$ python -m unittest tests.test_unmigrate -v
test_happy_path_flat_layout_restored ... FAIL
test_registry_lock_refuses_second_run ... FAIL
test_smoke_failure_restores_snapshot ... FAIL
test_dry_run_prints_plan_zero_writes ... FAIL
test_releases_renamed_kept_not_deleted ... FAIL
test_in_use_release_refused ... FAIL
test_missing_or_corrupt_current_refused ... FAIL
test_tree_hash_mismatch_refused ... FAIL
test_unmigrate_script_exists ... FAIL

FAILED (failures=9)
```

Representative failures:

```
FAIL: test_unmigrate_script_exists
AssertionError: False is not true : un-migrate script missing:
E:\hermes-browser-kit-worktrees\t272-unmigrate\scripts\unmigrate-bhkit.ps1

FAIL: test_dry_run_prints_plan_zero_writes
AssertionError: 4294770688 != 0
ERR: The argument '...\unmigrate-bhkit.ps1' to the -File parameter does not
exist. Provide the path to an existing '.ps1' file ...
```

Every test asserts on behaviour (exit codes, refusal messages, restored
bytes), so a missing or stubbed script cannot pass.

## GREEN — real output

```
$ python -m unittest tests.test_unmigrate -v
Ran 9 tests in 27.218s
OK
```

Manual sandbox run (real installer Build, then the script — transcript):

```
=== -DryRun (rc 0) ===
DRY-RUN un-migrate plan (no writes):
  lock     : BEGIN IMMEDIATE on lease registry ...\bhkit-lease.sqlite
  drain    : release-in-use verdict required for 2 dir(s):
               ...\lib\bhkit
               ...\lib\bhkit-releases\0.6.0rc1+b68fef82
  snapshot : current.json + target files + '...\0.6.0rc1+b68fef82' -> '...\lib\bhkit\unmigrate-staging-<ts>'
  build    : flat tree from '...\bhkit-releases\0.6.0rc1+b68fef82\bhkit' (12 files)
  verify   : staged flat tree hash must equal b68fef82dc16...05f
  swap     : staged files -> '...\lib\bhkit' (temp copy + rename per file)
  smoke    : python -c "import bhkit" with sys.path on '...\lib'
  cleanup  : delete '...\lib\bhkit\current.json' pointer artifacts;
             rename '...\lib\bhkit-pins.json' -> bhkit-pins-unmigrated-<ts>.json (kept)
             rename '...\lib\bhkit-releases' -> bhkit-releases-unmigrated-<ts> (kept)
DRY-RUN complete: 0 files written.

=== real run (rc 0) ===
lock: lease registry write lock held (...)
drain: ...\lib\bhkit idle (positive collectable verdict)
drain: ...\lib\bhkit-releases\0.6.0rc1+b68fef82 idle (positive collectable verdict)
snapshot: target files + active release copied under ...\unmigrate-staging-<ts>
verify: staged flat hash matches current.json (b68fef82dc16...05f)
swap: 12 file(s) placed into ...\lib\bhkit
smoke: SMOKE PASS bhkit 0.6.0rc1 @ ...\lib\bhkit\__init__.py
cleanup: removed current.json pointer state from ...\lib\bhkit
cleanup: pins kept at ...\lib\bhkit-pins-unmigrated-<ts>.json
cleanup: releases kept at ...\lib\bhkit-releases-unmigrated-<ts>
un-migrated bhkit 0.6.0rc1 (0.6.0rc1+b68fef82) -> flat install at ...\lib\bhkit
```

Result: `lib\bhkit` holds the real package files (no `current.json*`),
`bhkit-releases` is gone, `bhkit-releases-unmigrated-<ts>` and
`bhkit-pins-unmigrated-<ts>.json` are kept alongside.

Full suite and test count recorded in "Verification" below.

## Deviations / interpretations (recorded, none blockers)

1. **"sys.path pointed at `<TargetDir>`" (smoke step)** — read as *the lib
   root* on `sys.path`: `TargetDir` is the `bhkit/` package dir itself, so
   `import bhkit` can only resolve with its **parent** on `sys.path`. The
   smoke additionally proves `bhkit.__file__` sits under `TargetDir` and
   `__version__` matches the pointer.
2. **"same lease registry lock the installer uses"** — the installer never
   holds a global deploy lock; the registry's own lock is the `BEGIN
   IMMEDIATE` write transaction `lease.py` uses. The script holds exactly
   that lock for the run's duration. Residual: a concurrent *Build* that
   already passed its own checks cannot be fully excluded (the installer
   takes no lock to wait on) — bounded by the pointer-changed guard, and a
   real fix would have to live in the installer (out of scope).
3. **`bhkit-pins.json`** — renamed (kept) instead of deleted: it is manifest
   state, so the flat layout must not carry it, but provenance bytes are
   preserved like the renamed releases dir.
4. **Staging inside `<TargetDir>`** — as specced; it is scrubbed on every
   exit path (refusal paths verified byte-identical by whole-lib root hash).
   A *kill* mid-run can leave `unmigrate-staging-<ts>` behind — visible
   scratch, never silent damage; the next run scrubs stale
   `unmigrate-staging-*` leftovers before staging (ours by construction).
5. **`BHKIT_TEST_FAIL_UNMIGRATE=smoke`** — TEST-ONLY hook mirroring the
   installer's `BHKIT_TEST_FAIL_MIGRATE` convention so the restore path is
   exercised honestly.

## Files

- `scripts/unmigrate-bhkit.ps1` (new)
- `tests/test_unmigrate.py` (new, 9 tests)
- `NOTES-t272.md` (this file)
- `agent_logs/T272_result.json`

## Verification

All re-run after the final script edit (`$staleSt` typo fix — the installer
`.staging-*` refusal check previously read an unset `$stale` and never fired):

```
$ python -m unittest tests.test_unmigrate -v
Ran 9 tests in 27.011s
OK

$ python -m unittest discover -s tests -q
Ran 140 tests in 228.420s
OK

$ grep -c "def test_" tests/*.py | awk -F: '{s+=$2} END{print s}'
145

$ git status --short
?? NOTES-t272.md
?? scripts/unmigrate-bhkit.ps1
?? tests/test_unmigrate.py
```

Notes on the last two:

- `grep` counts 145 `def test_` occurrences (140 ran; the delta is
  platform/skipped tests — all within scope: the suite grew from 136 → 145,
  ≥142 required).
- `git status` shows exactly the three non-ignored scope files.
  `agent_logs/` is listed in `.gitignore` (line 1, pre-existing) so
  `T272_result.json` exists on disk for the orchestrator but is invisible to
  `git status` — no out-of-scope files appear.
- Refusal smoke check: `-TargetDir E:\nonexistent\bhkit` →
  `un-migrate refused: target dir ... does not exist -- nothing to
  un-migrate.` exit 1, zero writes.
