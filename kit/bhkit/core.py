"""bhkit core — public API (INTERFACES §2.3).

wait_until / wait_gone / wait_stable / find / click / click_text / type_into /
read_text / get_state plus the §2.2 exception surface. Everything reaches the
browser through ``runtime.h()`` at call time; nothing here runs at import.
"""
import json
import time

from . import runtime


# --- exceptions (§2.2, FROZEN) ------------------------------------------------
class BhkitError(Exception):
    """Base class for all bhkit errors."""


class WaitTimeout(BhkitError):
    """Condition not met in time; message includes url + last value."""


class TargetNotFound(BhkitError):
    """Target could not be resolved."""


class VerifyFailed(BhkitError):
    """Post-action verification failed after all attempts."""


# --- JS library ---------------------------------------------------------------
# Injected into every evaluate call. bhCand = interactive candidate set
# (buttons, links, inputs, selects, textareas, [role=button], h1-h6, labels,
# plus div/span carrying an onclick handler). bhPick resolves a target spec:
# {x,y} -> elementFromPoint, {css,index}, {text,tag} with exact-trim-equality
# pass first then case-insensitive substring, visible-first.
_JS_LIB = r"""
const BH_SEL='button,a,input,select,textarea,[role="button"],h1,h2,h3,h4,h5,h6,label';
function bhLab(e){
  let t=(e.innerText||'').trim();
  if(!t)t=(e.value!==undefined&&e.value!==null?String(e.value):'').trim();
  if(!t)t=(e.getAttribute('aria-label')||'').trim();
  if(!t)t=(e.getAttribute('placeholder')||'').trim();
  if(!t)t=(e.getAttribute('title')||'').trim();
  return t;
}
function bhVis(e,r){
  r=r||e.getBoundingClientRect();
  try{
    if(typeof e.checkVisibility==='function')
      return e.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&(r.width>0||r.height>0);
  }catch(_){}
  const s=getComputedStyle(e);
  return s.display!=='none'&&s.visibility!=='hidden'&&s.opacity!=='0'&&(r.width>0||r.height>0);
}
function bhHint(e){
  if(e.id)return'#'+e.id;
  const tag=e.tagName.toLowerCase();
  const cn=(typeof e.className==='string'?e.className:'').trim().split(/\s+/).filter(Boolean);
  if(cn.length)return tag+'.'+cn[0];
  const p=e.parentElement;
  if(p){const same=[].slice.call(p.children).filter(c=>c.tagName===e.tagName);
    if(same.length>1)return tag+':nth-of-type('+(same.indexOf(e)+1)+')';}
  return tag;
}
function bhMeta(e){
  const r=e.getBoundingClientRect();
  return{tag:e.tagName.toLowerCase(),text:bhLab(e).slice(0,160),
    x:r.x,y:r.y,w:r.width,h:r.height,visible:bhVis(e,r),
    disabled:!!(e.disabled||e.hasAttribute('disabled')||e.getAttribute('aria-disabled')==='true'),
    hint:bhHint(e)};
}
function bhCand(){
  const els=[].slice.call(document.querySelectorAll(BH_SEL));
  const extras=document.querySelectorAll('div,span');
  for(const e of extras)if(e.onclick||e.hasAttribute('onclick'))els.push(e);
  return els;
}
function bhMatch(e,spec){
  if(spec.tag&&e.tagName.toLowerCase()!==String(spec.tag).toLowerCase())return false;
  if(spec.text===null||spec.text===undefined)return true;
  const t=bhLab(e).trim(),w=String(spec.text).trim();
  if(!t)return false;
  return spec.exact?t===w:t.toLowerCase().indexOf(w.toLowerCase())>=0;
}
function bhList(spec){
  const els=spec.css?[].slice.call(document.querySelectorAll(spec.css)):bhCand();
  return els.filter(e=>bhMatch(e,spec));
}
function bhPick(spec){
  if(spec.x!==undefined&&spec.x!==null&&spec.y!==undefined&&spec.y!==null)
    return document.elementFromPoint(spec.x,spec.y);
  let els=bhList({css:spec.css||null,tag:spec.tag||null,text:spec.text,exact:true});
  if(!els.length&&spec.text!==null&&spec.text!==undefined)
    els=bhList({css:spec.css||null,tag:spec.tag||null,text:spec.text,exact:false});
  if(!els.length)return null;
  const i=spec.index||0;
  if(i)return els[i]||null;
  for(const e of els)if(bhVis(e))return e;
  return els[0];
}
function bhFire(e){
  let fired=false;
  const seq=[[window.PointerEvent,'pointerdown'],[window.MouseEvent,'mousedown'],
             [window.PointerEvent,'pointerup'],[window.MouseEvent,'mouseup'],
             [window.MouseEvent,'click']];
  for(const s of seq){
    if(!s[0])continue;
    let ev=null;
    try{ev=new s[0](s[1],{bubbles:true,cancelable:true,composed:true,view:window});}
    catch(_){try{ev=new s[0](s[1],{bubbles:true,cancelable:true});}catch(__){}}
    if(ev){try{e.dispatchEvent(ev);fired=true;}catch(_){}}
  }
  return fired;
}
function bhActivate(e){
  const nat=['BUTTON','A','INPUT','SELECT','TEXTAREA','LABEL','SUMMARY','OPTION'];
  const c=(e.closest&&(e.closest('button,a,input,select,textarea,label,summary')||e))||e;
  if(nat.indexOf((c.tagName||'').toUpperCase())>=0&&typeof c.click==='function'){
    try{c.click();return true;}catch(_){}
  }
  return bhFire(c);
}
"""

