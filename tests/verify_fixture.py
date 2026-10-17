#!/usr/bin/env python3
"""T-215 fixture verifier — stdlib only (INTERFACES.md §5.1 / §5.3).

Runs against a live fixture server pair and prints one line per check:

    python tests/verify_fixture.py --base http://127.0.0.1:8813 \
        --partner http://127.0.0.1:8814

Prints "FIXTURE OK (n=<passed>)" and exits 0 when every check passes,
otherwise prints the failed check names and exits 1.
"""
import argparse
import hashlib
import json
import sys
import urllib.error
import urllib.request

STATE_KEYS = {"seed", "records", "uploads", "downloads", "counters",
              "flags", "state_hash"}

# INTERFACES §5.3 stable element IDs per fixture page.
PAGE_IDS = {
    "/forms": ["f-title", "f-amount", "f-status", "f-save", "records"],
    "/dynamic": ["load-panel", "delayed-panel", "delayed-btn",
                 "flaky-btn", "redirect-btn"],
    "/frames": ["f-same", "f-cross", "shadow-open", "shadow-closed",
                "frame-log"],
    "/ops": ["up-file", "up-submit", "dl-report", "open-popup",
             "ask-confirm", "ops-log"],
    "/visual": ["cv", "vstate", "visual-log"],
    "/concurrency": ["conc-field", "conc-save", "conc-log"],
}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Return 3xx responses to the caller instead of following them."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


class Client:
    """Minimal HTTP client: returns (status, headers, body_bytes)."""

    def __init__(self, base):
        self.base = base.rstrip("/")

    def req(self, method, path, body=None, headers=None, ctype=None):
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = str(body).encode("utf-8")
            if ctype:
                hdrs["Content-Type"] = ctype
        r = urllib.request.Request(self.base + path, data=data,
                                   headers=hdrs, method=method)
        try:
            resp = _OPENER.open(r, timeout=15)
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()
        return resp.status, resp.headers, resp.read()

    def get(self, path, headers=None):
        return self.req("GET", path, headers=headers)

    def post(self, path, payload, headers=None):
        return self.req("POST", path, body=json.dumps(payload).encode("utf-8"),
                        headers=headers, ctype="application/json")

    def post_raw(self, path, data, ctype, headers=None):
        return self.req("POST", path, body=data, headers=headers, ctype=ctype)

    def patch(self, path, payload, headers=None):
        return self.req("PATCH", path, body=json.dumps(payload).encode("utf-8"),
                        headers=headers, ctype="application/json")

    def delete(self, path, headers=None):
        return self.req("DELETE", path, headers=headers)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    line = "%-46s %s" % (name, "PASS" if ok else "FAIL")
    if detail:
        line += "  [%s]" % detail
    print(line, flush=True)


def jbody(status, headers, body):
    return json.loads(body.decode("utf-8"))


def multipart_file(field, filename, data):
    boundary = "----t215verifyboundary9d2f"
    head = (
        "--" + boundary + "\r\n"
        'Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n" % (field, filename)
    ).encode("utf-8")
    tail = ("\r\n--" + boundary + "--\r\n").encode("utf-8")
    return head + data + tail, "multipart/form-data; boundary=" + boundary


