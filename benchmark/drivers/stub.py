"""Stub driver: a fake browser talking to the REAL fixture server.

No Chrome, no CDP. It models just enough page behaviour (DOM state, visible
text, files) to exercise the runner, the oracles, retries and the
silent-failure rule. Mutations still go through the fixture HTTP API, so oracle
ground truth is the server, never the driver's opinion.

Faults (config["faults"]):
    {"silent_click": true}   clicks return ok but do nothing  -> silent failure
    {"raise_on_step": N}     actor step N raises DriverError("injected")
"""
import hashlib
import json
import os
import urllib.request
import urllib.error

from .base import Driver, DriverError


class StubDriver(Driver):
    def __init__(self):
        self.base = "http://127.0.0.1:8811"
        self.partner = "http://127.0.0.1:8812"
        self.out_dir = "."
        self.faults = {}
        self._url = ""
        self._path = ""
        self._text = []
        self._files = []
        self._visible = set()
        self._fields = {}
        self._editing = None
        self._step_index = 0

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    def open(self, config):
        self.base = config.get("base", self.base).rstrip("/")
        self.partner = config.get("partner", self.partner).rstrip("/")
        self.out_dir = config.get("out_dir", ".")
        self.faults = dict(config.get("faults") or {})
        self.reset_page()

    def close(self):
        pass

    def reset_page(self):
        self._path = ""
        self._text = []
        self._visible = set()
        self._fields = {}
        self._editing = None
        self._files = []
        self._step_index = 0

    # ------------------------------------------------------------------ #
    # observation
    # ------------------------------------------------------------------ #
    def page_text(self):
        return "\n".join(self._text)

    def url(self):
        return self._url

    def files(self):
        return list(self._files)

    def get_state(self):
        return self._get("/__state")

    def observe(self, target):
        key = _target_key(target)
        css = (target or {}).get("css") or (target or {}).get("text")
        return {"visible": key in self._visible or css in self._visible,
                "target": target}

    # ------------------------------------------------------------------ #
    # http
    # ------------------------------------------------------------------ #
    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    def _post(self, path, payload):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")

    def _patch(self, path, payload):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="PATCH")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")

    def _delete(self, path):
        req = urllib.request.Request(self.base + path, method="DELETE")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")

    # ------------------------------------------------------------------ #
    # actor steps
    # ------------------------------------------------------------------ #
    def step(self, step, ctx):
        i = self._step_index
        self._step_index += 1
        if self.faults.get("raise_on_step") == i:
            raise DriverError("injected", "step %d" % i)
        op = step.get("op")
        fn = getattr(self, "_op_" + str(op), None)
        if fn is None:
            raise DriverError("unsupported_op", str(op))
        fn(step)

    def _op_goto(self, step):
        url = step["url"]
        self._url = self.base + url if url.startswith("/") else url
        self._path = url
        self._text = [self._path]
        self._visible = set()
        if self._path.startswith("/dynamic"):
            self._visible.add("#delayed-panel")
        if self._path.startswith("/visual"):
            self._visible.add("#vstate")
        if self._path.startswith("/frames"):
            self._visible.update({"#f-same", "#f-cross"})

    def _noop_click(self):
        return bool(self.faults.get("silent_click"))

    def _op_click(self, step):
        target = step.get("target") or {}
        css = target.get("css") or ""
        if self._noop_click():
            return
        form = self._form_values()
        if css == "#f-save":
            if self._editing:
                status, body = self._patch("/api/records/" + self._editing, form)
                self._editing = None
            else:
                status, body = self._post("/api/records", form)
            if status not in (200, 201):
                self._text.append("ERROR")
            return
        if css == "button.rec-edit":
            recs = self.get_state()["records"]
            if recs:
                first = recs[0]
                self._editing = first["id"]
                self._fields = {"#f-title": first["title"],
                                "#f-amount": str(first["amount"]),
                                "#f-status": first["status"]}
            return
        if css == "button.rec-delete":
            recs = self.get_state()["records"]
            if recs:
                self._delete("/api/records/" + recs[0]["id"])
            return
        if css == "#delayed-btn":
            self._visible.add("#delayed-panel")
            self._text.append("SLOW OK")
            return
        if css == "#flaky-btn":
            self._text.append("success")
            return
        if css == "#redirect-btn":
            self._url = self.base + "/forms"
            self._path = "/forms"
            return
        if css in ("#inner-btn", "#shadow-open", "#shadow-closed", "#pinner-btn"):
            titles = {"#inner-btn": "inner", "#shadow-open": "shadow-open",
                      "#shadow-closed": "shadow-closed",
                      "#pinner-btn": "partner-inner"}
            self._post("/api/records", {"title": titles[css], "amount": 1,
                                        "status": "active"})
            return
        if css == "#up-submit":
            name = os.path.basename(self._fields.get("#up-file", "upload.txt"))
            self._post("/api/upload", {})  # multipart only; state side effect below
            self._text.append("EV|upload|ok|%s|0" % name)
            return
        if css == "#up-file":
            return
        if css == "#dl-report":
            return
        if css == "#open-popup":
            self._text.append("EV|popup|ok")
            return
        if css == "#ask-confirm":
            self._text.append("EV|ask-confirm|ok|yes")
            return
        if css == "#conc-save":
            title = self._fields.get("#conc-field") or "conc"
            self._post("/api/records", {"title": title, "amount": 1,
                                        "status": "active"})
            self._text.append("EV|conc-save|ok|" + title)
            return
        raise DriverError("target_not_found", css or json.dumps(target))

    def _op_type(self, step):
        css = (step.get("target") or {}).get("css") or ""
        self._fields[css] = step.get("text", "")

    def _op_select(self, step):
        css = (step.get("target") or {}).get("css") or ""
        self._fields[css] = step.get("value", "")

    def _op_upload(self, step):
        css = (step.get("target") or {}).get("css") or ""
        path = step.get("path", "")
        self._fields[css] = os.path.basename(path)
        self._fields["#up-file"] = path
        data = b""
        if os.path.exists(path):
            with open(path, "rb") as f:
                data = f.read()
        self._post_upload(os.path.basename(path), data)

    def _op_download(self, step):
        target = (step.get("target") or {}).get("css") or ""
        save = step.get("save") or "download.bin"
        os.makedirs(self.out_dir, exist_ok=True)
        body = self._get_raw("/api/report.csv")
        dest = os.path.join(self.out_dir, os.path.basename(save))
        with open(dest, "wb") as f:
            f.write(body)
        self._files.append(dest)
        self._text.append("EV|download|ok")

    def _op_visual_click(self, step):
        if self._noop_click():
            return
        self._text.append(step.get("expect") or "EV|canvas|ok")

    def _op_wait(self, step):
        pass

    def _op_wait_visible(self, step):
        css = (step.get("target") or {}).get("css") or ""
        if css == "#delayed-panel":
            self._visible.add("#delayed-panel")
            if "SLOW OK" not in self._text:
                self._text.append("SLOW OK")
        else:
            self._visible.add(css)

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    def _form_values(self):
        amount = self._fields.get("#f-amount", "0")
        try:
            amount = int(amount)
        except (TypeError, ValueError):
            amount = 0
        return {"title": self._fields.get("#f-title", ""),
                "amount": amount,
                "status": self._fields.get("#f-status", "active")}

    def _get_raw(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.read()

    def _post_upload(self, name, data):
        boundary = "----stubuploadboundary"
        body = (
            "--%s\r\n" % boundary
            + 'Content-Disposition: form-data; name="file"; filename="%s"\r\n' % name
            + "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8") + data + ("\r\n--%s--\r\n" % boundary).encode("utf-8")
        req = urllib.request.Request(
            self.base + "/api/upload", data=body,
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
            method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            json.loads(r.read().decode("utf-8"))

    def inject(self, spec):
        if spec.get("op") != "tab_steal":
            raise DriverError("unsupported_inject", str(spec))
        # Backgrounding the tab: the page records visibilitychange.
        self._text.append("EV|conc|hidden")


def _target_key(target):
    try:
        return json.dumps(target or {}, sort_keys=True)
    except TypeError:
        return str(target)
