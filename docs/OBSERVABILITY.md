# bhkit observability (T-209)

`kit/bhkit/observe.py` — task manifests, notes, artifacts, secret redaction.
`scripts/inspect-trace.py` — offline inspector (no harness, no Chrome, stdlib only).

## Quick start

```python
from bhkit import observe

st = observe.task_start("my-task", meta={"owner": "t209", "token": "AAbb11CC22dd33EE44ff"})
observe.task_note("step 1 done")
observe.task_artifact("/path/to/report.json", kind="json")
manifest = observe.task_end(status="ok")
```

- `task_start(name, dir=None, meta=None)` → `{"task_id", "dir", "manifest"}`. Always works
  (no harness, no env). Seeds `manifest.json` with `{schema:1, task_id, name, started, meta}`.
- `task_note(text)` → appends a **redacted** note; `False` when no task is active.
- `task_artifact(path, kind=None, note=None)` → `{"name","path","kind","size","sha256","note"}`;
  `{}` when no task; `BhkitError` only when a task IS active and `path` is missing.
- `task_end(status="ok", meta=None)` → finalizes the manifest
  (`ended, duration_s, status, counts, artifacts, notes`, plus redacted `meta_end`),
  clears the active task, returns the manifest dict; `{}` when no task.
- The active task is **in-process only** — a process restart loses an unfinished task.

## Where manifests live

```
$BH_AGENT_WORKSPACE/tasks/<yyyymmdd-hhmmss>-<slug>/manifest.json
```

`$BH_AGENT_WORKSPACE` is exported by `scripts/bhkit-run.sh` (D-008: always native
`E:/...` paths). With no env override, observe falls back to `<cwd>/.bh-workspace`.
Manifests are UTF-8, LF, `json.dump(indent=2)`.

## Redaction rules (canonical — see the observe.py module docstring)

| rule | pattern | example |
|---|---|---|
| (a) keyword value | `(?i)(api[-_]?key\|secret\|token\|passw(or)?d)\s*[:=]\s*(['"]?)([A-Za-z0-9_\-]{8,})\3` → mask group 4 | `api_key=AAbb11CC22dd33EE44ff` → `api_key=AAbb…44ff` |
| (b) standalone token | `[A-Za-z0-9_\-]{40,}` with upper+lower+digit (lookarounds) | `Aa1xxx…(43)` → `Aa1x…xxxx` |
| (c) provider key | `sk-[A-Za-z0-9]{20,}` | `sk-B9B9…` → `sk-B…B9B9` |

Mask format: len ≥ 12 → first 4 + `…` + last 4; len < 12 → `<redacted:N>`.
`redact_text` is idempotent. Applied to `task_start`/`task_end` meta (recursively
over string values) and `task_note` text ONLY — never to sha256/paths/names.
An artifact's free-text `note` is redacted too (note-like user text).

## Trace-count semantics

`counts` derives from `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl` (the bhkit action
trace, INTERFACES §2.4): lines whose `ts` ∈ [started, ended]. `ts` is parsed
liberally (epoch number or ISO-8601 string). Missing file / unparseable lines →
zeros; counting never raises. `failures` = lines with `ok == false` (or
`success == false`) or a non-empty `error`/`exception`.

⚠ The trace is **shared** across concurrent agents — `actions_total` is a
lower bound for your own actions, never an exact count.

## Offline inspector

```
"$VP" scripts/inspect-trace.py <task-dir> [--json]          # manifest summary
"$VP" scripts/inspect-trace.py <trace.jsonl> [--json] [--tail N] [--failures-only]
```

```
$ "$VP" scripts/inspect-trace.py .bh-workspace/tasks/20261012-235959-my-task
task     : my-task (20261012-235959-my-task)
status   : ok
duration : 3.21 s
counts   : actions_total=7 failures=0 by_action={"click": 4, "wait_until": 3}
artifacts: 1
  - report.json (json, 1234 bytes) sha256=9f2c…
notes    : 2
```

Trace mode prints a header (file, n lines, time span, action kinds) and one row
per line: `time action OK|FAIL dur url-ish`. `--tail N` keeps the last N rows
(default 50), `--failures-only` keeps FAIL rows, `--json` emits the whole
structure. Exit code is always 0; `--help` works.

## Limitations

- Active task state is in-process only; notes/artifacts are persisted at `task_end`.
- Counts are approximate under concurrency (shared trace file).
- Redaction is heuristic: it masks anything matching the secret shapes above and
  can mask non-secrets that look like them (e.g. a 40+ char mixed-case token).
- The inspector is read-only; it never opens Chrome or imports bhkit.
