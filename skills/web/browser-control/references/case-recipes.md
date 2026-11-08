# Case recipes (proven) — browser-control

Các recipe dưới đây đã verify live. Load file này khi gặp đúng loại task.

## §8. ChatGPT cleanup (VN UI)
- Settings: bottom-left profile menu ("Mở menu hồ sơ") → "Cài đặt".
- Delete ALL chats: "Kiểm soát dữ liệu" → "Xóa tất cả" → confirm ([Huỷ]/[Xóa tất cả], "Không thể hoàn tác").
- Saved memories: "Cá nhân hóa" → "bộ nhớ đã lưu" → dialog → top-right "Tùy chọn khác" → "Xóa tất cả bộ nhớ" → confirm.
- Memory toggle "Bật bộ nhớ ChatGPT" (check TogglePattern). "Xoá và tắt bộ nhớ" turns the feature OFF but does NOT clear the saved list — still clear it via "Xóa tất cả bộ nhớ".
- After deletes, re-open the list to verify empty; sidebar "Gần đây" may still show chats — check if they're new.

## §8b. Reading a ChatGPT conversation (full-thread extract, proven)

Sếp gửi link chatgpt.com để đọc/nối tiếp hội thoại — debug Chrome đã đăng nhập sẵn. DOM chatgpt.com hiện KHÔNG còn `[data-message-author-role]` / `[data-message-id]` (đếm = 0 dù text hiện trên màn hình) — đừng lặp selector, dùng recipe:

1. `new_tab(url)` + `wait_for_load()` + ~4 s; sidebar phải hiện (đã login).
2. Tìm scroll container: quét `div` với `scrollHeight > clientHeight + 200 && clientHeight > 300`, chọn cái `scrollHeight` lớn nhất; gán tạm id.
3. **Dump `innerText` của container ra file workspace** — chứa marker vai trò ("Bạn đã nói:", "ChatGPT đã nói:") + toàn bộ nội dung; xử lý tiếp bằng Python.
4. Tin nhắn cũ: scroll container `scrollTop = 0` theo vòng (~1 s/lần); label "Đang tải tin nhắn cũ hơn…" còn sót lại không sao — bản dump hiện có vẫn dùng được.
5. ĐỪNG mass-click mọi element khớp text "Đang tải…" (một lần khớp 21 node → state loạn) — text dump là đường an toàn.
6. `/backend-api/conversation/<id>` — verify 16/10/2026: chạy tốt với Bearer từ `/api/auth/session` (đọc đủ JSON mapping trong 1 call, kể cả message đang stream); vẫn có thể 404 với một số hội thoại → giữ DOM text dump làm fallback.
7. Build 10/2026: `.markdown`/`article`/`[data-message-author-role]` đều đếm = 0 — đừng lặp selector cũ. Sau tin nhắn mới (stream làm innerText bị cắt cụt) → reload trang rồi dump lại (xem §8d).

## §8c. Facebook — tạo Trang (verified 2026-10-12)

- Form `facebook.com/pages/create`: Tên Trang (text) · Hạng mục (combobox — gõ từng ký tự để lọc, xem pitfall combobox §5) · Tiểu sử (textarea); nút "Tạo Trang" ở đáy form.
- Bấm "Tạo Trang" thành công → FB chuyển sang wizard "Bước 1/5" kèm "Thành công! Bạn đã tạo <tên>" — TRANG ĐÃ TẠO, wizard optional (rời đi được). Sau khi chọn hạng mục, a11y message "Đã thêm <hạng mục>" xuất hiện.
- Lấy URL Trang sau tạo (avatar switcher / Meta Business Suite): CHƯA chốt route — verify lại trước khi tin.

## §8d. ChatGPT — gửi tin nhắn mới & chờ trả lời xong (verified 2026-10-12; kèm-file 17/10/2026)

