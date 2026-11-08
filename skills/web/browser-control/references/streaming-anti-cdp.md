# Anti-CDP streaming players (phim VN) — playbook

## Dấu hiệu nhận biết
- Site phim (vd `yanhh3d.ee`) nhúng iframe player `streamfree.vip` ("hrm-player"): mở bằng chrome-debug (CDP) → player hiện **"Oh, vui lòng tắt công cụ nhà phát triển và thử lại. (-3)"** — chặn dai dẳng qua reload; đổi server nguồn V1/V2 (`/embed/vt/<id>` vs `/v/<id>`) không thoát; click "Thử lại" (kể cả press/release thật) vô hiệu; script player tự mang detector `QK_WebVideo_Takeover_Disable_Detector`.
- **Chrome THẬT của user (không CDP): chạy bình thường** (verified 13/10/2026, Tiên Nghịch tập 66).

## Playbook (task xem phim / player chống devtools)
1. Mở bằng **Chrome THẬT**: `powershell.exe Start-Process '<URL>'` — KHÔNG dùng chrome-debug, KHÔNG thử phá detector (đã thử hết biến thể: V1/V2, reload, click thử lại — vô ích).
2. Điều khiển bằng lane UIA (`references/uia-fallback.md`): `chrome_windows.ps1` lấy HWND → `uia_action.ps1 -Find "Thuyết minh" -Match contains -Click`. Nút dưới màn hình (Y>screen) → cuộn trước bằng `send_input.ps1 -Mode keys -Keys "{PGDN}"` hoặc `-Mode wheel`.
3. Verify bằng vision: `screencap.ps1` → `vision_analyze` ("video đang chạy? thuyết minh bật? fullscreen?").
4. Khi đã ĐẠT yêu cầu (phim phát, đúng chế độ): **DỪNG NGAY** — đừng can thiệp thêm (Sếp đang xem). Nếu chỉ hụt 1 thao tác phụ, ưu tiên báo Sếp tự làm hơn là tiếp tục giành chuột.

## Ghi chú
- Toạ độ UIA = physical; scripts đã DPI-aware — dùng thẳng.
- Đây là ngoại lệ ĐƯỢC PHÉP của §0 (lane 2 trong quyết định §0.5): player chặn CDP có chủ đích — không phải lỗi cấu hình.
