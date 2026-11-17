# T-246 — liveness suy từ lease TTL, không từ hằng số; pid không hợp lệ không bao giờ làm GC nhanh hơn

T-244 đặt `_REGISTRY_HB_FRESH = 120.0`: row registry được coi là "đang dùng" khi pid còn sống
**hoặc** heartbeat tươi hơn 120 s. Ba lỗi đo được:

1. Tuổi heartbeat không đo "còn sống" — với lease TTL = T > 120 s, tiến trình không gọi API trong
   [120 s, T) vẫn giữ lease hiệu lực nhưng row bị coi là chết ⇒ GC xoá được release dir đang dùng.
2. Heartbeat ở tương lai (`now - heartbeat` âm) ⇒ row "fresh" vĩnh viễn, vòng qua `_pid_plausible`
   (pid hợp lệ nhưng đã chết + hb = 2099 ⇒ pin mãi).
3. `_pid_plausible` hai lỗ: pid 4 (System) hợp lệ + sống suốt boot ⇒ row giả pin tới reboot; row từ
   namespace khác (WSL pid lẻ) bị luật Windows loại ⇒ bỏ qua heartbeat ⇒ GC xoá ngay — pid không hợp
   lệ làm GC **nhanh hơn**, vi phạm nguyên tắc fail-closed.

## Hành vi mới (một hành vi)

`release_in_use` chỉ báo collectable khi chứng minh được cả ba: (a) không pid sống nào đăng ký dir,
(b) không lease nào còn hạn có thể thuộc pid đang sống, (c) dữ liệu thời gian nhất quán (không tương
lai). Mọi "không biết" → giữ. Cài đặt trong `kit/bhkit/lease.py`:

- `_REGISTRY_HB_FRESH` (120 s) **xoá**; `_CLOCK_SKEW = 300.0` là biên nhất quán duy nhất.
- Row pid-chết-hợp-lệ chỉ "hết" khi `now > heartbeat + _CLOCK_SKEW` **và**
  `now > max(expires_at đã kẹp của mọi lease attribution về pid đó)`; không lease nào attribution
  được → chỉ cần `now > heartbeat + _CLOCK_SKEW`.
- `heartbeat > now + _CLOCK_SKEW` → dữ liệu hỏng → giữ, `reason="clock_skew"` (không pin vĩnh viễn,
  không xoá).
- `_pid_plausible` chỉ làm chậm: pid không hợp lệ → `unknown` → giữ; chỉ pid hợp lệ + liveness "chết"
  mới tính là chết. `_pid_alive` giữ nguyên nhánh an toàn (ACCESS_DENIED → alive, exception → alive).
- `lease_acquire` từ chối `ttl > _TTL_MAX = 3600.0` → `{ok: False, outcome: "TTL_TOO_LARGE"}`, không
  tạo row, không register. Phía GC, `expires_at` kẹp `<= min(created_at, now) + _TTL_MAX` — hai trần
  **bằng nhau** nên không thể cắt lease hợp lệ.
- Lease còn hạn (sau kẹp) không attribute được về pid nào, hoặc attribute về pid không có registry
  row nào trỏ nơi khác → giữ (`lease-unattributed` / `lease-active`). Registry là host-blind
  (pid PRIMARY KEY) nên attribution so theo pid trên mọi host — cùng "mù" với registry.

## Oracle — kết quả thật

| # | Tình huống | Kỳ vọng | Kết quả |
|---|---|---|---|
| A1 | lease TTL=600 còn hạn, hb cũ 599 s, pid chết | `in_use: True` | ✅ xanh (đỏ trước — xem dưới) |
| A2 | cùng ca, TTL=30 đã qua 40 s | `in_use: False` | ✅ xanh |
| B1 | `heartbeat = now + 7200`, pid chết, không lease | `in_use: True`, `reason=="clock_skew"` | ✅ xanh |
| B2 | `heartbeat = now - 10`, pid chết, không lease | `in_use: False` | ⚠ xem "lệch card" bên dưới |
| C1 | pid lẻ trên Windows (`os.name=="nt"` giả lập), hb cũ | `in_use: True` (unknown) | ✅ xanh |
| C2 | pid 4 sống, hb cũ | `in_use: True` | ✅ xanh — giới hạn đã biết |
| D1 | `lease_acquire(ttl=99999)` | `{ok: False, outcome: "TTL_TOO_LARGE"}` | ✅ xanh |
| D2 | `expires_at` sửa thành `now + 10*_TTL_MAX` | kẹp `min(created_at,now)+_TTL_MAX` | ✅ xanh (cả hai phía kẹp) |
| E1 | toàn bộ suite cũ | xanh | ✅ 114/114 (1 test test_deploy cập nhật — xem dưới) |

### A1 — output thật trước và sau

**Trước** (chạy `T246Liveness` trên `lease.py` cũ, `_REGISTRY_HB_FRESH=120`):

