"""Validate benchmark/tasks.json against the INTERFACES 5.2 contract.

Usage: python benchmark/schema_check.py [path-to-tasks.json]
Exit 0 when valid; exit 1 with a diff-style report when invalid.
"""
import json
import os
import re
import sys

GROUPS = {
    "df": "dom_form",
    "dy": "dynamic",
    "fs": "frame_shadow",
    "bo": "browser_ops",
    "vi": "visual",
    "cn": "concurrency",
}
GROUP_NAMES = set(GROUPS.values())
ID_RE = re.compile(r"^(df|dy|fs|bo|vi|cn)-(\d{2})$")

ACTOR_OPS = {"goto", "click", "type", "select", "upload", "download",
             "visual_click", "wait", "wait_visible"}
ORACLE_KINDS = {"state_records_contains", "state_records_count",
                "state_field_equals", "url_matches", "file_downloaded",
                "upload_recorded", "page_text_contains", "element_visible"}
INJECT_OPS = {"tab_steal"}

OP_REQUIRED_KEYS = {
    "goto": {"url"},
    "click": {"target"},
    "type": {"target", "text"},
    "select": {"target", "value"},
    "upload": {"target", "path"},
    "download": {"target", "save"},
    "visual_click": {"instruction"},
    "wait": {"ms"},
    "wait_visible": {"target", "timeout_ms"},
}
OP_TARGET_REQUIRED = {"click", "type", "select", "upload", "download", "wait_visible"}
ORACLE_REQUIRED_KEYS = {
    "state_records_contains": {"record"},
    "state_records_count": {"count"},
    "state_field_equals": {"field", "value"},
    "url_matches": {"pattern"},
    "file_downloaded": {"name"},
    "upload_recorded": {"name"},
    "page_text_contains": {"text"},
    "element_visible": {"target"},
}


def _is_nonempty_str(v):
    return isinstance(v, str) and bool(v.strip())


def _check_target(target, where, problems):
    if not isinstance(target, dict):
        problems.append(f"{where}: target must be an object, got {type(target).__name__}")
        return
    keys = set(target.keys())
    has_css = "css" in keys
    has_text = "text" in keys
    if has_css == has_text:
        problems.append(
            f"{where}: target must have exactly one of css|text, got {sorted(keys)}")
        return
    value = target.get("css") if has_css else target.get("text")
    if not _is_nonempty_str(value):
        problems.append(f"{where}: target {'css' if has_css else 'text'} must be a non-empty string")


def _check_oracle(oracle, where, problems):
    if not isinstance(oracle, dict):
        problems.append(f"{where}: oracle must be an object")
        return
    kind = oracle.get("kind")
    if kind not in ORACLE_KINDS:
        problems.append(f"{where}: unknown oracle kind {kind!r} (expected one of {sorted(ORACLE_KINDS)})")
        return
    for key in ORACLE_REQUIRED_KEYS[kind]:
        if key not in oracle:
            problems.append(f"{where}: oracle {kind!r} missing required key {key!r}")
    if kind == "state_records_contains":
        rec = oracle.get("record")
        if not isinstance(rec, dict) or not rec:
            problems.append(f"{where}: state_records_contains record must be a non-empty object")
    if kind == "state_records_count":
        if not isinstance(oracle.get("count"), int) or isinstance(oracle.get("count"), bool):
            problems.append(f"{where}: state_records_count count must be an integer")
    if kind == "element_visible":
        _check_target(oracle.get("target"), f"{where}: element_visible target", problems)