_STABLE_EXPR = (
    "document.body ? (document.body.childElementCount + ':' + "
    "document.body.innerText.length) : '0'"
)


def _eval(body):
    """Evaluate a JS IIFE body (the bh* helpers are in scope)."""
    return runtime.h().js("(()=>{" + _JS_LIB + body + "})()")


def _spec(target):
    """Normalize a public target into a resolver spec dict."""
    if isinstance(target, str):
        return {"css": target, "index": 0}
    if isinstance(target, dict):
        if "x" in target and "y" in target:
            return {"x": target["x"], "y": target["y"]}
        if "css" in target:
            return {"css": target["css"], "index": int(target.get("index") or 0)}
        if "text" in target:
            spec = {"text": target["text"]}
            if target.get("tag"):
                spec["tag"] = target["tag"]
            return spec
    raise TargetNotFound(f"unsupported target: {target!r}")


def _is_point(spec):
    return "x" in spec and "y" in spec and "css" not in spec and "text" not in spec


def _url():
    return runtime._current_url()


def _guarded_dispatch(kind, fn):
    """Early-delegate into action_guard when the guard is enabled (§6.2/§6.7).

    OFF (default): runs ``fn`` directly — zero behavior change. ON: routes
    through ``action_guard._dispatch_input`` (lease + revision + focus mutex).
    """
    try:
        from . import action_guard
    except Exception:
        return fn()
    return action_guard.guarded(kind, fn)


def _wait_value(condition, timeout, interval, message=None):
    """Poll condition until truthy; returns (value, polls). Untraced — shared
    by wait_until and by the verify phase inside click/type_into so each public
    action still emits exactly one trace line."""
    deadline = time.time() + timeout
    last = None
    polls = 0
    while True:
        polls += 1
        try:
            v = runtime.h().js(condition) if isinstance(condition, str) else condition()
            last = v
            if v:
                return v, polls
        except Exception as e:
            last = e
        if time.time() >= deadline:
            raise WaitTimeout(
                f"{message or 'condition'} not met within {timeout}s at {_url()}; last={last!r}"
            )
        time.sleep(interval)


def _resolve_scroll(spec) -> "dict | None":
    """Find target and scrollIntoView; returns meta dict (or point dict)."""
    if _is_point(spec):
        return {"tag": None, "text": None, "x": spec["x"], "y": spec["y"],
                "w": 1, "h": 1, "visible": True, "disabled": False, "hint": "point"}
    meta = _eval(
        "const e=bhPick(" + json.dumps(spec) + ");if(!e)return null;"
        "try{e.scrollIntoView({block:'center',inline:'center',behavior:'instant'});}"
        "catch(_){try{e.scrollIntoView();}catch(__){}}"
        "return bhMeta(e);"
    )
    return meta if isinstance(meta, dict) else None


