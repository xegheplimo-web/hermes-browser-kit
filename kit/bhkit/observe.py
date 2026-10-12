r"""bhkit observe — task observability: manifests, notes, artifacts, redaction.

M2 observability API (INTERFACES §2.6, FROZEN). Import-safe outside a harness:
stdlib only at import time; this module never touches ``bhkit.runtime`` (the
inspector runs fully offline). The active task is in-process only.

Workspace: ``$BH_AGENT_WORKSPACE`` (normalized to a native path, D-008). When
unset, an ``os.getcwd()``-based fallback ``<cwd>/.bh-workspace`` is used (noted
here per §2.6; ``bhkit.runtime._workspace()`` resolves the same location).

Task log layout::

    <workspace>/tasks/<yyyymmdd-hhmmss>-<slug>/manifest.json

Manifest (UTF-8, LF, ``json.dump(indent=2)``) on start::

    {schema: 1, task_id, name, started, meta}            # meta redacted

on end adds::

    {ended, duration_s, status, counts, artifacts, notes, meta_end}

Redaction rules (CANONICAL — ``redact_text`` implements exactly these):

(a) value after api-key/secret/token/password-style words:
    ``(?i)(api[-_]?key|secret|token|passw(or)?d)\s*[:=]\s*(['"]?)([A-Za-z0-9_\-]{8,})\3``
    → mask group 4;
(b) standalone ``[A-Za-z0-9_\-]{40,}`` tokens containing upper+lower+digit
    (lookarounds keep them standalone);
(c) ``sk-[A-Za-z0-9]{20,}`` provider keys.

Mask format: len >= 12 → first 4 + "…" + last 4; len < 12 → ``<redacted:N>``.
``redact_text`` is idempotent. Applied to ``task_start``/``task_end`` meta
(recursively over string values) and ``task_note`` text ONLY — never to
sha256/paths/names. (An artifact's free-text ``note`` is redacted too: it is
note-like user text, not a path/name/hash.)

``counts`` derives from ``$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`` (the bhkit
action trace, INTERFACES §2.4): lines whose ``ts`` falls within
[started, ended]. ts parsing is liberal (ISO string or epoch number). Missing
file / unparseable lines → zeros; counting NEVER raises. ``failures`` = lines
with ``ok == false`` (or ``success == false``) or a non-empty
``error``/``exception``.
"""
import hashlib
import json
import os
import re
import time
from datetime import datetime

from .core import BhkitError

__all__ = ["task_start", "task_note", "task_artifact", "task_end", "redact_text"]

# --------------------------------------------------------------------------
# redaction
# --------------------------------------------------------------------------

_RE_KW = re.compile(
    r"""(?i)(api[-_]?key|secret|token|passw(or)?d)\s*[:=]\s*(['"]?)([A-Za-z0-9_\-]{8,})\3"""
)
_RE_STANDALONE = re.compile(r"(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{40,}(?![A-Za-z0-9_\-])")
_RE_SK = re.compile(r"sk-[A-Za-z0-9]{20,}")


def _mask(secret):
    """first 4 + … + last 4 for len >= 12, else <redacted:N>."""
    if len(secret) >= 12:
        return secret[:4] + "…" + secret[-4:]
    return "<redacted:%d>" % len(secret)


def _has_upper_lower_digit(s):
    return (
        any(c.isupper() for c in s)
        and any(c.islower() for c in s)
        and any(c.isdigit() for c in s)
    )


def redact_text(text):
    """Mask secret-looking substrings per the canonical rules (module docstring).

    Idempotent: masked output (``ABcd…wxyz`` / ``<redacted:N>``) never re-matches
    any rule, so ``redact_text(redact_text(x)) == redact_text(x)``.
    """
    if not isinstance(text, str):
        return text

    def _kw_sub(m):
        # keep the prefix (keyword + separator + open quote) and any trailing
        # match text (e.g. the closing quote \3) around the masked group 4
        return (
            m.string[m.start(0):m.start(4)]
            + _mask(m.group(4))
            + m.string[m.end(4):m.end(0)]
        )

    out = _RE_KW.sub(_kw_sub, text)
    out = _RE_SK.sub(lambda m: _mask(m.group(0)), out)
    out = _RE_STANDALONE.sub(
        lambda m: _mask(m.group(0)) if _has_upper_lower_digit(m.group(0)) else m.group(0),
        out,
    )
    return out


