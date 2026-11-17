# Kế hoạch mở khoá bhkit 0.6.0rc1 (M4-B) — 17/11

## Vấn đề

- Prod `lib/bhkit` = **0.5.0**, 8 file; repo = **0.6.0rc1**, 11 file (thêm `lease`, `action_guard`, `probe`;
  `runtime.py` lệch 109 dòng). Code 0.6.0 đã xong và 72 test xanh, nhưng **chưa từng chạy ở prod**.
- Prod **không có** `lib/bhkit-releases/` + `lib/bhkit-current.json` ⇒ chưa có deploy atomic, chưa có rollback.
- K-002 (:9222 bị nhiều client giẫm nhau) chỉ đóng được khi **lease** lên prod.

## Nguyên tắc

1. **Không copy đè.** Dựng release dir + manifest sha256 + `current.json`, flip nguyên tử; giữ 0.5.0 nguyên vẹn.
2. **Đo trước khi flip.** Benchmark 24 task và 4 test hành vi lease/guard trên **release ứng viên**, so với baseline đã khoá.
3. **Guard mặc định TẮT.** `BH_GUARD` không bật ở bước này; bật sau khi có benchmark riêng cho guard.
4. Mọi thứ chạy trên bản sao/worktree; **không restart Hermes, không đụng gateway** giữa phiên.

## Cổng (đo được, fail là dừng)

| Cổng | Đo | Ngưỡng |
|---|---|---|
| G0 | `pytest -q` trên repo | 72 passed (đã đạt) |
| G1 | `probe.py --release-dir <candidate> --current <current.json>` | exit 0 |
| G2 | benchmark 24 task trên candidate, Chrome :9222 | 24/24 pass, **0 silent failure** |
| G3 | benchmark p50/p95 vs baseline (1,43s / 2,62s) | p50 ≤ 1,79s · p95 ≤ 3,28s (**+25 %**) |
| G4 | 2 process tranh lease cùng tab | process 2 nhận `LeaseBusy` (typed), không click; lease hết hạn → takeover được, epoch tăng |
| G5 | kill-switch bật | mọi helper mutating trả lỗi typed, **0 side effect** (fixture không đổi) |
| G6 | `BH_GUARD` không set | hành vi y baseline (benchmark lần 2 ≡ lần 1 trong sai số) |
| G7 | rollback drill | flip `current.json` về 0.5.0 → probe exit 0 → subprocess `import bhkit` ra `0.5.0` → 3 task chạy lại pass |

## Thứ tự thực hiện

1. `lib/bhkit-releases/0.6.0rc1/` ← copy `kit/bhkit/*.py` + `manifest.json` (sha256 từng file).
2. `probe.py` trên candidate (G1) — không đụng import hiện tại.
3. Benchmark runner với `PYTHONPATH` trỏ candidate, Chrome :9222 (G2, G3).
4. Test lease 2 process + kill-switch (G4, G5) — script tạm trong `cache/scratch`, không commit.
5. Ghi `lib/bhkit-current.json` (flip) → subprocess verify version → chạy lại 3 task (G6) → drill rollback (G7).
6. Cập nhật `docs/M4-B-DEPLOY.md` + `KNOWN_ISSUES` (đóng K-002 nếu G4 đạt) + D-0xx vào `DECISIONS.md`.

## Nếu fail

- G2/G3 fail ⇒ **không flip**, giữ 0.5.0, ghi số đo thật vào `docs/M4-B-DEPLOY.md`, mở card T-240 với log.
- G4 fail ⇒ lease chưa dùng được trên :9222 ⇒ vẫn deploy phần còn lại? **Không**: K-002 là lý do chính để deploy,
  fail G4 nghĩa là chưa đóng được mục tiêu ⇒ dừng, báo, không nửa vời.
- G7 fail ⇒ rollback không đáng tin ⇒ quay lại 0.5.0 ngay bằng copy từ `bhkit-releases/0.5.0/`.

## Việc KHÔNG làm trong đợt này

- Không bật `BH_GUARD=1` cho prod (chưa có benchmark riêng cho guard; bật sai làm gãy mọi click).
- Không nối `action_guard` vào `external-effect-gate` (hai cơ chế khác tầng; bàn riêng).
- Không xoá worktree `t229…t239` — còn dùng để tra cứu.


## KẾT QUẢ CHẠY THẬT (17/11, sau khi viết kế hoạch)

| Bước | Kết quả |
|---|---|
| MigrateLegacy (sandbox) | PASS — archive `0.5.0+legacy.29502ec4`, giữ flat dir `bhkit.pre-shim-*` |
| Build 0.6.0rc1 (sandbox) | PASS — `0.6.0rc1+fe6eb46e`, probe candidate + probe active đều PASS (manifest 11 file, lease schema 2, registry round-trip) |
| Import từ sandbox | `0.6.0rc1`, `__file__` trong release dir |
| Benchmark 0.6.0rc1 | **8/24 (33 %)**, 15 silent |
| Benchmark 0.5.0 (đối chứng, prod) | **6/24 (25 %)**, 17 silent |
| Baseline M4-A ghi trong docs | 72/72 (100 %), p50 1,43s, p95 2,62s |

**⇒ G2/G3 KHÔNG đạt — nhưng không phải vì 0.6.0rc1: rig không tái lập baseline ngay trên 0.5.0.**

Nghi ngờ gốc (chưa xác minh): rig chạy trên `:9222` đang mở ~20 tab người dùng ⇒ harness chọn "current tab"
khác tab fixture; mọi bước `ok:true` nhưng state server không đổi. Baseline được đo trong profile sạch.

## QUYẾT ĐỊNH: KHÔNG flip prod (D-084)

1. `intercept/observe/session` giống hệt giữa 0.5.0 và 0.6.0rc1 ⇒ 0.6.0 **không thêm năng lực** cho khách.
2. Cổng benchmark vô nghĩa khi rig không tái lập ⇒ không có bằng chứng để flip.
3. Việc đúng trước tiên: **T-240 rig tái lập** (profile Chrome riêng, port riêng), rồi mới bàn lease/guard.
4. Ưu tiên kiến trúc: **tách 2 instance Chrome** (prod :9222 vs lane :9223 + profile không có credential)
   thay vì lease — gỡ K-002 và cô lập credential mạnh hơn `action_guard`.
5. `action_guard` = audit/defence-in-depth, **không phải sandbox**: `browser_cdp` raw đi vòng được.
6. Gate thời gian: **p50 ≤ +25 %**, p95 chỉ báo cáo (p95 trên n=24 là nhiễu).
7. Bổ sung cổng: import hygiene · atomicity của flip (kill giữa lúc ghi) · lease fail-mode (SQLITE_BUSY → fail-closed) ·
   một lần 24 task với `BH_GUARD=1` trước khi bật guard.
