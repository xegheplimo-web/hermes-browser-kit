"""T-209 observe verification — runs inside the browser-harness runner.

    bash scripts/bhkit-run.sh tests/verify_observe.py bhkit-t209

Cases v1..v5 (task spec): manifest lifecycle on a real data: page, redaction
unit rules, no-op behaviour, offline inspector subprocess, missing-artifact
error path. Prints "OK <id>" / "FAIL <id> <detail>"; exits 0 only when all
pass; final line "VERIFY_OBSERVE OK (n=<N>)".
"""
import os, sys; sys.path.insert(0, os.environ.get("BH_KIT_ROOT", os.path.abspath("kit"))); import bhkit

import hashlib
import json
import subprocess
import time
import urllib.parse

from bhkit import observe, runtime
from bhkit.core import BhkitError

# NOTE: keep non-ASCII as \u escapes in code below — the browser-harness
# runner exec()s this file from a stdin read decoded with the LOCALE codec,
# so raw UTF-8 literals mojibake on cp1252 runners (T-249). Comments and
# docstrings are inert either way.
_TOKEN = "AAbb11CC22dd33EE44ff"
_MASKED = "AAbb\u2026" + "44ff"
_V1_DIR = []
_RESULTS = []
_V1_RETRIED = [False]


def _report(ok, cid, detail=""):
    if ok:
        print("OK %s" % cid)
    else:
        print("FAIL %s %s" % (cid, detail))
    _RESULTS.append(bool(ok))
    return ok


