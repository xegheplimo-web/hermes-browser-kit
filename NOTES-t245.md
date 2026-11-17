# T-245 — positive collectable verdict: exit 1 never deletes

T-244 made `release_in_use` fail-closed *inside* `lease.py`, but the installer
contract was still `exit 0 = keep / exit 1 = delete` — and `1` is Python's
default exit for ANY error (argparse, SyntaxError, ImportError, a crashed
interpreter, a stale `$LASTEXITCODE`). A release's own `lease.py` pre-T-245
answers `1` on a broken registry, so a wedged Python would have let GC delete
every old release in one run. T-245 flips the signal: **only a positive
collectable verdict — exit 10 AND a verdict JSON naming the dir — may
delete.** Every other outcome keeps the dir.

## The fix

- `kit/bhkit/lease.py` — `release-in-use` gains `--verdict-token`:
  - proven idle → `{"verdict":"collectable","release_dir":<abspath>}`, exit **10**
  - anything else (in-use, unreadable registry, internal error) →
    `{"verdict":"keep","reason":...}`, exit **0**. Exit 1 is never emitted in
    this mode; the legacy 0/1 contract is unchanged for other callers.
- `scripts/install-bhkit.ps1` — new helpers `Read-VerdictLine` /
  `Test-CollectableVerdict`; **both** call sites now require
  `$code -eq 10` AND `release_dir` matching `[System.IO.Path]::GetFullPath`
  of the dir under review:
  - `Invoke-ReleaseGC` — deletes only on the positive verdict; keep reasons
    are logged (`in-use`, `registry-unreadable`, `could not run <py>`,
    `old lease.py, no verdict token (GC disabled for this release)`, ...).
  - MigrateLegacy drain check — "drained" now needs the same verdict; the
    flat install's own `lease.py` is tried first, then the repo copy (always
    verdict-capable) when the first emits no verdict — so migrating a
    pre-T-245 flat install still works, only *harder* (fail-closed).
