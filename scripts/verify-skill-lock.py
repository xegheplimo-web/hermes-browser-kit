#!/usr/bin/env python3
"""verify-skill-lock.py — drift gate for the skills vendored into this repo.

Default mode compares every file recorded in .orchestrator/skill-lock.json
against the live skill installed under %LOCALAPPDATA%\\hermes\\skills (deployment
gate for this machine). `--repo` compares against the COPY VENDORED IN THE REPO
(`skills/<source>/...`) instead — the mode CI runs, since a CI checkout has no
hermes install. Exit 0 iff the checked copies match the lock exactly; exit 1
with a per-file report otherwise.

Usage:
    python scripts/verify-skill-lock.py            # installed-vs-lock (local)
    python scripts/verify-skill-lock.py --repo     # repo copy-vs-lock (CI)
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
    use_repo = "--repo" in sys.argv
    if not os.path.isfile(LOCK):
        print("FAIL: lock file missing: %s" % LOCK)
        return 1
    lock = json.load(open(LOCK, encoding="utf-8"))
    entries = lock["skills"] if "skills" in lock else [lock]

    drift, missing, extra = [], [], []
    checked = 0
    for entry in entries:
        name = entry.get("name") or entry.get("skill")
        # Lock sources are recorded Windows-style ("web\\browser-control");
        # normalize so a Linux checkout resolves the same directory.
        rel = entry["source"].replace("\\", "/")
        repo_dir = os.path.join(REPO, "skills", rel)
        inst_dir = os.path.join(SKILLS, rel)
        base_dir = repo_dir if use_repo else inst_dir
        locked_paths = {f["path"] for f in entry["files"]}
        for f in entry["files"]:
            ip = os.path.join(base_dir, f["path"])
            if not os.path.isfile(ip):
                missing.append("%s/%s" % (name, f["path"]))
                continue
            checked += 1
            if sha256(ip) != f["sha256"]:
                drift.append("%s/%s" % (name, f["path"]))
        if os.path.isdir(base_dir):
            for root, _dirs, files in os.walk(base_dir):
                for fn in files:
                    if fn.endswith(".pyc"):
                        continue
                    rp = os.path.relpath(os.path.join(root, fn), base_dir).replace(os.sep, "/")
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
