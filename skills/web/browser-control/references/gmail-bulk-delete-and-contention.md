# Gmail bulk-delete recipe + đa-phiên shared Chrome (verified 2026-10-12)

## A. Gmail bulk delete (xóa cả view → Thùng rác) — flow ĐÃ KIỂM CHỨNG
Mục tiêu: chuyển TOÀN BỘ hội thoại của một view vào Thùng rác (khôi phục 30 ngày).
Làm theo CATEGORY view (search view KHÔNG hiện offer "Chọn tất cả").

1. Mở view (vd `#category/promotions`). Đọc số THẬT: header `trong số N` + title `(N unread)`.
2. Master checkbox = `[role="checkbox"]` **KHÔNG thuộc `tr[role="row"]`**, sort theo y, lấy bản ĐẦU — KHÔNG lọc theo band y cố định: toolbar có thể nằm CAO khi cửa sổ ngắn (đo thật 12/10: master **(282,88)**, nút Xóa **(430,88)**; các checkbox 190<y<250 chỉ là checkbox HÀNG — click nhầm sẽ chỉ chọn 1 mục). Click master bằng hover-move + `click_at_xy`; verify banner `Đã chọn N mục` (N = tổng view) + `aria-checked` → true.
3. Banner `Đã chọn ...` xuất hiện + OFFER `Chọn tất cả N cuộc trò chuyện trong <Category>` (chỉ khi N > page-size).
   - Đọc banner bằng textContent ĐƠN GIẢN (KHÔNG hit-test — hit-test sẽ loại nhầm banner thật).
   - Real-click offer: hit-test `elementFromPoint`, sort rv-first, lọc `40<y<420` (loại bản stale `visibility:hidden` y≈0).
4. Real-click nút Xóa: `[role="button"],[data-tooltip]` có aria-label khớp `/^(Xóa|Delete)/`, loại trong row, hit-test (rv). Tọa độ THAY ĐỔI theo layout cửa sổ — LUÔN re-find bằng rv-finder, đừng hard-code (đo thật: có lúc (621,214), có lúc (430,88); các `.T-I.J-J5-Ji.nX` 0×0 = template ẩn — bỏ).
   - Click ĐÚNG 1 LẦN → MỞ dialog xác nhận. Click phát 2 = tự đóng dialog (bug từng gây hiểu nhầm "không ăn").
5. Dialog `Xác nhận thao tác hàng loạt` (khi bulk > page-size): đọc text (số lượng), click `[OK]`. Chọn lẻ trong page (≤50): xóa trực tiếp, không dialog, có toast.
6. Toast `... vào Thùng rác` + `Chúng tôi sẽ làm tương tự với những cuộc trò chuyện còn lại` = Gmail xóa TIẾP Ở NỀN ~1.000 thư/phút (đo thật: 24.4k xong ~25 phút). Poll title `(N)` giảm dần — đừng tưởng treo.
7. Verify: re-read `trong số N` của view + các category khác.

**Gate an toàn bắt buộc trước MỖI click destructive:** đọc lại TÊN ACCOUNT (`document.title` + profile chip `[aria-label*="@gmail.com"]`) — chỉ click khi khớp tài khoản đích. (Đã cứu: không xóa nhầm sang tài khoản khác trong sự cố tranh tab 12/10.)

## B. Shared debug Chrome — tranh chấp giữa các phiên (sự cố thật 2026-10-12)
Mọi phiên Hermes dùng CHUNG 1 debug Chrome + 1 "current tab" phía harness. Hai phiên chạy browser song song ⇒ tab/account nhảy giữa call, `No target with given id`, tab mới tạo bị phiên kia điều hướng, search lạ xuất hiện, account đổi liên tục.

Chẩn đoán (trước khi kết luận "browser hỏng/kỳ ảo"):
- `read ~/AppData/Local/hermes/desktop/interrupted_turns.json` → phiên `auto_continue` khác đang sống.
- `ls -lt cache/scratch` + `find cache/scratch -mmin -10` → file phiên khác đang ghi (vd `gmail_u1_unread.json`).
- `tail logs/desktop.log` → chuỗi compacting/hoạt động của session khác.