def _rebox(spec) -> "dict | None":
    """Re-resolve and return a fresh {x,y,w,h,cx,cy,hit,hitOk} box: center
    clamped to the viewport + an elementFromPoint hit-test at that center
    (hitOk = the center reaches the target element or one of its descendants).
    None when the element is gone."""
    if _is_point(spec):
        x, y = float(spec["x"]), float(spec["y"])
        return {"x": x, "y": y, "w": 1, "h": 1, "cx": x, "cy": y,
                "hit": "point", "hitOk": True}
    box = _eval(
        "const e=bhPick(" + json.dumps(spec) + ");if(!e)return null;"
        "const r=e.getBoundingClientRect();"
        "const cx=Math.max(0,Math.min(r.x+r.width/2,innerWidth-1));"
        "const cy=Math.max(0,Math.min(r.y+r.height/2,innerHeight-1));"
        "const h=document.elementFromPoint(cx,cy);"
        "const hitOk=!!h&&(h===e||e.contains(h));"
        "return{x:r.x,y:r.y,w:r.width,h:r.height,cx:cx,cy:cy,"
        "hit:h?(h.tagName||'').toLowerCase():null,hitOk:hitOk};"
    )
    return box if isinstance(box, dict) else None


def _scan_clean_point(spec, box):
    """Bounded clean-point scan inside box ∩ viewport (§2.9, D-012): ONE
    _eval round-trip. Probes up to 16 candidate points (center, edge
    midpoints + corners inset ~10%, then a small inner grid); the FIRST
    candidate whose elementFromPoint lands in the target subtree wins
    (same containment rule as _rebox.hitOk). Candidates outside the
    viewport are skipped. Returns {"used", "px", "py", "n"}; used=False
    means no clean point exists and the caller takes the JS fallback.
    """
    res = _eval(
        "const e=bhPick(" + json.dumps(spec) + ");if(!e)return{used:false,n:0};"
        "const B=" + json.dumps(
            {"x": box["x"], "y": box["y"], "w": box["w"], "h": box["h"]}) + ";"
        "const IW=innerWidth-1,IH=innerHeight-1;"
        "const FR=[[.5,.5],[.5,.1],[.5,.9],[.1,.5],[.9,.5],"
        "[.1,.1],[.9,.1],[.1,.9],[.9,.9],"
        "[.25,.25],[.75,.25],[.25,.75],[.75,.75],"
        "[.5,.25],[.25,.5],[.75,.5]];"
        "const seen={};let n=0;"
        "for(const f of FR){"
        "const px=B.x+B.w*f[0],py=B.y+B.h*f[1];"
        "if(px<0||px>IW||py<0||py>IH)continue;"
        "const k=Math.round(px)+','+Math.round(py);if(seen[k])continue;"
        "seen[k]=1;n++;"
        "const h=document.elementFromPoint(px,py);"
        "if(h&&(h===e||e.contains(h)))return{used:true,px:px,py:py,n:n};"
        "}"
        "return{used:false,n:n};"
    )
    return res if isinstance(res, dict) else {"used": False, "n": 0}


def _mouse_click(x, y):
    """Real mouse click at viewport (x,y): press -> release.

    DEVIATION from §2.3's "move->press->release": on Chrome >=154 an attached
    BACKGROUND tab never acks Input.dispatchMouseEvent type=mouseMoved /
    mouseWheel (the daemon's dedicated tab is created background=True) — the
    IPC call times out after 5s. The same events answer in ~20ms on an
    activated tab, but activating steals the user's visible Chrome tab, which
    named daemons exist to avoid. press/release alone deliver a real trusted
    click (identical to helpers.click_at_xy).
    """
    cdp = runtime.h().cdp
    cdp("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y,
        button="left", clickCount=1)
    cdp("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y,
        button="left", clickCount=1)