0. **Kèm file đính kèm (upload TRƯỚC khi gõ text — verified 17/10/2026):** CDP `Input.dispatchDragEvent` dragEnter→dragOver→drop vào tâm composer "Hỏi ChatGPT" — payload `data={items: [], files: [path], dragOperationsMask: 1}` (**`items` PHẢI là array rỗng** — chuỗi `items:'Files'` gây lỗi CBOR serialize phía daemon; chi tiết SKILL.md §5) → verify chip `span[class*='group/composer-attachment']` chứa đúng tên file; sau khi gửi chip tiêu thụ (composer chips = 0). Tên file nên CHƯA từng upload trong hội thoại (tránh suffix '(2)' — dù nội dung vẫn đúng).

1. Mở đúng hội thoại: `goto_url('https://chatgpt.com/c/<id>')` + `wait_for_load()` + ~3 s, rồi verify `location.href` vẫn chứa `/c/<8-ky-tu-dau-id>` — **id sai (ghép nhầm suffix, lấy id conv khác) không báo lỗi nào mà redirect lặng về `https://chatgpt.com/` trần**. Gặp home trần: đừng retry navigation cùng URL (id xấu thì retry mãi vẫn về home) — xác nhận id qua list `/backend-api/conversations?...order=updated` (Bearer recipe trong SKILL.md) rồi mở lại đúng id.
2. Composer = editor ProseMirror aria-label **"Hỏi ChatGPT"** (id `prompt-textarea` KHÔNG còn). CHỌN THEO NHÃN, không querySelector trần: trang có thể có writing-block `aria-label="Bắt đầu viết"` đứng TRƯỚC → querySelector chèn nhầm vào tài liệu user (sự cố thật 16/10/2026). `const ed = [...document.querySelectorAll('div.ProseMirror[contenteditable=true]')].find(e => e.getAttribute('aria-label') === 'Hỏi ChatGPT')`; focus `ed.click(); ed.focus()`; assert `document.activeElement.getAttribute('aria-label') === 'Hỏi ChatGPT'` NGAY trước insertText; readback từ chính `ed`.
3. Nhập: `cdp('Input.insertText', text=MSG)` (đa dòng OK) → readback `el.innerText` + **equality SAU CHUẨN HÓA whitespace** (`re.sub(r'\s+',' ',a).strip() == re.sub(r'\s+',' ',b).strip()` + tail-match) — gate chính, mạnh hơn ratio ≥97% độ dài; ProseMirror thêm dòng trống giữa paragraph nên raw length lệch vài % là bình thường. CHƯA khớp thì ĐỪNG gửi. Payload lớn (≥~10KB) có thể ném timeout 5s phía daemon dù text ĐÃ vào đủ — timeout ≠ fail: readback trước, KHÔNG retry mù (§5).
4. Gửi: Enter qua `Input.dispatchKeyEvent` keyDown+keyUp **KHÔNG submit** → click nút `aria-label="Gửi"` (filter button theo /gửi|send/i trên aria-label+data-testid, bản `!disabled`). Verify: composer rỗng (~1 ký tự "\n") + message hiện ở cuối hội thoại — check "message hiện" theo **innerText chứa cụm đầu của tin mình + nút `Ngừng` xuất hiện**, đừng đếm `div[data-message-author-role]` (selector đếm 0 trong build này dù đã gửi thành công — xem §8b). Rỗng-thật của composer = `p[data-empty-paragraph="true"]` + `textContent == ''` (đừng gate bằng `innerText.length === 0` — không bao giờ đúng; verified 17/10/2026). Tâm nút Gửi có thể bị overlay che (`elementFromPoint` → `hit:false`) mà **JS click vẫn ăn** — gặp covered thì JS click ngay, không cần quét điểm sạch cho nút này.
5. Chờ xong: "Đã xử lý trong Xm Ys" là **đồng hồ live** (2m7s → 4m8s cùng 1 turn) — không phải mốc hoàn tất. Bận = "Đang suy nghĩ"/"Đang tìm kiếm" + timer tăng. Xong thật = body đứng yên ≥2 lần đọc (3-4 s/lần; tín hiệu chính) + nút "Ngừng" biến mất — **phát hiện nút "Ngừng" bằng aria-label regex /dừng|stop/i KHÔNG đáng tin cậy** trên build hiện (trả False dù GPT đang stream, verified 21/10), nên dùng length-stability làm primary, nút "Ngừng" chỉ là phụ trợ: "Đã hoàn tất phản hồi" đã quan sát VẮNG MẶT dù reply xong đủ (đừng gate stability sau marker), phụ trợ = footer đuôi body "ChatGPT có thể mắc lỗi"/"Phản hồi mới nhất". Poll trong browser_exec: mỗi call bị cap ~420 s dù timeout_s lớn hơn → lặp từng chunk ≤380 s, đừng thiết kế 1 vòng poll dài hơn. Turn nặng (search + đọc file ZIP) mất 2–10 phút; pause im lặng giữa bước là bình thường — khoan kết luận.
6. Dump: trong lúc stream innerText container có thể bị CẮT (virtualization); reload (`goto_url` lại) → chờ render → scroll đáy → `document.body.innerText` đầy đủ. `.markdown`/`article`/`[data-message-author-role]` = 0 trong build này — chỉ dùng text dump.
7. Mẹo: lưu MSG ra file workspace (`msg_*.txt`) ngay trong call gửi — call sau đọc lại khỏi chép lại chuỗi dài.