def _redact_value(value):
    """Recursively redact string values inside dicts/lists (keys untouched)."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: _redact_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value(v) for v in value]
    return value


# --------------------------------------------------------------------------
# workspace / paths
# --------------------------------------------------------------------------

def _winpath(p):
    """Normalize a git-bash POSIX path (/e/foo) to Windows form (E:/foo) (D-008)."""
    if os.name == "nt" and len(p) > 3 and p[0] == "/" and p[2] == "/" and p[1].isalpha():
        return p[1].upper() + ":" + p[2:]
    return p


def _workspace():
    raw = os.environ.get("BH_AGENT_WORKSPACE")
    if raw:
        return _winpath(raw)
    # No env override: cwd-based fallback (see module docstring).
    return os.path.join(os.getcwd(), ".bh-workspace")


def _write_manifest(dir_path, manifest):
    path = os.path.join(dir_path, "manifest.json")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")


# --------------------------------------------------------------------------
# active task (in-process only)
# --------------------------------------------------------------------------

_ACTIVE = None  # dict(task_id, dir, manifest, notes, artifacts) while a task is live


def task_start(name, dir=None, meta=None):
    """Create/activate the task log and seed its manifest.

    Task dir: ``<workspace>/tasks/<yyyymmdd-hhmmss>-<slug>/`` (``dir=`` overrides).
    Returns ``{"task_id", "dir", "manifest"}``. Always works — no harness, no
    env required. Any previously active task is replaced (its on-disk manifest
    is left as-is).
    """
    global _ACTIVE
    started = time.time()
    if dir is None:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(started))
        slug = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")[:40] or "task"
        dir = os.path.join(_workspace(), "tasks", "%s-%s" % (stamp, slug))
    dir = os.path.abspath(_winpath(dir))
    os.makedirs(dir, exist_ok=True)
    manifest = {
        "schema": 1,
        "task_id": os.path.basename(os.path.normpath(dir)),
        "name": str(name),
        "started": started,
        "meta": _redact_value(meta) if meta is not None else {},
    }
    _ACTIVE = {
        "task_id": manifest["task_id"],
        "dir": dir,
        "manifest": manifest,
        "notes": [],
        "artifacts": [],
    }
    _write_manifest(dir, manifest)
    return {"task_id": manifest["task_id"], "dir": dir, "manifest": manifest}


def task_note(text):
    """Append a redacted note to the active task. False when no task is active."""
    if _ACTIVE is None:
        return False
    _ACTIVE["notes"].append(redact_text(str(text)))
    return True


def task_artifact(path, kind=None, note=None):
    """Register an existing file: {"name","path","kind","size","sha256","note"}.

    ``{}`` when no task is active. Raises ``BhkitError`` only when a task IS
    active and ``path`` does not exist. ``kind`` defaults to the file
    extension (``"file"`` when none); the free-text ``note`` is redacted.
    """
    if _ACTIVE is None:
        return {}
    if not os.path.isfile(path):
        raise BhkitError("task_artifact: file not found: %s" % (path,))
    path = os.path.abspath(_winpath(path))
    if kind is None:
        kind = os.path.splitext(path)[1].lstrip(".").lower() or "file"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    art = {
        "name": os.path.basename(path),
        "path": path,
        "kind": kind,
        "size": os.path.getsize(path),
        "sha256": h.hexdigest(),
        "note": redact_text(note) if note is not None else None,
    }
    _ACTIVE["artifacts"].append(art)
    return art


def task_end(status="ok", meta=None):
    """Finalize the manifest and clear the active task.

    Adds ``{ended, duration_s, status, counts, artifacts, notes}`` (plus
    redacted ``meta_end`` when ``meta`` is given) and returns the manifest
    dict. ``{}`` when no task is active.
    """
    global _ACTIVE
    if _ACTIVE is None:
        return {}
    ended = time.time()
    m = _ACTIVE["manifest"]
    m["ended"] = ended
    m["duration_s"] = round(ended - m["started"], 4)
    m["status"] = str(status)
    m["counts"] = _count_actions(m["started"], ended)
    m["artifacts"] = _ACTIVE["artifacts"]
    m["notes"] = _ACTIVE["notes"]
    if meta is not None:
        m["meta_end"] = _redact_value(meta)
    _write_manifest(_ACTIVE["dir"], m)
    _ACTIVE = None
    return m


# --------------------------------------------------------------------------
# trace counting (never raises)
# --------------------------------------------------------------------------

def _parse_ts(value):
    """Liberal ts parse: epoch number or ISO-8601 string → epoch float, else None."""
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
        return dt.timestamp()  # naive → local time, matching time.time()
    return None


def _is_failure(rec):
    if rec.get("ok") is False or rec.get("success") is False:
        return True
    for k in ("error", "exception"):
        v = rec.get(k)
        if isinstance(v, str) and v.strip():
            return True
    return False


def _count_actions(started, ended):
    """Count trace lines with ts ∈ [started, ended]. Zeros on any problem."""
    zero = {"actions_total": 0, "by_action": {}, "failures": 0}
    path = os.path.join(_workspace(), "bhkit-actions.jsonl")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return zero
    total = 0
    by_action = {}
    failures = 0
    for line in lines:
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        ts = _parse_ts(rec.get("ts"))
        if ts is None or ts < started or ts > ended:
            continue
        total += 1
        action = str(rec.get("action") or "")
        by_action[action] = by_action.get(action, 0) + 1
        if _is_failure(rec):
            failures += 1
    return {"actions_total": total, "by_action": by_action, "failures": failures}


# --------------------------------------------------------------------------
# selftest hook (INTERFACES §2.6 convention; names globally unique, prefix o_)
# --------------------------------------------------------------------------

def selftest_cases():
    return {
        "o1_lifecycle_manifest": o1_lifecycle_manifest,
        "o2_redact_rules": o2_redact_rules,
        "o3_noop": o3_noop,
    }


def o1_lifecycle_manifest():
    """Compact v1: start → real actions on a data: page → note → artifact → end."""
    import urllib.parse

    from . import runtime
    from .core import click, wait_until

    task_end()  # never inherit a stale active task
    st = task_start(
        "o1-lifecycle",
        meta={"case": "o1", "auth": "token=AAbb11CC22dd33EE44ff"},
    )
    tdir = st["dir"]
    try:
        html = (
            '<!doctype html><html><body style="margin:40px">'
            "<button id='o1-btn' onclick='window._o1=(window._o1||0)+1'>go</button>"
            "</body></html>"
        )
        runtime_h = runtime.h()
        runtime_h.goto_url("data:text/html;charset=utf-8," + urllib.parse.quote(html))
        wait_until("document.readyState==='complete'", timeout=8, interval=0.15)
        wait_until("document.getElementById('o1-btn') !== null", timeout=5)
        # D-007: activate the daemon tab once after navigation, before clicks.
        runtime_h.activate_tab(runtime_h.current_tab())
        r1 = click("#o1-btn", verify="window._o1>=1")
        assert r1.get("ok"), r1
        r2 = click("#o1-btn", verify="window._o1>=2")
        assert r2.get("ok"), r2
        assert task_note("token=AAbb11CC22dd33EE44ff") is True
        art_path = os.path.join(tdir, "o1-notes.txt")
        with open(art_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("o1 artifact\n")
        art = task_artifact(art_path, note="plain note")
        assert art.get("sha256"), art
        m = task_end(status="ok", meta={"done": True})
        assert m.get("status") == "ok", m
        mpath = os.path.join(tdir, "manifest.json")
        with open(mpath, "r", encoding="utf-8") as f:
            disk = json.load(f)
        assert disk["schema"] == 1, disk
        assert disk["started"] and disk["ended"], disk
        assert disk["duration_s"] >= 0, disk
        assert disk["counts"]["actions_total"] >= 2, disk["counts"]
        h = hashlib.sha256()
        with open(art_path, "rb") as f:
            h.update(f.read())
        assert disk["artifacts"][0]["sha256"] == h.hexdigest(), disk["artifacts"]
        with open(mpath, "r", encoding="utf-8") as f:
            raw = f.read()
        assert "AAbb11CC22dd33EE44ff" not in raw, "raw token leaked into manifest"
        assert "AAbb…44ff" in raw, "masked token missing from manifest"
    finally:
        task_end()  # never leave an active task behind


def o2_redact_rules():
    """Unit checks for redaction rules (a)(b)(c) + clean string + idempotence."""
    rt = redact_text
    # (a) keyword-style values
    assert rt("api_key=AAbb11CC22dd33EE44ff") == "api_key=AAbb…44ff"
    assert rt('token: "AAbb11CC22dd33EE44ff"') == 'token: "AAbb…44ff"'
    assert rt("password=abcdefgh") == "password=<redacted:8>"
    assert rt("SECRET=AAbb11CC22dd33EE44ff") == "SECRET=AAbb…44ff"
    # (b) standalone 40+ token with upper+lower+digit
    tok = "Aa1" + "x" * 40
    assert rt("key %s end" % tok) == "key Aa1x…xxxx end"
    # a 40+ all-lowercase run looks like a hash → NOT masked
    hexish = "a" * 44
    assert rt("hash " + hexish) == "hash " + hexish
    # (c) provider keys
    sk = "sk-" + "B9" * 12
    assert rt("k %s z" % sk) == "k sk-B…B9B9 z"
    # clean string unchanged
    clean = "plain text 123, no secrets!"
    assert rt(clean) == clean
    # idempotence
    once = rt("token=AAbb11CC22dd33EE44ff key %s sk-%s" % (tok, "Zz9" * 10))
    assert rt(once) == once, once


def o3_noop():
    """No active task → note False, artifact {}, end {}; task_start always works."""
    task_end()  # clear any stale active task
    assert task_note("hello") is False
    assert task_artifact("/nonexistent/xyz-209") == {}
    assert task_end() == {}
    st = task_start("o3-probe")
    assert st["task_id"] and st["dir"] and st["manifest"]["schema"] == 1, st
    m = task_end()
    assert m["status"] == "ok" and m["counts"]["actions_total"] >= 0, m