# T-271: rerender-race hardening for coordinate clicks. press and release are
# separate CDP round-trips (~ms apart); a DOM swap landing between them makes
# Chrome synthesize `click` on no common ancestor — the event never fires and
# the click is silently lost while click() still reports ok. The watch below
# arms a capture-phase listener, then verifies a click event actually reached
# the target's subtree; a proven miss re-resolves and retries, bounded.
_CLICK_WATCH_JS = (
    "if(!window.__bhKitWatch){"
    "window.__bhKitWatch=function(ev){"
    "if(!window.__bhKitArm)return;"
    "if(ev.type==='mouseup')window.__bhKitUp=ev.target||null;"
    "else if(ev.type==='click')window.__bhKitLast=ev.target||null;"
    "};"
    "document.addEventListener('mouseup',window.__bhKitWatch,true);"
    "document.addEventListener('click',window.__bhKitWatch,true);}"
)

_CLICK_SETTLE = 0.3        # bounded wait for the release half to be processed
_CLICK_MOUSE_RETRIES = 2   # re-dispatches after a proven miss (<=1s each)


def _click_arm(spec):
    """Re-resolve `spec`, tag the node and arm the click-watch. One eval."""
    return _eval(
        _CLICK_WATCH_JS +
        "const e=bhPick(" + json.dumps(spec) + ");if(!e)return{found:false};"
        "window.__bhKitArm=1;window.__bhKitLast=null;window.__bhKitUp=null;"
        "window.__bhKitNode=e;return{found:true};"
    )


def _click_check(spec):
    """Decisive watch read once mouseup has been seen.

    `landed` = the recorded click target is the aimed node, inside it, or
    inside the freshly re-resolved pick (covers a swap BEFORE press). A null
    click record after mouseup means Chrome synthesized no click at all —
    the proven mid-dispatch swap signature.
    """
    return _eval(
        "const up=window.__bhKitUp||null;"
        "if(!up)return{up:false};"
        "window.__bhKitArm=0;"
        "const last=window.__bhKitLast||null;"
        "const node=window.__bhKitNode||null;"
        "window.__bhKitLast=null;window.__bhKitUp=null;window.__bhKitNode=null;"
        "const cur=bhPick(" + json.dumps(spec) + ");"
        "let landed=false;"
        "if(last){try{landed=(last===node)||(node&&node.contains(last))||"
        "(cur&&(last===cur||cur.contains(last)));}catch(_){}}"
        "let replaced=true;"
        "try{replaced=!(node&&node.isConnected)||cur!==node;}catch(_){}"
        "const d=function(el){if(!el)return null;"
        "let s=(el.tagName||'?').toLowerCase();if(el.id)s+='#'+el.id;return s;};"
        "let lt=null,ct=null,nt=null;"
        "try{lt=d(last);}catch(_){}try{ct=d(cur);}catch(_){}"
        "try{nt=d(node);}catch(_){}"
        "return{up:true,landed:landed,replaced:replaced,last:lt,cur:ct,node:nt};"
    )


def _click_settled(spec, timeout=_CLICK_SETTLE):
    """Poll the watch until the release half settles.

    Returns the decisive check dict {up, landed, replaced, ...} once mouseup
    has been seen, else None (inconclusive: eval failure, or no mouseup
    within `timeout` — input may still be queued).
    """
    deadline = time.time() + timeout
    while True:
        try:
            st = _click_check(spec)
        except Exception:
            return None
        if not isinstance(st, dict):
            return None
        if st.get("up"):
            return st
        if time.time() >= deadline:
            return None
        time.sleep(0.02)


def _mouse_click_guarded(spec, x, y):
    """_mouse_click hardened against mid-dispatch node replacement (T-271).

    Re-resolves `spec` immediately before dispatch (fresh node + watch),
    sends press/release, then verifies the click event reached the target.
    A proven miss re-resolves for fresh coordinates and retries — at most
    `_CLICK_MOUSE_RETRIES` times, no sleeps, each cycle well under 1s.
    Inconclusive checks return silently so callers keep their existing
    settle/verify/ok semantics unchanged.
    """
    for _ in range(_CLICK_MOUSE_RETRIES + 1):
        try:
            arm = _click_arm(spec)
        except Exception:
            return
        if not isinstance(arm, dict) or not arm.get("found"):
            return
        _mouse_click(x, y)  # CDP errors propagate to the attempt loop
        settled = _click_settled(spec)
        # Retry only on the proven signature: click missed AND the aimed
        # node was actually swapped. A miss on a still-current node (page
        # suppressing click, delegation to an ancestor) keeps old behavior.
        if settled is None or settled.get("landed") or not settled.get("replaced"):
            return
        box = _rebox(spec)
        if not isinstance(box, dict):
            return
        x, y = box["cx"], box["cy"]


