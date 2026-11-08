# CDP capability map — browser_exec (verified live 12/10/2026)

Nguồn: kiểm chứng trực tiếp trên Chrome 154 · browser-harness 0.1.13 · bhkit 0.3.0 (phiên 12/10/2026).
Mọi mảnh dưới đây đã CHẠY THẬT — dùng trước khi tự phát minh lại. Side-effect gọi mạng nhớ bọc `void (...)` để khỏi treo evaluate (xem SKILL.md §5, pitfall awaitPromise).

## 1. Console & lỗi JS (observability)
- `cdp('Runtime.enable')` (một lần trong call) → `drain_events()` chứa `Runtime.consoleAPICalled` / `Runtime.exceptionThrown`.
- Arg: primitives có `.value`; object/array chỉ `.description`/preview — cần giá trị đầy đủ thì log bằng `JSON.stringify` (hoặc thử `Runtime.getProperties`, chưa test).
- `drain_events()` là drain CHUNG (Network+Runtime+Page+Target+Fetch…) và TIÊU THỤ buffer — lọc theo `e['method']`.

## 2. Dialogs (alert/confirm/prompt/beforeunload)
- Sự kiện: `Page.javascriptDialogOpening` (Page domain harness bật sẵn) — hiện trong `drain_events()`.
- Trả lời: `cdp('Page.handleJavaScriptDialog', accept=True|False[, promptText='..'])`.
- alert gọi ĐỒNG BỘ trong `js()` khoá renderer → js() treo; schedule `void setTimeout(()=>alert('x'),50)` → drain → respond. (verified: 'bhdlg-probe' → accept → page sống lại.)
- Đường built-in tools (khi browser_cdp/browser_dialog registered): supervisor surface `pending_dialogs` trong `browser_snapshot` → tool `browser_dialog(action, prompt_text, dialog_id)`; policy `browser.dialog_policy`: must_respond (mặc định, auto-dismiss sau 300s) / auto_dismiss / auto_accept.

## 3. Performance counters
- `cdp('Performance.enable')` TRƯỚC, rồi `cdp('Performance.getMetrics')` → ~36 metrics (Nodes, JSEventListeners, Documents, Frames, LayoutObjects…). Chưa enable → mảng rỗng (đã gặp).

## 4. Chặn request (block)
- `cdp('Network.enable')` + `cdp('Network.setBlockedURLs', urls=['*pattern*'])` → request khớp pattern fail (fetch → `Failed to fetch`).
- Gỡ: `urls=[]`.

## 5. Fetch interception (sửa/giả request) — verified end-to-end
- `cdp('Fetch.enable', patterns=[{'urlPattern': '*kw*', 'requestStage': 'Request'}])`.
- Pump: vòng lặp `drain_events()` chờ `Fetch.requestPaused` (~0.25s/lần, timeout ~3s).
- Xử lý theo `p['params']['requestId']` — chọn 1:
  - `cdp('Fetch.fulfillRequest', requestId=…, responseCode=200, responseHeaders=[{'name':'Content-Type','value':'text/plain'}, {'name':'Access-Control-Allow-Origin','value':'*'}], body=…)`
  - `cdp('Fetch.continueRequest', requestId=…)` — thả cho đi tiếp
  - `cdp('Fetch.failRequest', requestId=…, errorReason='Aborted')`
- Xong LUÔN `cdp('Fetch.disable')` (đặt trong finally).
- BẪY verified:
  - `body` phải là **base64** chuẩn (string thường → CDP lỗi `Failed to deserialize params.body - invalid base64`).
  - Fetch cross-origin từ page: fulfill THIẾU `Access-Control-Allow-Origin` → promise reject `Failed to fetch` dù mạng OK; thêm header → `OK:hello-bhval` ngay.
  - Fetch bị pause mà không ai pump → `js()` nào chờ promise đó treo tới timeout (`Runtime.evaluate timed out` — đã gặp).

## 6. Bằng chứng (evidence)
- `capture_screenshot()` — chụp ảnh (đường dẫn in ra output).
- Record phiên: `start_recording(name=None, title=None)` → mỗi action: 1 screenshot + 1 dòng trace; `stop_recording()` trả dir; `recording_dir()` None khi idle.
- Cây trợ năng: `cdp('Accessibility.getFullAXTree')` — role/name chuẩn khi DOM rối.

## 7. Chưa xác minh (đừng re-test mù)
- `Emulation.setDeviceMetricsOverride` — áp dụng không ổn định khi tab nền (đọc lại ra giá trị cũ; nghi background-tab throttle). Nếu buộc dùng: activate tab trước + poll `innerWidth` xác nhận, đừng tin một lần đọc.
- `Runtime.getProperties` cho object args của console — chưa test; dùng `JSON.stringify` thay thế khi cần.
