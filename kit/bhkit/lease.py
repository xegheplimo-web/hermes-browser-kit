"""bhkit lease — exclusive per-tab leases (INTERFACES §6.1, FROZEN surface).

Stdlib ``sqlite3`` store, no service. GLOBAL by design: cooperating agents run
in different processes/workspaces, but the arbitration point is the shared
Chrome. Key = ``(browser_instance, target_id)`` where ``browser_instance`` is
the browser UUID from ``GET http://<cdp>/json/version``
``webSocketDebuggerUrl`` (stable per Chrome process — a new Chrome process is
a new instance, so old leases are never honored).

``epoch`` is a monotonically increasing INTEGER fencing token. The store keeps
a single global AUTOINCREMENT sequence so an epoch identifies exactly one lease
row across all (instance, target) keys — per-key epochs still increase
monotonically, and ``lease_release(epoch)`` / ``lease_renew(epoch)`` stay
unambiguous with the frozen signatures.

Expiry is TTL-based; there is no heartbeat daemon. A lease held by a live
owner is exclusive; an expired lease is NOT exclusive (takeover bumps epoch).

Import-safe outside a harness (§2.1): stdlib only, no browser_harness access.
"""
import contextlib
import json
import os
import re
import socket
import sqlite3
import time
import urllib.request
import uuid

_LEASE_TTL = 15.0

# Ceiling on lease TTL (T-246): liveness is derived from lease expiry, so an
# unbounded ttl would let one acquire pin a release dir (and its registry
# row) for as long as the forger likes. ``lease_acquire`` refuses
# ``ttl > _TTL_MAX``; the GC-side clamp in ``_lease_horizon`` uses the SAME
# bound so it can never cut a legitimately acquired lease (fail-open).
_TTL_MAX = 3600.0

# DB schema version tracked in ``PRAGMA user_version`` (additive migrations
# only): 1 = leases + lease_epochs (T-216 baseline; old DBs report 0 and are
# migrated forward), 2 = + registry (T-219a deploy registry),
# 3 = + leases.renewed_at (T-252: renew-aware GC horizon).
SCHEMA_VERSION = 3


def _hermes_home():
    raw = os.environ.get("HERMES_HOME")
    if raw:
        return raw
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return os.path.join(base, "hermes")
    return os.path.join(os.path.expanduser("~"), ".hermes")


def _db_path():
    override = os.environ.get("BH_LEASE_DB")
    if override:
        return override
    return os.path.join(_hermes_home(), "state", "bhkit-lease.sqlite")


def _cdp_http():
    return (
        os.environ.get("BH_CDP_URL")
        or os.environ.get("BU_CDP_URL")
        or "http://127.0.0.1:9222"
    ).rstrip("/")


def _browser_instance():
    """UUID of the browser process behind the CDP endpoint (§6.1).

    Falls back to a deterministic ``unreachable:<cdp>`` tag when /json/version
    cannot be fetched (offline lease tests, dead browser) so the store still
    works — leases just key under the fallback instance consistently.
    """
    cdp = _cdp_http()
    try:
        with urllib.request.urlopen(cdp + "/json/version", timeout=1.5) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        ws = str(data.get("webSocketDebuggerUrl") or "")
        m = re.search(
            r"/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\b",
            ws,
        )
        if m:
            return m.group(1)
        if ws:
            return ws
    except Exception:
        pass
    return "unreachable:" + cdp


_RUN_ID = None


def _run_id():
    """Process run id: env BH_RUN_ID else ``host:pid:uuid8`` (stable per process).

    MUST be stable: lease_acquire/lease_hold/lease_renew compare owner_run_id
    for same-owner depth sharing — a fresh uuid per call would make every
    acquire look like a different owner (conflict on re-entry)."""
    global _RUN_ID
    rid = os.environ.get("BH_RUN_ID")
    if rid:
        return rid
    if _RUN_ID is None:
        _RUN_ID = "%s:%d:%s" % (
            socket.gethostname(), os.getpid(), uuid.uuid4().hex[:8]
        )
    return _RUN_ID


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS leases("
    " instance TEXT NOT NULL,"
    " target_id TEXT NOT NULL,"
    " epoch INTEGER NOT NULL,"
    " owner_run_id TEXT NOT NULL,"
    " expires_at REAL NOT NULL,"
    " depth INTEGER NOT NULL DEFAULT 1,"
    " created_at REAL NOT NULL,"
    # Last proven-live instant (T-252): acquire stamps it, lease_renew and
    # same-owner re-acquire refresh it. The GC horizon clamps from THIS,
    # not created_at — a lease held across renewals must not read as dead
    # just because acquisition is > _TTL_MAX old. Nullable so hand-built
    # rows stay valid; reads COALESCE to created_at.
    " renewed_at REAL,"
    " PRIMARY KEY (instance, target_id));"
    "CREATE TABLE IF NOT EXISTS lease_epochs("
    " id INTEGER PRIMARY KEY AUTOINCREMENT);"
    # Deploy registry (T-219a): one row per live process using a release, so
    # the deployer can refuse to GC a release dir that still has live pids.
    "CREATE TABLE IF NOT EXISTS registry("
    " pid INTEGER PRIMARY KEY,"
    " version TEXT,"
    " release_dir TEXT,"
    " heartbeat REAL NOT NULL,"
    " started_at REAL NOT NULL);"
)


