"""T-202 adversarial test site — stdlib-only static server.

Two ThreadingHTTPServer instances in ONE process:
  - 8811: site root (/ -> index.html, frames, downloads, api, upload)
  - 8812: partner server (/partner.html) for the cross-origin iframe

Loud failure if a port is occupied (no silent fallback). Prints
"LISTENING 8811/8812" once both are bound.
"""
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

ROOT = __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0]  # tests/site/

CSV_BODY = "id,name,value\n1,alpha,10\n2,beta,20\n3,gamma,30\n"


def _read(rel):
    with open(ROOT + "\\" + rel.replace("/", "\\"), "rb") as f:
        return f.read()


class SiteHandler(BaseHTTPRequestHandler):
    """Serves the T-202 site on 8811."""

    def log_message(self, fmt, *args):  # quiet
        pass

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

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            self._send(_read("index.html"))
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
        elif path == "/api/slow":
            time.sleep(1.5)
            self._send("SLOW OK", "text/plain; charset=utf-8")
        elif path == "/api/gated":
            # M2 (T-210): immediate JSON — the interception E2E target.
            self._send(
                json.dumps({"state": "LIVE", "ts": int(time.time() * 1000)}),
                "application/json; charset=utf-8",
            )
        else:
            self.send_error(404, "not found: %s" % path)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/upload":
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            qs = parse_qs(urlparse(self.path).query)
            name = qs.get("name", ["unnamed"])[0]
            payload = json.dumps({"ok": True, "name": name, "size": n})
            self._send(payload, "application/json; charset=utf-8")
        else:
            self.send_error(404, "not found: %s" % path)


class PartnerHandler(BaseHTTPRequestHandler):
    """Serves the cross-origin partner page on 8812."""

    def log_message(self, fmt, *args):  # quiet
        pass

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/partner.html"):
            body = _read("partner.html")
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
    import threading

    errs = []
    servers = []

    # 8811 — site root
    try:
        s1 = ThreadingHTTPServer(("127.0.0.1", 8811), SiteHandler)
        servers.append(s1)
    except OSError as e:
        errs.append("8811: %s" % e)

    # 8812 — partner
    try:
        s2 = ThreadingHTTPServer(("127.0.0.1", 8812), PartnerHandler)
        servers.append(s2)
    except OSError as e:
        errs.append("8812: %s" % e)

    if errs:
        # Loud failure — no silent fallback to other ports.
        print("SERVER FAILED to bind: " + "; ".join(errs), flush=True)
        raise SystemExit(1)

    threading.Thread(target=serve, args=(s1,), daemon=True).start()
    threading.Thread(target=serve, args=(s2,), daemon=True).start()
    print("LISTENING 8811/8812", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