def v1_manifest_lifecycle():
    cid = "v1-manifest-lifecycle"
    try:
        observe.task_end()  # clean slate
        st = observe.task_start(
            "t209-verify-v1", meta={"case": "v1", "auth": "token=" + _TOKEN}
        )
        _V1_DIR.append(st["dir"])
        tdir = st["dir"]
        html = (
            '<!doctype html><html><body style="margin:40px">'
            "<button id='v1-btn' onclick='window._v1=(window._v1||0)+1'>go</button>"
            "</body></html>"
        )
        runtime_h = runtime.h()
        runtime_h.goto_url("data:text/html;charset=utf-8," + urllib.parse.quote(html))
        bhkit.wait_until("document.readyState==='complete'", timeout=8, interval=0.15)
        # JS-injected button (per spec): create it via page JS, then click it.
        runtime_h.js(
            "(()=>{var b=document.createElement('button');b.id='v1-js-btn';"
            "b.textContent='JS';b.onclick=function(){window._v1js=(window._v1js||0)+1};"
            "document.body.appendChild(b);return true})()"
        )
        bhkit.wait_until("document.getElementById('v1-js-btn') !== null", timeout=5)
        # D-007: activate the daemon tab once after navigation, before coordinate clicks.
        runtime_h.activate_tab(runtime_h.current_tab())
        r1 = bhkit.click("#v1-js-btn", verify="window._v1js>=1")
        if not r1.get("ok"):
            raise AssertionError("click1 failed: %r" % (r1,))
        r2 = bhkit.click("#v1-js-btn", verify="window._v1js>=2")
        if not r2.get("ok"):
            # D-007 retry: re-activate once and retry ONCE.
            runtime_h.activate_tab(runtime_h.current_tab())
            r2 = bhkit.click("#v1-js-btn", verify="window._v1js>=2")
            if not r2.get("ok"):
                raise AssertionError("click2 failed: %r" % (r2,))
        if observe.task_note("token=" + _TOKEN) is not True:
            raise AssertionError("task_note did not return True")
        art_path = os.path.join(tdir, "v1-notes.txt")
        with open(art_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("t209 v1 artifact\n")
        art = observe.task_artifact(art_path)
        if not art.get("sha256"):
            raise AssertionError("artifact sha256 missing: %r" % (art,))
        m = observe.task_end(status="ok", meta={"done": True})
        if m.get("status") != "ok":
            raise AssertionError("bad status: %r" % (m,))
        mpath = os.path.join(tdir, "manifest.json")
        with open(mpath, "r", encoding="utf-8") as f:
            disk = json.load(f)
        if disk.get("schema") != 1:
            raise AssertionError("schema != 1: %r" % (disk,))
        if not disk.get("started") or not disk.get("ended"):
            raise AssertionError("started/ended missing: %r" % (disk,))
        if disk.get("duration_s") is None or disk["duration_s"] < 0:
            raise AssertionError("bad duration_s: %r" % (disk,))
        counts = disk.get("counts") or {}
        # lower-bound tolerant: the trace is SHARED with other agents
        if counts.get("actions_total", 0) < 2:
            raise AssertionError("actions_total < 2: %r" % (counts,))
        h = hashlib.sha256()
        with open(art_path, "rb") as f:
            h.update(f.read())
        arts = disk.get("artifacts") or []
        if not arts or arts[0].get("sha256") != h.hexdigest():
            raise AssertionError("artifact sha mismatch: %r vs %s" % (arts, h.hexdigest()))
        with open(mpath, "r", encoding="utf-8") as f:
            raw = f.read()
        if _TOKEN in raw:
            raise AssertionError("raw token leaked into manifest")
        if _MASKED not in raw:
            raise AssertionError("masked token missing from manifest")
        return _report(True, cid)
    except Exception as e:
        observe.task_end()
        if "cdp_disconnected" in str(e) and not _V1_RETRIED[0]:
            # Transient daemon WS drop on a reused connection — heal + retry
            # v1 ONCE (v1 is restart-safe: task_end() first, fresh task dir).
            _V1_RETRIED[0] = True
            time.sleep(1.0)
            try:
                runtime.h().js("1")
            except Exception:
                pass
            return v1_manifest_lifecycle()
        return _report(False, cid, "%s: %s" % (type(e).__name__, e)[:200])


def v2_redact_unit():
    cid = "v2-redact-unit"
    try:
        rt = observe.redact_text
        # (a) keyword-style values
        assert rt("api_key=AAbb11CC22dd33EE44ff") == "api_key=AAbb\u2026" + "44ff"
        assert rt('token: "AAbb11CC22dd33EE44ff"') == 'token: "AAbb\u2026' + '44ff"'
        assert rt("password=abcdefgh") == "password=<redacted:8>"
        assert rt("SECRET=AAbb11CC22dd33EE44ff") == "SECRET=AAbb\u2026" + "44ff"
        # (b) standalone 40+ token with upper+lower+digit
        tok = "Aa1" + "x" * 40
        assert rt("key %s end" % tok) == "key Aa1x\u2026" + "xxxx end"
        # a 40+ all-lowercase run looks like a hash → NOT masked
        hexish = "a" * 44
        assert rt("hash " + hexish) == "hash " + hexish
        # (c) provider keys
        sk = "sk-" + "B9" * 12
        assert rt("k %s z" % sk) == "k sk-B\u2026" + "B9B9 z"
        # clean string unchanged
        clean = "plain text 123, no secrets!"
        assert rt(clean) == clean
        # idempotence
        once = rt("token=AAbb11CC22dd33EE44ff key %s sk-%s" % (tok, "Zz9" * 10))
        assert rt(once) == once, once
        return _report(True, cid)
    except Exception as e:
        return _report(False, cid, "%s: %s" % (type(e).__name__, e)[:200])


def v3_noop():
    cid = "v3-noop"
    try:
        observe.task_end()  # ensure no task is active
        assert observe.task_note("hello") is False
        assert observe.task_artifact("/nonexistent/xyz-209") == {}
        assert observe.task_end() == {}
        return _report(True, cid)
    except Exception as e:
        return _report(False, cid, "%s: %s" % (type(e).__name__, e)[:200])


def _find_task_dir(repo_root):
    if _V1_DIR and os.path.isfile(os.path.join(_V1_DIR[0], "manifest.json")):
        return _V1_DIR[0]
    ws = os.environ.get("BH_AGENT_WORKSPACE") or os.path.join(repo_root, ".bh-workspace")
    tasks = os.path.join(ws, "tasks")
    try:
        entries = sorted(os.listdir(tasks))
    except OSError:
        return None
    for name in reversed(entries):
        cand = os.path.join(tasks, name)
        if os.path.isfile(os.path.join(cand, "manifest.json")):
            return cand
    return None


def v4_inspector():
    cid = "v4-inspector"
    try:
        kit_root = os.environ.get("BH_KIT_ROOT")
        if not kit_root:
            raise AssertionError("BH_KIT_ROOT not set")
        repo_root = os.path.dirname(os.path.normpath(kit_root))
        tdir = _find_task_dir(repo_root)
        if not tdir:
            raise AssertionError("no task dir with manifest.json found")
        script = os.path.join(repo_root, "scripts", "inspect-trace.py")
        p = subprocess.run(
            [sys.executable, script, tdir, "--json"],
            cwd=repo_root,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if p.returncode != 0:
            raise AssertionError("json mode exit=%s stderr=%s" % (p.returncode, p.stderr[-200:]))
        data = json.loads(p.stdout)
        if data.get("task") not in p.stdout:
            raise AssertionError("task name missing from json output")
        p2 = subprocess.run(
            [sys.executable, script, tdir],
            cwd=repo_root,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if p2.returncode != 0:
            raise AssertionError("human mode exit=%s stderr=%s" % (p2.returncode, p2.stderr[-200:]))
        p3 = subprocess.run(
            [sys.executable, script, tdir, "--metrics"],
            cwd=repo_root,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if p3.returncode != 0:
            raise AssertionError("metrics mode exit=%s stderr=%s" % (p3.returncode, p3.stderr[-200:]))
        met = json.loads(p3.stdout)
        for key in ("schema_version", "coverage", "success", "duration_s"):
            if key not in met:
                raise AssertionError("metrics structure missing key %r: %r" % (key, sorted(met)))
        if met["schema_version"] != 1:
            raise AssertionError("unexpected metrics schema_version: %r" % (met["schema_version"],))
        return _report(True, cid)
    except Exception as e:
        return _report(False, cid, "%s: %s" % (type(e).__name__, e)[:200])


def v5_artifact_missing():
    cid = "v5-artifact-missing"
    try:
        observe.task_end()
        observe.task_start("t209-verify-v5")
        try:
            observe.task_artifact("/nonexistent/xyz-209")
            raise AssertionError("task_artifact did not raise for missing path")
        except BhkitError:
            pass
        m = observe.task_end()
        if m.get("status") != "ok" or not m.get("ended"):
            raise AssertionError("task_end after failed artifact did not succeed: %r" % (m,))
        return _report(True, cid)
    except Exception as e:
        observe.task_end()
        return _report(False, cid, "%s: %s" % (type(e).__name__, e)[:200])


def v6_cross_process():
    cid = "v6-cross-process"
    import tempfile

    try:
        observe.task_end()  # clean slate in the real workspace
        ws = tempfile.mkdtemp(prefix="bhkit-verify-v6-")
        ptr_path = os.path.join(ws, "bhkit-task.json")

        def _run(code):
            env = dict(os.environ)
            env["BH_AGENT_WORKSPACE"] = ws
            return subprocess.run(
                [sys.executable, "-c", code],
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )

        code_a = (
            "import os, sys; "
            "sys.path.insert(0, os.environ.get('BH_KIT_ROOT', 'kit')); "
            "from bhkit import observe; "
            "st = observe.task_start('t212-verify-v6'); "
            "assert observe.task_note('cross-A') is True; "
            "print('DIR=' + st['dir'], flush=True)"
        )
        pa = _run(code_a)
        if pa.returncode != 0:
            raise AssertionError("proc A exit=%s stderr=%s" % (pa.returncode, pa.stderr[-300:]))
        tdir = None
        for line in pa.stdout.splitlines():
            if line.startswith("DIR="):
                tdir = line[4:].strip()
        if not tdir:
            raise AssertionError("proc A did not print DIR (stdout=%r)" % (pa.stdout[-300:],))
        code_b = (
            "import os, sys; "
            "sys.path.insert(0, os.environ.get('BH_KIT_ROOT', 'kit')); "
            "from bhkit import observe; "
            "ok = observe.task_note('cross-B'); "
            "print('NOTE=%r' % (ok,), flush=True); "
            "assert ok is True, ok; "
            "m = observe.task_end(status='ok'); "
            "print('STATUS=%s' % (m.get('status'),), flush=True); "
            "assert m.get('status') == 'ok', m"
        )
        pb = _run(code_b)
        if pb.returncode != 0 or "NOTE=True" not in pb.stdout or "STATUS=ok" not in pb.stdout:
            raise AssertionError(
                "proc B failed exit=%s stdout=%s stderr=%s"
                % (pb.returncode, pb.stdout[-300:], pb.stderr[-300:])
            )
        with open(os.path.join(tdir, "manifest.json"), "r", encoding="utf-8") as f:
            disk = json.load(f)
        if disk.get("status") != "ok":
            raise AssertionError("bad status: %r" % (disk,))
        if not disk.get("ended"):
            raise AssertionError("ended missing: %r" % (disk,))
        if disk.get("notes") != ["cross-A", "cross-B"]:
            raise AssertionError("bad notes: %r" % (disk.get("notes"),))
        if os.path.exists(ptr_path):
            raise AssertionError("pointer not removed after task_end")
        return _report(True, cid)
    except Exception as e:
        observe.task_end()
        return _report(False, cid, "%s: %s" % (type(e).__name__, e)[:200])


def main():
    v1_manifest_lifecycle()
    v2_redact_unit()
    v3_noop()
    v4_inspector()
    v5_artifact_missing()
    v6_cross_process()
    n = len(_RESULTS)
    ok = all(_RESULTS) and n >= 5
    print("VERIFY_OBSERVE OK (n=%d)" % n if ok else "VERIFY_OBSERVE FAILED (n=%d)" % n)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
