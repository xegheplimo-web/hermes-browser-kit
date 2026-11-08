// browser-control semantic snapshot — v2.1.0 (SKILL.md §0 step 2a / §4b)
// Usage (browser_exec):
//   snap = js(open(r'C:\Users\atton\AppData\Local\hermes\skills\web\browser-control\scripts\semantic-snapshot.js', encoding='utf-8').read())
// Returns: {url, title, scope, total, elements:[{id, role, name, enabled, selector, type?, checked?, expanded?, selected?}], truncated}
// Bounded observation: rendered interactive elements only, <=80 elements / ~12k chars. No input values, no password/token data.
(() => {
  const SEL = 'a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=tab],[role=checkbox],[role=radio],[role=switch],[role=combobox],[role=menuitem],[role=option],[contenteditable="true"]';
  const MAX_EL = 80;
  const MAX_CHARS = 12000;
  const isRendered = el => { const r = el.getBoundingClientRect(); if (r.width <= 0 || r.height <= 0) return false; const s = getComputedStyle(el); return s.visibility !== 'hidden' && s.display !== 'none'; };
  const accName = el => {
    let n = el.getAttribute('aria-label');
    if (!n) { const lb = el.getAttribute('aria-labelledby'); if (lb) { n = lb.split(/\s+/).map(id => { const t = document.getElementById(id); return t ? t.innerText : ''; }).join(' ').trim(); } }
    if (!n && el.labels && el.labels.length) n = [...el.labels].map(x => x.innerText).join(' ').trim();
    if (!n) n = (el.placeholder || '').trim();
    if (!n) n = (el.innerText || '').trim().split('\n')[0];
    if (!n && el.value && (el.type === 'submit' || el.type === 'button')) n = el.value;
    if (!n) n = (el.title || el.getAttribute('name') || '').trim();
    return (n || '').slice(0, 100);
  };
  const cssPath = el => {
    if (el.id) return '#' + CSS.escape(el.id);
    const nm = el.getAttribute('name');
    if (nm) return el.tagName.toLowerCase() + '[name="' + nm + '"]';
    let p = [], cur = el;
    while (cur && cur.nodeType === 1 && p.length < 3 && cur !== document.body) {
      let seg = cur.tagName.toLowerCase();
      const par = cur.parentElement;
      if (par) { const sib = [...par.children].filter(c => c.tagName === cur.tagName); if (sib.length > 1) seg += ':nth-of-type(' + (sib.indexOf(cur) + 1) + ')'; }
      const cls = (typeof cur.className === 'string' && cur.className.trim()) ? cur.className.trim().split(/\s+/)[0] : '';
      if (cls && !/^[0-9]/.test(cls)) seg += '.' + CSS.escape(cls);
      p.unshift(seg); cur = par;
    }
    return p.join(' > ') || null;
  };
  const cands = [document.querySelector('dialog[open]'), ...document.querySelectorAll('[role="dialog"]'), document.querySelector('main, [role="main"]')].filter(Boolean);
  let scope = null;
  for (const c of cands) { if ([...c.querySelectorAll(SEL)].some(isRendered)) { scope = c; break; } }
  scope = scope || document.body;
  const els = [...scope.querySelectorAll(SEL)].filter(isRendered);
  const isFormCtl = el => el.matches('input,textarea,select,[contenteditable="true"],[role="textbox"],[role="combobox"],[role="searchbox"],[role="spinbutton"]');
  const mapped = els.slice(0, MAX_EL * 4).map(el => {
    const o = { role: (el.getAttribute('role') || el.tagName.toLowerCase()), name: accName(el), enabled: !el.disabled, selector: cssPath(el) };
    if (el.type) o.type = el.type;
    if (el.type === 'checkbox' || el.type === 'radio') o.checked = el.checked;
    const ex = el.getAttribute('aria-expanded'); if (ex !== null) o.expanded = ex === 'true';
    const se = el.getAttribute('aria-selected'); if (se !== null) o.selected = se === 'true';
    o._p = isFormCtl(el) ? 0 : 1;
    return o;
  });
  mapped.sort((a, b) => a._p - b._p); // stable: form controls first, rest in DOM order
  const out = mapped.slice(0, MAX_EL);
  for (const o of out) delete o._p;
  out.forEach((o, i) => { o.id = i + 1; });
  const res = { url: location.href, title: document.title, scope: scope.tagName.toLowerCase(), total: els.length, elements: out, truncated: els.length > out.length };
  let s = JSON.stringify(res);
  if (s.length > MAX_CHARS) { while (res.elements.length > 0 && s.length > MAX_CHARS) { res.elements.pop(); res.truncated = true; s = JSON.stringify(res); } }
  return res;
})()
