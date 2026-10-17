import json, os, sys, time
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "E:/hermes-browser-kit-worktrees/T-220/kit"))
import bhkit
from bhkit import runtime
h = runtime.h()
out = {}
h.goto_url("http://127.0.0.1:8811/forms"); h.wait_for_load()
out["vis_before"] = h.js("document.visibilityState")
try:
    h.cdp("Page.bringToFront"); out["bring"] = "ok"
except Exception as e:
    out["bring"] = "%s: %s" % (type(e).__name__, e)
time.sleep(0.3)
out["vis_after"] = h.js("document.visibilityState")
bhkit.type_into({"css": "#f-title"}, "Invoice")
bhkit.click({"css": "#f-save"})
time.sleep(0.8)
st = json.loads(h.js("fetch('/__state').then(r=>r.text())"))
out["records"] = [(r['id'], r['title']) for r in st['records']][-2:]
h.goto_url("http://127.0.0.1:8811/visual"); h.wait_for_load()
try:
    h.cdp("Page.bringToFront")
except Exception: pass
bhkit.canvas_click("#cv", x=120, y=40)
time.sleep(0.6)
out["visual_log"] = h.js("document.querySelector('#visual-log').textContent")
out["vis2"] = h.js("document.visibilityState")
print(json.dumps(out, ensure_ascii=False))
