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
