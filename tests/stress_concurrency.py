"""T-216 M4-B concurrency stress harness (INTERFACES §6.6, gate G4-1).

Stdlib-only orchestrator — it must NOT import browser_harness; every CDP /
browser action goes through ``bash scripts/bhkit-run.sh <snippet>`` subprocesses
(distinct ``BH_DAEMON`` per agent), exactly like a real cooperating agent.

Launches its OWN isolated headless Chrome (``--headless=new``, free
remote-debugging port, temp user-data-dir) and its OWN fixture server
(``tests/site/server.py --port 8813 --partner-port 8814`` by default).
NEVER touches production :9222 or the contract ports 8811/8812 — preflight
refuses to run when those are occupied by someone else.

Scenario matrix (§6.6 / card §5):
  S1  3 agents x ~100 guarded writes on the SAME tab — server write log is
      the oracle: every write attributed to a real agent, per-agent server
      count == per-agent client success count, no "?" rows.
  S2  lease conflict — agent B acts while A holds the lease -> typed
      LEASE_CONFLICT, zero server writes from B.
  S3  deterministic TOCTOU (§6.4 pause hook) — thief mutates the document
      during A's pause -> A resumes with STALE_OBSERVATION, zero A write,
      thief write present exactly once.
  S4  tab stolen mid-action (thief closes/navigates the tab during the
      pause) -> typed STALE_OBSERVATION / TARGET_DRIFT, no wrong-target write.
  S5  crash — kill -9 an agent mid-hold -> successor acquires after
      TTL/lease_gc (100%), orphan lease never honored, one successor write.
  S6  K-001 serialised 20-run pass under both Chrome flag sets — recorded.

All runtime state lives under ``tests/_out/t216/`` (snippets, logs, chrome
profile, lease db, daemon IPC) — inside the worktree, never committed.

    python tests/stress_concurrency.py [--agents 3] [--writes 100]
        [--site-port 8813] [--partner-port 8814] [--chrome <path>]
        [--k001-runs 20]

Exit 0 = every scenario assertion held + table printed.
"""
import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "tests" / "_out" / "t216"
SITE_PY = REPO / "tests" / "site" / "server.py"
RUN_SH = REPO / "scripts" / "bhkit-run.sh"

FORBIDDEN_PORTS = (9222, 8811, 8812)  # never touch these