def _check_actor(actor, where, problems):
    if not isinstance(actor, list) or not actor:
        problems.append(f"{where}: actor must be a non-empty list of steps")
        return
    for i, step in enumerate(actor):
        sw = f"{where}: actor[{i}]"
        if not isinstance(step, dict):
            problems.append(f"{sw}: step must be an object")
            continue
        op = step.get("op")
        if op not in ACTOR_OPS:
            problems.append(f"{sw}: unknown op {op!r} (expected one of {sorted(ACTOR_OPS)})")
            continue
        for key in OP_REQUIRED_KEYS[op]:
            if key not in step:
                problems.append(f"{sw}: op {op!r} missing required key {key!r}")
        if op in OP_TARGET_REQUIRED and "target" in step:
            _check_target(step.get("target"), f"{sw}: target", problems)
        if op == "wait" and "ms" in step and (not isinstance(step["ms"], int) or step["ms"] < 0):
            problems.append(f"{sw}: wait ms must be a non-negative integer")
        if op == "wait_visible" and "timeout_ms" in step and (
                not isinstance(step["timeout_ms"], int) or step["timeout_ms"] < 0):
            problems.append(f"{sw}: wait_visible timeout_ms must be a non-negative integer")


def validate(doc):
    """Return a list of problems (empty list means valid)."""
    problems = []
    if not isinstance(doc, dict):
        return ["root: tasks document must be an object"]
    if doc.get("schema") != 1:
        problems.append(f"root: schema must be 1, got {doc.get('schema')!r}")
    tasks = doc.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        return ["root: tasks must be a non-empty list"]

    ids = [t.get("id") for t in tasks if isinstance(t, dict)]
    seen = set()
    for tid in ids:
        if tid in seen:
            problems.append(f"tasks: duplicate id {tid!r}")
        seen.add(tid)

    per_group = {}
    for idx, task in enumerate(tasks):
        where = f"tasks[{idx}]"
        if not isinstance(task, dict):
            problems.append(f"{where}: task must be an object")
            continue
        tid = task.get("id")
        for key in ("id", "group", "title", "actor", "oracle"):
            if key not in task:
                problems.append(f"{where} ({tid!r}): missing required key {key!r}")
        m = ID_RE.match(tid) if isinstance(tid, str) else None
        if not m:
            problems.append(f"{where}: id {tid!r} must match ^(df|dy|fs|bo|vi|cn)-\\d{{2}}$")
        else:
            prefix, num = m.group(1), m.group(2)
            if not (1 <= int(num) <= 4):
                problems.append(f"{where}: id {tid!r} number must be 01..04")
            expected_group = GROUPS[prefix]
            if task.get("group") != expected_group:
                problems.append(
                    f"{where}: id prefix {prefix!r} implies group {expected_group!r}, "
                    f"got {task.get('group')!r}")
        if task.get("group") not in GROUP_NAMES:
            problems.append(f"{where} ({tid!r}): unknown group {task.get('group')!r}")
        else:
            per_group.setdefault(task.get("group"), []).append(tid)
        _check_actor(task.get("actor"), where, problems)
        _check_oracle(task.get("oracle"), where, problems)
        inject = task.get("inject")
        if inject is not None:
            iw = f"{where} ({tid!r}): inject"
            if not isinstance(inject, dict):
                problems.append(f"{iw}: inject must be an object")
            else:
                if inject.get("op") not in INJECT_OPS:
                    problems.append(f"{iw}: unknown inject op {inject.get('op')!r}")
                at = inject.get("at_step")
                actor = task.get("actor")
                n = len(actor) if isinstance(actor, list) else 0
                if not isinstance(at, int) or isinstance(at, bool) or not (0 <= at < max(n, 1)):
                    problems.append(f"{iw}: at_step {at!r} must be an integer in [0, {max(n - 1, 0)}]")

    for group in sorted(GROUP_NAMES):
        tids = per_group.get(group, [])
        if len(tids) != 4:
            problems.append(f"group {group!r}: expected 4 tasks, got {len(tids)} ({sorted(tids)})")
    if len(tasks) != 24:
        problems.append(f"tasks: expected 24 tasks, got {len(tasks)}")
    return problems


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    path = argv[0] if argv else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "tasks.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except FileNotFoundError:
        print(f"FAIL: tasks file not found: {path}")
        return 1
    except json.JSONDecodeError as e:
        print(f"FAIL: tasks file is not valid JSON: {e}")
        return 1
    problems = validate(doc)
    if not problems:
        print(f"OK: {path} (schema 1, 24 tasks, 4 per group)")
        return 0
    print(f"FAIL: {path} ({len(problems)} problem(s))")
    for p in problems:
        print(f"  - {p}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
