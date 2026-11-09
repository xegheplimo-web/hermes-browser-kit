"""bhkit deploy probe — validate a release before/after the current.json flip.

Runs standalone (``python kit/bhkit/probe.py ...``) or as a module
(``python -m bhkit.probe ...``). Deliberately self-contained: no relative
imports, so the deployer can probe a CANDIDATE release while ``import bhkit``
still resolves to the old release (or to nothing at all).

Checks, in order; exits non-zero on the FIRST failure with a clear message:

  1. current.json exists, parses, and points at an existing release dir
     (``--release-dir`` + ``--current`` must agree when both are given);
  2. every file in ``<release>/manifest.json`` exists under the release dir
     and its sha256 matches (``__pycache__`` entries skipped);
  3. the release's ``__version__`` equals ``version`` in current.json;
  4. the lease DB is writable and ``PRAGMA user_version`` >= the release's
     expected schema version (connecting applies the additive migration —
     an old DB is migrated, not rejected);
  5. the registry is readable: the probe registers its own
     pid/version/release_dir, reads the snapshot back, then deregisters;
  6. the kill-switch flag path is readable (ABSENT flag = "not tripped" —
     a missing flag is normal operation, never an error).

The probe writes ONLY to the lease DB (register/deregister round-trip). It
never writes under the lib dir and never mutates a release dir.

Env: ``BH_CURRENT`` (current.json), ``BH_LEASE_DB`` (lease DB),
``BH_KILL_SWITCH`` (kill flag), ``BH_LIB_DIR`` / ``HERMES_HOME`` / ``LOCALAPPDATA``
(base dirs). CLI flags override env; env overrides defaults.
"""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
import sys


def _lib_dir():
    v = os.environ.get("BH_LIB_DIR")
    if v:
        return v
    home = os.environ.get("HERMES_HOME")
    if home:
        return os.path.join(home, "lib")
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return os.path.join(base, "hermes", "lib")
    return os.path.join(os.path.expanduser("~"), ".hermes", "lib")


def _default_current(release_dir):
    v = os.environ.get("BH_CURRENT")
    if v:
        return v
    if release_dir:
        # <lib>/bhkit-releases/<v> -> <lib>/bhkit/current.json
        lib = os.path.dirname(os.path.dirname(os.path.abspath(release_dir)))
        return os.path.join(lib, "bhkit", "current.json")
    # Self-location: deployed probe sits at <release>/bhkit/probe.py.
    here = os.path.dirname(os.path.abspath(__file__))
    release = os.path.dirname(here)
    if os.path.isfile(os.path.join(release, "manifest.json")):
        lib = os.path.dirname(os.path.dirname(release))
        return os.path.join(lib, "bhkit", "current.json")
    return os.path.join(_lib_dir(), "bhkit", "current.json")


