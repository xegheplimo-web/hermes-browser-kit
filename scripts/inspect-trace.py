#!/usr/bin/env python3
"""Offline bhkit inspector — trace timelines and task manifests.

    python scripts/inspect-trace.py <trace.jsonl|task-dir> [--json] [--tail N] [--failures-only] [--metrics]

Stdlib only; NO harness, NO Chrome, NO bhkit import. Exit code is always 0.

task-dir mode: reads <dir>/manifest.json and prints a summary (task, status,
started/ended/duration, counts, artifacts with sha256, notes count) plus a
one-line artifact list. --json emits the whole structure.

task-dir --metrics: instead of the summary, emit a schema-v1 benchmark metrics
dict (derived fields from the manifest; agent-provided fields from task meta;
null = not instrumented, never 0).

trace mode: prints a header (file, n lines, time span, action kinds) and one
timeline row per trace line:  time action OK|FAIL dur url-ish
--failures-only keeps FAIL rows; --tail N keeps only the last N rows
(default 50); --json emits the whole structure.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime

DEFAULT_TAIL = 50


def _winpath(p):
    """Normalize a git-bash POSIX path (/e/foo) to Windows form (E:/foo) (D-008)."""
    if os.name == "nt" and len(p) > 3 and p[0] == "/" and p[2] == "/" and p[1].isalpha():
        return p[1].upper() + ":" + p[2:]
    return p


def _parse_ts(value):
    """Liberal ts parse: epoch number or ISO-8601 string -> epoch float, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            pass
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        try:
            dt = datetime.fromisoformat(iso)
        except ValueError:
            return None
        return dt.timestamp()
    return None


def _is_failure(rec):
    if rec.get("ok") is False or rec.get("success") is False:
        return True
    for k in ("error", "exception"):
        v = rec.get(k)
        if isinstance(v, str) and v.strip():
            return True
    return False


def _fmt_hms(ts):
    try:
        return time.strftime("%H:%M:%S", time.localtime(ts)) + ".%03d" % int(round((ts % 1) * 1000))
    except Exception:
        return "?"


def _fmt_iso(ts):
    try:
        return datetime.fromtimestamp(ts).isoformat(timespec="seconds")
    except Exception:
        return "?"