def _js_click(spec):
    """Synthetic activation fallback (no usable box, or covered center).

    bhActivate: native .click() for real clickables (button/a/input/...);
    a full pointerdown->mousedown->pointerup->mouseup->click sequence
    otherwise (wrapper divs/SVGs have no .click and React widgets often
    listen on pointer events). True on dispatch.
    """
    return bool(_eval(
        "const e=bhPick(" + json.dumps(spec) + ");if(!e)return false;"
        "return bhActivate(e);"
    ))


def _reactivate():
    """Best-effort re-activation of the daemon's tab before a retry.

    D-007: coordinate clicks are silently swallowed on a deactivated tab
    (sent, never delivered); activation can be lost mid-run. Re-activating
    on the failure path makes retries meaningful. Never raises.
    """
    try:
        h = runtime.h()
        h.activate_tab(h.current_tab())
    except Exception:
        pass


def _point(target, settle) -> "tuple[dict, dict, dict]":
    """Shared resolve->scroll->settle->rebox phase of click/type_into."""
    spec = _spec(target)
    meta = _resolve_scroll(spec)
    if meta is None:
        raise TargetNotFound(f"no element for target {target!r} at {_url()}")
    time.sleep(settle)
    box = _rebox(spec)
    if box is None:
        raise TargetNotFound(f"target vanished before click: {target!r} at {_url()}")
    return spec, meta, box


def _run_verify(verify, timeout):
    """Run a post-action verify (JS string or callable); raises VerifyFailed."""
    try:
        _wait_value(verify, timeout=timeout, interval=0.2)
    except Exception as e:
        raise VerifyFailed(str(e)) from e


# --- public API (§2.3) --------------------------------------------------------
def wait_until(condition, timeout=10.0, interval=0.25, message=None):
    """Poll until `condition` (JS expression string or callable) is truthy.

    Returns the truthy value. Per-poll exceptions count as falsy (last error
    remembered). Timeout raises WaitTimeout with url + last value.
    """
    t0 = time.time()
    try:
        value, polls = _wait_value(condition, timeout, interval, message)
    except Exception as e:
        runtime.trace_event("wait_until", condition, False, 1,
                            time.time() - t0, None, error=e)
        raise
    runtime.trace_event("wait_until", condition, True, polls, time.time() - t0, None)
    runtime.recorder_notify("wait", (round(time.time() - t0, 3),))
    return value


def wait_gone(js_expr, timeout=10.0, interval=0.25):
    """Wait until `js_expr` evaluates falsy (truthy = still present).

    Per-poll exceptions are treated as 'not gone' (the context may be
    mid-navigation) and recorded as the last value. Returns None.
    """
    t0 = time.time()
    deadline = t0 + timeout
    last = None
    polls = 0
    try:
        while True:
            polls += 1
            try:
                last = runtime.h().js(js_expr)
                if not last:
                    break
            except Exception as e:
                last = e
            if time.time() >= deadline:
                raise WaitTimeout(
                    f"wait_gone: expression still truthy within {timeout}s at {_url()}; last={last!r}"
                )
            time.sleep(interval)
    except Exception as e:
        runtime.trace_event("wait_gone", js_expr, False, polls,
                            time.time() - t0, None, error=e)
        raise
    runtime.trace_event("wait_gone", js_expr, True, polls, time.time() - t0, None)
    runtime.recorder_notify("wait", (round(time.time() - t0, 3),))
    return None


