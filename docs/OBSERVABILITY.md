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
  clears the active task, removes the pointer file, returns the manifest dict;
  `{}` when no task (in-process or pointer-resumable).
- Cross-call persistence (§2.10): the live task survives process restarts via
  the pointer file (below) — `task_note` / `task_artifact` / `task_end` lazily
  resume from it when no in-process task is live.

## Pointer file, lazy resume, supersede

- **Pointer file** `$BH_AGENT_WORKSPACE/bhkit-task.json`
  (`{"schema":1,"task_id","dir","name","started","ts"}`, UTF-8, LF,
  `json.dump(indent=2)`): written by `task_start`, removed by `task_end`
  (missing pointer on remove is OK). Same pattern as the §2.8 session pin.
- **Lazy resume:** `task_note` / `task_artifact` / `task_end` with no live
  in-process task read the pointer → load `<dir>/manifest.json` → proceed
  with `notes`/`artifacts` defaulting to `[]`. Missing/unreadable pointer,
  missing dir/manifest → behave exactly as "no active task" (`False` / `{}`
  / `{}`); resume never raises. A resumed task counts as active, so
  `task_artifact` with a missing file still raises `BhkitError`.
- **Supersede:** `task_start` first finalizes any previous task — in-process
  active OR pointer-resumable — with `status="superseded"`
  (`ended`/`duration_s`/`counts` computed, notes/artifacts kept, manifest
  left valid JSON), then creates the new task + overwrites the pointer.
  Supersede never raises (unreadable/corrupt pointer → just overwritten).
- A **stale pointer** means a previous interpreter started a task and exited
  without `task_end` (e.g. a crashed or fire-and-forget agent call). The next
  `task_start` marks that task `superseded`; the next `task_note` /
  `task_artifact` / `task_end` in a fresh process transparently continues it.
- **Incremental writes:** `task_note` / `task_artifact` write the updated
  `manifest.json` immediately, so `notes`/`artifacts` arrays exist on disk
  before `task_end` (crash-safe; the o1 disk asserts hold mid-task).
- **Single-writer assumption:** no locking — one agent owns the task at a
  time (unchanged in spirit from §2.6). Concurrent writers can interleave
  notes; the manifest stays valid JSON at all times.

## Cross-process usage example (the o4 flow)

```python
# Process A (e.g. first browser_exec call): start + note, then exit (no end).
import os, sys
sys.path.insert(0, os.environ["BH_KIT_ROOT"])
from bhkit import observe
st = observe.task_start("my-task")
observe.task_note("cross-A")
print("DIR=" + st["dir"])  # pointer bhkit-task.json now points here
```

```python
# Process B (a LATER call, fresh interpreter): resume via the pointer.
import os, sys
sys.path.insert(0, os.environ["BH_KIT_ROOT"])
from bhkit import observe
assert observe.task_note("cross-B") is True   # resumed, no task_start needed
m = observe.task_end(status="ok")
assert m["status"] == "ok"
assert m["notes"] == ["cross-A", "cross-B"]   # order stable
# $BH_AGENT_WORKSPACE/bhkit-task.json is now removed.
```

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
"$VP" scripts/inspect-trace.py <task-dir> [--json] [--metrics]   # manifest summary / benchmark metrics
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

### Benchmark metrics (`--metrics`, task-dir mode)

`"$VP" scripts/inspect-trace.py <task-dir> --metrics` prints a schema-v1
benchmark metrics structure for measurement rounds (browser-control skill §6):

- Derived from the manifest: `duration_s`, `bhkit_action_count`,
  `bhkit_failure_count` (counted from the bhkit trace at `task_end`).
- Agent-provided via `task_end(meta=…)`: `screenshot_count`, `model_call_count`,
  `recovery_count`, `unknown_count`, `success`, `verification`.
- `null` means NOT instrumented — never report it as 0. `coverage` flags say
  which sources were recorded: `bhkit_trace` (true in task-dir mode),
  `harness_actions` (false — raw `js`/`cdp`/`click_at_xy` are never traced),
  `model_telemetry` (true when `model_call_count` was supplied).

Compare runs on the same workload (median/p95/success-rate); never claim an
improvement without a valid baseline.

## Limitations

- Notes/artifacts persist incrementally, but `counts` still derive from the
  trace segment at `task_end` time.
- Counts are approximate under concurrency (shared trace file).
- Redaction is heuristic: it masks anything matching the secret shapes above and
  can mask non-secrets that look like them (e.g. a 40+ char mixed-case token).
- The inspector is read-only; it never opens Chrome or imports bhkit.