### §8d-bis. Chèn nhầm editor (writing-block) — chẩn đoán & khôi phục (verified 16/10/2026)

Trang ChatGPT có thể chứa >1 ProseMirror: composer "Hỏi ChatGPT" + writing-block "Bắt đầu viết" (khối tài liệu user, visible). Guard readback trước khi gửi (độ dài/fuzzy-startswith) là lưới an toàn bắt buộc — readback lệch = ĐÃ chèn nhầm chỗ, KHÔNG gửi.
- Chẩn đoán: liệt kê mọi editor — `[...document.querySelectorAll('div.ProseMirror[contenteditable=true]')].map(e => ({aria: e.getAttribute('aria-label'), len: e.innerText.length, vis: e.offsetParent !== null}))`.
- Khôi phục (đừng để nguyên nội dung chèn nhầm trong tài liệu user):
  1. Dump FULL innerText editor bị nhiễm ra file trước khi sửa.
  2. Phần gốc = cắt tại vị trí marker mở đầu tin mình đã chèn: `full.find('<cụm từ thân đầu tiên>')` — ProseMirror có thể đã NUỐT cặp "**" mở đầu khi nối sau text kết thúc bằng "**"; tìm marker theo cụm từ thân, KHÔNG kèm "**".
  3. Xóa sạch editor: JS range `r.selectNodeContents(e)` + CDP `Input.dispatchKeyEvent` key='Delete', code='Delete', windowsVirtualKeyCode=46 → ăn ngay (len→1). **Ctrl+Z qua CDP là NO-OP** (thử ×10 không ăn) — đừng trông vào undo.
  4. `cdp('Input.insertText', text=phần_gốc)`.
  5. Verify bằng so khớp CHUẨN HÓA whitespace: `re.sub(r'\s+',' ',live).strip() == re.sub(r'\s+',' ',goc).strip()` — innerText sau insert lại có thể thêm dòng trống giữa paragraph (len chênh vài chục ký tự là bình thường; khớp chuẩn hóa là đủ).

## §8e. ChatGPT — gửi tiếp vào hội thoại có sẵn + đọc reply (verified 2026-10-16)