def _kill_flag_path():
    # Keep in sync with action_guard._kill_flag_path (probe is standalone and
    # cannot import the package mid-flip).
    v = os.environ.get("BH_KILL_SWITCH")
    if v:
        return v
    home = os.environ.get("HERMES_HOME")
    if not home:
        base = os.environ.get("LOCALAPPDATA")
        home = os.path.join(base, "hermes") if base else os.path.join(
            os.path.expanduser("~"), ".hermes")
    return os.path.join(home, "state", "bhkit-killswitch.flag")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_release_module(release_dir, name):
    """Load ``<release>/bhkit/<name>.py`` standalone (no package context)."""
    p = os.path.join(release_dir, "bhkit", name + ".py")
    if not os.path.isfile(p):
        raise ProbeError("release module missing: %s" % p)
    spec = importlib.util.spec_from_file_location("bhkit_probe_%s" % name, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _extract_version(init_path):
    """``__version__`` from an __init__.py WITHOUT importing it (ast)."""
    tree = ast.parse(open(init_path, "rb").read(), filename=init_path)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "__version__":
                    if isinstance(node.value, ast.Constant) \
                            and isinstance(node.value.value, str):
                        return node.value.value
    return None


class ProbeError(Exception):
    pass


def _check_current(args):
    """Check 1: current.json exists/parses/points at an existing release."""
    cur = os.path.abspath(args.current)
    if not os.path.isfile(cur):
        raise ProbeError("current.json missing: %s" % cur)
    try:
        data = json.load(open(cur, encoding="utf-8"))
    except Exception as e:
        raise ProbeError("current.json invalid JSON: %s (%s)" % (cur, e))
    if not isinstance(data, dict):
        raise ProbeError("current.json is not a JSON object: %s" % cur)
    version = data.get("version")
    rel = data.get("release_dir")
    if not version or not rel:
        raise ProbeError(
            "current.json missing version/release_dir keys: %s" % cur)
    release_dir = rel if os.path.isabs(rel) else os.path.normpath(
        os.path.join(os.path.dirname(cur), rel))
    release_dir = os.path.abspath(release_dir)
    if not os.path.isdir(release_dir):
        raise ProbeError(
            "current.json points at a missing release dir: %s" % release_dir)
    if args.release_dir:
        want = os.path.abspath(args.release_dir)
        if os.path.normcase(want) != os.path.normcase(release_dir):
            raise ProbeError(
                "--release-dir %s disagrees with current.json -> %s"
                % (want, release_dir))
    return {
        "current": cur, "version": str(version),
        "release_dir": release_dir, "data": data,
    }


def _check_manifest(info):
    """Check 2: every manifest file exists under the release dir, hash matches."""
    release_dir = info["release_dir"]
    mpath = os.path.join(release_dir, "manifest.json")
    if not os.path.isfile(mpath):
        raise ProbeError("manifest missing: %s" % mpath)
    try:
        man = json.load(open(mpath, encoding="utf-8"))
        files = man["files"]
    except Exception as e:
        raise ProbeError("manifest invalid: %s (%s)" % (mpath, e))
    bad = []
    checked = 0
    for entry in files:
        rel = str(entry.get("path", "")).replace("\\", "/")
        if "__pycache__" in rel:
            continue
        fp = os.path.join(release_dir, rel.replace("/", os.sep))
        if not os.path.isfile(fp):
            bad.append("MISSING " + rel)
            continue
        checked += 1
        if _sha256(fp) != entry.get("sha256"):
            bad.append("DRIFT " + rel)
    if bad:
        raise ProbeError(
            "manifest verification failed (%d/%d bad): %s"
            % (len(bad), len(files), "; ".join(bad[:8])))
    info["manifest_files"] = checked
    if man.get("version") and str(man["version"]) != info["version"]:
        raise ProbeError(
            "manifest version %r != current.json version %r"
            % (man["version"], info["version"]))


def _check_version(info):
    """Check 3: release __version__ == current.json version."""
    init = os.path.join(info["release_dir"], "bhkit", "__init__.py")
    if not os.path.isfile(init):
        raise ProbeError("release has no bhkit/__init__.py: %s" % init)
    ver = _extract_version(init)
    if ver != info["version"]:
        raise ProbeError(
            "release __version__ %r != current.json version %r"
            % (ver, info["version"]))
    info["release_version"] = ver


def _check_lease_db(info, args):
    """Check 4: lease DB writable + PRAGMA user_version >= expected."""
    if args.db:
        os.environ["BH_LEASE_DB"] = args.db
    lease = _load_release_module(info["release_dir"], "lease")
    want = int(getattr(lease, "SCHEMA_VERSION", 2))
    try:
        con = lease._connect()  # applies the additive migration
    except Exception as e:
        raise ProbeError("lease DB not writable: %s" % e)
    try:
        uv = int(con.execute("PRAGMA user_version").fetchone()[0])
    finally:
        con.close()
    if uv < want:
        raise ProbeError(
            "lease DB user_version %d < expected schema %d" % (uv, want))
    info["_lease"] = lease
    info["user_version"] = uv
    info["schema_want"] = want


def _check_registry(info):
    """Check 5: registry round-trip — register own pid/version/release_dir,
    read it back in the snapshot, then deregister."""
    lease = info["_lease"]
    pid = os.getpid()
    try:
        lease.registry_register(
            version=info["version"], release_dir=info["release_dir"], pid=pid)
        snap = lease.registry_snapshot()
    except Exception as e:
        raise ProbeError("registry not readable/writable: %s" % e)
    hit = None
    for row in snap.get("registry", []):
        if int(row.get("pid") or -1) == pid:
            hit = row
            break
    if hit is None:
        raise ProbeError("registry snapshot does not list probe pid %d" % pid)
    if hit.get("version") != info["version"]:
        raise ProbeError(
            "registry row version %r != %r" % (hit.get("version"),
                                               info["version"]))
    got = os.path.normpath(os.path.abspath(str(hit.get("release_dir"))))
    want = os.path.normpath(os.path.abspath(info["release_dir"]))
    if got != want:
        raise ProbeError(
            "registry row release_dir %r != %r" % (got, want))
    try:
        lease.registry_deregister(pid)
    except Exception as e:
        raise ProbeError("registry deregister failed: %s" % e)


def _check_kill_flag(info, args):
    """Check 6: kill-switch flag path readable; ABSENT flag = not tripped."""
    flag = os.path.abspath(args.kill_flag or _kill_flag_path())
    parent = os.path.dirname(flag) or "."
    if not os.path.isdir(parent):
        # The flag's parent dir does not exist yet (fresh machine, state dir
        # never created) -> no flag can exist -> vacuously "not tripped".
        info["kill_switch"] = "not tripped (flag dir absent: %s)" % parent
        return
    try:
        os.listdir(parent)
    except Exception as e:
        raise ProbeError(
            "kill-switch flag path not readable: %s (%s)" % (parent, e))
    if os.path.exists(flag):
        if not os.path.isfile(flag):
            raise ProbeError("kill-switch flag is not a file: %s" % flag)
        try:
            with open(flag, "rb"):
                pass
        except Exception as e:
            raise ProbeError("kill-switch flag unreadable: %s (%s)" % (flag, e))
        info["kill_switch"] = "SET (tripped — actions will refuse)"
    else:
        info["kill_switch"] = "not tripped"


_CHECKS = (
    ("current", _check_current),
    ("manifest", _check_manifest),
    ("version", _check_version),
    ("lease-db", _check_lease_db),
    ("registry", _check_registry),
    ("kill-switch", _check_kill_flag),
)


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="bhkit.probe",
        description="Validate a bhkit release before/after the flip.")
    ap.add_argument("--release-dir", default=None,
                    help="release dir to validate (default: from current.json)")
    ap.add_argument("--current", default=None,
                    help="current.json path (default: derived/BH_CURRENT)")
    ap.add_argument("--db", default=None,
                    help="lease DB path (default: BH_LEASE_DB/HERMES_HOME)")
    ap.add_argument("--kill-flag", default=None,
                    help="kill-switch flag path (default: BH_KILL_SWITCH/state)")
    ap.add_argument("--json", action="store_true", help="JSON report")
    args = ap.parse_args(argv)
    if args.release_dir:
        args.release_dir = os.path.abspath(args.release_dir)
    if not args.current:
        args.current = _default_current(args.release_dir)

    report = {"checks": []}
    info = {}
    for name, fn in _CHECKS:
        try:
            if name == "current":
                info.update(fn(args))
            elif name in ("lease-db", "kill-switch"):
                fn(info, args)
            else:
                fn(info)
        except ProbeError as e:
            report["checks"].append({"check": name, "ok": False,
                                     "detail": str(e)})
            report.update({"ok": False, "failed_check": name,
                           "current": args.current})
            if info.get("release_dir"):
                report["release_dir"] = info["release_dir"]
            if args.json:
                print(json.dumps(report, indent=1, sort_keys=True))
            else:
                print("PROBE FAIL %s: %s" % (name, e))
                print("PROBE FAIL — release NOT safe to activate")
            return 1
        detail = ""
        if name == "current":
            detail = "%s -> %s" % (info["current"], info["release_dir"])
        elif name == "manifest":
            detail = "%d file(s) verified" % info["manifest_files"]
        elif name == "version":
            detail = info["release_version"]
        elif name == "lease-db":
            detail = "user_version %d >= %d, writable" % (
                info["user_version"], info["schema_want"])
        elif name == "registry":
            detail = "pid %d registered, listed, deregistered" % os.getpid()
        elif name == "kill-switch":
            detail = info["kill_switch"]
        report["checks"].append({"check": name, "ok": True, "detail": detail})

    report.update({"ok": True, "version": info["version"],
                   "release_dir": info["release_dir"],
                   "current": info["current"]})
    if args.json:
        print(json.dumps(report, indent=1, sort_keys=True))
    else:
        for c in report["checks"]:
            print("ok %-11s %s" % (c["check"], c["detail"]))
        print("PROBE PASS bhkit %s @ %s"
              % (info["version"], info["release_dir"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
