#!/usr/bin/env python3
"""verify-skill-lock.py — drift gate for the skills vendored into this repo.

Compares every file recorded in .orchestrator/skill-lock.json against the live
skill installed under %LOCALAPPDATA%\\hermes\\skills. Exit 0 iff the installed
skills match the locked copies exactly; exit 1 with a per-file report otherwise.

Usage:
    python scripts/verify-skill-lock.py            # full report
    python scripts/verify-skill-lock.py --quiet    # only the summary line
"""
import hashlib
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCALAPPDATA = os.environ.get("LOCALAPPDATA") or r"C:/Users/atton/AppData/Local"
SKILLS = os.path.join(LOCALAPPDATA, "hermes", "skills")
LOCK = os.path.join(REPO, ".orchestrator", "skill-lock.json")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    quiet = "--quiet" in sys.argv
    if not os.path.isfile(LOCK):
        print("FAIL: lock file missing: %s" % LOCK)
        return 1
    lock = json.load(open(LOCK, encoding="utf-8"))
    entries = lock["skills"] if "skills" in lock else [lock]

    drift, missing, extra = [], [], []
    checked = 0
    for entry in entries:
        name = entry.get("name") or entry.get("skill")
        rel = entry["source"]
        repo_dir = os.path.join(REPO, "skills", rel)
        inst_dir = os.path.join(SKILLS, rel)
        locked_paths = {f["path"] for f in entry["files"]}
        for f in entry["files"]:
            ip = os.path.join(inst_dir, f["path"])
            if not os.path.isfile(ip):
                missing.append("%s/%s" % (name, f["path"]))
                continue
            checked += 1
            if sha256(ip) != f["sha256"]:
                drift.append("%s/%s" % (name, f["path"]))
        if os.path.isdir(inst_dir):
            for root, _dirs, files in os.walk(inst_dir):
                for fn in files:
                    if fn.endswith(".pyc"):
                        continue
                    rp = os.path.relpath(os.path.join(root, fn), inst_dir).replace(os.sep, "/")
                    if rp not in locked_paths:
                        extra.append("%s/%s" % (name, rp))

    if not quiet:
        for line in drift:
            print("DRIFT   %s" % line)
        for line in missing:
            print("MISSING %s" % line)
        for line in extra:
            print("EXTRA   %s" % line)

    total = len(drift) + len(missing) + len(extra)
    if total == 0:
        print("SKILL LOCK OK — %d file(s) verified across %d skill(s), no drift"
              % (checked, len(entries)))
        return 0
    print("SKILL LOCK DRIFT — %d drift, %d missing, %d extra (checked %d file(s))"
          % (len(drift), len(missing), len(extra), checked))
    return 1


if __name__ == "__main__":
    sys.exit(main())