def wait_stable(js_expr=None, quiet=0.6, timeout=15.0):
    """Wait until `js_expr` returns an unchanged value for `quiet` seconds.

    Default expression tracks body child count + innerText length (§2.3).
    Evaluation errors reset the stability clock. Returns None.
    """
    expr = js_expr or _STABLE_EXPR
    t0 = time.time()
    deadline = t0 + timeout
    last = object()
    stable_since = None
    last_seen = None
    polls = 0
    step = min(0.25, max(0.05, quiet / 4.0))
    try:
        while True:
            polls += 1
            try:
                v = runtime.h().js(expr)
            except Exception as e:
                last = object()          # never equal -> keeps clock resetting
                last_seen = e
                stable_since = time.time()
            else:
                now = time.time()
                last_seen = v
                if v != last:
                    last = v
                    stable_since = now
                elif stable_since is not None and now - stable_since >= quiet:
                    break
            if time.time() >= deadline:
                raise WaitTimeout(
                    f"page not stable within {timeout}s at {_url()}; last={last_seen!r}"
                )
            time.sleep(step)
    except Exception as e:
        runtime.trace_event("wait_stable", expr, False, polls,
                            time.time() - t0, None, error=e)
        raise
    runtime.trace_event("wait_stable", expr, True, polls, time.time() - t0, None)
    runtime.recorder_notify("wait", (round(time.time() - t0, 3),))
    return None


def find(text=None, css=None, exact=False, limit=5):
    """Locate interactive elements; returns up to `limit` dicts, visible first.

    dicts: {tag, text, x, y, w, h, visible, disabled, hint} in viewport CSS px.
    `css` matches via querySelectorAll; `text` matches exact (trim equality)
    when exact=True else case-insensitive substring. No args -> the interactive
    candidate set.
    """
    t0 = time.time()
    spec = {"css": css or None, "text": text, "exact": bool(exact)}
    try:
        metas = _eval(
            "const els=bhList(" + json.dumps(spec) + ");"
            "return els.map(e=>bhMeta(e));"
        ) or []
        metas.sort(key=lambda m: not m.get("visible"))
        metas = metas[: max(1, int(limit))]
    except Exception as e:
        runtime.trace_event("find", {"text": text, "css": css}, False, 1,
                            time.time() - t0, None, error=e)
        raise
    runtime.trace_event("find", {"text": text, "css": css}, True, 1,
                        time.time() - t0, None)
    return metas


def click(target, verify=None, timeout=8.0, attempts=2, settle=0.12):
    """Real-mouse click on `target` with fresh re-resolve per attempt.

    target: "<css>" | {"text": str, "tag"?} | {"css": str, "index"?} | {"x","y"}.
    Flow per attempt: resolve -> scrollIntoView -> settle -> re-read box ->
    hit-test the box center (document.elementFromPoint, Playwright-style
    "receives events") -> real mouse press/release only when the center
    reaches the target — each dispatch re-resolves the node and verifies
    the click event reached the target subtree, retrying bounded on a
    mid-dispatch node swap (T-271); a covered center first runs the §2.9
    clean-point scan (bounded candidates inside box ∩ viewport, ONE
    round-trip) and a real mouse click lands on the first clean point
    found; only when no clean point exists — or the box is zero-size —
    does it fall back to synthetic activation (bhActivate; via="js";
    covered=True whenever the center was unreachable, so a covering
    overlay can never silently eat a click meant for the target)
    -> settle -> verify.
    verify=None means "box existed and click dispatched"; a JS string/callable
    is awaited via wait_until semantics inside the retry loop — VerifyFailed
    is raised only after the last attempt, TargetNotFound when resolution
    never succeeded. Before each retry the tab is re-activated (D-007: a
    deactivated tab silently swallows coordinate clicks).
    Returns {"ok", "attempts", "box": {x,y,w,h}, "url", "via", "covered",
    "point"?: {x,y}, "scan"?: {"used", "candidates"}} — point = the
    actually clicked point on every mouse-backed path (absent on js);
    scan is present only when the covered-center branch ran.
    When the action guard is enabled (BH_GUARD=1 / action_guard.enable()) the
    call routes through action_guard._dispatch_input and the result gains a
    "lease" key; guard-OFF behavior is unchanged.
    """
    return _guarded_dispatch(
        "click",
        lambda: _click_impl(
            target, verify=verify, timeout=timeout,
            attempts=attempts, settle=settle,
        ),
    )


