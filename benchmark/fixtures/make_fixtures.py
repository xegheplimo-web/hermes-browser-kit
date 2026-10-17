"""Generate deterministic fixture inputs used by benchmark tasks.

    python benchmark/fixtures/make_fixtures.py [--check]

Writes benchmark/fixtures/assets/upload.txt and a SHA256SUMS entry. Byte-stable:
no timestamps, no randomness.
"""
import argparse
import hashlib
import os

HERE = os.path.dirname(os.path.abspath(__file__))
UPLOAD = os.path.join(HERE, "assets", "upload.txt")
SUMS = os.path.join(HERE, "SHA256SUMS")
UPLOAD_BYTES = b"M4-A benchmark upload fixture\nline two\n"


def write_all():
    os.makedirs(os.path.dirname(UPLOAD), exist_ok=True)
    with open(UPLOAD, "wb") as f:
        f.write(UPLOAD_BYTES)
    digest = hashlib.sha256(UPLOAD_BYTES).hexdigest()
    with open(SUMS, "w", encoding="utf-8", newline="\n") as f:
        f.write("%s  assets/upload.txt\n" % digest)
    return digest


def check():
    if not os.path.exists(UPLOAD) or not os.path.exists(SUMS):
        return "missing files; run without --check"
    with open(UPLOAD, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    with open(SUMS, "r", encoding="utf-8") as f:
        recorded = f.read().split()[0]
    if digest != recorded:
        return "checksum mismatch: %s != %s" % (digest, recorded)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    if args.check:
        problem = check()
        if problem:
            print("FIXTURES FAIL: " + problem)
            return 1
        print("FIXTURES OK")
        return 0
    digest = write_all()
    print("FIXTURES OK sha256=%s" % digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