def _connect():
    path = _db_path()
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    con = sqlite3.connect(path, timeout=10.0)
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=10000")
        con.executescript(_SCHEMA)
        # Additive schema migration: old installs (user_version 0) gain the
        # registry table via the IF NOT EXISTS DDL above, then the version
        # stamp catches up. Never lowers an existing (newer) stamp.
        row = con.execute("PRAGMA user_version").fetchone()
        if row is not None and int(row[0]) < SCHEMA_VERSION:
            # v2 -> v3 (T-252): leases gains renewed_at. Backfill from
            # created_at — a migrated lease must neither fail open (read
            # artificially dead) nor fabricate a younger live-proof than
            # the data holds.
            cols = {r[1] for r in con.execute("PRAGMA table_info(leases)")}
            if "renewed_at" not in cols:
                con.execute(
                    "ALTER TABLE leases ADD COLUMN renewed_at REAL")
                con.execute(
                    "UPDATE leases SET renewed_at=created_at")
            con.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
            con.commit()
    except Exception:
        con.close()
        raise
    return con


# --- deploy registry (T-219a) -------------------------------------------------
# Keyed by pid: {pid, version, release_dir, heartbeat, started_at}. Register on
# lease acquire, refresh heartbeat on renew, deregister on release when the pid
# holds no remaining live lease. The deployer consults ``release_in_use`` so a
# release dir with live pids is never GC'd (D-019).


# Clock-skew bound for registry time data (T-246). There is no heartbeat
# daemon — expiry is TTL-based — so a registry row's "still possibly active"
# horizon is derived from the leases attributable to its pid, not from a
# fixed freshness constant. ``_CLOCK_SKEW`` is only a consistency bound:
# a heartbeat more than this far in the future is corrupt data (clock jump,
# sleep/resume, cross-namespace write), not "fresh" — the row is kept as
# indeterminate (reason ``clock_skew``). For a provably dead pid the row is
# "over" only once ``now`` passes BOTH ``heartbeat + _CLOCK_SKEW`` AND the
# latest clamped ``expires_at`` of every lease attributable to that pid.
_CLOCK_SKEW = 300.0


def _self_release():
    """``(version, release_dir)`` this process is running from — best effort.

    In a package context the values come from ``runtime.release_info()`` (the
    imported bhkit's own version + release dir when it lives in a deploy
    layout). Standalone (`python lease.py` / spec-loaded) falls back to env
    overrides ``BH_VERSION`` / ``BH_RELEASE_DIR``; either may stay None —
    registry rows tolerate nulls, ``release_in_use`` just won't match them.
    """
    ver = rel = None
    try:
        from . import runtime  # package context only
        info = runtime.release_info()
        ver, rel = info.get("version"), info.get("release_dir")
    except Exception:
        pass
    if ver is None:
        ver = os.environ.get("BH_VERSION")
    if rel is None:
        rel = os.environ.get("BH_RELEASE_DIR")
    return ver, rel


def registry_register(version=None, release_dir=None, pid=None):
    """Upsert this pid's registry row (called from ``lease_acquire``).

    ``heartbeat`` refreshes every call; ``started_at`` keeps the first
    registration time. ``{ok, pid, version, release_dir}``.
    """
    pid = os.getpid() if pid is None else int(pid)
    if version is None or release_dir is None:
        ver, rel = _self_release()
        if version is None:
            version = ver
        if release_dir is None:
            release_dir = rel
    now = time.time()
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO registry(pid,version,release_dir,heartbeat,started_at)"
            " VALUES(?,?,?,?,?)"
            " ON CONFLICT(pid) DO UPDATE SET"
            " version=COALESCE(excluded.version, registry.version),"
            " release_dir=COALESCE(excluded.release_dir,"
            " registry.release_dir),"
            " heartbeat=excluded.heartbeat",
            (pid, version, release_dir, now, now),
        )
        con.commit()
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        con.close()
    return {"ok": True, "pid": pid, "version": version,
            "release_dir": release_dir, "heartbeat": now}


def registry_heartbeat(pid=None):
    """Touch this pid's heartbeat (called from ``lease_renew``)."""
    pid = os.getpid() if pid is None else int(pid)
    now = time.time()
    con = _connect()
    try:
        con.execute(
            "UPDATE registry SET heartbeat=? WHERE pid=?", (now, pid)
        )
        con.commit()
    finally:
        con.close()
    return {"ok": True, "pid": pid, "heartbeat": now}


def registry_deregister(pid=None):
    """Drop this pid's registry row. Idempotent — ``{ok, removed}``."""
    pid = os.getpid() if pid is None else int(pid)
    con = _connect()
    try:
        cur = con.execute("DELETE FROM registry WHERE pid=?", (pid,))
        con.commit()
        removed = cur.rowcount > 0
    finally:
        con.close()
    return {"ok": True, "removed": removed}