def _click_impl(target, verify=None, timeout=8.0, attempts=2, settle=0.12):
    t0 = time.time()
    tries = max(1, int(attempts))
    last_err = None
    for attempt in range(1, tries + 1):
        try:
            spec, meta, box = _point(target, settle)
            via = "mouse"
            covered = False
            point = None
            scan = None
            if _is_point(spec):
                _mouse_click(box["cx"], box["cy"])
                point = {"x": box["cx"], "y": box["cy"]}
            elif not (box["w"] > 0 and box["h"] > 0):
                if not _js_click(spec):
                    raise TargetNotFound(f"target vanished before click: {target!r} at {_url()}")
                via = "js"
            elif box.get("hitOk"):
                _mouse_click_guarded(spec, box["cx"], box["cy"])
                point = {"x": box["cx"], "y": box["cy"]}
            else:
                # Center covered by another element (§2.9): scan for a clean
                # point inside the target first — a real click there still
                # reaches it. Only when no clean point exists do we
                # synthesize on the target.
                covered = True
                scan = _scan_clean_point(spec, box)
                if scan.get("used"):
                    _mouse_click_guarded(spec, scan["px"], scan["py"])
                    point = {"x": scan["px"], "y": scan["py"]}
                else:
                    if not _js_click(spec):
                        raise TargetNotFound(f"target vanished before click: {target!r} at {_url()}")
                    via = "js"
            time.sleep(settle)
            if verify is not None:
                _run_verify(verify, timeout)
            result = {
                "ok": True,
                "attempts": attempt,
                "box": {"x": box["x"], "y": box["y"], "w": box["w"], "h": box["h"]},
                "url": _url(),
                "via": via,
                "covered": covered,
            }
            if point is not None:
                result["point"] = point
            if scan is not None:
                result["scan"] = {"used": bool(scan.get("used")),
                                  "candidates": int(scan.get("n") or 0)}
            runtime.trace_event("click", target, True, attempt,
                                time.time() - t0, verify)
            runtime.recorder_notify("click_at_xy", (box["cx"], box["cy"]))
            return result
        except Exception as e:
            last_err = e
            if attempt < tries:
                _reactivate()
                time.sleep(min(0.3, settle + 0.1))
    err = VerifyFailed(str(last_err)) if isinstance(last_err, VerifyFailed) else last_err
    runtime.trace_event("click", target, False, tries, time.time() - t0,
                        verify, error=err)
    raise err


def click_text(text, verify=None, **kw):
    """click({"text": text}, ...) — locate an interactive element by label."""
    return _guarded_dispatch(
        "click",
        lambda: _click_impl({"text": text}, verify=verify, **kw),
    )


def type_into(target, text, verify=None, clear=True, submit=False, timeout=8.0):
    """Real-click focus, then Input.insertText (multiline ok).

    clear=True selects the element's existing content first (element.select()
    or a Range for contenteditable) so insertText replaces it; clear=False
    appends at the caret. Default verify: element value (or innerText) equals
    `text` after typing — ends-with when appending. submit=True presses Enter
    after verify. Returns {"ok", "box", "url", "submitted"}.
    Guard-enabled calls route through action_guard._dispatch_input.
    """
    return _guarded_dispatch(
        "type_into",
        lambda: _type_into_impl(
            target, text, verify=verify, clear=clear, submit=submit,
            timeout=timeout,
        ),
    )