Protocol:
1. Resolve tab đích theo TÊN ACCOUNT (title/chip) — KHÔNG theo `/u/N` (mapping u/N đổi được theo thời gian!).
2. Khóa tab fail 2 call liên tiếp → DỪNG hẳn; báo Sếp phiên nào đang tranh; không cố tiếp (mọi hành động sẽ land nhầm tab).
3. Đọc passive KHÔNG tranh session bằng HTTP thuần: `curl :9222/json` (title mang account + `(N unread)`); probe tab: `curl -X PUT 'http://127.0.0.1:9222/json/new?<url-encoded>'`, đợi ~10s, đọc lại `/json`, rồi `curl '.../json/close/<tid>'` — CHỈ close khi title vẫn là tab mình tạo (bị điều hướng thành việc phiên khác ⇒ để yên).
4. Tuyệt đối không đụng tab/account của phiên khác; không tự stop phiên khác (việc của người dùng).

**Sự cố #2 (12/10 ~22:1x, bulk mark-read Gmail):** phiên song song `bnb-buy` (task mua BNB trên Binance) tranh pointer GIỮA call — `click_at_xy` của phiên Gmail land nhầm vào tab Binance (mở overlay cookie "Trung tâm tùy chọn bảo mật"), và `switch_tab` của mình chặn pointer của họ. Rule bổ sung:
- Khi có dấu hiệu tranh chấp: CHỈ dùng JS `element.click()` theo selector (land nhầm tab → vô hại vì selector không match); TUYỆT ĐỐI không `click_at_xy`/coordinates.
- Trước MỖI action: verify `document.title` chứa đúng account + `location.href` đúng view.
- Task tiền đang chạy (mua/bán/lệnh Binance…) ⇒ DỪNG hẳn thao tác browser của mình, báo user, hẹn lại sau.
- Nhận diện phiên khác: tab 🐴 lạ (vd Binance Ví) + scratch mới (`cache/scratch/bnb-buy/*`) + `interrupted_turns.json` entry lạ.

## C. Bulk mark-read "Đánh dấu là đã đọc" (verify một phần 12/10/2026 — dùng để resume)
Giống §A nhưng nút khác; làm theo CATEGORY view:
1. Mở **category view** (`#category/promotions|updates|social|primary`) — search view KHÔNG hiện offer "Chọn tất cả".
2. Click master checkbox (hover-move + `click_at_xy`) → banner `Đã chọn 50 mục`.
3. Click offer `Chọn tất cả N cuộc trò chuyện...` (hit-test `elementFromPoint`, lọc `40<y<420`) → banner `Đã chọn tất cả cuộc trò chuyện`.
4. Nút đọc = `div[role="button"][aria-label="Đánh dấu là đã đọc"]` (cls `T-I J-J5-Ji m9`, ~20×20); click bằng **JS `element.click()` TRỰC TIẾP** — `click_at_xy` toạ độ TỪNG trúng nhầm nút "?" (mở menu Trợ giúp; overlay `.asa`/`.uW2Fw-bHm` chặn elementFromPoint). JS click bypass overlay.
5. View ≤ page-size (vd social 4 mục): KHÔNG có offer — chọn master rồi click nút đọc luôn.
6. Bulk mark-read KHÔNG có dialog xác nhận (khác §A); verify bằng title `(N)` giảm dần.
Gate account (§B) trước mỗi action. **Trạng thái 12/10 ~22:30 — u/1 attong39:** 6 email quan trọng đã ⭐ (Sếp chọn phương án C — giữ chưa đọc, KHÔNG xóa); bulk mark-read CHƯA chạy (select-all verified trên promotions; tạm dừng vì tranh chấp phiên `bnb-buy`). Resume: từng category, JS-only clicks, chờ Sếp nói "dọn tiếp".