- **Đọc kết quả KHÔNG cần browser (thử trước)**: `mcp__gpt2agent__get_conversation` (conversation_id, max_messages) trả `messages[]` (role/text/status, gồm cả assistant parts) — thấy ngay tin mình đã vào chưa và reply xong chưa. NHƯỢC ĐIỂM: text các part dài bị CẮT CỤT âm thầm → cần bản đầy đủ thì dump render từ browser (`chatgpt_thread_<id>_full_*.txt`).
- **Dump nhiều conv / nhiều fetch tuần tự trong 1 biểu thức js():** vòng for-await có thể vượt IPC ~5 s → `Runtime.evaluate` timeout (fetch vẫn chạy tốt phía trang). Pattern fire-and-forget: `window.__sp = null; void (async () => { …; window.__sp = JSON.stringify(out); })()` — call sau poll `window.__sp ? 'READY' : 'WAIT'` (~2 s/lần), khi READY lấy `js('window.__sp')` trả NGUYÊN chuỗi trong 1 call (~150 KB OK) và split ra file phía Python.
- **Composer targeting**: chọn editor theo aria-label "Hỏi ChatGPT" + assert activeElement TRƯỚC insertText — trang có thể có writing-block editor khác đứng trước; chống chèn nhầm + khôi phục: §8d-bis.
- **Xác nhận "đã gửi"**: click JS nút `aria-label="Gửi"` là đủ (không cần real click) → verify kép: composer về rỗng (draft_len≈0) VÀ xuất hiện nút aria-label "Ngừng" (đang stream). **ĐỪNG retry press/release thật trên nút Gửi** — đã thử ×3 no-op (composer còn nguyên) trong khi JS click ăn ngay; composer không đổi sau 1–2 lần real-click = đổi đường, không thử thêm (tab background/activation steal). Bằng chứng chắc nhất: `/backend-api/conversation/<id>` — đếm user messages + head tin cuối (fetch in-page 1 call, KHÔNG in token).
- **Debug Chrome dùng chung nhiều phiên Hermes**: session mặc định của browser_exec có thể bị phiên khác kéo current-tab → `js()` poll đọc sang HỘI THOẠI KHÁC (sự cố thật: dump ra chủ đề hoàn toàn khác). Phòng: (1) luôn `browser_exec(session='<tên riêng>')` cho việc ghi/đọc dài; (2) verify `location.href` ngay sau new_tab VÀ KIỂM LẠI trong vòng poll khi thấy nội dung lệch; (3) trước mọi ghi (insertText/click Gửi) re-verify tab; (4) dấu hiệu lệch = dump không chứa đoạn văn mình vừa gửi / mở đầu bằng chủ đề khác.
- `new_tab(url)` + `wait_for_load()` + ~4 s render OK cho SPA chatgpt.com; dump `main.innerText` từ vị trí tin của mình (tìm marker chuỗi) để lấy phần mới; phần đầu có thể bị virtualization ("Đang tải tin nhắn cũ hơn…") — không sao.
- **Marker khi dump render: tiêu đề KHÔNG còn ký hiệu markdown** (verified 16/10/2026 — suýt dump reply rỗng): `# Tiêu đề` trong nguồn gpt2agent render thành `Tiêu đề` trong innerText → `rfind('# …')` trả -1 dù bài có mặt. Tìm marker bằng cụm từ thân (không kèm `#`/`##`); đếm occurrence trước khi slice.
- **`get_conversation` cắt NGẦM từng part ~2k ký tự** — reply dài hiện như nhiều part liên tiếp, mỗi part tự cắt; thấy "đã xong" trong API vẫn phải đọc bản đầy đủ từ dump browser khi cần nguyên văn (verified 16/10: reply P0 5.6KB, API chỉ hiện ~2×2k).

- **Nút "Gửi" có thể còn DISABLED thoáng qua** ngay sau `insertText` / khi SPA vừa render — lần check đầu có thể `NO_SEND_BTN:1` (1 match, disabled), ~40 s sau cùng selector trả enabled. Gặp disabled: chờ 1–2 s re-check, nếu vẫn disabled thử gõ space+Backspace (`Input.dispatchKeyEvent` keyDown+keyUp) để resync rồi click lại — đừng kết luận hỏng ở lần check đầu.
- **Tab đích có thể BIẾN MẤT giữa các call** (bị phiên khác/user đóng) hoặc current-tab trỏ `about:blank` — sự cố thật 16/10: gửi lần đầu gặp `HREF: about:blank`. Trong CÙNG call ghi, tự định vị lại: `list_tabs()` → có tab chứa `<conv-id>` thì `switch_tab`, không có thì `new_tab(url)`; verify href+title TRƯỚC khi gõ/gửi (guard: sai tab → KHÔNG GUI, tuyệt đối không gõ vào tab khác).