def _type_into_impl(target, text, verify=None, clear=True, submit=False,
                    timeout=8.0):
    t0 = time.time()
    text = "" if text is None else str(text)
    try:
        spec, meta, box = _point(target, 0.12)
        if not _is_point(spec):
            _eval(
                "const e=bhPick(" + json.dumps(spec) + ");if(!e)return null;"
                "if(document.activeElement!==e){try{e.focus();}catch(_){}}"
                "return document.activeElement===e;"
            )
        if clear:
            if _is_point(spec):
                hh = runtime.h()
                try:
                    mods = hh._select_all_modifier()
                except Exception:
                    mods = 2
                sel = {"key": "a", "code": "KeyA", "modifiers": mods,
                       "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65,
                       "commands": ["SelectAll"]}
                hh.cdp("Input.dispatchKeyEvent", type="rawKeyDown", **sel)
                hh.cdp("Input.dispatchKeyEvent", type="keyUp",
                       **{k: v for k, v in sel.items() if k != "commands"})
            else:
                _eval(
                    "const e=bhPick(" + json.dumps(spec) + ");if(!e)return false;"
                    "if(typeof e.select==='function'){try{e.select();return true;}catch(_){}}"
                    "const r=document.createRange();r.selectNodeContents(e);"
                    "const s=getSelection();s.removeAllRanges();s.addRange(r);return true;"
                )
        runtime.h().cdp("Input.insertText", text=text)
        if verify is None:
            cmp = "endsWith" if not clear else "eq"
            verify_expr = (
                "(()=>{" + _JS_LIB +
                "const e=bhPick(" + json.dumps(spec) + ");if(!e)return false;"
                "const v=(e.value!==undefined&&e.value!==null)?String(e.value):String(e.innerText||'');"
                + ("return v.endsWith(" + json.dumps(text) + ");"
                   if cmp == "endsWith" else
                   "return v===" + json.dumps(text) + ";")
                + "})()"
            )
            _run_verify(verify_expr, timeout)
        else:
            _run_verify(verify, timeout)
        if submit:
            runtime.h().press_key("Enter")
            runtime.recorder_notify("press_key", ("Enter",))
        result = {
            "ok": True,
            "box": {"x": box["x"], "y": box["y"], "w": box["w"], "h": box["h"]},
            "url": _url(),
            "submitted": bool(submit),
        }
        runtime.trace_event("type_into", target, True, 1, time.time() - t0, verify)
        runtime.recorder_notify("fill_input",
                                (spec.get("css") or meta.get("hint") or repr(target)[:80], text))
        return result
    except Exception as e:
        err = e
        runtime.trace_event("type_into", target, False, 1, time.time() - t0,
                            verify, error=err)
        raise


def read_text(target):
    """Return the resolved element's label/value text. TargetNotFound if missing."""
    t0 = time.time()
    try:
        spec = _spec(target)
        value = _eval(
            "const e=bhPick(" + json.dumps(spec) + ");if(!e)return null;return bhLab(e);"
        )
        if value is None:
            raise TargetNotFound(f"no element for target {target!r} at {_url()}")
    except Exception as e:
        runtime.trace_event("read_text", target, False, 1, time.time() - t0,
                            None, error=e)
        raise
    runtime.trace_event("read_text", target, True, 1, time.time() - t0, None)
    return value


def get_state(target):
    """{found, visible, disabled, value, text, box, url} — never raises on a
    missing element (found=False)."""
    t0 = time.time()
    try:
        spec = _spec(target)
    except Exception as e:
        runtime.trace_event("get_state", target, False, 1, time.time() - t0,
                            None, error=e)
        return {"found": False, "visible": False, "disabled": False,
                "value": None, "text": None, "box": None, "url": _url()}
    try:
        st = _eval(
            "const e=bhPick(" + json.dumps(spec) + ");"
            "if(!e)return{found:false,visible:false,disabled:false,value:null,"
            "text:null,box:null,url:location.href};"
            "const r=e.getBoundingClientRect();const m=bhMeta(e);"
            "return{found:true,visible:m.visible,disabled:m.disabled,"
            "value:(e.value!==undefined&&e.value!==null?e.value:null),text:m.text,"
            "box:{x:r.x,y:r.y,w:r.width,h:r.height},url:location.href};"
        ) or {"found": False}
        st.setdefault("url", _url())
        for k, d in (("visible", False), ("disabled", False), ("value", None),
                     ("text", None), ("box", None)):
            st.setdefault(k, d)
    except Exception as e:
        runtime.trace_event("get_state", target, False, 1, time.time() - t0,
                            None, error=e)
        return {"found": False, "visible": False, "disabled": False,
                "value": None, "text": None, "box": None, "url": _url()}
    runtime.trace_event("get_state", target, True, 1, time.time() - t0, None)
    return st
