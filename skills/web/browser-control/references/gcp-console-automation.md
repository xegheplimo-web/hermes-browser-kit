# Google Cloud Console automation (auth platform/OAuth client/branding) — proven recipe

Console Cloud = Angular Material (cfc-/mat- components). UI label nền tảng có thể là FR/EN — luôn tìm nút theo `textContent.trim()` (Créer/Enregistrer/Suivant/Terminer/Arrêter = Create/Save/Next/Finish/Shut down).

## 1. Kỷ luật tab trước MỌI click thật (bắt buộc)
- Tìm targetId qua `cdp('Target.getTargets')` theo URL (`console.cloud.google.com`) rồi `cdp('Target.activateTarget', targetId=...)` — `Page.bringToFront` của harness bật tab hiện tại, có thể KHÔNG phải tab mình cần.
- Assert `js('document.visibilityState') === 'visible'` trước click thật. Tab hidden/background → `click_at_xy` trả về im lặng (`ok=True` nhưng không có gì xảy ra trên trang — kiểm bằng delta state, không bằng return value).
- Sau submit/dialog/advance: luôn reload state (location.href + innerText) trước bước kế.

## 2. Nút dưới viewport phải scroll TRƯỚC
`click_at_xy` là viewport coordinate. Nút y > viewport (vd "Enregistrer" ở cuối form branding) → `window.scrollBy(0, N)` rồi đọc lại bbox trước khi click. JS `.click()` trên button vẫn ăn được trên console nếu bbox xác định đúng — dùng js-click khi click_at_xy không tới và scroll đã đủ.

## 3. Select/dropdown Material (cfc-select)
Não chỉ có 1 node `cfc-select` với internal markup (không có `mat-select`/options ngay khi dump). Click bbox đúng trigger → `.cdk-overlay-pane` mở ra → options dạng `[role=option]` — đọc list bằng `getAll(opt => ({role, txt}))` rồi click option theo bbox (vd "Application Web"). Khởi tạo input name ở form client dùng trực tiếp `fill_input('#_0rif_mat-input-0', ...)`. Checkbox có sẵn `value='on'` là **value attr**, không phải state — đọc `.checked`.

## 4. File upload branding (logo)
`input[type=file]` exist ngay trong branding edit page (accept `.png,.jpg,.bmp` — **≤1MB**, resize ≤512×512 bằng sharp trước nếu file gốc lớn). Set file qua CDP: `DOM.getDocument` → `DOM.querySelector(selector='input[type=file]')` → `DOM.setFileInputFiles(files=[abs_path/windows], nodeId=<n>)`. Lưu thành công kiểm bằng: toast "bien être enregistrées" + nút "Supprimer" xuất hiện trong section logo — KHÔNG dùng 'nút Enregistrer biến mất' làm flag.

## 5. Wizard multi-step
- Tạo project: `console.cloud.google.com/projectcreate` — fill name → submit. Verify thành công bằng `projectselector2` chứa tên project (URL redirect không đáng tin).
- OAuth platform: `auth/overview/create` stepper 3 bước (app name → Cible/Audience: chọn 'Externe' cho gmail cá nhân → Coordonnées). Mỗi bước có nút `Suivant` riêng — advance rồi re-dump innerText theo keyword bước (Cible/Coordonnées).
- Clients create: `auth/clients/create` — *Type d'application* là cfc-select; section "Origines JavaScript autorisées" và "URI de redirection autorisés" MỖI section có nút "Ajouter un URI" riêng (ordboard 1=origin, 2=redirect) — click ĐÚNG button trong section redirect cho redirect; mỗi lần thêm lại re-dump `input` list (id tăng dần nhưng có thể out-of-order như input-7 trước input-5).
- **Sửa client đã tồn tại (thêm redirect URI):** danh sách client ở `apis/credentials` — click vào hàng bằng **anchor** `a[href*="/auth/clients/"]` (click theo innerText của `<td>` KHÔNG điều hướng, trang đứng yên không báo lỗi). KHÔNG tự ghép URL từ ID nhìn thấy trong bảng: ID hiển thị bị cắt (`…-1m7q...`) → trang báo "Le client OAuth n'existe pas"; luôn lấy href đầy đủ từ link trong hàng.
- Thêm redirect URI trên client có sẵn: click "Ajouter un URI" thứ 2 (section redirect) → input mới rỗng (placeholder `https://www.example.com`) → focus + `cdp('Input.insertText', text=uri)` → click "Enregistrer" → **reload lại URL client rồi đọc lại `input` values** để chứng minh đã lưu (sau khi lưu trang có thể nhảy sang URL lỗi/khác; chỉ phép đọc lại sau reload mới là bằng chứng).
- Đổi redirect URI có độ trễ lan truyền (console ghi 5 phút–vài giờ, thực tế thường nhanh): verify bằng cách mở lại luồng OAuth — URL `accounts.google.com/.../accountchooser` = OK, còn `/signin/oauth/error?authError=...redirect_uri_mismatch` = chưa ăn hoặc URI gửi lên không khớp CHÍNH XÁC chuỗi đã đăng ký (so cả `/api/...` và dấu `/` cuối).

## 6. Secrets một lần hiển thị
Secret OAuth (prefix `GOCSPX-`) chỉ render DIALOG một lần: bấm "Add secret" → trong CÙNG browser_exec chờ dialog + grep `GOCSPX-` từ innerText + ghi NGAY vào file local (python `open().write()` — không print giá trị). Nút deny' dừng giữa chừng để làm việc khác là bí quyết; sau đó console chỉ còn mask (`****xxxx`) và phải Add secret mới để đổi.

## 7. Xóa/shutdown project
IAM & admin → settings (`iam-admin/settings?project=<id>`) → nút "Arrêter" (top action bar) → dialog yêu cầu gõ project ID (input trong `.cdk-overlay-pane`) → nút "Arrêter quand même". Mốc thành công = toast "Le projet... est désormais arrêté, scheduled sau ~30 ngày" — restore được trong cửa sổ đó. Khởi tạo dialog không phải `[role=dialog]` — dùng `.cdk-overlay-pane`/`mat-mdc-dialog-container`.

## 8. Bẫy tổng hợp
- `document.body.innerText` là nguồn quan sát nhanh nhất — grep keyword ("gmail", secret, bước stepper) trước khi tìm DOM selector cụ thể.
- Real mouse click cần `Page.bringToFront` + visibility mỗi lần mới (steal-tab giữa flow làm click rơi tab khác — lầm là form submit thất bại).
- Khi nút biến mất forbidden-state sau advance, đừng re-click toạ độ cũ: re-dump + re-bbox.
- Mọi giá trị sensitive (secret/token) KHÔNG bao giờ print vào output; ghi trực tiếp path file local rồi báo [REDACTED]​.