- Two PowerShell pitfalls fixed at both sites (real bugs, verified on
  5.1.26100.9818):
  - `$LASTEXITCODE = 0` inside a function/script scope SHADOWS the
    automatic variable (native runner only updates `$global:`) — every
    read stays 0 and GC would never see a real exit code. Both sites use
    `$global:LASTEXITCODE = 0`.
  - under `$ErrorActionPreference='Stop'`, PS 5.1 turns ANY native stderr
    write (an old `lease.py`'s argparse usage text) into a terminating
    `NativeCommandError` even with `2>$null` — hiding the real exit code.
    Both sites scope `$ErrorActionPreference='Continue'` around the call;
    command-discovery failures still reach the catch (`$code = -1`).

## Oracle — real outputs

`SCENARIO` lines are from `tests/gc_contract_probe.ps1`, which extracts the
REAL `Invoke-ReleaseGC` + helpers from the installer and runs them against a
synthetic layout (no mocks inside the GC decision).

| # | Situation | Expected | Real output |
|---|---|---|---|
| A1 | registry DB corrupt | exit 0, keep, dir stays | `{"pids": [], "reason": "registry-unreadable", "release_dir": "...\\rel-t245-a1", "verdict": "keep"}` exit 0 · `SCENARIO a1-corrupt-db: PASS -- keep release 0.5.0+aaaa0000 -- registry-unreadable` |
| A2 | DB path is a directory | exit 0, keep | `{"pids": [], "reason": "registry-unreadable", "verdict": "keep"}` exit 0 · `SCENARIO a2-db-is-dir: PASS -- keep release 0.5.0+aaaa0000 -- registry-unreadable` |
| A3 | DB missing + read-only dir | exit 0, keep | `{"pids": [], "reason": "registry-unreadable", "verdict": "keep"}` exit 0 · `SCENARIO a3-missing-db: PASS` |
| A4 | `PyExe` → nonexistent | installer keep, reason, no Remove-Release | `SCENARIO a4-bad-python: PASS -- keep release 0.5.0+aaaa0000 -- could not run C:\...\no-such-python.exe (GC fails closed)` |
| A5 | stale `$LASTEXITCODE`=1 | affects neither decision | `SCENARIO a5-stale-exit: PASS -- keep release 0.5.0+bbbb1111 -- in-use \| gc'd release 0.5.0+aaaa0000 (positive collectable verdict, 4 -> 3 releases)` |
| B1 | release has pre-T-245 `lease.py` | keep + `old lease.py` message | stub exits 2 + no verdict JSON (python-level test) · `SCENARIO b1-old-lease: PASS -- keep release 0.5.0+aaaa0000 -- old lease.py, no verdict token (GC disabled for this release)` |
| C1 | truly idle (no rows/leases) | exit 10, collectable, installer deletes | `{"release_dir": "...\\rel-t245-c1", "verdict": "collectable"}` exit 10 · `SCENARIO c1-collectable: PASS -- gc'd release 0.5.0+aaaa0000 (positive collectable verdict, 3 -> 2 releases)` |
| C2 | row, dead pid, overdue heartbeat | exit 10 | exit 10 + `"verdict": "collectable"` (`test_c2_dead_pid_overdue_row_verdict_collectable`) |
| C3 | live lease (real holder process) | exit 0, keep | `{"pids": [<live holder pid>], "reason": "in-use", "verdict": "keep"}` exit 0 (`test_c3_live_lease_verdict_keep`) |

## What did NOT change (cái gì không đổi)

- Legacy `release-in-use` contract: still exit 0 in-use / 1 idle, same JSON —
  `test_legacy_release_in_use_contract_unchanged` guards it.
- `release_in_use()` semantics (T-244): live-pid-or-fresh-heartbeat,
  fail-closed unreadable, `_pid_plausible` forged-row rule. Untouched.
- Installer Migrate/Build/Rollback, probe, flip, pin, restore paths: the only
  behavioral change inside MigrateLegacy is the drain check's *stronger*
  proof (verdict required, repo `lease.py` fallback for old flat installs);
  flip/archive/restore logic identical.
- `Remove-Release` is still reachable solely from `Invoke-ReleaseGC`.
- No new files under `kit/` or `docs/`; no CI/dependency changes.

## Verification

```
$ python -m unittest tests.test_t243_decision 2>&1 | tail -4
Ran 41 tests in 83.408s
OK

$ python -m unittest discover -s tests 2>&1 | tail -4
Ran 102 tests in 160.192s
OK

$ powershell -NoProfile -File tests/gc_contract_probe.ps1
SCENARIO a1-corrupt-db: PASS -- keep release 0.5.0+aaaa0000 -- registry-unreadable
SCENARIO a2-db-is-dir: PASS -- keep release 0.5.0+aaaa0000 -- registry-unreadable
SCENARIO a3-missing-db: PASS -- keep release 0.5.0+aaaa0000 -- registry-unreadable
SCENARIO a4-bad-python: PASS -- keep release 0.5.0+aaaa0000 -- could not run C:\...\no-such-python.exe (GC fails closed)
SCENARIO a5-stale-exit: PASS -- keep release 0.5.0+bbbb1111 -- in-use | gc'd release 0.5.0+aaaa0000 (positive collectable verdict, 4 -> 3 releases) | keep release 0.5.0+bbbb1111 -- in-use
SCENARIO b1-old-lease: PASS -- keep release 0.5.0+aaaa0000 -- old lease.py, no verdict token (GC disabled for this release)
SCENARIO c1-collectable: PASS -- gc'd release 0.5.0+aaaa0000 (positive collectable verdict, 3 -> 2 releases)
SCENARIO keep-live-pid: PASS -- keep release 0.5.0+aaaa0000 -- in-use
SCENARIO keep-no-leasepy: PASS -- keep release 0.5.0+aaaa0000 -- no lease.py (GC fails closed)

$ git diff --stat -- kit/bhkit/lease.py scripts/install-bhkit.ps1
 kit/bhkit/lease.py        |  32 ++++++++++++
 scripts/install-bhkit.ps1 | 124 ++++++++++++++++++++++++++++++++++++++--------
```

12 new tests in `tests/test_t243_decision.py` (class `T245VerdictToken`) +
harness `tests/gc_contract_probe.ps1`. No `@expectedFailure` needed — every
oracle row passes on this code.