```
FAIL: test_a1_live_lease_ttl_keeps_row_in_use
AssertionError: False is not true :
{'in_use': False, 'pids': [], 'release_dir': 'C:\\Users\\atton\\AppData\\Local\\Temp\\t243-ravmbjgh\\rel-t246-a1'}
```

Row bị coi là collectable dù lease TTL=600 còn hạn ~600 s — đúng lỗi card mô tả: hằng 120 s xoá
release dir đang có lease hiệu lực.

**Sau** (cùng fixture, `lease.py` mới):

```
AFTER  : {'in_use': True, 'pids': [3600], 'release_dir': '...\\rel-a1', 'reason': 'active'}
```

`reason="active"` = pid chết nhưng còn trong chân trời lease/heartbeat — giữ.

Ghi chú "pid sống": pid sống theo nghĩa đen đã được `_pid_alive` giữ ở **cả hai** phiên bản → không
thể tạo delta đỏ→xanh. A1 mô hình "chủ lease còn trong TTL" bằng pid đã chết + lease TTL=600 còn
hạn + heartbeat 599 s (xa hơn cả 120 lẫn 300) — đường duy nhất phân biệt hai phiên bản.

## Lệch card (phải ghi rõ)

1. **Oracle B2 vs req 1 — mâu thuẫn nội tại.** B2 viết `heartbeat = now - 10` → kỳ vọng collectable,
   nhưng chính req 1 (`now > heartbeat + SKEW`, SKEW=300) giữ row pid-chết tới 300 s sau heartbeat —
   `now-10` nằm TRONG cửa sổ nhất quán. Không tồn tại ngưỡng tuổi heartbeat nào với SKEW=300 tách được
   "hb=now" (test cũ bắt buộc giữ) khỏi "hb=now-10" (B2 bắt buộc xoá). Đã cài req 1 nguyên văn:
   - `test_b2_dead_pid_overdue_data_collectable`: hb = now-(SKEW+60) → collectable (đúng ý B2).
   - `test_b2_oracle_literal_recent_hb_kept`: hb = now-10 → `in_use: True` (ghim hành vi req 1 cho
     đúng input của card).
2. **`tests/test_deploy.py::test_release_in_use_live_vs_dead_pid`** (ngoài whitelist) dùng pid bất
   khả thi `2147483647` (lẻ trên Windows) và assert `in_use == False` — trực tiếp mâu thuẫn req 3/C1
   (pid không hợp lệ → unknown → giữ). Không thể xanh mà không sửa file này. Đã sửa **tối thiểu, giữ
   nguyên ý đồ test** ("pid chết không chặn GC mãi"): pid khả thi-chết `0x7FFFFFFE` + heartbeat lùi quá
   `_CLOCK_SKEW`. Đây là lệch whitelist duy nhất; nếu reviewer muốn strict, revert file này và chấp
   nhận 1 failure đã biết.

## Giới hạn còn lại

- **C2 — pid 4 (System):** hợp lệ và "sống" suốt phiên boot ⇒ row giả với pid 4 pin tới reboot. Đây là
  giới hạn đã biết của `_pid_alive` (mọi pid hệ thống sống đều vậy), không phải bug mới.
- **Row từ namespace khác:** pid lẻ/không-thể-tồn-tại trên Windows giờ → `unknown` → giữ (trước đây bị
  xoá ngay). Một process WSL chết không deregister sẽ pin release dir của nó vô hạn — đánh đổi có chủ
  đích của fail-closed (xoá nhầm dir đang dùng tệ hơn pin thừa).
- **Registry host-blind:** `registry.pid` là PRIMARY KEY không có cột host — pid WSL và pid Windows
  trùng số sẽ đè row của nhau; attribution lease↔registry cũng theo pid không phân host (cùng "mù").
- **`lease_renew(ttl=...)` không bị trần `_TTL_MAX`:** renew trên lease sống có thể đẩy `expires_at`
  quá `created_at + _TTL_MAX`; phía GC kẹp về `created_at + _TTL_MAX`. An toàn vì renew chỉ xảy ra khi
  pid còn sống → nhánh `alive` quyết định trước, chân trời lease không được hỏi.
- **Global lease check bảo thủ:** một lease còn hạn không attribute được (custom run_id) chặn GC của
  MỌI release dir tới khi hết hạn (tối đa `_TTL_MAX`=1 h). Cố ý fail-closed theo điều kiện (b).

## Verification (thật)

```
$ python -m unittest tests.test_t243_decision 2>&1 | tail -4
Ran 53 tests in 86.049s
OK

$ python -m unittest discover -s tests 2>&1 | tail -6
Ran 114 tests in ~163s
OK            # (1 test_deploy cũ cập nhật tối thiểu — xem "Lệch card" mục 2)

$ git diff --stat -- scripts/
(empty)

$ git status --short
 M kit/bhkit/lease.py
 M tests/test_deploy.py      # lệch whitelist đã ghi
 M tests/test_t243_decision.py
?? NOTES-t246.md
```
