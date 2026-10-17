"""Probe: does type+click actually work on /forms and /visual?"""
import json
import os
import sys

sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "E:/hermes-browser-kit-worktrees/T-220/kit"))
import bhkit
from bhkit import runtime

h = runtime.h()
out = {}

h.goto_url("http://127.0.0.1:8811/forms")
h.wait_for_load()
out["after_goto_url"] = h.js("location.href")
out["state_before"] = len(json.loads(h.js("fetch('/__state').then(r=>r.text())") or "{}"))

try:
    bhkit.type_into({"css": "#f-title"}, "Invoice")
    out["type_ok"] = True
except Exception as exc:
    out["type_ok"] = "%s: %s" % (type(exc).__name__, exc)
out["field_title"] = h.js("document.querySelector('#f-title').value")

try:
    bhkit.click({"css": "#f-save"})
    out["click_ok"] = True
except Exception as exc:
    out["click_ok"] = "%s: %s" % (type(exc).__name__, exc)

import time
time.sleep(1.0)
out["form_err"] = h.js("document.querySelector('#form-err').textContent")
out["records_len"] = h.js("document.querySelector('#records').children.length")
out["btn_box"] = h.js("(() => { const b = document.querySelector('#f-save'); const r = b.getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}; })()")
out["active"] = h.js("document.activeElement ? document.activeElement.id : null")
out["vis"] = h.js("document.visibilityState")

# visual page
h.goto_url("http://127.0.0.1:8811/visual")
h.wait_for_load()
out["cv_box"] = h.js("(() => { const c=document.querySelector('#cv'); const r=c.getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height}; })()")
try:
    bhkit.canvas_click("#cv", x=120, y=40)
    out["canvas_ok"] = True
except Exception as exc:
    out["canvas_ok"] = "%s: %s" % (type(exc).__name__, exc)
time.sleep(0.6)
out["visual_log"] = h.js("document.querySelector('#visual-log').textContent")

# helpers surface
out["helpers"] = [n for n in dir(h) if not n.startswith("_")][:60]

print(json.dumps(out, indent=2, ensure_ascii=False))