def main():
    ap = argparse.ArgumentParser(description="T-215 fixture verifier")
    ap.add_argument("--base", default="http://127.0.0.1:8813",
                    help="site server base URL (default %(default)s)")
    ap.add_argument("--partner", default="http://127.0.0.1:8814",
                    help="partner server base URL (default %(default)s)")
    args = ap.parse_args()

    site = Client(args.base)
    partner = Client(args.partner)
    port = args.base.rsplit(":", 1)[-1]
    partner_port = args.partner.rsplit(":", 1)[-1]

    # ------------------------------------------------------------------ #
    # health + reset determinism (§5.1)
    # ------------------------------------------------------------------ #
    st, h, b = site.get("/__health")
    j = jbody(st, h, b) if st == 200 else {}
    check("__health ok+port", st == 200 and j.get("ok") is True
          and j.get("port") == int(port), json.dumps(j)[:60])

    st, h, b = site.post("/__reset", {})
    j1 = jbody(st, h, b)
    check("__reset default seed=1",
          st == 200 and j1.get("seed") == 1
          and isinstance(j1.get("state_hash"), str),
          "seed=%s" % j1.get("seed"))

    site.post("/__reset", {"seed": 1})
    st, h, b = site.post("/__reset", {"seed": 1})
    j2 = jbody(st, h, b)
    check("reset determinism (same seed)",
          st == 200 and j2.get("state_hash") == j1.get("state_hash"))

    st, h, b = site.post("/__reset", {"seed": 2})
    j3 = jbody(st, h, b)
    check("reset determinism (different seed)",
          st == 200 and j3.get("state_hash") != j1.get("state_hash"))

    st, h, b = site.get("/__state")
    s2 = jbody(st, h, b)
    titles = [r["title"] for r in s2["records"]]
    check("seed 2 re-seeds 6 rows (+2 offset)",
          len(s2["records"]) == 6
          and titles == ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]
          and s2["records"][0]["amount"] == 12,
          "first amount=%s" % s2["records"][0]["amount"])

    # ------------------------------------------------------------------ #
    # state shape + reset clearing (§5.1)
    # ------------------------------------------------------------------ #
    site.post("/__reset", {"seed": 1})
    st, h, b = site.get("/__state")
    base_state = jbody(st, h, b)
    check("__state shape (7 canonical keys)",
          set(base_state.keys()) == STATE_KEYS
          and len(base_state["records"]) == 6
          and all(set(r) == {"id", "title", "amount", "status"}
                  for r in base_state["records"])
          and base_state["flags"] == {"unlocked": False},
          "keys=%d" % len(base_state))

    site.post("/api/records", {"title": "tmp", "amount": 1})
    up_body, up_ctype = multipart_file("file", "tmp.txt", b"tmp-bytes")
    site.post_raw("/api/upload", up_body, up_ctype)
    site.post("/api/unlock", {"token": "letmein"})
    site.get("/api/report.csv")
    site.post("/__reset", {"seed": 1})
    st, h, b = site.get("/__state")
    snap = jbody(st, h, b)
    check("reset clears records/uploads/flags",
          snap["records"] == base_state["records"]
          and snap["uploads"] == [] and snap["downloads"] == []
          and snap["flags"] == {"unlocked": False}
          and all(v == 0 for v in snap["counters"].values()),
          "uploads=%d flags=%s" % (len(snap["uploads"]), snap["flags"]))

    # ------------------------------------------------------------------ #
    # records CRUD + query (§5.1)
    # ------------------------------------------------------------------ #
    site.post("/__reset", {"seed": 1})
    st, h, b = site.post("/api/records", {"title": "new", "amount": 7,
                                          "status": "active"})
    j = jbody(st, h, b) if st == 201 else {}
    check("POST /api/records -> 201 id/record",
          st == 201 and j.get("id") == "r7" and j.get("record", {}).get("title") == "new",
          "status=%s id=%s" % (st, j.get("id")))

    st, h, b = site.get("/api/records")
    j = jbody(st, h, b)
    check("GET /api/records total after create",
          st == 200 and j.get("total") == 7 and len(j.get("items", [])) == 7,
          "total=%s" % j.get("total"))

    st, h, b = site.post("/api/records", {"title": "no-amount"})
    check("POST invalid record -> 422", st == 422, "status=%s" % st)

    st, h, b = site.patch("/api/records/r7", {"amount": 9})
    j = jbody(st, h, b) if st == 200 else {}
    check("PATCH record amount", st == 200 and j.get("record", {}).get("amount") == 9,
          "status=%s" % st)

    st, h, b = site.patch("/api/records/nope", {"amount": 1})
    check("PATCH unknown record -> 404", st == 404, "status=%s" % st)

    st, h, b = site.delete("/api/records/r7")
    check("DELETE record -> 200", st == 200, "status=%s" % st)
    st, h, b = site.delete("/api/records/r7")
    check("DELETE again -> 404", st == 404, "status=%s" % st)

    st, h, b = site.get("/api/records?q=alpha")
    j = jbody(st, h, b)
    check("GET records ?q=alpha", st == 200 and j.get("total") == 1
          and j["items"][0]["title"] == "alpha", "total=%s" % j.get("total"))

    st, h, b = site.get("/api/records?sort=-amount")
    j = jbody(st, h, b)
    check("GET records ?sort=-amount", st == 200
          and j["items"][0]["title"] == "zeta", "first=%s" % (j["items"][0]["title"] if j.get("items") else None))

    st, h, b = site.get("/api/records?limit=2")
    j = jbody(st, h, b)
    check("GET records ?limit=2 (total=6)", st == 200 and len(j["items"]) == 2
          and j.get("total") == 6, "items=%d total=%s" % (len(j.get("items", [])), j.get("total")))

    # ------------------------------------------------------------------ #
    # upload / download (§5.1)
    # ------------------------------------------------------------------ #
    site.post("/__reset", {"seed": 1})
    payload = b"hello-upload"
    body, ctype = multipart_file("file", "up.txt", payload)
    st, h, b = site.post_raw("/api/upload", body, ctype)
    j = jbody(st, h, b) if st == 201 else {}
    check("POST /api/upload -> 201 name/bytes/sha256",
          st == 201 and j.get("name") == "up.txt" and j.get("bytes") == len(payload)
          and j.get("sha256") == hashlib.sha256(payload).hexdigest(),
          "status=%s name=%s" % (st, j.get("name")))

    st, h, b = site.get("/__state")
    snap = jbody(st, h, b)
    check("upload recorded in state.uploads",
          len(snap["uploads"]) == 1 and snap["uploads"][0]["name"] == "up.txt"
          and snap["counters"]["upload"] == 1,
          "uploads=%d" % len(snap["uploads"]))

    st, h, b = site.post_raw("/api/upload", b"{}", "application/json")
    check("POST /api/upload without file -> 422", st == 422, "status=%s" % st)

    st, h, b = site.get("/api/report.csv")
    disp = (h.get("Content-Disposition") or "") if h else ""
    check("GET /api/report.csv csv + attachment name",
          st == 200 and (h.get("Content-Type") or "").startswith("text/csv")
          and "report-1.csv" in disp
          and b.decode("utf-8").startswith("id,title,amount,status"),
          "disp=%s" % disp[:50])

    st, h, b = site.get("/__state")
    snap = jbody(st, h, b)
    check("download counter + state.downloads",
          snap["counters"]["download"] == 1
          and snap["downloads"][0]["name"] == "report-1.csv",
          "n=%s" % snap["counters"]["download"])

    # ------------------------------------------------------------------ #
    # flaky / gated / redirect
    # ------------------------------------------------------------------ #
    site.post("/__reset", {"seed": 1})
    codes = [site.get("/api/flaky?fail_times=2")[0] for _ in range(3)]
    check("flaky: 500,500,200", codes == [500, 500, 200], str(codes))
    st, h, b = site.get("/__state")
    check("flaky counter=3", jbody(st, h, b)["counters"]["flaky_calls"] == 3)

    site.post("/__reset", {"seed": 1})
    st, h, b = site.get("/api/gated")
    try:
        legacy = json.loads(b)
    except Exception:
        legacy = {}
    check("gated: legacy route is LIVE without a cookie",
          st == 200 and legacy.get("state") == "LIVE", "status=%s body=%r" % (st, b))
    st, h, b = site.get("/api/gated-secure")
    check("gated-secure: 401 before unlock", st == 401, "status=%s" % st)
    st, h, b = site.post("/api/unlock", {"token": "letmein"})
    cookie = ""
    for k, v in (h.items() if h else []):
        if k.lower() == "set-cookie" and "unlocked=1" in v:
            cookie = v.split(";")[0]
    check("unlock: 200 + Set-Cookie unlocked=1", st == 200 and cookie == "unlocked=1",
          "cookie=%s" % cookie)
    st, h, b = site.get("/api/gated-secure", headers={"Cookie": cookie})
    check("gated: 200 after unlock (LIVE)",
          st == 200 and jbody(st, h, b).get("state") == "LIVE", "status=%s" % st)
    st, h, b = site.post("/api/unlock", {"token": "nope"})
    check("unlock bad token -> 403", st == 403, "status=%s" % st)

    site.post("/__reset", {"seed": 1})
    st, h, b = site.get("/api/redirect?to=/forms")
    loc = (h.get("Location") or "") if h else ""
    check("redirect: 302 -> /forms", st == 302 and loc == "/forms",
          "status=%s loc=%s" % (st, loc))
    st, h, b = site.get("/__state")
    check("redirect counter=1", jbody(st, h, b)["counters"]["redirect"] == 1)

    # ------------------------------------------------------------------ #
    # fixture pages + stable ids (§5.3)
    # ------------------------------------------------------------------ #
    site.post("/__reset", {"seed": 1})
    for page, ids in PAGE_IDS.items():
        st, h, b = site.get(page)
        html = b.decode("utf-8", "replace")
        missing = [i for i in ids if ('id="%s"' % i) not in html]
        check("page %s (200, %d ids)" % (page, len(ids)),
              st == 200 and not missing, "missing=%s" % (missing or "-"))

    st, h, b = site.get("/")
    check("legacy index still serves", st == 200 and 'id="btn-part-cover"' in b.decode("utf-8", "replace"))
    st, h, b = site.get("/frames/child.html")
    check("legacy frames/child.html", st == 200 and 'id="child-btn"' in b.decode("utf-8", "replace"))
    st, h, b = site.get("/popup.html")
    check("legacy popup.html", st == 200 and 'id="popup-btn"' in b.decode("utf-8", "replace"))
    st, h, b = site.get("/downloads/report.csv")
    check("legacy downloads/report.csv", st == 200 and b.startswith(b"id,name,value"))
    st, h, b = site.get("/style.css")
    check("style.css", st == 200)
    st, h, b = site.get("/app.js")
    check("app.js", st == 200)

    st, h, b = site.get("/frames")
    check("#f-cross points at partner origin",
          st == 200 and args.partner.rstrip("/") in b.decode("utf-8", "replace"),
          "partner=%s" % args.partner)

    st, h, b = site.get("/nope")
    check("unknown site path -> 404", st == 404, "status=%s" % st)

    # ------------------------------------------------------------------ #
    # partner server
    # ------------------------------------------------------------------ #
    st, h, b = partner.get("/partner.html")
    check("partner /partner.html", st == 200, "status=%s" % st)
    st, h, b = partner.get("/partner-inner")
    check("partner /partner-inner has pinner ids",
          st == 200 and 'id="pinner-btn"' in b.decode("utf-8", "replace"))
    st, h, b = partner.get("/nope")
    check("partner unknown path -> 404", st == 404, "status=%s" % st)

    # ------------------------------------------------------------------ #
    # final determinism: same seed -> same hash as the first run
    # ------------------------------------------------------------------ #
    st, h, b = site.post("/__reset", {"seed": 1})
    check("reset determinism after work (seed 1)", jbody(st, h, b)["state_hash"] == j1["state_hash"])

    passed = sum(1 for _, ok in RESULTS if ok)
    failed = [name for name, ok in RESULTS if not ok]
    print()
    if failed:
        print("FIXTURE FAIL (%d/%d) failed: %s" % (len(failed), len(RESULTS), ", ".join(failed)))
        return 1
    print("FIXTURE OK (n=%d)" % passed)
    return 0


if __name__ == "__main__":
    sys.exit(main())

