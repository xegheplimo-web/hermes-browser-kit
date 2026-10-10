# T-202 — adversarial test site + verify_site harness check

A deliberately hostile static site for exercising a browser-automation kit, plus a
harness-runnable verification script. Frozen element IDs/semantics live in
`.orchestrator/INTERFACES.md` §3.

## Layout

- `tests/site/server.py` — stdlib-only dual HTTP server (port 8811 = site root,
  port 8812 = partner server). Loud failure if a port is occupied (no silent
  fallback); prints `LISTENING 8811/8812` once both are bound.
- `tests/site/index.html`, `app.js`, `style.css` — main page + all traps.
- `tests/site/frames/child.html` (+ `child.js`) — same-origin child frame.
- `tests/site/partner.html` — cross-origin partner page (served by 8812).
- `tests/site/popup.html` — popup window page.
- `tests/verify_site.py` — 11-step assertion script, runs inside the harness.
- Frame pages: `#partner-btn` / `#child-btn` are absolutely positioned at
  `top:150px` (clear of the in-flow heading+input) with `#partner-log` /
  `#child-log` kept below them; iframes render 240 px tall.

## Start the server

From the worktree root, using the pinned venv python:

```bash
"C:/Users/atton/AppData/Local/hermes/installs/6e6d900815cdde0a/environments/c8665f59091846f3a5576e2fe8255c49/venv/Scripts/python.exe" tests/site/server.py &
```

Smoke check:

```bash
curl -s http://127.0.0.1:8811/ | grep -c btn-rerender      # >= 1
curl -s http://127.0.0.1:8812/partner.html | grep -c partner-btn  # >= 1
```

Stop the server by killing the captured PID.

## Run verify_site

```bash
bash scripts/bhkit-run.sh tests/verify_site.py bhkit-site
```

Exit code 0 + stdout `VERIFY_SITE OK (n=11)` = all checks passed. Any failure prints
`VERIFY_SITE FAIL: <step>` and exits 1. The script uses only raw harness helpers
(`js`, `cdp`, `goto_url`, `wait_for_load`, `wait_for_element`, `click_at_xy`,
`iframe_target`) with small poll loops — never a bare sleep > 2 s on the assert path.

## What each trap tests

| Step | Element / route | Trap it exercises |
|------|-----------------|-------------------|
| 1 | `GET /` | Page loads; `body.data-ready="1"` is set immediately. |
| 2–3 | `#btn-delayed` | Late-injected DOM (~1.2 s after load): absent at load, appears later. Naive "load → immediately assert" check fails. |
| 4 | `#btn-text` | Plain click-by-box-center via `click_at_xy`; label must read exactly `Save changes`; event lands in `#log`. |
| 5 | `#iframe-same` → `#child-btn` | Same-origin iframe: NO own CDP target — driven from the parent via `iframe.contentDocument` (click + child-log read go straight through the child document). |
| 6 | `#iframe-cross` → `#partner-btn` | Cross-origin iframe on 8812 (OOPIF): `iframe_target("8812")` after `wait_for_network_idle` (short poll — the frame may attach late), then click + log read on that target. |
| 7 | `#shadow-open-host` → `#so-btn` | Open Shadow DOM: must pierce `shadowRoot` via JS (`host.shadowRoot.getElementById`); event goes to the page-level `#log`. |
 8 | `#canvas-btn` | Canvas painted as a button (`Canvas OK`): no DOM button inside — must click by bounding-box coordinates. |
| 9 | `#slow-region`, `/api/slow` | Async fetch (`loading…` → `SLOW OK` after ~1.5 s) without reload: requires polling element text. |
| 10 | `#btn-alert` | Native `alert("confirm me")`: page JS thread freezes until the dialog is handled via CDP `Page.handleJavaScriptDialog`; event is logged only after handling. |
| 11 | `#upload-visible`, `#upload-hidden` | File inputs exist (one `display:none`) — visibility checks must distinguish DOM presence from rendered visibility. File setting itself is M1 territory. |

## Other site traps (not in the 11 steps — M1 targets)

- `#btn-rerender` — replaces the whole `#panel` div on click (stale-element / re-query trap).
- `#shadow-closed-host` — closed shadow root; expected NOT pierceable from outside.
- `#upload-visible` / `#upload-hidden` change events log `EV|upload|visible:<name>,hidden:<name>`.
- `#link-blob-download` / `#link-server-download` — blob and server (`/downloads/report.csv`) downloads.
- `#btn-popup` — opens `/popup.html`; popup logs `EV|popup-btn|ok` in its own `#popup-log`.
- `#btn-toast` — click logs `EV|btn-toast|ok`; ~300 ms later a `.toast-error` div (`Something failed`) appears.
- `#sticky-overlay` — fixed 50 px overlay (z-index 9999) deliberately covering `#overlay-btn` (~30 px from top): naive click hits the overlay; scroll-then-click succeeds.
- `POST /upload` — echoes `{"ok":true,"name":<file name>,"size":<bytes>}`.
- `GET /downloads/report.csv` — `text/csv` with `Content-Disposition: attachment; filename="report.csv"`.