def _load_lines(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.readlines()
    except OSError as e:
        print("error: cannot read %s: %s" % (path, e), file=sys.stderr)
        return None


def _parsed_rows(lines):
    rows = []
    for line in lines:
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if isinstance(rec, dict) and _parse_ts(rec.get("ts")) is not None:
            rows.append(rec)
    return rows


def _row_struct(rec):
    ts = _parse_ts(rec.get("ts"))
    return {
        "ts": ts,
        "time": _fmt_hms(ts),
        "action": str(rec.get("action") or "?"),
        "ok": bool(rec.get("ok")) if rec.get("ok") is not None else None,
        "status": "FAIL" if _is_failure(rec) else "OK",
        "duration": rec.get("duration"),
        "url": rec.get("url"),
        "target": rec.get("target"),
        "error": rec.get("error"),
    }


def _row_human(rec):
    r = _row_struct(rec)
    dur = r["duration"]
    dur_s = ("%.2fs" % dur) if isinstance(dur, (int, float)) else "-"
    url = (r["url"] or "")[:60]
    return "%s %-20s %-4s %7s %s" % (r["time"], r["action"][:20], r["status"], dur_s, url)


def inspect_task_dir(path, as_json):
    mpath = os.path.join(path, "manifest.json")
    try:
        with open(mpath, "r", encoding="utf-8") as f:
            m = json.load(f)
    except OSError as e:
        print("error: cannot read %s: %s" % (mpath, e), file=sys.stderr)
        return 0
    except ValueError as e:
        print("error: %s is not valid JSON: %s" % (mpath, e), file=sys.stderr)
        return 0
    counts = m.get("counts") or {}
    arts = m.get("artifacts") or []
    notes = m.get("notes") or []
    struct = {
        "task": m.get("name"),
        "task_id": m.get("task_id"),
        "status": m.get("status"),
        "started": _fmt_iso(m["started"]) if isinstance(m.get("started"), (int, float)) else m.get("started"),
        "ended": _fmt_iso(m["ended"]) if isinstance(m.get("ended"), (int, float)) else m.get("ended"),
        "duration_s": m.get("duration_s"),
        "counts": counts,
        "artifacts": [
            {
                "name": a.get("name"),
                "path": a.get("path"),
                "kind": a.get("kind"),
                "size": a.get("size"),
                "sha256": a.get("sha256"),
                "note": a.get("note"),
            }
            for a in arts
        ],
        "notes_count": len(notes),
        "notes": notes,
    }
    if as_json:
        print(json.dumps(struct, indent=2, ensure_ascii=False))
        return 0
    print("task     : %s (%s)" % (m.get("name"), m.get("task_id")))
    print("status   : %s" % (m.get("status"),))
    print("started  : %s" % struct["started"])
    print("ended    : %s" % struct["ended"])
    print("duration : %s s" % (m.get("duration_s"),))
    print(
        "counts   : actions_total=%s failures=%s by_action=%s"
        % (
            counts.get("actions_total"),
            counts.get("failures"),
            json.dumps(counts.get("by_action") or {}, sort_keys=True),
        )
    )
    print("artifacts: %d" % len(arts))
    for a in arts:
        print(
            "  - %s (%s, %s bytes) sha256=%s"
            % (a.get("name"), a.get("kind"), a.get("size"), a.get("sha256"))
        )
    print("notes    : %d" % len(notes))
    return 0


def task_metrics(path):
    """Schema-v1 benchmark metrics for a task dir (browser-control SKILL.md §6).

    Derived from manifest.json: duration_s + bhkit counts (actions_total /
    failures, counted from the bhkit trace at task_end). Agent-provided fields
    (screenshot_count, model_call_count, recovery_count, unknown_count,
    success, verification) are read from manifest meta when the task recorded
    them (task_end(meta=...)), else null. null means NOT instrumented — never
    coerce to 0. coverage flags tell which sources were actually recorded.
    """
    mpath = os.path.join(path, "manifest.json")
    try:
        with open(mpath, "r", encoding="utf-8") as f:
            m = json.load(f)
    except OSError as e:
        print("error: cannot read %s: %s" % (mpath, e), file=sys.stderr)
        return 0
    except ValueError as e:
        print("error: %s is not valid JSON: %s" % (mpath, e), file=sys.stderr)
        return 0
    counts = m.get("counts") or {}
    meta = m.get("meta") or {}
    out = {
        "schema_version": 1,
        "task": m.get("name"),
        "task_id": m.get("task_id"),
        "status": m.get("status"),
        "duration_s": m.get("duration_s"),
        "bhkit_action_count": counts.get("actions_total"),
        "bhkit_failure_count": counts.get("failures"),
        "screenshot_count": meta.get("screenshot_count"),
        "model_call_count": meta.get("model_call_count"),
        "recovery_count": meta.get("recovery_count"),
        "unknown_count": meta.get("unknown_count"),
        "success": meta.get("success"),
        "verification": meta.get("verification"),
        "coverage": {
            "bhkit_trace": True,
            "harness_actions": False,
            "model_telemetry": "model_call_count" in meta,
        },
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def inspect_trace(path, as_json, tail, failures_only):
    lines = _load_lines(path)
    if lines is None:
        return 0
    rows = _parsed_rows(lines)
    kinds = {}
    for r in rows:
        k = str(r.get("action") or "?")
        kinds[k] = kinds.get(k, 0) + 1
    tss = [_parse_ts(r.get("ts")) for r in rows]
    span = (min(tss), max(tss)) if tss else None
    shown = [r for r in rows if not failures_only or _is_failure(r)]
    if tail and tail > 0:
        shown = shown[-tail:]
    struct = {
        "file": path,
        "n_lines": len(lines),
        "n_parsed": len(rows),
        "time_span": {"start": _fmt_iso(span[0]), "end": _fmt_iso(span[1])} if span else None,
        "action_kinds": kinds,
        "failures_only": bool(failures_only),
        "rows": [_row_struct(r) for r in shown],
    }
    if as_json:
        print(json.dumps(struct, indent=2, ensure_ascii=False))
        return 0
    print("file    : %s" % path)
    print("lines   : %d (%d parsed)" % (len(lines), len(rows)))
    if span:
        print("span    : %s -> %s" % (_fmt_iso(span[0]), _fmt_iso(span[1])))
    print("actions : %s" % json.dumps(kinds, sort_keys=True))
    for r in shown:
        print(_row_human(r))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Offline bhkit inspector: task manifests and action-trace timelines."
    )
    ap.add_argument("path", help="trace .jsonl file, or a task dir containing manifest.json")
    ap.add_argument("--json", action="store_true", help="emit the whole structure as JSON")
    ap.add_argument(
        "--tail",
        type=int,
        default=DEFAULT_TAIL,
        help="keep only the last N timeline rows (default %d)" % DEFAULT_TAIL,
    )
    ap.add_argument("--failures-only", action="store_true", help="keep only FAIL rows (trace mode)")
    ap.add_argument(
        "--metrics",
        action="store_true",
        help="task-dir mode: emit the schema-v1 benchmark metrics dict (null = not instrumented)",
    )
    args = ap.parse_args(argv)
    path = _winpath(args.path)
    try:
        if os.path.isdir(path):
            if args.metrics:
                return task_metrics(path)
            return inspect_task_dir(path, args.json)
        if args.metrics:
            print("error: --metrics needs a task dir, got %s" % path, file=sys.stderr)
            return 0
        return inspect_trace(path, args.json, args.tail, args.failures_only)
    except Exception as e:  # the inspector never fails the pipeline
        print("error: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
