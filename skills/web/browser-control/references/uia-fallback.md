# UIA fallback — điều khiển Chrome thật KHÔNG cần CDP (Windows)

> Lane này CHỈ dùng khi §0 (debug Chrome + CDP) bất khả thi — vd trang chống devtools (xem `streaming-anti-cdp.md`) hoặc phải thao tác trong cửa sổ Chrome user đang mở sẵn. Chậm + chiếm foreground: flow phải NGẮN, verify từng bước.

## A. Chuẩn bị
1. **Mở trang (nếu cần):** `powershell.exe Start-Process '<URL>'` — KHÔNG `cmd /c start` (nuốt `&` trong URL).
2. **Liệt kê cửa sổ:** `powershell.exe -NoProfile -ExecutionPolicy Bypass -File '<SKILL>/scripts/chrome_windows.ps1'` → HWND + `[chrome / USER|HERMES-DEBUG]` + title + tabs + `[MINIMIZED]`. Chọn HWND đúng NGAY trước MỖI thao tác (HWND đổi khi user tương tác — không cache).
3. **Health-check toolchain:** `<SKILL>/scripts/selfcheck.ps1` → PASS/FAIL ×4 (CDP :9222 · UIA windows · screencap · UIA find engine).

## B. Thao tác — scripts (verified E2E 13/10/2026)

### uia_action.ps1 — find / click / dump
```
uia_action.ps1 -Hwnd <HWND> -Find "Thuyết minh" -Match contains     # tìm
-Find "..." -Match contains -Click -WaitMs 1500                       # tìm + click THẬT vào tâm element
-Dump 30 -MaxY 9999                                                   # dump cây (chẩn đoán)
-FgOnly                                                               # chỉ foreground
```
- UIA BoundingRectangle = pixel VẬT LÝ; script đã DPI-aware → khớp thẳng với SetCursorPos.
- Tự động: restore nếu minimized → ALT→SetForeground→ALT → guard off-screen (thử ScrollIntoView, WARN nếu vẫn ngoài màn hình) → mouse down/up → chờ WaitMs.
- Tự retry a11y 3×0.7s khi lần query đầu rỗng (`retry N (a11y waking)`).
- Tiếng Việt: tránh truyền qua CLI arg — ghi file UTF-8 rồi `-FindFile`.

### send_input.ps1 — chuột/phím THẬT
```
-Mode foreground -Hwnd N          # restore+foreground; in `fg=<hwnd> ok=True/False`
-Mode click -X 414 -Y 560        # click trái tại toạ độ màn hình (khôi phục vị trí chuột cũ)
-Mode wheel -X 600 -Y 800 -Notches 6 [-Up]
-Mode keys -Keys "{PGDN}"         # SendKeys → cửa sổ FOREGROUND
-Mode rect                        # rect x,y WxH minimized=False (đo cửa sổ)
```
- Mọi mode: tự restore minimized → ALT-dance → in `fg=... ok=...` — **ok=False thì kết quả vô hiệu, đừng tin**.
- `keys`: trang phải có keyboard focus — click vào trang trước; syntax SendKeys: `{PGDN} {PGUP} {TAB} {ENTER}` v.v.
- `wheel`: cuộn cửa sổ đang ở dưới con trỏ (cần cửa sổ đích topmost tại điểm X,Y).

### screencap.ps1 — ảnh → vision_analyze (model ĐỌC ĐƯỢC ảnh)
```
screencap.ps1 -Out C:/.../screen.png [-X -Y -W -H]   # mặc định: toàn virtual screen
```
→ `vision_analyze(path)` = "mắt" verify: video đang chạy? nút ở đâu? state UI? (~±20px).

## C. Điều kiện thành công (checklist trước khi tin kết quả)
1. Cửa sổ VISIBLE + foreground (`fg ok=True`).
2. Element trong màn hình (không `(off-screen)`); nếu ngoài → scroll trước (`keys {PGDN}` / `wheel`).
3. Với keys: page có focus (click vào vùng trang trước).
4. Verify hậu quả bằng vision hoặc CDP (nếu tab có CDP song song).

## D. Cao hơn
- **Pin/topmost khi bị cửa sổ khác che:** SetWindowPos(HWND_TOPMOST) → thao tác → trả NOTOPMOST (nhớ trả lại).
- **User takeover giữa flow:** down/up có thể hụt nếu Sếp đang dùng chuột — re-run thao tác, verify lại; máy có người dùng → thao tác ngắn, đừng giành màn hình.
- **Nghi hỏng — thứ tự chẩn đoán:** (1) minimized? ([MINIMIZED]/IsIconic) (2) sai HWND? (chrome_windows lại) (3) a11y chưa wake? (retry tự động / chạy lại) (4) element ngoài màn hình? (5) tự viết script mới mà click lệch → thiếu `SetThreadDpiAwarenessContext([IntPtr](-4))`.

## E. Pitfalls chọn lọc (đầy đủ: SKILL.md §5)
- **DPI unaware** (PS 5.1 trên scale 1.6×): toạ độ lệch 1.6× — mọi script OS-input mới PHẢI set PER_MONITOR_AWARE_V2.
- **Minimized**: UIA trống + phím chết — ShowWindow(9) trước.
- **a11y bất đồng bộ**: query đầu sau idle có thể rỗng — retry lần 2.
- **.ps1 chứa tiếng Việt**: PHẢI có BOM UTF-8, nếu không match im lặng hỏng (script hiện tại dùng message ASCII — an toàn).
- SendKeys gửi tới cửa sổ FOREGROUND — không phải tới HWND (HWND chỉ dùng để foreground trước).

## F. Ví dụ đã chạy thật (13/10/2026)
- **yanhh3d/Tiên Nghịch:** chrome-debug bị player chặn CDP → Chrome thật + chrome_windows + uia_action: thấy nút "Thuyết minh 1080 V1/V2" nhưng Y≈2042 (ngoài viewport) → cần cuộn trước khi click.
- **E2E test trang tự tạo:** UIA find "BAM TEST BUTTON" → CLICK → CDP verify mousedown/mouseup/click tại (180,156)css + PGDN 836px + wheel 200px + send_input click → clicked=2. Chuỗi hoàn chỉnh: chrome_windows → find → click → verify.