def _registry_release_if_idle(con, pid):
    """Inside a release txn: drop the pid's registry row when no live lease
    can be attributed to it; else just refresh the heartbeat.

    Fail closed (T-244): attribution parses ``owner_run_id`` as
    ``host:pid:tail``. A live lease whose run id does not parse (custom
    run ids) may still belong to this process — the row is kept, and its
    heartbeat refreshed, rather than dropped while the pid is provably
    not idle."""
    now = time.time()
    rid = os.environ.get("BH_RUN_ID")
    host = socket.gethostname().lower()
    rows = con.execute(
        "SELECT owner_run_id FROM leases WHERE expires_at>?", (now,)
    ).fetchall()
    live = False
    for (owner,) in rows:
        if rid and owner == rid:
            live = True
            break
        parsed = _run_id_pid(owner)
        if parsed is None or parsed == (host, pid):
            live = True
            break
    if live:
        con.execute("UPDATE registry SET heartbeat=? WHERE pid=?", (now, pid))
    else:
        con.execute("DELETE FROM registry WHERE pid=?", (pid,))


def registry_snapshot():
    """Read-only registry listing: ``{registry: [...], count: n}``.

    Each row gains ``age`` (s since heartbeat) and ``alive`` (pid liveness,
    best-effort same-host check — the deployer's "still live per the
    registry" signal).
    """
    now = time.time()
    con = _connect()
    try:
        rows = con.execute(
            "SELECT pid,version,release_dir,heartbeat,started_at"
            " FROM registry ORDER BY pid"
        ).fetchall()
    finally:
        con.close()
    reg = [
        {
            "pid": r[0],
            "version": r[1],
            "release_dir": r[2],
            "heartbeat": r[3],
            "started_at": r[4],
            "age": round(now - r[3], 3),
            "alive": _pid_alive(r[0]),
        }
        for r in rows
    ]
    return {"registry": reg, "count": len(reg)}


