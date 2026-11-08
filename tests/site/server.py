"""T-215 fixture server — stdlib-only, deterministic (INTERFACES.md §5.1/§5.3).

Two ThreadingHTTPServer instances in ONE process:
  - <port>         : site root (/ -> index.html, frames, downloads, api, upload, fixtures)
  - <partner-port> : partner server (/partner.html, /partner-inner) for the cross-origin iframe

Defaults are the contract ports 8811/8812; a worktree lane runs
`python tests/site/server.py --port 8813 --partner-port 8814`. Loud failure if a
port is occupied (no silent fallback). Prints "LISTENING <port>/<partner>" once
both are bound.
"""
import json
import os
import re
import socket
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class ExclusiveHTTPServer(ThreadingHTTPServer):
    """Windows lets several processes bind 127.0.0.1:<port> when SO_REUSEADDR is
    set, so a stale fixture server can silently serve an old build and poison a
    benchmark run. Refuse to share the port instead."""

    allow_reuse_address = False

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return  # a benchmark run closing its page mid-request is normal
        super().handle_error(request, client_address)
from urllib.parse import urlparse, parse_qs

from state import Store, RecordNotFound, ValidationError

ROOT = __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0]  # tests/site/

STORE = Store()

CSV_BODY = "id,name,value\n1,alpha,10\n2,beta,20\n3,gamma,30\n"

# T-215 fixture pages (INTERFACES §5.3), served by the site server.
FIXTURE_PAGES = {
    "/forms": "fixtures/forms.html",
    "/dynamic": "fixtures/dynamic.html",
    "/frames": "fixtures/frames.html",
    "/ops": "fixtures/ops.html",
    "/visual": "fixtures/visual.html",
    "/concurrency": "fixtures/concurrency.html",
    "/inner": "fixtures/inner.html",
}

# T-215 partner pages (cross-origin), served by the partner server.
PARTNER_PAGES = {
    "/": "partner.html",
    "/partner.html": "partner.html",
    "/partner-inner": "fixtures/partner-inner.html",
}

# Set in main() from --partner-port so /frames can point #f-cross at it.
PARTNER_ORIGIN = ["http://127.0.0.1:8812"]

RECORD_RE = re.compile(r"^/api/records/([A-Za-z0-9_.-]+)$")


def _read(rel):
    with open(ROOT + "\\" + rel.replace("/", "\\"), "rb") as f:
        return f.read()


def report_csv():
    """Deterministic CSV built from the current (seeded) records."""
    snap = STORE.snapshot()
    lines = ["id,title,amount,status"]
    for r in snap["records"]:
        lines.append("%s,%s,%s,%s" % (r["id"], r["title"], r["amount"], r["status"]))
    return "\n".join(lines) + "\n"


def parse_multipart(body, content_type):
    """Minimal stdlib multipart/form-data parser -> {name: str|{filename,data}}."""
    m = re.search(r'boundary="?([^";]+)"?', content_type or "")
    if not m:
        return {}
    boundary = ("--" + m.group(1)).encode("utf-8")
    fields = {}
    for part in body.split(boundary):
        if not part or part in (b"--\r\n", b"--"):
            continue
        head, sep, data = part.partition(b"\r\n\r\n")
        if not sep:
            continue
        headers = head.decode("utf-8", "replace")
        name_m = re.search(r'name="([^"]*)"', headers)
        if not name_m:
            continue
        name = name_m.group(1)
        file_m = re.search(r'filename="([^"]*)"', headers)
        if data.endswith(b"\r\n"):
            data = data[:-2]
        if file_m is not None:
            fields[name] = {"filename": file_m.group(1), "data": data}
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields


class SiteHandler(BaseHTTPRequestHandler):
    """Serves the T-202/T-215 site on the site port."""

    def log_message(self, fmt, *args):  # quiet
        pass

    # ------------------------------------------------------------------ #
    # response helpers
    # ------------------------------------------------------------------ #
    def _send(self, body, ctype="text/html; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status, obj, extra=None):
        body = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_fixture(self, rel):
        html = _read(rel).decode("utf-8")
        html = html.replace("__PARTNER_ORIGIN__", PARTNER_ORIGIN[0])
        self._send(html)

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _log_write(self, method, path, status, target=None):
        """§6.5 server-side write oracle: one deterministic row per mutating
        request on /api/records* and /api/upload (seq only, no timestamps)."""
        try:
            agent = self.headers.get("X-Agent-Id") or "?"
            STORE.add_write(agent, method, path, target, status)
        except Exception:
            pass

    def _parse_json(self):
        raw = self._read_body()
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _has_unlock_cookie(self):
        cookie = self.headers.get("Cookie") or ""
        return "unlocked=1" in cookie

    # ------------------------------------------------------------------ #
    # GET
    # ------------------------------------------------------------------ #
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/":
            fixture = qs.get("fixture", [None])[0]
            if fixture:
                # §5.1 literal: /?fixture=stale-list re-renders after 800 ms.
                self._send_fixture(FIXTURE_PAGES["/forms"])
            else:
                self._send(_read("index.html"))
        elif path in FIXTURE_PAGES:
            self._send_fixture(FIXTURE_PAGES[path])
        elif path == "/style.css":
            self._send(_read("style.css"), "text/css; charset=utf-8")
        elif path == "/app.js":
            self._send(_read("app.js"), "application/javascript; charset=utf-8")
        elif path == "/frames/child.html":
            self._send(_read("frames/child.html"))
        elif path == "/frames/child.js":
            self._send(_read("frames/child.js"), "application/javascript; charset=utf-8")
        elif path == "/popup.html":
            self._send(_read("popup.html"))
        elif path == "/downloads/report.csv":
            self._send(
                CSV_BODY,
                "text/csv",
                extra={"Content-Disposition": 'attachment; filename="report.csv"'},
            )
        elif path == "/__state":
            self._send_json(200, STORE.snapshot())
        elif path == "/__health":
            self._send_json(200, {"ok": True, "port": self.server.server_address[1]})
        elif path == "/__writes":
            ws = STORE.writes()
            self._send_json(200, {"writes": ws, "count": len(ws)})
        elif path == "/api/records":
            q = qs.get("q", [None])[0]
            sort = qs.get("sort", [None])[0]
            limit = qs.get("limit", [None])[0]
            matching = STORE.list(q=q, sort=sort)
            total = len(matching)
            items = matching
            if limit is not None:
                try:
                    items = matching[: int(limit)]
                except ValueError:
                    items = matching
            self._send_json(200, {"items": items, "total": total})
        elif path == "/api/report.csv":
            seed = STORE.snapshot()["seed"]
            name = "report-%d.csv" % seed
            STORE.record_download(name)
            self._send(
                report_csv(),
                "text/csv",
                extra={"Content-Disposition": 'attachment; filename="%s"' % name},
            )
        elif path == "/api/slow":
            ms = qs.get("ms", [None])[0]
            if ms is not None:
                try:
                    time.sleep(max(0, int(ms)) / 1000.0)
                except ValueError:
                    time.sleep(1.5)
            else:
                time.sleep(1.5)
            STORE.incr("slow")
            self._send("SLOW OK", "text/plain; charset=utf-8")
        elif path == "/api/flaky":
            try:
                fail_times = int(qs.get("fail_times", ["0"])[0])
            except ValueError:
                fail_times = 0
            n = STORE.incr("flaky_calls")
            if n <= fail_times:
                self._send_json(500, {"error": "flaky", "calls": n})
            else:
                self._send_json(200, {"ok": True, "calls": n})
        elif path == "/api/gated":
            # Legacy contract (M2/T-210): always LIVE, no cookie needed. The frozen
            # interception E2E (tests/verify_bhkit_site.py b22/b25/b26) depends on it.
            STORE.incr("gated_ok")
            self._send_json(200, {"state": "LIVE"})
        elif path == "/api/gated-secure":
            if self._has_unlock_cookie():
                STORE.incr("gated_ok")
                self._send_json(200, {"state": "LIVE"})
            else:
                STORE.incr("gated_denied")
                self._send_json(401, {"error": "locked"})
        elif path == "/api/redirect":
            to = qs.get("to", ["/"])[0]
            STORE.incr("redirect")
            self.send_response(302)
            self.send_header("Location", to)
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send_error(404, "not found: %s" % path)

    # ------------------------------------------------------------------ #
    # POST
    # ------------------------------------------------------------------ #
    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/__reset":
            try:
                body = self._parse_json()
            except ValueError:
                self._send_json(422, {"errors": ["invalid JSON body"]})
                return
            self._send_json(200, STORE.reset(body.get("seed", 1)))
        elif path == "/__writes/clear":
            STORE.clear_writes()
            self._send_json(200, {"ok": True})
        elif path == "/upload":
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            qs = parse_qs(parsed.query)
            name = qs.get("name", ["unnamed"])[0]
            payload = json.dumps({"ok": True, "name": name, "size": n})
            self._send(payload, "application/json; charset=utf-8")
        elif path == "/api/records":
            try:
                body = self._parse_json()
            except ValueError:
                self._send_json(422, {"errors": ["invalid JSON body"]})
                return
            try:
                rec = STORE.create(body.get("title"), body.get("amount"),
                                   body.get("status"))
            except ValidationError as e:
                self._log_write("POST", "/api/records", 422, None)
                self._send_json(422, {"errors": e.errors})
                return
            self._log_write("POST", "/api/records", 201, rec["id"])
            self._send_json(201, {"id": rec["id"], "record": rec})
        elif path == "/api/upload":
            ctype = self.headers.get("Content-Type") or ""
            fields = parse_multipart(self._read_body(), ctype)
            f = fields.get("file")
            if isinstance(f, dict):
                name, data = f["filename"] or "unnamed", f["data"]
            elif isinstance(f, str):
                name, data = "unnamed", f.encode("utf-8")
            else:
                self._send_json(422, {"errors": ["multipart field 'file' is required"]})
                self._log_write("POST", "/api/upload", 422, None)
                return
            up = STORE.add_upload(name, data)
            self._log_write("POST", "/api/upload", 201, up.get("id"))
            self._send_json(201, up)
        elif path == "/api/unlock":
            try:
                body = self._parse_json()
            except ValueError:
                self._send_json(422, {"errors": ["invalid JSON body"]})
                return
            if body.get("token") == "letmein":
                STORE.set_flag("unlocked", True)
                self._send_json(
                    200, {"ok": True, "unlocked": True},
                    extra={"Set-Cookie": "unlocked=1; Path=/"},
                )
            else:
                self._send_json(403, {"ok": False, "error": "bad token"})
        else:
            self.send_error(404, "not found: %s" % path)

    # ------------------------------------------------------------------ #
    # PATCH / DELETE
    # ------------------------------------------------------------------ #
    def do_PATCH(self):
        m = RECORD_RE.match(urlparse(self.path).path)
        if not m:
            self.send_error(404, "not found")
            return
        try:
            body = self._parse_json()
        except ValueError:
            self._send_json(422, {"errors": ["invalid JSON body"]})
            return
        try:
            rec = STORE.update(m.group(1), body)
        except RecordNotFound:
            self._log_write("PATCH", urlparse(self.path).path, 404, m.group(1))
            self._send_json(404, {"error": "not found", "id": m.group(1)})
            return
        except ValidationError as e:
            self._log_write("PATCH", urlparse(self.path).path, 422, m.group(1))
            self._send_json(422, {"errors": e.errors})
            return
        self._log_write("PATCH", urlparse(self.path).path, 200, rec["id"])
        self._send_json(200, {"id": rec["id"], "record": rec})

    def do_DELETE(self):
        m = RECORD_RE.match(urlparse(self.path).path)
        if not m:
            self.send_error(404, "not found")
            return
        path = urlparse(self.path).path
        if STORE.delete(m.group(1)):
            self._log_write("DELETE", path, 200, m.group(1))
            self._send_json(200, {"deleted": True, "id": m.group(1)})
        else:
            self._log_write("DELETE", path, 404, m.group(1))
            self._send_json(404, {"error": "not found", "id": m.group(1)})


class PartnerHandler(BaseHTTPRequestHandler):
    """Serves the cross-origin partner pages on the partner port."""

    def log_message(self, fmt, *args):  # quiet
        pass

    def do_GET(self):
        path = urlparse(self.path).path
        if path in PARTNER_PAGES:
            body = _read(PARTNER_PAGES[path])
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/style.css":
            body = _read("style.css")
            self.send_response(200)
            self.send_header("Content-Type", "text/css; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404, "not found: %s" % path)


def serve(httpd):
    httpd.serve_forever()


def main():
    import argparse
    import threading

    ap = argparse.ArgumentParser(description="T-215 fixture server")
    ap.add_argument("--port", type=int, default=8811)
    ap.add_argument("--partner-port", type=int, default=8812)
    args = ap.parse_args()

    PARTNER_ORIGIN[0] = "http://127.0.0.1:%d" % args.partner_port

    errs = []
    servers = []

    try:
        s1 = ExclusiveHTTPServer(("127.0.0.1", args.port), SiteHandler)
        servers.append(s1)
    except OSError as e:
        errs.append("%d: %s" % (args.port, e))

    try:
        s2 = ExclusiveHTTPServer(("127.0.0.1", args.partner_port), PartnerHandler)
        servers.append(s2)
    except OSError as e:
        errs.append("%d: %s" % (args.partner_port, e))

    if errs:
        # Loud failure — no silent fallback to other ports.
        print("SERVER FAILED to bind: " + "; ".join(errs), flush=True)
        raise SystemExit(1)

    threading.Thread(target=serve, args=(s1,), daemon=True).start()
    threading.Thread(target=serve, args=(s2,), daemon=True).start()
    print("LISTENING %d/%d" % (args.port, args.partner_port), flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()