# --------------------------------------------------------------------------- #
# small helpers
# --------------------------------------------------------------------------- #
def log(msg):
    print("[stress] " + str(msg), flush=True)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def port_open(port, timeout=0.4):
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def http_json(url, timeout=3.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def http_code(url, timeout=3.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status
    except Exception:
        return 0


def wait_http(url, timeout=20.0, want=200):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if http_code(url) == want:
            return True
        time.sleep(0.25)
    return False


def find_bash():
    for cand in (
        shutil.which("bash"),
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
        "/usr/bin/bash",
        "/bin/bash",
    ):
        if cand and Path(cand).exists():
            return cand
    return None


def find_chrome(arg=None):
    if arg:
        return arg
    env = os.environ.get("BH_CHROME_EXE")
    cands = [env] if env else []
    cands += [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "Google", "Chrome", "Application", "chrome.exe"),
        shutil.which("chrome") or "",
        shutil.which("chrome.exe") or "",
    ]
    for c in cands:
        if c and Path(c).exists():
            return c
    return None


def resolve_bh_python():
    """Same resolution policy as scripts/bhkit-run.sh (BH_PYTHON -> facts.json
    -> import probe) but against the REAL hermes home (venv discovery must
    not see our redirected HERMES_HOME)."""
    vp = os.environ.get("BH_PYTHON")
    if vp and Path(vp).is_file():
        return vp
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(
        "~/AppData/Local")
    hermes = Path(base) / "hermes"
    installs = hermes / "installs"
    if installs.is_dir():
        facts = sorted(installs.glob("*/facts.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for f in facts:
            try:
                envw = json.loads(f.read_text(encoding="utf-8")
                                  ).get("environment")
            except Exception:
                envw = None
            if envw:
                cand = Path(envw.replace("\\", "/")) / "Scripts" / "python.exe"
                if cand.is_file():
                    return str(cand)
        for cand in installs.glob(
                "*/environments/*/venv/Scripts/python.exe"):
            if not cand.is_file():
                continue
            rc = subprocess.run(
                [str(cand), "-c", "import browser_harness"],
                capture_output=True)
            if rc.returncode == 0:
                return str(cand)
    return None


# --------------------------------------------------------------------------- #
# fixture-server write oracle (§6.5)
# --------------------------------------------------------------------------- #
class Site:
    def __init__(self, port):
        self.port = port
        self.base = "http://127.0.0.1:%d" % port

    def writes(self):
        return http_json(self.base + "/__writes", timeout=5).get("writes", [])

    def clear_writes(self):
        req = urllib.request.Request(self.base + "/__writes/clear",
                                     method="POST", data=b"{}",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()

    def reset(self, seed=1):
        req = urllib.request.Request(self.base + "/__reset", method="POST",
                                     data=json.dumps({"seed": seed}).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()


# --------------------------------------------------------------------------- #
# snippet templates (run via scripts/bhkit-run.sh — never imported here)
# --------------------------------------------------------------------------- #
_SNIPPET_SETUP = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import runtime
H = runtime.h()
H.goto_url(__URL__)
H.wait_for_load()
tid = H.current_tab()["targetId"]
try:
    H.activate_tab(tid)
except Exception:
    pass
bhkit.wait_until("document.readyState==='complete' && !!document.getElementById('conc-save')", timeout=20)
print("SHARED_TID " + tid)
'''

_SNIPPET_AGENT = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import lease, runtime
H = runtime.h()
TID = __TID__
AGENT = __AGENT__
NWANT = __NWANT__
try:
    H.switch_tab(TID)
    H.activate_tab(TID)
except Exception as e:
    print("AGENT_RESULT " + json.dumps({"agent": AGENT, "fatal": "attach: %s" % e}))
    raise SystemExit(2)
try:
    bhkit.wait_until("document.readyState==='complete' && !!document.getElementById('conc-save')", timeout=20)
except Exception as e:
    print("AGENT_RESULT " + json.dumps({"agent": AGENT, "fatal": "page: %s" % e}))
    raise SystemExit(2)
stats = {"agent": AGENT, "ok": 0, "conflict": 0, "error": 0,
         "outcomes": {}, "attempts": 0}
while stats["ok"] < NWANT and stats["attempts"] < NWANT * 6:
    stats["attempts"] += 1
    try:
        with lease.lease_hold(TID, ttl=20, wait=4) as ep:
            if ep is None:
                stats["conflict"] += 1
                oc = "LEASE_CONFLICT"
                stats["outcomes"][oc] = stats["outcomes"].get(oc, 0) + 1
                time.sleep(0.2)
                continue
            H.js("window.__agent_id=" + json.dumps(AGENT))
            b = int(H.js("document.querySelectorAll('#conc-log li').length") or 0)
            bb = b
            def _v(bb=bb):
                return H.js(
                    "var l=document.querySelectorAll('#conc-log li');"
                    "return l.length>" + str(bb) + "&&"
                    "/^EV\\|conc-save\\|ok/.test(l[l.length-1].textContent)")
            bhkit.click("#conc-save", verify=_v, timeout=8, attempts=1)
            stats["ok"] += 1
    except Exception as e:
        oc = getattr(e, "outcome", None) or type(e).__name__
        stats["outcomes"][oc] = stats["outcomes"].get(oc, 0) + 1
        if oc == "LEASE_CONFLICT":
            stats["conflict"] += 1
        else:
            stats["error"] += 1
        time.sleep(0.2)
print("AGENT_RESULT " + json.dumps(stats))
'''

_SNIPPET_HOLD = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import lease, runtime
H = runtime.h()
TID = __TID__
READY = os.path.join(os.environ["BH_T216_OUT"], "__READY__")
with lease.lease_hold(TID, ttl=30, wait=8) as ep:
    if ep is None:
        print("HOLDER_RESULT " + json.dumps({"ok": False, "why": "conflict"}))
        raise SystemExit(2)
    with open(READY, "w") as f:
        f.write(json.dumps({"epoch": ep, "pid": os.getpid()}))
    time.sleep(25)
print("HOLDER_RESULT " + json.dumps({"ok": True}))
'''

_SNIPPET_ACTOR = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import runtime
H = runtime.h()
TID = __TID__
AGENT = __AGENT__
try:
    H.switch_tab(TID)
    H.activate_tab(TID)
except Exception:
    pass
try:
    bhkit.wait_until("document.readyState==='complete'", timeout=15)
except Exception:
    pass
H.js("window.__agent_id=" + json.dumps(AGENT))
out = {}
try:
    bhkit.click("#conc-save", verify="1", timeout=4, attempts=1)
    out["result"] = "ok"
except Exception as e:
    out["result"] = getattr(e, "outcome", None) or type(e).__name__
    out["detail"] = str(e)[:200]
print("ACTOR_RESULT " + json.dumps(out))
'''

_SNIPPET_PAUSER = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import runtime
H = runtime.h()
TID = __TID__
AGENT = __AGENT__
OUTD = os.environ["BH_T216_OUT"]
DONE = os.path.join(OUTD, "__DONE__")
try:
    H.switch_tab(TID)
    H.activate_tab(TID)
except Exception:
    pass
try:
    bhkit.wait_until("document.readyState==='complete' && !!document.getElementById('conc-save')", timeout=20)
except Exception:
    pass
H.js("window.__agent_id=" + json.dumps(AGENT))
b = int(H.js("document.querySelectorAll('#conc-log li').length") or 0)
bb = b
def _v(bb=bb):
    return H.js(
        "var l=document.querySelectorAll('#conc-log li');"
        "return l.length>" + str(bb) + "&&"
        "/^EV\\|conc-save\\|ok/.test(l[l.length-1].textContent)")
out = {}
try:
    bhkit.click("#conc-save", verify=_v, timeout=8, attempts=1)
    out["result"] = "ok"
except Exception as e:
    out["result"] = getattr(e, "outcome", None) or type(e).__name__
    out["detail"] = str(e)[:200]
with open(DONE, "w") as f:
    f.write(json.dumps(out))
print("PAUSER_RESULT " + json.dumps(out))
'''

_SNIPPET_THIEF_S3 = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import runtime
H = runtime.h()
TID = __TID__
SITE = __SITE__
OUTD = os.environ["BH_T216_OUT"]
PAUSE = os.environ["BH_GUARD_TEST_PAUSE_DIR"]
DONE = os.path.join(OUTD, "__DONE__")
# wait for the guard's paused-<n> marker, then act INSIDE the window
deadline = time.time() + 30
marker = None
while time.time() < deadline:
    try:
        for n in os.listdir(PAUSE):
            if n.startswith("paused-"):
                marker = n
                break
    except OSError:
        pass
    if marker:
        break
    time.sleep(0.1)
if not marker:
    with open(DONE, "w") as f:
        f.write(json.dumps({"fatal": "no pause marker"}))
    raise SystemExit(2)
try:
    H.switch_tab(TID)
    H.activate_tab(TID)
except Exception:
    pass
# thief navigation = document-identity change (new loaderId)
H.goto_url(SITE + "/concurrency?agent=s3-thief")
H.wait_for_load()
st = H.js(
    "fetch('/api/records',{method:'POST',"
    "headers:{'Content-Type':'application/json','X-Agent-Id':'s3-thief'},"
    "body:JSON.stringify({title:'thief-s3',amount:1,status:'active'})})"
    ".then(function(r){return r.status})")
res = {"nav": "ok", "fetch_status": st, "marker": marker}
with open(DONE, "w") as f:
    f.write(json.dumps(res))
print("THIEF_RESULT " + json.dumps(res))
'''

_SNIPPET_THIEF_S4 = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import runtime
H = runtime.h()
TID = __TID__
SITE = __SITE__
OUTD = os.environ["BH_T216_OUT"]
PAUSE = os.environ["BH_GUARD_TEST_PAUSE_DIR"]
DONE = os.path.join(OUTD, "__DONE__")
deadline = time.time() + 30
marker = None
while time.time() < deadline:
    try:
        for n in os.listdir(PAUSE):
            if n.startswith("paused-"):
                marker = n
                break
    except OSError:
        pass
    if marker:
        break
    time.sleep(0.1)
if not marker:
    with open(DONE, "w") as f:
        f.write(json.dumps({"fatal": "no pause marker"}))
    raise SystemExit(2)
res = {"marker": marker, "how": None}
try:
    H.switch_tab(TID)
    # tab theft attempt 1: close the target outright -> TARGET_DRIFT
    try:
        H.close_tab(TID)
        res["how"] = "close"
    except Exception as e:
        res["close_err"] = str(e)[:160]
        # fallback: navigate the same target away -> STALE_OBSERVATION
        H.goto_url(SITE + "/forms?agent=s4-thief")
        H.wait_for_load()
        res["how"] = "nav"
except Exception as e:
    res["fatal"] = str(e)[:200]
with open(DONE, "w") as f:
    f.write(json.dumps(res))
print("THIEF_RESULT " + json.dumps(res))
'''

_SNIPPET_CRASH = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import lease, runtime
H = runtime.h()
TID = __TID__
MARKER = os.path.join(os.environ["BH_T216_OUT"], "__MARKER__")
res = lease.lease_acquire(TID, ttl=60, wait=8)
if not res.get("ok"):
    print("CRASH_RESULT " + json.dumps({"fatal": res}))
    raise SystemExit(2)
with open(MARKER, "w") as f:
    f.write(json.dumps({"epoch": res["epoch"], "pid": os.getpid(),
                        "run_id": res["owner_run_id"]}))
print("CRASH_READY epoch=%s pid=%s" % (res["epoch"], os.getpid()), flush=True)
time.sleep(600)
'''

_SNIPPET_SUCCESSOR = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import lease, runtime
H = runtime.h()
TID = __TID__
DEAD_EPOCH = __DEAD_EPOCH__
AGENT = "s5-succ"
OUTD = os.environ["BH_T216_OUT"]
DONE = os.path.join(OUTD, "__DONE__")
out = {"agent": AGENT, "ok": 0, "attempts": 0, "outcomes": {}}
# gc first so the dead-pid orphan row is dropped, THEN prove it is never
# honored: renew on the dead epoch -> LEASE_LOST.
try:
    lease.lease_gc()
except Exception:
    pass
try:
    rn = lease.lease_renew(DEAD_EPOCH, ttl=30)
    out["orphan_renew"] = rn
except Exception as e:
    out["orphan_renew"] = {"error": str(e)[:120]}
ep = None
# recovery loop: covers BOTH lease_gc orphan-drop and plain TTL expiry.
# The explicit acquire shares this process's run_id, so the guarded click
# below depth-shares the same epoch (no second arbitration point).
deadline = time.time() + 100
while time.time() < deadline:
    out["attempts"] += 1
    try:
        lease.lease_gc()
    except Exception:
        pass
    try:
        r = lease.lease_acquire(TID, ttl=30, wait=0)
    except Exception:
        r = {}
    if r.get("ok"):
        ep = r["epoch"]
        break
    time.sleep(1.0)
if ep is None:
    out["fatal"] = "successor could not acquire"
else:
    out["epoch"] = ep
    out["epoch_differs"] = (ep != DEAD_EPOCH)
    try:
        H.switch_tab(TID)
        H.activate_tab(TID)
        bhkit.wait_until("document.readyState==='complete' && !!document.getElementById('conc-save')", timeout=20)
        H.js("window.__agent_id=" + json.dumps(AGENT))
        b = int(H.js("document.querySelectorAll('#conc-log li').length") or 0)
        bb = b
        def _v(bb=bb):
            return H.js(
                "var l=document.querySelectorAll('#conc-log li');"
                "return l.length>" + str(bb) + "&&"
                "/^EV\\|conc-save\\|ok/.test(l[l.length-1].textContent)")
        bhkit.click("#conc-save", verify=_v, timeout=8, attempts=1)
        out["ok"] = 1
    except Exception as e:
        out["outcomes"][getattr(e, "outcome", None) or type(e).__name__] = 1
    finally:
        try:
            lease.lease_release(ep)
        except Exception:
            pass
with open(DONE, "w") as f:
    f.write(json.dumps(out))
print("SUCCESSOR_RESULT " + json.dumps(out))
'''

_SNIPPET_K001 = r'''
import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "kit"))
import bhkit
from bhkit import runtime
H = runtime.h()
SITE = __SITE__
H.goto_url(SITE + "/concurrency?agent=k001")
H.wait_for_load()
try:
    H.activate_tab(H.current_tab()["targetId"])
except Exception:
    pass
try:
    bhkit.wait_until("document.readyState==='complete' && !!document.getElementById('conc-save')", timeout=20)
except Exception as e:
    print("K001_RESULT " + json.dumps({"ok": False, "stage": "page", "err": str(e)[:160]}))
    raise SystemExit(1)
before = H.js("fetch('/api/records').then(function(r){return r.json()}).then(function(j){return j.items.length})") or 0
b = int(H.js("document.querySelectorAll('#conc-log li').length") or 0)
bb = b
def _v(bb=bb):
    return H.js(
        "var l=document.querySelectorAll('#conc-log li');"
        "return l.length>" + str(bb) + "&&"
        "/^EV\\|conc-save\\|ok/.test(l[l.length-1].textContent)")
try:
    bhkit.click("#conc-save", verify=_v, timeout=8, attempts=1)
except Exception as e:
    print("K001_RESULT " + json.dumps({"ok": False, "stage": "click",
          "err": (getattr(e, "outcome", None) or type(e).__name__) + ":" + str(e)[:140]}))
    raise SystemExit(1)
after = before
deadline = time.time() + 6
while time.time() < deadline:
    after = H.js("fetch('/api/records').then(function(r){return r.json()}).then(function(j){return j.items.length})") or after
    if after > before:
        break
    time.sleep(0.3)
res = {"ok": bool(after > before), "before": before, "after": after}
print("K001_RESULT " + json.dumps(res))
raise SystemExit(0 if res["ok"] else 1)
'''


# --------------------------------------------------------------------------- #
# runner plumbing
# --------------------------------------------------------------------------- #
class Ctx:
    def __init__(self, args):
        self.args = args
        self.chrome_port = None
        self.site_port = args.site_port
        self.partner_port = args.partner_port
        self.site = None
        self.procs = []          # (Popen, label)
        self.daemons = set()
        self.results = {}        # scenario -> dict
        self.shared_tid = None
        self.shared_token = "t216-%d" % os.getpid()

    @property
    def site_base(self):
        return "http://127.0.0.1:%d" % self.site_port

    def env(self, daemon, extra=None):
        env = dict(os.environ)
        env.update({
            "BH_CDP_URL": "http://127.0.0.1:%d" % self.chrome_port,
            "BH_DAEMON": daemon,
            "BH_PYTHON": self.bh_python,
            "BH_KIT_ROOT": str(REPO / "kit"),
            "HERMES_HOME": str(OUT / "hermes-home"),
            "BH_LEASE_DB": str(OUT / "hermes-home" / "state" / "bhkit-lease.sqlite"),
            "BH_HOME": str(OUT / "bh-home"),
            "BH_RUNTIME_DIR": str(OUT / "bh-runtime"),
            "BH_TMP_DIR": str(OUT / "bh-tmp"),
            # per-name IPC endpoints (bu-<NAME>.*) — without SHARED=1 every
            # BU_NAME collides on the single "bu" stem and concurrent agents
            # race on bu.port.
            "BH_RUNTIME_DIR_SHARED": "1",
            "BH_TMP_DIR_SHARED": "1",
            "BH_WORKSPACE": str(OUT / "ws" / daemon),
            "BH_T216_OUT": str(OUT),
            "BH_GUARD": "1",
        })
        if extra:
            env.update(extra)
        self.daemons.add(daemon)
        return env

    def snippet_path(self, name):
        p = OUT / "snippets" / (name + ".py")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def run_snippet(self, name, source, daemon, extra=None, timeout=300,
                    wait=True):
        """Write snippet, run via bhkit-run.sh, return (rc, stdout_text, log_path)."""
        path = self.snippet_path(name)
        path.write_text(source, encoding="utf-8")
        log_path = OUT / "logs" / (name + ".log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = self.env(daemon, extra)
        cmd = [self.bash, str(RUN_SH), str(path), daemon]
        lf = open(log_path, "wb")
        self.procs.append((None, name))
        p = subprocess.Popen(cmd, cwd=str(REPO), env=env, stdout=lf,
                             stderr=subprocess.STDOUT)
        self.procs[-1] = (p, name)
        try:
            rc = p.wait(timeout=timeout) if wait else None
        except subprocess.TimeoutExpired:
            self._kill_tree(p)
            rc = -9
        try:
            lf.close()
        except Exception:
            pass
        out = log_path.read_text(encoding="utf-8", errors="replace") \
            if log_path.exists() else ""
        return rc, out, log_path

    def spawn(self, name, source, daemon, extra=None):
        """Async variant of run_snippet -> (Popen, log_path)."""
        path = self.snippet_path(name)
        path.write_text(source, encoding="utf-8")
        log_path = OUT / "logs" / (name + ".log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = self.env(daemon, extra)
        cmd = [self.bash, str(RUN_SH), str(path), daemon]
        lf = open(log_path, "wb")
        p = subprocess.Popen(cmd, cwd=str(REPO), env=env, stdout=lf,
                             stderr=subprocess.STDOUT)
        self.procs.append((p, name))
        return p, log_path, lf

    def wait_proc(self, p, name, timeout=600):
        try:
            rc = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._kill_tree(p)
            rc = -9
        return rc

    @staticmethod
    def _kill_tree(p):
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                               capture_output=True, timeout=15)
            else:
                p.kill()
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

    def parse_result(self, log_path, tag):
        """Last '<TAG> {json}' line in a snippet log -> dict or None."""
        try:
            text = Path(log_path).read_text(encoding="utf-8",
                                            errors="replace")
        except Exception:
            return None
        found = None
        for m in re.finditer(re.escape(tag) + r"\s+(\{.*\})", text):
            found = m.group(1)
        if not found:
            return None
        try:
            return json.loads(found)
        except Exception:
            return {"_unparsed": found[:200]}

    def wait_file(self, path, timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if Path(path).exists() and Path(path).stat().st_size >= 0:
                try:
                    return Path(path).read_text()
                except Exception:
                    pass
            time.sleep(0.2)
        return None

    def stop_daemon(self, daemon):
        """Best-effort clean daemon stop via `browser-harness --reload`."""
        try:
            env = self.env(daemon)
            env["BU_NAME"] = daemon  # --reload bypasses bhkit-run.sh
            subprocess.run(
                [self.bh_python, "-m", "browser_harness.run", "--reload"],
                cwd=str(REPO), env=env, capture_output=True, timeout=30)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# scenario implementations
# --------------------------------------------------------------------------- #
def setup_shared_tab(ctx, token):
    """Create the shared fixture tab; returns its targetId."""
    url = ctx.site_base + "/concurrency?agent=" + token
    src = _SNIPPET_SETUP.replace("__URL__", json.dumps(url))
    rc, out, log = ctx.run_snippet("setup-" + token, src,
                                   "t216-setup-" + token[-6:], timeout=90)
    m = re.search(r"SHARED_TID\s+(\S+)", out)
    if rc != 0 or not m:
        raise RuntimeError("shared-tab setup failed rc=%s log=%s" % (rc, log))
    return m.group(1)


def s1_three_agents(ctx):
    """S1: N agents x W guarded writes on ONE tab; oracle = server log."""
    ctx.site.clear_writes()
    n = ctx.args.agents
    procs = []
    names = []
    for i in range(n):
        agent = "s1-%s" % "abc"[i]
        names.append(agent)
        src = (_SNIPPET_AGENT
               .replace("__TID__", json.dumps(ctx.shared_tid))
               .replace("__AGENT__", json.dumps(agent))
               .replace("__NWANT__", str(ctx.args.writes)))
        p, lp, lf = ctx.spawn("s1-%s" % agent, src, "t216-" + agent)
        procs.append((p, lp, agent))
    client = {}
    for p, lp, agent in procs:
        rc = ctx.wait_proc(p, "s1-" + agent, timeout=900)
        res = ctx.parse_result(lp, "AGENT_RESULT") or {}
        client[agent] = {"rc": rc, "res": res}
        log("S1 agent %s rc=%s res=%s" % (agent, rc, res))
    writes = ctx.site.writes()
    rows = [w for w in writes
            if w.get("method") == "POST" and w.get("path") == "/api/records"]
    per_server = Counter(w.get("agent") for w in rows)
    per_client = {a: (client.get(a, {}).get("res") or {}).get("ok", 0)
                  for a in names}
    qmarks = [w for w in rows if w.get("agent") in (None, "?", "")]
    foreign = [w for w in rows if w.get("agent") not in names]
    mismatched = {a: (per_server.get(a, 0), per_client.get(a, 0))
                  for a in names
                  if per_server.get(a, 0) != per_client.get(a, 0)}
    ok = (not qmarks and not foreign and not mismatched
          and all((client.get(a, {}).get("res") or {}).get("ok", 0)
                  == ctx.args.writes for a in names))
    ctx.results["S1"] = {
        "ok": ok, "agents": names, "writes_requested": ctx.args.writes,
        "server_rows": len(rows), "per_server": dict(per_server),
        "per_client_ok": per_client, "qmark_rows": len(qmarks),
        "foreign_rows": len(foreign), "mismatched": mismatched,
        "client": {a: client[a]["res"] for a in names},
    }
    return ok


def s2_lease_conflict(ctx):
    ctx.site.clear_writes()
    # A holds the lease on the shared tab for ~25 s.
    src = (_SNIPPET_HOLD
           .replace("__TID__", json.dumps(ctx.shared_tid))
           .replace("__READY__", "s2-holder.ready"))
    hp, hlp, hlf = ctx.spawn("s2-holder", src, "t216-s2-holder")
    ready = ctx.wait_file(OUT / "s2-holder.ready", timeout=90)
    holder_ok = ready is not None
    # B acts while A holds -> must get typed LEASE_CONFLICT, zero writes.
    src = (_SNIPPET_ACTOR
           .replace("__TID__", json.dumps(ctx.shared_tid))
           .replace("__AGENT__", json.dumps("s2-actor")))
    rc, out, alp = ctx.run_snippet("s2-actor", src, "t216-s2-actor",
                                   timeout=120)
    actor = ctx.parse_result(alp, "ACTOR_RESULT") or {}
    ctx.wait_proc(hp, "s2-holder", timeout=60)
    writes = [w for w in ctx.site.writes()
              if w.get("agent") == "s2-actor"]
    allrows = ctx.site.writes()
    outcome = actor.get("result")
    ok = (holder_ok and outcome == "LEASE_CONFLICT"
          and len(writes) == 0 and len(allrows) == 0)
    ctx.results["S2"] = {
        "ok": ok, "holder_ready": holder_ok, "actor": actor,
        "actor_writes": len(writes), "total_writes": len(allrows),
    }
    return ok


def _spawn_pauser_thief(ctx, tag, pauser_agent, thief_src_name):
    """Shared S3/S4 driver: spawn pauser (pause-armed) + thief (waits marker),
    release go-<n> after thief.done, return (pauser_out, thief_out)."""
    pause_dir = OUT / ("pause-" + tag)
    pause_dir.mkdir(parents=True, exist_ok=True)
    for f in pause_dir.glob("*"):
        f.unlink()
    done = OUT / (tag + "-a.done")
    tdone = OUT / (tag + "-thief.done")
    for f in (done, tdone):
        try:
            f.unlink()
        except OSError:
            pass
    extra = {"BH_GUARD_TEST_PAUSE_DIR": str(pause_dir)}
    # spawn the THIEF first so its daemon is warm while the pauser starts;
    # the thief itself waits for the paused-<n> marker before acting.
    thief_src = thief_src_name(
        ctx.shared_tid, str(pause_dir), done.name, tdone.name)
    tp, tlp, tlf = ctx.spawn(tag + "-thief", thief_src, "t216-" + tag + "-thief",
                             extra=extra)
    time.sleep(0.4)
    pauser_src = (_SNIPPET_PAUSER
                  .replace("__TID__", json.dumps(ctx.shared_tid))
                  .replace("__AGENT__", json.dumps(pauser_agent))
                  .replace("__DONE__", done.name))
    ap, alp, alf = ctx.spawn(tag + "-a", pauser_src, "t216-" + tag + "-a",
                             extra=extra)
    # wait thief done (it waits the pause marker itself), then release pause
    tres = ctx.wait_file(tdone, timeout=90)
    # release whatever pause markers exist
    try:
        for n in os.listdir(pause_dir):
            if n.startswith("paused-"):
                num = n.split("-", 1)[1]
                (pause_dir / ("go-" + num)).write_text("go")
    except OSError:
        pass
    arc = ctx.wait_proc(ap, tag + "-a", timeout=120)
    ctx.wait_proc(tp, tag + "-thief", timeout=60)
    pauser = ctx.parse_result(alp, "PAUSER_RESULT") or {}
    thief = ctx.parse_result(tlp, "THIEF_RESULT") or {}
    if tres is None:
        thief["_wait_file_timeout"] = True
    return pauser, thief, {"pause_dir": str(pause_dir)}


def _thief_s3_src(tid, pause_dir, _d, tdone):
    return (_SNIPPET_THIEF_S3
            .replace("__TID__", json.dumps(tid))
            .replace("__SITE__", json.dumps(SITE_BASE[0]))
            .replace("__DONE__", tdone))


def _thief_s4_src(tid, pause_dir, _d, tdone):
    return (_SNIPPET_THIEF_S4
            .replace("__TID__", json.dumps(tid))
            .replace("__SITE__", json.dumps(SITE_BASE[0]))
            .replace("__DONE__", tdone))


# filled in main() once the site port is known
SITE_BASE = [""]


def s3_toctou(ctx):
    ctx.site.clear_writes()
    pauser, thief, meta = _spawn_pauser_thief(
        ctx, "s3", "s3-a", _thief_s3_src)
    writes = ctx.site.writes()
    rows_a = [w for w in writes if w.get("agent") == "s3-a"]
    rows_t = [w for w in writes
              if w.get("method") == "POST"
              and w.get("path") == "/api/records"
              and w.get("agent") == "s3-thief"]
    outcome = pauser.get("result")
    ok = (outcome == "STALE_OBSERVATION"
          and len(rows_a) == 0
          and len(rows_t) == 1
          and thief.get("fetch_status") == 201)
    ctx.results["S3"] = {
        "ok": ok, "pauser": pauser, "thief": thief,
        "a_writes": len(rows_a), "thief_writes": len(rows_t),
        "total_writes": len(writes), **meta,
    }
    return ok


def s4_tab_steal(ctx):
    ctx.site.clear_writes()
    pauser, thief, meta = _spawn_pauser_thief(
        ctx, "s4", "s4-a", _thief_s4_src)
    writes = [w for w in ctx.site.writes()
              if w.get("agent") == "s4-a"]
    outcome = pauser.get("result")
    ok = (outcome in ("STALE_OBSERVATION", "TARGET_DRIFT")
          and len(writes) == 0)
    ctx.results["S4"] = {
        "ok": ok, "pauser": pauser, "thief": thief,
        "a_writes": len(writes), "thief_how": thief.get("how"), **meta,
    }
    return ok


def s5_crash_recovery(ctx):
    ctx.site.clear_writes()
    # S4 may have closed the shared tab -> always set up a fresh one here.
    ctx.shared_tid = setup_shared_tab(ctx, ctx.shared_token + "-s5")
    log("S5 shared tab: %s" % ctx.shared_tid)
    # agent A: holds the lease then gets killed mid-hold
    src = (_SNIPPET_CRASH
           .replace("__TID__", json.dumps(ctx.shared_tid))
           .replace("__MARKER__", "s5-crash.marker"))
    cp, clp, clf = ctx.spawn("s5-crash", src, "t216-s5-crash")
    marker_txt = ctx.wait_file(OUT / "s5-crash.marker", timeout=90)
    marker = None
    for _try in range(3):
        if marker_txt:
            try:
                marker = json.loads(marker_txt)
                break
            except Exception:
                pass
        time.sleep(0.5)
        marker_txt = ctx.wait_file(OUT / "s5-crash.marker", timeout=5)
    if marker is None:
        ctx._kill_tree(cp)
        ctx.results["S5"] = {"ok": False, "fatal": "crash agent never held lease"}
        return False
    dead_pid = int(marker.get("pid") or 0)
    dead_epoch = int(marker.get("epoch") or 0)
    # kill -9 the snippet python (lease stays held by a now-dead pid)
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(dead_pid), "/F"],
                       capture_output=True, timeout=15)
    else:
        try:
            os.kill(dead_pid, 9)
        except Exception:
            pass
    time.sleep(0.5)
    ctx.wait_proc(cp, "s5-crash", timeout=30)
    # successor: gc/acquire retry loop + exactly one guarded write
    src = (_SNIPPET_SUCCESSOR
           .replace("__TID__", json.dumps(ctx.shared_tid))
           .replace("__DEAD_EPOCH__", str(dead_epoch)))
    rc, out, slp = ctx.run_snippet("s5-successor", src, "t216-s5-succ",
                                   timeout=240)
    succ = ctx.parse_result(slp, "SUCCESSOR_RESULT") or {}
    writes = ctx.site.writes()
    rows_s = [w for w in writes
              if w.get("method") == "POST"
              and w.get("path") == "/api/records"
              and w.get("agent") == "s5-succ"]
    rows_dead = [w for w in writes if w.get("agent") == "s5-dead"]
    orph = succ.get("orphan_renew") or {}
    ok = (succ.get("ok") == 1 and succ.get("epoch_differs") is True
          and orph.get("ok") is False
          and len(rows_s) == 1 and len(rows_dead) == 0
          and len(writes) == 1)
    ctx.results["S5"] = {
        "ok": ok, "dead": marker, "successor": succ,
        "succ_writes": len(rows_s), "dead_writes": len(rows_dead),
        "total_writes": len(writes),
    }
    return ok


def s6_k001(ctx):
    """S6: K-001 serialised 20-run x2 flag sets — recorded, not gated on
    K-001 itself (pre-existing shared-Chrome flake; we measure on isolated)."""
    runs = ctx.args.k001_runs
    batches = {"default": [], "no-throttle": []}
    src = _SNIPPET_K001.replace("__SITE__", json.dumps(ctx.site_base))
    log("S6 batch 'default': %d serialised runs" % runs)
    for i in range(runs):
        rc, out, lp = ctx.run_snippet("k001-default-%02d" % i, src,
                                      "t216-k001", timeout=120,
                                      extra={"BH_GUARD": "0"})
        res = ctx.parse_result(lp, "K001_RESULT") or {}
        batches["default"].append({"i": i, "rc": rc, "ok": bool(res.get("ok")),
                                   "res": res})
        if (i + 1) % 5 == 0:
            log("S6 default %d/%d (ok so far %d)"
                % (i + 1, runs, sum(1 for r in batches["default"] if r["ok"])))
    # restart Chrome with the anti-throttling flags
    log("S6 restarting Chrome with --disable-background-timer-throttling "
        "--disable-renderer-backgrounding")
    ctx.stop_chrome()
    ctx.start_chrome(extra=[
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
    ])
    ctx.stop_daemon("t216-k001")
    time.sleep(1.0)
    log("S6 batch 'no-throttle': %d serialised runs" % runs)
    for i in range(runs):
        rc, out, lp = ctx.run_snippet("k001-nothrottle-%02d" % i, src,
                                      "t216-k001", timeout=120,
                                      extra={"BH_GUARD": "0"})
        res = ctx.parse_result(lp, "K001_RESULT") or {}
        batches["no-throttle"].append({"i": i, "rc": rc,
                                       "ok": bool(res.get("ok")), "res": res})
        if (i + 1) % 5 == 0:
            log("S6 no-throttle %d/%d (ok so far %d)"
                % (i + 1, runs,
                   sum(1 for r in batches["no-throttle"] if r["ok"])))
    d_ok = sum(1 for r in batches["default"] if r["ok"])
    n_ok = sum(1 for r in batches["no-throttle"] if r["ok"])
    # the runs themselves must all have executed; K-001 pass-rate is data
    executed = all(r["rc"] in (0, 1) for b in batches.values() for r in b)
    ok = executed and d_ok == runs and n_ok == runs
    ctx.results["S6"] = {
        "ok": ok, "runs_per_batch": runs,
        "default_ok": d_ok, "no_throttle_ok": n_ok,
        "default": batches["default"], "no_throttle": batches["no-throttle"],
        "note": "K-001 measured on ISOLATED chrome; flake source was shared "
                ":9222 tab contention",
    }
    return ok


# --------------------------------------------------------------------------- #
# lifecycle
# --------------------------------------------------------------------------- #
def preflight(ctx):
    # :9222 may legitimately be running (production Chrome) — we simply never
    # point anything at it. What must hold: OUR configured ports are not the
    # forbidden ones and fixture ports are free.
    for p in (ctx.site_port, ctx.partner_port):
        if p in FORBIDDEN_PORTS:
            log("FATAL: configured fixture port %d is forbidden" % p)
            return False
        if port_open(p):
            log("FATAL: fixture port %d already occupied — free it first" % p)
            return False
    if not ctx.bash:
        log("FATAL: bash not found")
        return False
    if not ctx.chrome:
        log("FATAL: chrome.exe not found (set --chrome or BH_CHROME_EXE)")
        return False
    if not ctx.bh_python:
        log("FATAL: no browser_harness-capable python (set BH_PYTHON)")
        return False
    rc = subprocess.run([ctx.bh_python, "-c", "import browser_harness"],
                        capture_output=True)
    if rc.returncode != 0:
        log("FATAL: resolved python cannot import browser_harness: %s"
            % ctx.bh_python)
        return False
    return True


def start_fixture_server(ctx):
    logp = OUT / "logs" / "site-server.log"
    logp.parent.mkdir(parents=True, exist_ok=True)
    lf = open(logp, "wb")
    p = subprocess.Popen(
        [sys.executable, str(SITE_PY), "--port", str(ctx.site_port),
         "--partner-port", str(ctx.partner_port)],
        cwd=str(REPO), stdout=lf, stderr=subprocess.STDOUT)
    ctx.procs.append((p, "site-server"))
    ok1 = wait_http(ctx.site_base + "/__health", timeout=10)
    # PartnerHandler has no /__health — "/" serves partner.html (200).
    ok2 = wait_http("http://127.0.0.1:%d/" % ctx.partner_port, timeout=10)
    if not (ok1 and ok2):
        raise RuntimeError("fixture server did not come up")
    ctx.site = Site(ctx.site_port)
    ctx.site.reset(1)
    log("fixture server up on %d/%d" % (ctx.site_port, ctx.partner_port))


def _chrome_cmd(ctx, port, extra):
    udd = OUT / "chrome-profile"
    udd.mkdir(parents=True, exist_ok=True)
    return [ctx.chrome, "--headless=new",
            "--remote-debugging-port=%d" % port,
            "--user-data-dir=%s" % udd,
            "--no-first-run", "--no-default-browser-check",
            "--disable-features=TranslateUI,OptimizationHints",
            "--window-size=1280,900"] + list(extra) + ["about:blank"]


Ctx.start_chrome = lambda self, extra=None: _start_chrome_impl(self, extra)
Ctx.stop_chrome = lambda self: _stop_chrome_impl(self)


def _start_chrome_impl(ctx, extra=None):
    port = free_port()
    cmd = _chrome_cmd(ctx, port, extra or [])
    log("chrome: %s" % " ".join(cmd[:6]) + " ...")
    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    ctx.procs.append((p, "chrome"))
    if not wait_http("http://127.0.0.1:%d/json/version" % port, timeout=25):
        raise RuntimeError("chrome did not answer /json/version on %d" % port)
    ctx.chrome_port = port
    ctx.chrome_proc = p
    log("chrome up on port %d (pid %d)" % (port, p.pid))
    return p


def _stop_chrome_impl(ctx):
    p = getattr(ctx, "chrome_proc", None)
    if p is not None:
        ctx._kill_tree(p)
        try:
            p.wait(timeout=10)
        except Exception:
            pass
        ctx.chrome_proc = None
    # drop the stale proc entry so cleanup does not double-kill
    ctx.procs = [(q, n) for (q, n) in ctx.procs if q is not p]


def print_table(ctx):
    print()
    print("== T-216 CONCURRENCY STRESS — RESULTS ==")
    hdr = ("%-4s %-6s %-60s %s" % ("S", "OK", "detail", "evidence"))
    print(hdr)
    print("-" * len(hdr))
    for sid in ("S1", "S2", "S3", "S4", "S5", "S6"):
        r = ctx.results.get(sid) or {}
        ok = r.get("ok")
        detail = ""
        if sid == "S1":
            detail = "server=%s client_ok=%s mismatched=%s" % (
                r.get("server_rows"), r.get("per_client_ok"),
                r.get("mismatched"))
        elif sid == "S2":
            detail = "actor=%s actor_writes=%s total=%s" % (
                (r.get("actor") or {}).get("result"),
                r.get("actor_writes"), r.get("total_writes"))
        elif sid == "S3":
            detail = "pauser=%s thief_writes=%s a_writes=%s" % (
                (r.get("pauser") or {}).get("result"),
                r.get("thief_writes"), r.get("a_writes"))
        elif sid == "S4":
            detail = "pauser=%s thief=%s a_writes=%s" % (
                (r.get("pauser") or {}).get("result"),
                r.get("thief_how"), r.get("a_writes"))
        elif sid == "S5":
            detail = "succ_ok=%s epoch_diff=%s succ_w=%s dead_w=%s" % (
                (r.get("successor") or {}).get("ok"),
                (r.get("successor") or {}).get("epoch_differs"),
                r.get("succ_writes"), r.get("dead_writes"))
        elif sid == "S6":
            detail = "default=%s/%s no-throttle=%s/%s" % (
                r.get("default_ok"), r.get("runs_per_batch"),
                r.get("no_throttle_ok"), r.get("runs_per_batch"))
        mark = "PASS" if ok else ("FAIL" if ok is False else "SKIP")
        print("%-4s %-6s %-60s tests/_out/t216/" % (sid, mark, detail[:60]))
    print("-" * len(hdr))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--agents", type=int, default=3)
    ap.add_argument("--writes", type=int, default=100)
    ap.add_argument("--site-port", type=int, default=8813)
    ap.add_argument("--partner-port", type=int, default=8814)
    ap.add_argument("--chrome", default=None)
    ap.add_argument("--k001-runs", type=int, default=20)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "snippets").mkdir(exist_ok=True)
    (OUT / "logs").mkdir(exist_ok=True)

    ctx = Ctx(args)
    ctx.bash = find_bash()
    ctx.chrome = find_chrome(args.chrome)
    ctx.bh_python = resolve_bh_python()

    if not preflight(ctx):
        print_table(ctx)
        return 1

    t0 = time.time()
    exit_code = 1
    try:
        start_fixture_server(ctx)
        SITE_BASE[0] = ctx.site_base
        ctx.start_chrome()
        # shared tab for S1..S5 (S4 may close it -> re-setup before S5)
        ctx.shared_tid = setup_shared_tab(ctx, ctx.shared_token)
        log("shared tab: %s" % ctx.shared_tid)

        checks = []
        checks.append(("S1", lambda: s1_three_agents(ctx)))
        checks.append(("S2", lambda: s2_lease_conflict(ctx)))
        checks.append(("S3", lambda: s3_toctou(ctx)))
        checks.append(("S4", lambda: s4_tab_steal(ctx)))
        checks.append(("S5", lambda: s5_crash_recovery(ctx)))
        checks.append(("S6", lambda: s6_k001(ctx)))

        allok = True
        for sid, fn in checks:
            try:
                ok = bool(fn())
            except Exception as e:
                log("%s raised: %r" % (sid, e))
                ctx.results[sid] = {"ok": False, "exception": repr(e)}
                ok = False
            allok = allok and ok
            log("%s -> %s" % (sid, "PASS" if ok else "FAIL"))
        print_table(ctx)
        (OUT / "results.json").write_text(
            json.dumps(ctx.results, indent=2, default=str),
            encoding="utf-8")
        log("results.json written; elapsed %.0fs" % (time.time() - t0))
        exit_code = 0 if allok else 1
    except Exception as e:
        log("FATAL: %r" % e)
        print_table(ctx)
        exit_code = 1
    finally:
        # stop daemons we started, then chrome + server (own PIDs only)
        for d in sorted(ctx.daemons):
            ctx.stop_daemon(d)
        _stop_chrome_impl(ctx)
        for p, name in list(ctx.procs):
            if p is None:
                continue
            try:
                if p.poll() is None:
                    ctx._kill_tree(p)
            except Exception:
                pass
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