def _lease_rows(con):
    """All lease rows as ``(owner_run_id, expires_at, live_at)``.

    ``live_at`` is the most recent instant the lease provably existed:
    ``created_at`` for a never-renewed lease, ``renewed_at`` once the
    owner renewed — the GC horizon anchors at the latest proof of life,
    never earlier (``MAX`` resists a forged-past renewed_at).

    A registry-only DB (hand-built or pre-lease schema) has no ``leases``
    table — that reads as "no leases", not "unreadable".
    """
    try:
        return con.execute(
            "SELECT owner_run_id, expires_at,"
            " MAX(created_at, COALESCE(renewed_at, created_at))"
            " FROM leases"
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return []
        raise


def _lease_horizon(expires_at, live_at, now):
    """Latest instant a lease can still be live, clamped to the TTL ceiling.

    ``expires_at`` is untrusted input: a row edited to ``now + 10*_TTL_MAX``
    must not pin a release dir. The clamp anchors at ``live_at`` — the
    last instant the lease provably lived (``created_at``, or
    ``renewed_at`` once renewed) — with the SAME ``_TTL_MAX`` bound
    ``lease_acquire`` enforces, so it can never cut a legitimately held
    lease. Unparseable times cannot prove the past — treated as still
    live (keep).
    """
    try:
        exp = float(expires_at)
        liv = float(live_at)
    except (TypeError, ValueError):
        return now + _TTL_MAX
    return min(exp, min(liv, now) + _TTL_MAX)


def _get_long_path_name(path):
    """Expand 8.3 short names via GetLongPathNameW; ``None`` otherwise."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(32767)
        n = ctypes.windll.kernel32.GetLongPathNameW(path, buf, len(buf))
        if 0 < n < len(buf):
            return buf.value
    except Exception:
        pass
    return None


def _canonical_dir(path):
    r"""Canonical spelling for release_dir identity (T-263).

    ``normcase(realpath(...))`` plus ``\\?\`` stripping and 8.3 expansion
    on Windows. Without it the same dir spelled under an 8.3 alias,
    different case, or extended-length prefix compares unequal — a live
    registry row goes invisible and GC deletes a release a live pid still
    holds. This only widens matches; every "unknown" still keeps the dir.
    """
    p = os.path.realpath(str(path))
    if p[:4] == "\\\\?\\":
        p = p[4:]
        if p[:4].lower() == "unc\\":
            p = "\\\\" + p[4:]
    long = _get_long_path_name(p)
    if long is not None:
        p = long
    return os.path.normcase(p)


def release_in_use(release_dir):
    """Is ``release_dir`` still used — provably?

    ``{in_use, pids, release_dir, reason}``. A dir is collectable only when
    ALL THREE are proven (T-246): (a) no live pid is registered for it,
    (b) no still-valid lease could belong to a live pid, and (c) the time
    data read is consistent (no heartbeat beyond ``_CLOCK_SKEW`` into the
    future). Every "unknown" keeps the dir:

    - pid alive -> keep (``alive``); pid plausible + liveness "dead" -> the
      row is "over" only once ``now`` passes ``heartbeat + _CLOCK_SKEW`` AND
      the latest clamped ``expires_at`` of every lease attributable to that
      pid (no attributable lease -> heartbeat bound alone);
    - heartbeat ``> now + _CLOCK_SKEW`` -> corrupt data -> keep
      (``clock_skew``) — never a permanent pin, never a delete;
    - pid failing ``_pid_plausible`` (odd on Windows, <= 0, beyond pid_max,
      unparseable) -> ``unknown`` -> keep: an invalid pid earns no
      heartbeat trust but is never concluded dead, so it can only slow GC,
      never speed it up;
    - a live lease unattributable to a pid, or attributable to a pid with
      no registry row pointing elsewhere -> keep (``lease-*``).

    Fail closed: a registry that cannot be read — missing, corrupt,
    locked, or unwritable — cannot prove the dir idle, so it reports
    ``in_use`` rather than let the deployer GC a live dir.
    """
    target = _canonical_dir(release_dir)
    unreadable = {"in_use": True, "pids": [],
                  "release_dir": str(release_dir),
                  "reason": "registry-unreadable"}
    try:
        if not os.path.isfile(_db_path()):
            return unreadable
        con = _connect()
        try:
            rows = con.execute(
                "SELECT pid,release_dir,heartbeat FROM registry"
            ).fetchall()
            leases = _lease_rows(con)
        finally:
            con.close()
        now = time.time()
        # pid -> furthest clamped lease horizon. The registry is host-blind
        # (pid PRIMARY KEY), so a lease attributable to pid N on ANY host
        # may belong to the process that wrote registry row N.
        horizon = {}
        live_leases = []
        for owner, exp, liv in leases:
            hz = _lease_horizon(exp, liv, now)
            parsed = _run_id_pid(owner)
            if parsed is not None and hz > horizon.get(parsed[1],
                                                     float("-inf")):
                horizon[parsed[1]] = hz
            live_leases.append((parsed, hz))
        # pid -> registered release_dirs, for the "provably elsewhere" check
        pid_dirs = {}
        for pid, rel, _heartbeat in rows:
            pid_dirs.setdefault(pid, []).append(rel)

        live = set()
        reasons = set()
        for pid, rel, heartbeat in rows:
            if not rel or _canonical_dir(rel) != target:
                continue
            try:
                hb = float(heartbeat or 0)
            except (TypeError, ValueError):
                raise  # corrupt time data -> unreadable -> keep
            if hb > now + _CLOCK_SKEW:
                live.add(pid)
                reasons.add("clock_skew")
            elif not _pid_plausible(pid):
                live.add(pid)
                reasons.add("unknown-pid")
            elif _pid_alive(pid):
                live.add(pid)
                reasons.add("alive")
            else:
                hz = horizon.get(int(pid))
                if now > hb + _CLOCK_SKEW and (hz is None or now > hz):
                    continue  # provably over: dead pid, consistent data
                live.add(pid)
                reasons.add("active")
        if not live:
            # (b) no registry row blocks — but a still-valid lease could
            # belong to a live pid that never registered (register() is
            # best-effort) or registered a different release.
            for parsed, hz in live_leases:
                if hz <= now:
                    continue
                if parsed is None:
                    reasons.add("lease-unattributed")
                    break
                owner_pid = parsed[1]
                elsewhere = any(
                    r and _canonical_dir(r) != target
                    for r in pid_dirs.get(owner_pid, ()))
                if not elsewhere:
                    live.add(owner_pid)
                    reasons.add("lease-active")
                    break
        reason = None
        if reasons:
            reason = ("clock_skew" if "clock_skew" in reasons
                      else "+".join(sorted(reasons)))
        return {"in_use": bool(reasons), "pids": sorted(live),
                "release_dir": str(release_dir), "reason": reason}
    except Exception:
        return unreadable


def _acquire_once(instance, target_id, run_id, ttl):
    """Single-shot acquire inside BEGIN IMMEDIATE. Returns the result dict."""
    now = time.time()
    expires = now + float(ttl)
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT epoch, owner_run_id, expires_at, depth FROM leases"
            " WHERE instance=? AND target_id=?",
            (instance, target_id),
        ).fetchone()
        if row is not None and row[2] > now:
            if row[1] == run_id:
                # Same owner re-entering (e.g. lease_hold + a guarded action
                # inside it): share the epoch, count depth so the inner
                # release does not drop the outer hold, refresh expiry.
                con.execute(
                    "UPDATE leases SET expires_at=?, renewed_at=?,"
                    " depth=depth+1 WHERE instance=? AND target_id=?",
                    (expires, now, instance, target_id),
                )
                con.commit()
                return {
                    "ok": True,
                    "epoch": row[0],
                    "owner_run_id": run_id,
                    "expires_at": expires,
                }
            con.commit()
            return {
                "ok": False,
                "outcome": "LEASE_CONFLICT",
                "owner_run_id": row[1],
                "expires_at": row[2],
            }
        cur = con.execute("INSERT INTO lease_epochs DEFAULT VALUES")
        epoch = int(cur.lastrowid)
        con.execute(
            "INSERT INTO leases(instance,target_id,epoch,owner_run_id,"
            "expires_at,depth,created_at,renewed_at) VALUES(?,?,?,?,?,1,?,?)"
            " ON CONFLICT(instance,target_id) DO UPDATE SET"
            " epoch=excluded.epoch, owner_run_id=excluded.owner_run_id,"
            " expires_at=excluded.expires_at, depth=1,"
            " created_at=excluded.created_at,"
            " renewed_at=excluded.renewed_at",
            (instance, target_id, epoch, run_id, expires, now, now),
        )
        con.commit()
        return {
            "ok": True,
            "epoch": epoch,
            "owner_run_id": run_id,
            "expires_at": expires,
        }
    except sqlite3.OperationalError as exc:
        try:
            con.rollback()
        except Exception:
            pass
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return {"ok": False, "outcome": "LEASE_BUSY"}
        raise
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        con.close()


def lease_acquire(target_id, run_id=None, ttl=15.0, wait=0.0):
    """Acquire the exclusive lease on ``(browser_instance, target_id)``.

    ok → ``{ok: True, epoch, owner_run_id, expires_at}``.
    Held by a live owner and ``wait`` exhausted →
    ``{ok: False, outcome: "LEASE_CONFLICT", owner_run_id, expires_at}``.
    ``run_id`` defaults to the process run id (env ``BH_RUN_ID`` else
    ``host:pid:uuid8``). ``wait`` seconds of retry before reporting conflict.
    ``ttl > _TTL_MAX`` is refused up front (``TTL_TOO_LARGE``) — liveness is
    TTL-derived, so an unbounded ttl could pin a release dir indefinitely.
    """
    if float(ttl) > _TTL_MAX:
        return {"ok": False, "outcome": "TTL_TOO_LARGE"}
    run_id = run_id or _run_id()
    # T-219a registry: a process acquiring a lease is running a release —
    # register BEFORE the attempt so a contender waiting in the retry loop
    # still counts as a live pid for deploy GC. Registration failures must
    # never block the lease path.
    try:
        registry_register()
    except Exception:
        pass
    instance = _browser_instance()
    deadline = time.time() + max(0.0, float(wait))
    while True:
        res = _acquire_once(instance, target_id, run_id, ttl)
        if res.get("ok") or time.time() >= deadline:
            return res
        time.sleep(0.05)


def lease_renew(epoch, ttl=15.0):
    """Extend a held lease. ``{ok: True, expires_at}`` or
    ``{ok: False, outcome: "LEASE_LOST"}`` when expired/replaced/released."""
    now = time.time()
    expires = now + float(ttl)
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT expires_at FROM leases WHERE epoch=?", (int(epoch),)
        ).fetchone()
        if row is None or row[0] <= now:
            con.commit()
            return {"ok": False, "outcome": "LEASE_LOST"}
        con.execute(
            "UPDATE leases SET expires_at=?, renewed_at=? WHERE epoch=?",
            (expires, now, int(epoch)),
        )
        con.execute(
            "UPDATE registry SET heartbeat=? WHERE pid=?",
            (time.time(), os.getpid()),
        )
        con.commit()
        return {"ok": True, "expires_at": expires}
    except sqlite3.OperationalError as exc:
        try:
            con.rollback()
        except Exception:
            pass
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return {"ok": False, "outcome": "LEASE_BUSY"}
        raise
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        con.close()


def lease_release(epoch):
    """Release a lease. Idempotent — ``{ok: bool, released: bool}``.

    ``released`` is True only when this call dropped the last hold (depth
    accounting keeps outer ``lease_hold`` scopes alive across nested
    same-owner acquires).
    """
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT depth FROM leases WHERE epoch=?", (int(epoch),)
        ).fetchone()
        if row is None:
            con.commit()
            return {"ok": True, "released": False}
        if row[0] > 1:
            con.execute(
                "UPDATE leases SET depth=depth-1 WHERE epoch=?", (int(epoch),)
            )
            con.commit()
            return {"ok": True, "released": False}
        con.execute("DELETE FROM leases WHERE epoch=?", (int(epoch),))
        _registry_release_if_idle(con, os.getpid())
        con.commit()
        return {"ok": True, "released": True}
    except sqlite3.OperationalError as exc:
        try:
            con.rollback()
        except Exception:
            pass
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return {"ok": False, "outcome": "LEASE_BUSY"}
        raise
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        con.close()


def lease_status(target_id=None):
    """Diagnostic listing of leases (``{leases: [...], count: n}``)."""
    now = time.time()
    con = _connect()
    try:
        if target_id is None:
            rows = con.execute(
                "SELECT instance,target_id,epoch,owner_run_id,expires_at,depth"
                " FROM leases ORDER BY instance,target_id"
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT instance,target_id,epoch,owner_run_id,expires_at,depth"
                " FROM leases WHERE target_id=? ORDER BY instance",
                (target_id,),
            ).fetchall()
    finally:
        con.close()
    leases = [
        {
            "instance": r[0],
            "target_id": r[1],
            "epoch": r[2],
            "owner_run_id": r[3],
            "expires_at": r[4],
            "depth": r[5],
            "expired": r[4] <= now,
        }
        for r in rows
    ]
    return {"leases": leases, "count": len(leases)}


def _pid_alive(pid):
    """Best-effort liveness check for a same-host pid (lease_gc orphans)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return True  # unparseable owner -> assume alive (conservative)
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not h:
                if ctypes.windll.kernel32.GetLastError() == 5:
                    return True
                return False
            try:
                code = ctypes.c_ulong(0)
                ok = ctypes.windll.kernel32.GetExitCodeProcess(
                    h, ctypes.byref(code)
                )
                return bool(ok) and code.value == 259  # STILL_ACTIVE
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            return True  # cannot determine -> do not drop
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _pid_plausible(pid):
    """Could ``pid`` be a real process id on this platform?

    A registry row whose pid could never exist is forged/corrupt data —
    trusting its heartbeat would let a fake row pin a release dir
    forever. Windows pids are always even and below 2**31; POSIX pids are
    bounded by pid_max (<= 2**22 on Linux).
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        return pid % 2 == 0
    return pid <= 4194304


def _run_id_pid(owner_run_id):
    """Parse a ``host:pid:tail`` run id -> ``(host_lower, pid_int)``.

    ``None`` when the run id cannot be attributed to a pid (custom run
    ids, malformed or non-positive pids) — an unattributable live lease
    cannot prove any particular process idle.

    Parses LEFT to right: the host component can never contain a colon,
    but the tail may (``host:1234:17:worker``). ``rsplit`` would read the
    tail's last segment as the pid — attributing the lease to a pid that
    is not the owner's, which is the fail-OPEN direction for
    ``_registry_release_if_idle`` (its row gets deleted while it lives).
    """
    try:
        host, pid_s, _tail = str(owner_run_id).split(":", 2)
        pid = int(pid_s)
    except (TypeError, ValueError):
        return None
    if not host or pid <= 0:
        return None
    return host.lower(), pid


def _orphaned(owner_run_id):
    """owner_run_id ``host:pid:hex`` on THIS host whose pid is dead."""
    try:
        host, pid, _tail = str(owner_run_id).split(":", 2)
    except ValueError:
        return False
    if host.lower() != socket.gethostname().lower():
        return False
    return not _pid_alive(pid)


def lease_gc():
    """Drop expired leases + orphans of dead same-host pids. ``{dropped: n}``."""
    now = time.time()
    con = _connect()
    try:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            "SELECT epoch, owner_run_id, expires_at FROM leases"
        ).fetchall()
        doomed = [
            r[0]
            for r in rows
            if r[2] <= now or _orphaned(r[1])
        ]
        for epoch in doomed:
            con.execute("DELETE FROM leases WHERE epoch=?", (epoch,))
        con.commit()
    except sqlite3.OperationalError as exc:
        try:
            con.rollback()
        except Exception:
            pass
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return {"dropped": 0, "outcome": "LEASE_BUSY"}
        raise
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        con.close()
    return {"dropped": len(doomed)}


@contextlib.contextmanager
def lease_hold(target_id, ttl=15.0, wait=0.0):
    """Context manager: acquire → yield epoch → release in finally.

    Yields the integer ``epoch`` on success, ``None`` when the lease could
    not be acquired within ``wait`` (check the yield value; conflict details
    via ``lease_status``/``lease_acquire``).
    """
    res = lease_acquire(target_id, ttl=ttl, wait=wait)
    epoch = res.get("epoch") if res.get("ok") else None
    try:
        yield epoch
    finally:
        if epoch is not None:
            lease_release(epoch)


def selftest_cases():
    """l1..l6 lease cases — offline (temp BH_LEASE_DB, no browser/CDP)."""
    import tempfile

    def _tmpdb():
        d = tempfile.mkdtemp(prefix="bhkit-lease-test-")
        return os.path.join(d, "lease.sqlite")

    def _with_db(fn):
        old = os.environ.get("BH_LEASE_DB")
        os.environ["BH_LEASE_DB"] = _tmpdb()
        try:
            fn()
        finally:
            if old is None:
                os.environ.pop("BH_LEASE_DB", None)
            else:
                os.environ["BH_LEASE_DB"] = old

    def l1_acquire_release():
        def go():
            t = "l1-tab"
            r1 = lease_acquire(t, run_id="l1-a", ttl=30)
            assert r1["ok"] is True, r1
            assert isinstance(r1["epoch"], int) and r1["epoch"] >= 1, r1
            assert r1["owner_run_id"] == "l1-a", r1
            assert r1["expires_at"] > time.time(), r1
            rel = lease_release(r1["epoch"])
            assert rel == {"ok": True, "released": True}, rel
            assert lease_status(t)["count"] == 0
            # idempotent release of the same epoch
            rel2 = lease_release(r1["epoch"])
            assert rel2["released"] is False, rel2
            r2 = lease_acquire(t, run_id="l1-a", ttl=30)
            assert r2["ok"] and r2["epoch"] > r1["epoch"], (r1, r2)
            lease_release(r2["epoch"])
        _with_db(go)

    def l2_conflict_wait():
        def go():
            t = "l2-tab"
            a = lease_acquire(t, run_id="l2-a", ttl=30)
            assert a["ok"], a
            b = lease_acquire(t, run_id="l2-b", ttl=30, wait=0)
            assert b["ok"] is False, b
            assert b["outcome"] == "LEASE_CONFLICT", b
            assert b["owner_run_id"] == "l2-a", b
            assert b["expires_at"] == a["expires_at"], b
            # wait>0 still conflicts while the owner is live
            t0 = time.time()
            b2 = lease_acquire(t, run_id="l2-b", ttl=30, wait=0.4)
            assert b2["ok"] is False and b2["outcome"] == "LEASE_CONFLICT", b2
            assert time.time() - t0 >= 0.35, "wait not honoured"
            lease_release(a["epoch"])
            b3 = lease_acquire(t, run_id="l2-b", ttl=30, wait=1)
            assert b3["ok"] is True, b3
            lease_release(b3["epoch"])
        _with_db(go)

    def l3_ttl_expiry_takeover():
        def go():
            t = "l3-tab"
            a = lease_acquire(t, run_id="l3-a", ttl=0.3)
            assert a["ok"], a
            time.sleep(0.5)
            b = lease_acquire(t, run_id="l3-b", ttl=30, wait=0)
            assert b["ok"] is True, b  # expired lease is not exclusive
            assert b["epoch"] > a["epoch"], (a, b)
            assert b["owner_run_id"] == "l3-b", b
            lease_release(b["epoch"])
        _with_db(go)

    def l4_renew_and_lost():
        def go():
            t = "l4-tab"
            a = lease_acquire(t, run_id="l4-a", ttl=30)
            rn = lease_renew(a["epoch"], ttl=30)
            assert rn["ok"] is True and rn["expires_at"] > time.time(), rn
            lease_release(a["epoch"])
            lost = lease_renew(a["epoch"], ttl=30)
            assert lost["ok"] is False and lost["outcome"] == "LEASE_LOST", lost
            # expired lease -> LEASE_LOST on renew
            b = lease_acquire(t, run_id="l4-b", ttl=0.2)
            time.sleep(0.4)
            lost2 = lease_renew(b["epoch"], ttl=30)
            assert lost2["ok"] is False and lost2["outcome"] == "LEASE_LOST", lost2
            lease_gc()
        _with_db(go)

    def l5_gc_orphan_and_expired():
        def go():
            t = "l5-tab"
            # a genuinely dead pid on this host -> orphan row. Windows reuses
            # pids quickly, so verify deadness and fall back to an invalid pid.
            dead_pid = None
            try:
                import subprocess
                import sys as _sys

                proc = subprocess.Popen(
                    [_sys.executable, "-c", "pass"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                proc.wait(timeout=10)
                if not _pid_alive(proc.pid):
                    dead_pid = proc.pid
            except Exception:
                pass
            if dead_pid is None:
                dead_pid = 2147483647  # invalid pid -> certainly dead
            host = socket.gethostname()
            orphan = lease_acquire(
                t, run_id="%s:%d:deadbeef" % (host, dead_pid), ttl=300
            )
            assert orphan["ok"], orphan
            # an expired row from a live pid
            exp = lease_acquire("l5-tab2", run_id="l5-live", ttl=0.15)
            assert exp["ok"], exp
            time.sleep(0.3)
            gc = lease_gc()
            assert gc["dropped"] >= 2, gc
            assert lease_status()["count"] == 0, lease_status()
            # orphan epoch is never honored: a fresh acquire succeeds
            ok = lease_acquire(t, run_id="l5-new", ttl=30, wait=1)
            assert ok["ok"] is True and ok["epoch"] != orphan["epoch"], (ok, orphan)
            lease_release(ok["epoch"])
        _with_db(go)

    def l6_hold_context_manager():
        def go():
            t = "l6-tab"
            with lease_hold(t, ttl=10, wait=1) as ep:
                assert isinstance(ep, int) and ep >= 1, ep
                # same-owner nested acquire shares the epoch (depth)
                nested = lease_acquire(t, run_id=_run_id(), ttl=10, wait=0)
                assert nested["ok"] and nested["epoch"] == ep, nested
                # a different owner conflicts while the hold lives
                other = lease_acquire(t, run_id="l6-other", ttl=10, wait=0)
                assert other["ok"] is False
                assert other["outcome"] == "LEASE_CONFLICT", other
                lease_release(nested["epoch"])  # depth-- : hold survives
            assert lease_status(t)["count"] == 0, lease_status(t)
            # conflict path yields None
            blocker = lease_acquire(t, run_id="l6-blocker", ttl=10)
            assert blocker["ok"], blocker
            try:
                with lease_hold(t, ttl=10, wait=0) as ep2:
                    assert ep2 is None, ep2
            finally:
                lease_release(blocker["epoch"])
            assert lease_status(t)["count"] == 0
        _with_db(go)

    def l7_registry_lifecycle():
        def go():
            t = "l7-tab"
            # acquire registers the pid; renew refreshes heartbeat; release
            # deregisters when no live lease remains.
            assert registry_snapshot()["count"] == 0
            a = lease_acquire(t, run_id=None, ttl=30)
            assert a["ok"], a
            snap = registry_snapshot()
            assert snap["count"] == 1, snap
            row = snap["registry"][0]
            assert row["pid"] == os.getpid(), row
            assert row["alive"] is True, row
            hb0 = row["heartbeat"]
            time.sleep(0.02)
            lease_renew(a["epoch"], ttl=30)
            snap2 = registry_snapshot()
            assert snap2["registry"][0]["heartbeat"] > hb0, snap2
            rel = lease_release(a["epoch"])
            assert rel["released"] is True, rel
            assert registry_snapshot()["count"] == 0, registry_snapshot()
            # release_in_use: a live registered pid blocks, a dead one doesn't
            registry_register(version="9.9.9-test", release_dir="X:\\nope")
            snap3 = registry_snapshot()
            assert snap3["registry"][0]["version"] == "9.9.9-test", snap3
            res = release_in_use("X:\\nope")
            assert res["in_use"] is True and res["pids"] == [os.getpid()], res
            registry_deregister()
            assert release_in_use("X:\\nope")["in_use"] is False
            # schema stamp migrated
            con = _connect()
            try:
                uv = con.execute("PRAGMA user_version").fetchone()[0]
            finally:
                con.close()
            assert int(uv) >= SCHEMA_VERSION, uv
        _with_db(go)

    return {
        "l1_lease_acquire_release": l1_acquire_release,
        "l2_lease_conflict_wait": l2_conflict_wait,
        "l3_lease_ttl_takeover": l3_ttl_expiry_takeover,
        "l4_lease_renew_lost": l4_renew_and_lost,
        "l5_lease_gc_orphan": l5_gc_orphan_and_expired,
        "l6_lease_hold_ctx": l6_hold_context_manager,
        "l7_registry_lifecycle": l7_registry_lifecycle,
    }


def _release_in_use_verdict(release_dir):
    """``--verdict-token`` mode (T-245): positive collectable signal only.

    Exit 10 + ``{"verdict":"collectable","release_dir":<abspath>}`` ONLY
    when the registry proves the dir idle. Every other outcome — in use,
    unreadable registry, bad args, an internal error — prints a
    ``{"verdict":"keep","reason":...}`` line and exits 0. Exit 1 is never a
    verdict in this mode: nothing but 10 may be read as "delete".
    """
    target = os.path.normpath(os.path.abspath(str(release_dir)))
    try:
        res = release_in_use(release_dir)
    except Exception as exc:
        print(json.dumps({"verdict": "keep", "reason": "error:%s" % exc,
                          "release_dir": target}, sort_keys=True))
        return 0
    if res["in_use"]:
        reason = "in-use" if res["pids"] else "registry-unreadable"
        print(json.dumps({"verdict": "keep", "reason": reason,
                          "pids": res["pids"], "release_dir": target},
                         sort_keys=True))
        return 0
    print(json.dumps({"verdict": "collectable", "release_dir": target},
                     sort_keys=True))
    return 10


def _main(argv=None):
    """Standalone CLI — ``python path/to/lease.py <cmd>`` (installer-side).

    lease.py has no relative imports precisely so it can run outside the
    package (the deployer cannot ``import bhkit`` mid-flip — the shim may be
    pointing at a release that does not exist yet).
    """
    import argparse
    import sys

    ap = argparse.ArgumentParser(prog="bhkit.lease")
    ap.add_argument("--db", default=None,
                    help="lease DB path (else BH_LEASE_DB / HERMES_HOME)")
    ap.add_argument("--verdict-token", action="store_true",
                    help="release-in-use: positive collectable verdict "
                         "(exit 10 + JSON) instead of the 0/1 contract")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("registry-snapshot",
                   help="print the deploy registry as JSON")
    riu = sub.add_parser(
        "release-in-use",
        help="exit 0 when <release_dir> has a live registered pid, else 1")
    riu.add_argument("release_dir")
    args = ap.parse_args(argv)
    if args.db:
        os.environ["BH_LEASE_DB"] = args.db
    if args.cmd == "registry-snapshot":
        print(json.dumps(registry_snapshot(), indent=1, sort_keys=True))
        return 0
    if args.cmd == "release-in-use":
        if args.verdict_token:
            return _release_in_use_verdict(args.release_dir)
        res = release_in_use(args.release_dir)
        print(json.dumps(res, sort_keys=True))
        return 0 if res["in_use"] else 1
    return 2


if __name__ == "__main__":
    import sys as _sys
    _sys.exit(_main())
