"""M4-A benchmark runner (INTERFACES 5.2).

    python benchmark/runner.py --tasks benchmark/tasks.json --config baseline-0.5.0 \
        --runs 3 --driver bhkit --out benchmark/results/baseline-0.5.0

Per (task, run):
  1. POST {base}/__reset {"seed": 1}          deterministic fixture state
  2. driver.open -> actor steps (inject honoured) -> driver.close
  3. evaluate the oracle over OBSERVED context (never the actor's claim)
  4. append one row to <out>/rows.jsonl

silent_failure = actor completed without raising AND the oracle failed.
That is the metric gate G4-0 protects: a benchmark that cannot see a quiet
wrong action is worth nothing.
"""
import argparse
import json
import os
import sys
import time
import traceback
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from benchmark import oracles  # noqa: E402
from benchmark.drivers.base import DriverError  # noqa: E402


def load_tasks(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def make_driver(name, http_probe):
    if name == "stub":
        from benchmark.drivers.stub import StubDriver
        return StubDriver()
    from benchmark.drivers.bhkit_driver import BhkitDriver
    return BhkitDriver()


def reset(base, seed=1):
    req = urllib.request.Request(
        base + "/__reset", data=json.dumps({"seed": seed}).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def run_one(driver, task, config, run_idx):
    """Execute a task; return (row, ctx). Never raises."""
    base = config["base"]
    partner = config["partner"]
    started = time.time()
    error_class = None
    action_count = 0
    trace = []

    reset(base, seed=1)
    try:
        driver.open(config)
    except Exception as exc:  # noqa: BLE001
        row = _row(task, config, run_idx, False, False, _cls(exc), 0.0, 0, [])
        row["oracle_detail"] = "driver open failed: %s" % exc
        return row

    inject = task.get("inject")
    steps = task.get("actor") or []
    try:
        for i, step in enumerate(steps):
            if inject and inject.get("at_step") == i:
                driver.inject(inject)
            driver.step(step, {"base": base, "partner": partner})
            action_count += 1
            trace.append({"step": i, "op": step.get("op"), "ok": True})
    except DriverError as exc:
        error_class = exc.error_class
        trace.append({"step": action_count, "op": steps[action_count].get("op")
                      if action_count < len(steps) else None,
                      "ok": False, "error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        error_class = _cls(exc)
        trace.append({"step": action_count, "ok": False, "error": str(exc)})
    finally:
        try:
            driver.close()
        except Exception:  # noqa: BLE001
            pass

    ctx = {
        "state": _safe(driver.get_state),
        "url": _safe(driver.url, ""),
        "page_text": _safe(driver.page_text, ""),
        "files": _safe(driver.files, []),
        "elements": {},
    }
    elements = {}
    for step in steps:
        for key in ("target",):
            target = step.get(key)
            if isinstance(target, dict):
                elements[_target_key(target)] = _safe(
                    lambda t=target: driver.observe(t), {"visible": False})
    if isinstance(task.get("oracle"), dict) and task["oracle"].get("kind") == "element_visible":
        target = task["oracle"].get("target") or {}
        elements[_target_key(target)] = _safe(
            lambda t=target: driver.observe(t), {"visible": False})
    ctx["elements"] = elements

    try:
        verdict = oracles.evaluate(task["oracle"], ctx)
        passed = bool(verdict.get("passed"))
        detail = verdict.get("detail", "")
    except Exception as exc:  # noqa: BLE001
        passed = False
        detail = "oracle error: %s" % exc
        error_class = error_class or "oracle_error"

    silent = bool(error_class is None and not passed)
    row = _row(task, config, run_idx, passed, silent, error_class,
               time.time() - started, action_count, trace)
    row["oracle_detail"] = detail
    return row


def _row(task, config, run_idx, success, silent, error_class, duration, actions, trace):
    return {
        "task_id": task["id"],
        "group": task["group"],
        "config": config["name"],
        "run": run_idx,
        "success": bool(success),
        "silent_failure": bool(silent),
        "error_class": error_class,
        "duration_s": round(duration, 4),
        "action_count": actions,
        "retries": 0,
        "trace": trace,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return default


def _cls(exc):
    return getattr(exc, "error_class", type(exc).__name__)


def _target_key(target):
    try:
        return json.dumps(target or {}, sort_keys=True)
    except TypeError:
        return str(target)


def main(argv=None):
    ap = argparse.ArgumentParser(description="M4-A benchmark runner")
    ap.add_argument("--tasks", default=os.path.join(HERE, "tasks.json"))
    ap.add_argument("--config", default="baseline")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--driver", choices=("stub", "bhkit"), default="stub")
    ap.add_argument("--out", default=os.path.join(HERE, "results", "run"))
    ap.add_argument("--only", default=None, help="group name or task id")
    ap.add_argument("--base", default="http://127.0.0.1:8811")
    ap.add_argument("--partner", default="http://127.0.0.1:8812")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-failures", action="store_true",
                    help="exit 0 even when tasks fail (benchmark mode)")
    args = ap.parse_args(argv)

    doc = load_tasks(args.tasks)
    tasks = doc["tasks"]
    if args.only:
        tasks = [t for t in tasks if t["id"] == args.only or t["group"] == args.only]
        if not tasks:
            print("no task matches --only %r" % args.only)
            return 2

    total = len(tasks) * args.runs
    if args.dry_run:
        print("DRY-RUN: %d task(s) x %d run(s) = %d executions (driver=%s, base=%s)"
              % (len(tasks), args.runs, total, args.driver, args.base))
        for t in tasks:
            print("  %-6s %-14s %s" % (t["id"], t["group"], t["title"]))
        return 0

    os.makedirs(args.out, exist_ok=True)
    rows_path = os.path.join(args.out, "rows.jsonl")
    meta = {
        "config": args.config,
        "driver": args.driver,
        "runs": args.runs,
        "tasks": len(tasks),
        "base": args.base,
        "partner": args.partner,
        "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "bhkit_version": _bhkit_version(args.driver),
    }
    with open(os.path.join(args.out, "meta.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")

    driver = make_driver(args.driver, None)
    config = {"name": args.config, "base": args.base, "partner": args.partner,
              "out_dir": os.path.join(args.out, "_downloads"),
              "faults": {"silent_click": True} if args.driver == "stub" and args.config.endswith("faulty") else {}}
    os.makedirs(config["out_dir"], exist_ok=True)

    failures = 0
    with open(rows_path, "w", encoding="utf-8", newline="\n") as rows:
        for run_idx in range(args.runs):
            for task in tasks:
                row = run_one(driver, task, config, run_idx)
                if not row["success"]:
                    failures += 1
                rows.write(json.dumps(row, ensure_ascii=False) + "\n")
                rows.flush()
                flag = "ok  " if row["success"] else ("SILENT" if row["silent_failure"] else "FAIL")
                print("run%d %-6s %-14s %6.2fs %s %s"
                      % (run_idx, row["task_id"], row["group"], row["duration_s"],
                         flag, row.get("error_class") or ""))

    ok = total - failures
    print("\n%d/%d passed (%.1f%%), silent failures: %d, rows: %s"
          % (ok, total, 100.0 * ok / max(total, 1),
             sum(1 for _ in _iter(rows_path, "silent_failure")), rows_path))
    if failures and not args.allow_failures:
        return 1
    return 0


def _iter(path, key):
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get(key):
                yield row


def _bhkit_version(driver_name):
    if driver_name != "bhkit":
        return None
    try:
        import bhkit
        return getattr(bhkit, "__version__", None)
    except Exception:  # noqa: BLE001
        return None


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