## §8g. ChatGPT — bắt đầu hội thoại mới từ đầu (verified 2026-10-21)

Khi chưa có `/c/<id>` (muốn phiên audit mới, chưa ghim):
- **ĐỪNG** gọi `POST /backend-api/conversations` body `{}` — build hiện trả `id:null` (verified 21/10), conversation không được tạo; mở lại cùng URL sẽ treo ở home.
- **Làm đúng:** `new_tab('https://chatgpt.com')` + wait → trang home có sẵn **composer rỗng** (aria-label "Hỏi ChatGPT", `isEmpty=True`); dùng nó cho message đầu. Sau lần đầu gửi, lấy id mới từ `location.pathname` (`/c/<id>`) để poll dump + mở lại sau này.
- Muốn mở một conversation đã có: list `/backend-api/conversations?...order=updated` (Bearer recipe SKILL.md §4b) → lấy `items[0].id` — **không lấy link đầu sidebar** vì conversation ghim cũ vẫn đứng đầu (verified 13/10).

## §8f. Mouse-skills benchmark — tinhoc.io.vn (verified 2026-10-17, 3 lượt)

URL: https://www.tinhoc.io.vn/2025/12/luyen-chuot-voi-tro-choi-mouse-skills.html — game inline (không iframe), object `MsGame`.

**Luật (đọc từ source, không đoán):** 5 level × 10 target; timer 100 giảm 0.5 mỗi 40ms (≈8s), hộp co 90→30px; L5 icon 80px không co.
- L1 `onmouseenter` · L2 `onmousedown` button 0 · L3 `ondblclick` · L4 `oncontextmenu` · L5 kéo icon vào `#ms-drop-zone` (140px; `isCol` = tâm icon nằm trong rect zone; handler `document.onmousemove/onmouseup`).
- Điểm +10 + floor(timer), miss −5. HUD: `#ms-level-display`, `#ms-score-display`, `#ms-timer-display`; kết thúc: overlay title `HOÀN THÀNH!` + tổng điểm.

**Quy trình đã verify:**
1. Pin tab + `activate_tab(current_tab())` + `cdp('Page.bringToFront')` (mouseMoved không ack ở tab nền) → scroll game vào giữa viewport.
2. Ẩn ads trước khi click: `iframe[id^="aswift_"], ins.adsbygoogle` → `display:none`; **scroll lại** (layout sập) rồi hit-test `elementFromPoint` tại tâm nút phải là BUTTON.
3. Press/release thật vào "Bắt Đầu Ngay"; verify overlay hidden + tồn tại `.ms-target:not(.ms-popping)`.
4. Mỗi target: đọc rect MỚI → hành động theo level → verify delta (score/level/tâm target) → retry 1 lần nếu không đổi.
   - L1: `mouseMoved` ra góc area rồi vào tâm (mouseenter cần leave→enter).
   - L2: press/release left `clickCount=1`.
   - L3: press/release `clickCount=1` rồi press/release `clickCount=2` (không sleep giữa 2 cặp).
   - L4: press/release `button='right'`, `buttons=2/0`.
   - L5: press tại tâm icon → 8 `mouseMoved` `buttons=1` nội suy tới tâm zone → **sleep 50ms + đọc lại: tâm icon phải nằm trong rect zone** → release tại tâm zone.
5. Verify cuối: level=5, overlay `HOÀN THÀNH!`, đọc `#ms-score-display`.

**Đo thực tế (cùng máy):**

| Lượt | L1 | L2 | L3 | L4 | L5 | Tổng | Ghi chú |
|--|--|--|--|--|--|--|--|
| 1 | 2.18s / 987 | 2.20s / 2057 | 2.37s / 3063 | 2.00s / 4136 | 34.71s / 4544 (37 act, 20 rec) | 4544 | thiếu settle trước release |
| 2 | 2.09s / 1082 | 2.09s / 2154 | 2.45s / 3222 | 2.10s / 4296 | 34.79s / 4789 (37 act, 20 rec) | 4789 | `pointer-events:none` trên zone KHÔNG sửa được gì |
| 3 | — | — | — | — | ~3s / 1028, 10 act, 0 rec | 5327 | settle 50ms + assert containment |

