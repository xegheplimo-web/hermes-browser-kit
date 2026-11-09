# KNOWN_ISSUES — quarantined gates, accepted debt, intentional skips

> Same contract as `E:\hermes-orchestrator\.orchestrator\KNOWN_ISSUES.md`: one line per item with an
> id and an exit criterion. A skip not listed here is an undocumented gate hole. Hermes owns this
> file; agents may propose entries, never edit it.

## Quarantined tests

| ID | Test / gate | Why quarantined | Exit criterion |
|---|---|---|---|
| K-002 | _(:9222 shared-profile contention)_ | K-001's exit criterion was met on an ISOLATED headless Chrome (20/20 under both flag sets, T-216 S6) — the ORIGINAL condition (:9222 shared with other agents) was never re-measured after 0.5.0. **2026-11-09 evidence:** 33 live `browser_harness` daemons were found holding CDP sockets to ONE :9222 (accumulated across repeated regression/e2e runs — daemons are per-name and never reaped); with that population the suite flaked (STEP 3 `verify_observe`, or STEP 6 `verify_site`/STEP 7 E2E, differently each run), and after `Stop-Process` on all daemons the SAME trees went 9/9 twice (worktree `45ec2da`, main `d1ea65a`). Chrome also exited unattended twice in the same window (S-001 only covers ":9222 not running" for the port test, not a mid-suite death). | 20 consecutive green runs against :9222 with 2+ concurrent bhkit agents; if it flakes, record the flag set that fixes it and propose a K-001-style closure |

## Accepted debt

| ID | Where | Why accepted | Exit criterion |
|---|---|---|---|
| D-001 | _(kit module)_ | _(reason)_ | _(trigger that forces repayment)_ |

## Intentional skips (guards absent on purpose)

| ID | Skip | Condition it guards | Behaviour when absent |
|---|---|---|---|
| S-001 | Chrome debug port test | :9222 not running | skip with printed reason, record `unavailable` — never fake a pass |

## Closed

| ID | Closed on | Resolution |
|---|---|---|
| K-001 | 2026-11-09 | Exit criterion met by T-216 S6: 20/20 consecutive runs on ISOLATED headless Chrome, both default and `--disable-background-timer-throttling --disable-renderer-backgrounding`. The flake source was shared-:9222 tab contention, not kit code. Superseded by K-002 for the :9222 condition itself. |
