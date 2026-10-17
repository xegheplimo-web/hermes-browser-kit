"""Oracle evaluation for the T-220 benchmark harness.

evaluate(oracle, ctx) -> {"passed": bool, "detail": str}

ctx = {"state": dict, "url": str, "page_text": str, "files": [str],
       "elements": {target_key: {"visible": bool, ...}}}

Oracles NEVER read the actor's claim: only ctx (ground truth observed from
the page / driver) is consulted.
"""
import os
import re

ORACLE_KINDS = ("state_records_contains", "state_records_count",
                "state_field_equals", "url_matches", "file_downloaded",
                "upload_recorded", "page_text_contains", "element_visible")


def _records(ctx):
    state = ctx.get("state") or {}
    recs = state.get("records")
    return recs if isinstance(recs, list) else []


def _uploads(ctx):
    state = ctx.get("state") or {}
    ups = state.get("uploads")
    return ups if isinstance(ups, list) else []


def _name_matches(entry, name):
    """Match an upload/download entry (dict with 'name' or plain str) by basename."""
    if isinstance(entry, dict):
        entry = entry.get("name", "")
    if not isinstance(entry, str):
        return False
    return os.path.basename(entry) == name or entry.endswith(name)


def evaluate(oracle, ctx):
    if not isinstance(oracle, dict):
        raise ValueError(f"oracle must be an object, got {type(oracle).__name__}")
    kind = oracle.get("kind")
    if kind not in ORACLE_KINDS:
        raise ValueError(f"unknown oracle kind: {kind!r}")
    ctx = ctx or {}

    if kind == "state_records_contains":
        rec = oracle.get("record") or {}
        for r in _records(ctx):
            if isinstance(r, dict) and all(r.get(k) == v for k, v in rec.items()):
                return {"passed": True,
                        "detail": f"record {rec} found in {len(_records(ctx))} record(s)"}
        return {"passed": False,
                "detail": f"record {rec} not found in {len(_records(ctx))} record(s)"}

    if kind == "state_records_count":
        n = len(_records(ctx))
        expected = oracle.get("count")
        ok = n == expected
        return {"passed": ok, "detail": f"records count {n} {'==' if ok else '!='} {expected}"}

    if kind == "state_field_equals":
        field = oracle.get("field")
        expected = oracle.get("value")
        state = ctx.get("state") or {}
        actual = state.get(field) if isinstance(state, dict) else None
        ok = actual == expected and type(actual) is type(expected)
        return {"passed": ok, "detail": f"state[{field!r}]={actual!r} {'==' if ok else '!='} {expected!r}"}

    if kind == "url_matches":
        url = ctx.get("url") or ""
        pattern = oracle.get("pattern") or ""
        try:
            ok = re.search(pattern, url) is not None
        except re.error as e:
            return {"passed": False, "detail": f"bad url pattern {pattern!r}: {e}"}
        return {"passed": ok, "detail": f"url {url!r} {'matches' if ok else 'does not match'} {pattern!r}"}

    if kind == "file_downloaded":
        name = oracle.get("name") or ""
        files = ctx.get("files") or []
        hit = next((f for f in files if _name_matches(f, name)), None)
        ok = hit is not None
        return {"passed": ok,
                "detail": f"downloaded file {name!r} {'found' if ok else 'not found'} in {list(files)}"}

    if kind == "upload_recorded":
        name = oracle.get("name") or ""
        ups = _uploads(ctx)
        hit = next((u for u in ups if _name_matches(u, name)), None)
        ok = hit is not None
        return {"passed": ok,
                "detail": f"upload {name!r} {'recorded' if ok else 'not recorded'} in {ups}"}

    if kind == "page_text_contains":
        text = ctx.get("page_text") or ""
        needle = oracle.get("text") or ""
        ok = needle in text
        return {"passed": ok,
                "detail": f"page text {'contains' if ok else 'does not contain'} {needle!r}"}

    if kind == "element_visible":
        target = oracle.get("target") or {}
        import json
        key = json.dumps(target, sort_keys=True)
        elements = ctx.get("elements") or {}
        info = elements.get(key)
        ok = bool(info and info.get("visible"))
        return {"passed": ok,
                "detail": f"element {key} {'visible' if ok else 'not visible'}: {info}"}

    raise ValueError(f"unknown oracle kind: {kind!r}")