**Root cause L5 (đã xác nhận, không phải giả thuyết):** `mouseReleased` tới trước khi layout cập nhật vị trí icon theo `mouseMoved` cuối → `isCol` tính trên rect CŨ → false. Overlap icon/zone = 0% ở mọi target nên che khuất không liên quan. Fix = settle + assert containment trước release.

```python
# L5 drag chuẩn
cdp('Input.dispatchMouseEvent', type='mouseMoved', x=tx, y=ty, button='none')
cdp('Input.dispatchMouseEvent', type='mousePressed', x=tx, y=ty, button='left', clickCount=1, buttons=1)
for i in range(1, 9):
    cdp('Input.dispatchMouseEvent', type='mouseMoved', x=tx+(zx-tx)*i/8, y=ty+(zy-ty)*i/8, button='none', buttons=1)
time.sleep(0.05)
assert inside(icon_rect, zone_rect)   # đọc lại DOM — KHÔNG bỏ bước này
cdp('Input.dispatchMouseEvent', type='mouseReleased', x=zx, y=zy, button='left', clickCount=1, buttons=0)
```

**Ngưỡng regression gợi ý:** 50/50 target · 0 recovery · tổng điểm ≥5000 · tổng wall ≤60s.

## §10. HTML report → PDF (printToPDF)

Cho report/dashboard HTML (dark theme, bảng rộng nowrap) — quy trình đã verify:
1. `goto_url("file:///…")` + `wait_for_load()` → inject print CSS: giữ màu `*{-webkit-print-color-adjust:exact!important;print-color-adjust:exact!important}`, chống cắt block `.card,.sec,.stat,tr{break-inside:avoid}` + `h2{break-after:avoid}`, gọn bảng `@media print{ th,td{padding:5px 6px;font-size:12.5px} td:last-child, th:last-child{white-space:normal} }`.
2. Đo bề rộng layout cần: dưới `Emulation.setEmulatedMedia(media='print')`, clone bảng rộng nhất vào box offscreen `width:min-content`, đo `scrollWidth` = m; reset emulation (`media=''`) sau khi đo. Cần `L = max(wrap_max_width, 2m − wrap_max_width + 100)` (bảng nằm trong wrap căn giữa).
3. `scale = min(0.9, 96×(paperWidth − margins)/L)` — scale là zoom: bề rộng layout khi in = printable_px ÷ scale (scale nhỏ hơn ⇒ bảng được NHIỀU chỗ hơn, không phải nội dung bị thu nhỏ cứng). A4 ngang: `paperWidth=8.27, paperHeight=11.69, landscape=True, printBackground=True`.
4. Footer số trang: `displayHeaderFooter=True, headerTemplate='<div></div>', footerTemplate='…trang <span class="pageNumber"></span>/<span class="totalPages"></span>…'` (marginBottom ≥ 0.45).
5. Verify bằng pypdf (đừng nhìn mắt): `uv run --no-project --with pypdf python -c "…"` — đếm trang + probe text (đủ ticker/mục ⇒ không cắt cột) + đếm 'trang' == số trang.

```python
res = cdp('Page.printToPDF', landscape=True, printBackground=True, scale=sc,
          paperWidth=8.27, paperHeight=11.69, marginTop=0.25, marginBottom=0.5,
          marginLeft=0.3, marginRight=0.3, displayHeaderFooter=True,
          headerTemplate='<div></div>', footerTemplate=FOOTER, preferCSSPageSize=False)
open(pdf, 'wb').write(base64.b64decode(res['data']))
```

Pitfall chính: `th,td{white-space:nowrap}` là thứ làm bảng tràn — chỉ giải phóng nowrap cho cột cuối trong print; in mà không đo trước ⇒ cột phải bị cắt âm thầm (pypdf probe là lưới an toàn).

