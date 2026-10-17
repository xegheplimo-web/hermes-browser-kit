import json, os, sys
sys.path.insert(0, os.environ.get("BH_KIT_ROOT", "E:/hermes-browser-kit-worktrees/T-220/kit"))
from bhkit import runtime
h = runtime.h()
h.goto_url("http://127.0.0.1:8811/ops"); h.wait_for_load()
info = h.page_info()
out = {"page_info_keys": sorted(info.keys()) if isinstance(info, dict) else str(type(info)),
       "page_info": {k: info[k] for k in list(info)[:8]} if isinstance(info, dict) else None}
tg = h.cdp("Target.getTargets")
pages = [t for t in tg.get("targetInfos", []) if t.get("type") == "page"]
out["targets"] = [(p.get("targetId")[:8], p.get("url")[:60]) for p in pages]
print(json.dumps(out, ensure_ascii=False))
