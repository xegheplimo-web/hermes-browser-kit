"""bhkit driver — real Chrome via browser-harness helpers (baseline 0.5.0).

Imports bhkit lazily so this module stays importable without a harness.
Every failure is normalised to DriverError(error_class) so the report can
histogram error classes instead of prose.

Selector resolution order for click/wait_visible:
  1. main document (bhkit)
  2. same-origin iframe `#f-same`   (frame_eval)
  3. cross-origin iframe `#f-cross` (frame_eval on the OOPIF target)
"""
import json
import os
import time
import urllib.request

from .base import Driver, DriverError

FRAME_MAP = (("#f-same", "/inner"), ("#f-cross", "partner-inner"))


class BhkitDriver(Driver):
    def __init__(self):
        self.base = "http://127.0.0.1:8811"
        self.partner = "http://127.0.0.1:8812"
        self.out_dir = "."
        self._files = []
        self._bk = None
        self._h = None

    # ------------------------------------------------------------------ #
    # lifecycle
    # ------------------------------------------------------------------ #
    def open(self, config):
        import bhkit  # lazy: needs the harness
        from bhkit import runtime

        self._bk = bhkit
        self._h = runtime.h()
        self.base = config.get("base", self.base).rstrip("/")
        self.partner = config.get("partner", self.partner).rstrip("/")
        self.out_dir = config.get("out_dir", ".")
        os.makedirs(self.out_dir, exist_ok=True)

    def close(self):
        pass

    # ------------------------------------------------------------------ #
    # observation
    # ------------------------------------------------------------------ #
    def page_text(self):
        try:
            return self._h.js("document.body ? document.body.innerText : ''") or ""
        except Exception:
            return ""

    def url(self):
        try:
            return self._h.js("location.href") or ""
        except Exception:
            return ""

    def files(self):
        return list(self._files)

    def get_state(self):
        with urllib.request.urlopen(self.base + "/__state", timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    def observe(self, target):
        spec = target or {}
        css = spec.get("css")
        try:
            if css:
                expr = (
                    "(() => { const e = document.querySelector(%s); if (!e) return false;"
                    " const r = e.getBoundingClientRect();"
                    " const s = getComputedStyle(e);"
                    " return r.width > 0 && r.height > 0 && s.display !== 'none'"
                    " && s.visibility !== 'hidden'; })()" % json.dumps(css))
                return {"visible": bool(self._h.js(expr)), "target": target}
            if spec.get("text"):
                return {"visible": bool(self._bk.find(text=spec["text"])),
                        "target": target}
        except Exception as exc:  # noqa: BLE001 - observation must not raise
            return {"visible": False, "target": target, "error": str(exc)}
        return {"visible": False, "target": target}

    # ------------------------------------------------------------------ #
    # actor steps
    # ------------------------------------------------------------------ #
    def step(self, step, ctx):
        op = step.get("op")
        fn = getattr(self, "_op_" + str(op), None)
        if fn is None:
            raise DriverError("unsupported_op", str(op))
        try:
            fn(step)
        except DriverError:
            raise
        except Exception as exc:  # normalise every driver failure
            raise DriverError(_classify(exc), "%s: %s" % (type(exc).__name__, exc))

    def _op_goto(self, step):
        url = step["url"]
        if url.startswith("/"):
            url = self.base + url
        self._h.goto_url(url)
        self._h.wait_for_load()

    def _op_click(self, step):
        target = step.get("target") or {}
        try:
            self._bk.click(target)
            return
        except Exception as exc:  # noqa: BLE001 - try frame fallback
            first = exc
        css = target.get("css")
        if css and self._click_in_frames(css):
            return
        raise DriverError(_classify(first), "%s: %s" % (type(first).__name__, first))

    def _click_in_frames(self, css):
        expr = ("(() => { const e = document.querySelector(%s); if (!e) return false;"
                " e.click(); return true; })()" % json.dumps(css))
        for frame, _hint in FRAME_MAP:
            try:
                if self._bk.frame_eval(frame, expr):
                    return True
            except Exception:  # noqa: BLE001 - try the next frame
                continue
        return False

    def _op_type(self, step):
        self._bk.type_into(step.get("target") or {}, step.get("text", ""))

    def _op_select(self, step):
        css = (step.get("target") or {}).get("css")
        if not css:
            raise DriverError("unsupported_target", json.dumps(step.get("target")))
        expr = ("(() => { const e = document.querySelector(%s); if (!e) return false;"
                " e.value = %s; e.dispatchEvent(new Event('input', {bubbles: true}));"
                " e.dispatchEvent(new Event('change', {bubbles: true}));"
                " return true; })()" % (json.dumps(css), json.dumps(step.get("value", ""))))
        if not self._h.js(expr):
            raise DriverError("target_not_found", css)

    def _op_upload(self, step):
        path = step.get("path", "")
        if not os.path.isabs(path):
            path = os.path.abspath(path)
        self._bk.upload(step.get("target") or {}, path)

    def _op_download(self, step):
        save = step.get("save") or "download.bin"
        before = set(os.listdir(self.out_dir))
        self._bk.download(step.get("target") or {}, save_dir=self.out_dir)
        deadline = time.time() + 20
        produced = None
        while time.time() < deadline:
            now = set(os.listdir(self.out_dir)) - before
            done = [n for n in now if not n.endswith(".crdownload")]
            if done:
                produced = max((os.path.join(self.out_dir, n) for n in done),
                               key=os.path.getmtime)
                break
            time.sleep(0.25)
        if not produced:
            raise DriverError("download_missing", "no file appeared in " + self.out_dir)
        want = os.path.join(self.out_dir, os.path.basename(save))
        if produced != want:
            try:
                os.replace(produced, want)
                produced = want
            except OSError:
                pass
        self._files.append(produced)

    def _op_visual_click(self, step):
        css = (step.get("target") or {}).get("css") or "#cv"
        point = self._h.js(
            "(() => { const c = document.querySelector(%s); if (!c) return null;"
            " return {x: Number(c.dataset.cx), y: Number(c.dataset.cy)}; })()" % json.dumps(css))
        if not point:
            raise DriverError("target_not_found", css)
        self._bk.canvas_click(css, x=point["x"], y=point["y"])

    def _op_wait(self, step):
        time.sleep(max(0, int(step.get("ms", 0))) / 1000.0)

    def _op_wait_visible(self, step):
        target = step.get("target") or {}
        css = target.get("css")
        timeout = max(0, int(step.get("timeout_ms", 8000))) / 1000.0
        if css:
            expr = ("(() => { const e = document.querySelector(%s); if (!e) return false;"
                    " const r = e.getBoundingClientRect();"
                    " const s = getComputedStyle(e);"
                    " return r.width > 0 && r.height > 0 && s.display !== 'none'"
                    " && s.visibility !== 'hidden'; })()" % json.dumps(css))
            self._bk.wait_until(expr, timeout=timeout, message="visible " + css)
        else:
            self._bk.wait_until("true", timeout=timeout)

    # ------------------------------------------------------------------ #
    # inject (v1)
    # ------------------------------------------------------------------ #
    def inject(self, spec):
        if spec.get("op") != "tab_steal":
            raise DriverError("unsupported_inject", str(spec))
        try:
            page = self._h.page_info()
            original = page.get("targetId") or page.get("id")
            cdp = getattr(self._h, "cdp", None)
            if not cdp or not original:
                raise RuntimeError("cdp/page_info unavailable")
            cdp("Target.createTarget", url="about:blank")
            time.sleep(0.4)
            cdp("Target.activateTarget", targetId=original)
            time.sleep(0.4)
        except Exception as exc:  # noqa: BLE001
            raise DriverError("unsupported_inject", "tab_steal: %s" % exc)


def _classify(exc):
    name = type(exc).__name__
    msg = str(exc).lower()
    if name in ("TargetNotFound",):
        return "target_not_found"
    if name in ("WaitTimeout",):
        return "timeout"
    if name in ("VerifyFailed",):
        return "verify_failed"
    if "timeout" in msg:
        return "timeout"
    if "not found" in msg:
        return "target_not_found"
    return "driver_error"
