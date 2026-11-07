# KNOWN_ISSUES — quarantined gates, accepted debt, intentional skips

> Same contract as `E:\hermes-orchestrator\.orchestrator\KNOWN_ISSUES.md`: one line per item with an
> id and an exit criterion. A skip not listed here is an undocumented gate hole. Hermes owns this
> file; agents may propose entries, never edit it.

## Quarantined tests

| ID | Test / gate | Why quarantined | Exit criterion |
|---|---|---|---|
| K-001 | _(snippet / test)_ | flaky against shared Chrome :9222 (tab contention, not code) | run serialised or isolated profile + 20 green runs |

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
| — | — | — |
