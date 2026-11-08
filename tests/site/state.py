"""T-215 deterministic fixture state store (INTERFACES.md §5.1).

In-memory, deterministic, thread-safe state backing the M4-A benchmark fixture
server. No wall-clock and no RNG are used anywhere in canonical state, so two
resets with the same seed MUST produce the same ``state_hash``.

Canonical snapshot keys (exactly 7):
    seed, records, uploads, downloads, counters, flags, state_hash
"""
import hashlib
import json
import threading

# Order is irrelevant (canonical JSON sorts keys) but documents the shape.
STATE_KEYS = ("seed", "records", "uploads", "downloads", "counters", "flags")


class RecordNotFound(Exception):
    """Raised when a record id does not exist."""


class ValidationError(Exception):
    """Raised for an invalid record payload; carries a list of messages."""

    def __init__(self, errors):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


def canonical_json(obj):
    """Canonical JSON: sorted keys, tight separators, UTF-8 safe."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def state_hash(snapshot):
    """sha256 over the canonical JSON of the state fields (no state_hash key)."""
    body = {k: snapshot[k] for k in STATE_KEYS}
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


class Store:
    """Deterministic, lock-guarded fixture state."""

    def __init__(self):
        # RLock: reset() calls snapshot() while holding the lock (reentrant).
        self._lock = threading.RLock()
        self._seed = 1
        self._records = []
        self._uploads = []
        self._downloads = []
        self._counters = {}
        self._flags = {}
        self._next_id = 1
        self._writes = []
        self.reset(1)

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    def reset(self, seed=1):
        """Clear everything and re-seed defaults. Returns {ok, seed, state_hash}."""
        with self._lock:
            self._seed = int(seed)
            self._records = self._seed_records(self._seed)
            self._next_id = len(self._records) + 1
            self._uploads = []
            self._downloads = []
            self._counters = {
                "download": 0,
                "flaky_calls": 0,
                "gated_denied": 0,
                "gated_ok": 0,
                "record_create": 0,
                "record_delete": 0,
                "record_patch": 0,
                "redirect": 0,
                "reset": 0,
                "slow": 0,
                "upload": 0,
            }
            self._flags = {"unlocked": False}
            self._writes = []
            snap = self.snapshot()
            return {"ok": True, "seed": self._seed, "state_hash": snap["state_hash"]}

    def _seed_records(self, seed):
        """>=5 deterministic default rows; the seed perturbs amounts."""
        base = [
            ("alpha", 10, "active"),
            ("beta", 20, "active"),
            ("gamma", 30, "inactive"),
            ("delta", 40, "active"),
            ("epsilon", 50, "inactive"),
            ("zeta", 60, "active"),
        ]
        offset = seed % 10
        return [
            {
                "id": "r%d" % (i + 1),
                "title": title,
                "amount": amount + offset,
                "status": status,
            }
            for i, (title, amount, status) in enumerate(base)
        ]

    def snapshot(self):
        """Canonical state snapshot (7 keys, including state_hash)."""
        with self._lock:
            snap = {
                "seed": self._seed,
                "records": [dict(r) for r in self._records],
                "uploads": [dict(u) for u in self._uploads],
                "downloads": [dict(d) for d in self._downloads],
                "counters": dict(self._counters),
                "flags": dict(self._flags),
            }
            snap["state_hash"] = state_hash(snap)
            return snap

    # ------------------------------------------------------------------ #
    # records
    # ------------------------------------------------------------------ #
    def list(self, q=None, sort=None, limit=None):
        with self._lock:
            items = [dict(r) for r in self._records]
        if q:
            needle = str(q).lower()
            items = [r for r in items if needle in (r.get("title") or "").lower()]
        if sort:
            key = sort.lstrip("-")
            reverse = sort.startswith("-")
            if key in ("id", "title", "amount", "status"):
                items.sort(key=lambda r: (r.get(key) is None, r.get(key)),
                           reverse=reverse)
        if limit is not None:
            try:
                limit = int(limit)
            except (TypeError, ValueError):
                limit = None
            if limit is not None:
                items = items[:limit]
        return items

    def get(self, rec_id):
        with self._lock:
            for r in self._records:
                if r["id"] == rec_id:
                    return dict(r)
        return None

    def create(self, title, amount, status="active"):
        with self._lock:
            errors = self._validate(title, amount)
            if errors:
                raise ValidationError(errors)
            rec = {
                "id": "r%d" % self._next_id,
                "title": str(title).strip(),
                "amount": amount,
                "status": "active" if status is None else status,
            }
            self._next_id += 1
            self._records.append(rec)
            self._counters["record_create"] += 1
            return dict(rec)

    def update(self, rec_id, fields):
        with self._lock:
            for r in self._records:
                if r["id"] == rec_id:
                    title = fields.get("title", r["title"])
                    amount = fields.get("amount", r["amount"])
                    errors = self._validate(title, amount)
                    if errors:
                        raise ValidationError(errors)
                    if "title" in fields:
                        r["title"] = str(fields["title"]).strip()
                    if "amount" in fields:
                        r["amount"] = fields["amount"]
                    if "status" in fields:
                        r["status"] = fields["status"]
                    self._counters["record_patch"] += 1
                    return dict(r)
        raise RecordNotFound(rec_id)

    def delete(self, rec_id):
        with self._lock:
            for i, r in enumerate(self._records):
                if r["id"] == rec_id:
                    del self._records[i]
                    self._counters["record_delete"] += 1
                    return True
        return False

    @staticmethod
    def _validate(title, amount):
        errors = []
        if title is None or str(title).strip() == "":
            errors.append("title is required")
        if amount is None or isinstance(amount, bool) or not isinstance(amount, (int, float)):
            errors.append("amount must be numeric")
        return errors

    # ------------------------------------------------------------------ #
    # uploads / downloads
    # ------------------------------------------------------------------ #
    def add_upload(self, name, data):
        with self._lock:
            rec = {
                "id": "u%d" % (len(self._uploads) + 1),
                "name": name,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            self._uploads.append(rec)
            self._counters["upload"] += 1
            return dict(rec)

    def record_download(self, name):
        with self._lock:
            self._counters["download"] += 1
            self._downloads.append({"name": name, "n": self._counters["download"]})
            return self._counters["download"]

    # ------------------------------------------------------------------ #
    # counters / flags
    # ------------------------------------------------------------------ #
    def counter(self, name):
        with self._lock:
            return self._counters.get(name, 0)

    def incr(self, name, n=1):
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + n
            return self._counters[name]

    def get_flag(self, name):
        with self._lock:
            return self._flags.get(name, False)

    def set_flag(self, name, value=True):
        with self._lock:
            self._flags[name] = value
            return value

    # ------------------------------------------------------------------ #
    # write log (§6.5) — server-side oracle for wrong-target counting.
    # Deterministic: seq only, no timestamps. NOT part of snapshot()/state_hash.
    # ------------------------------------------------------------------ #
    def add_write(self, agent, method, path, target, status):
        with self._lock:
            row = {
                "seq": len(self._writes) + 1,
                "agent": agent,
                "method": method,
                "path": path,
                "target": target,
                "status": status,
            }
            self._writes.append(row)
            return dict(row)

    def writes(self):
        with self._lock:
            return [dict(w) for w in self._writes]

    def clear_writes(self):
        with self._lock:
            self._writes = []
            return True
