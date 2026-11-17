# DECISIONS — hermes-browser-kit

One entry per binding decision. Newest at the bottom. Frozen interfaces/names change only via a new entry.

## D-001 (2026-10-11) — Control plane seeded

- Workspace created via `bootstrap-project.sh`; control plane seeded (state, tasks, rules,
  verification, decisions, interfaces).

## D-002 (2026-10-11) — M0 split & lanes

- T-201 bhkit core → Devin (hard); T-202 test site + verify_site → Cline (medium); T-203 bootstrap +
  installer + docs → OpenCode (light). M1: T-204 ops + integrated regression → Cline; T-205 live
  acceptance + skill update → Hermes.

## D-003 (2026-10-11) — pure-CDP, no Playwright inside bhkit

- bhkit builds ONLY on browser_harness primitives via lazy access (`runtime.h()`); no playwright, no
  new pip packages. Playwright sidecar (connect_over_cdp) is explicitly deferred (T-206, optional).

## D-004 (2026-10-11) — harness run convention

- `scripts/bhkit-run.sh` (INTERFACES §1) is the single sanctioned way agents run harness snippets:
  named daemons only; the user's "default" session daemon is never touched.

## D-005 (2026-10-11) — test site ports + trace path frozen

- Test site: 8811 main / 8812 cross-origin partner; trace file `$BH_AGENT_WORKSPACE/bhkit-actions.jsonl`
  (INTERFACES §2.4/§3) so M1 regression can assert on both.

## D-006 (2026-10-11) — installer gains optional -SourceDir

- `install-bhkit.ps1` takes additive `-SourceDir <dir>` (default `<repo>/kit`) so its acceptance test
  can run pre-merge against a stub source dir; default behavior unchanged.

## D-007 (2026-10-11) — mouse input on backgrounded tabs (T-201 + T-202 findings)

- `Input.dispatchMouseEvent` type=mouseMoved/mouseWheel NEVER ack on Chrome 154 + the daemon's
  backgrounded dedicated tab (~5s IPC timeout). mousePressed/mouseReleased (`button="left"`,
  `clickCount=1`) answer ~20ms — press→release only; harness `scroll()` (mouseWheel) likewise
  unusable → JS `scrollIntoView`/`scrollTo` everywhere (T-204 guidance).
- T-202 live A/B/C on the real site (http://127.0.0.1:8811): coordinate press→release on the
  hidden daemon tab is sent but the page does NOT receive the click; after
  `activate_tab(current_tab())` the identical click lands. `tests/verify_site.py` activates the tab
  once after goto. (T-201's data:-URL selftest passed clicks while hidden — divergence not
  isolated; **activate-before-click is the sanctioned practice for real-site runs**.)
  Note: activate_tab only switches the active tab inside the debug Chrome window — it does not
  steal OS focus.

## D-008 (2026-10-11) — native paths for BH_* env vars

- `scripts/bhkit-run.sh` normalizes the repo path via `pwd -W` (native `E:/...`). bhkit normalizes
  internally too, but browser_harness internals do NOT — always pass native paths (never `/e/...`)
  in BH_AGENT_WORKSPACE / BH_KIT_ROOT / BH_WORKSPACE or harness workspace resolution leaks to
  `E:\e\...` (observed; cleaned).

## D-009 (2026-10-12) — M1 ops implementation (T-207): frozen surfaces + mechanisms

- `kit/bhkit/ops.py` implemented by Hermes (T-207); public signatures frozen in INTERFACES §2.5
  (new section): upload / download / wait_for_tab / frame_eval / shadow_query / shadow_click /
  canvas_click / net_events / net_wait. bhkit → 0.3.0.
- Mechanisms (pure CDP, per D-003):
  - upload: `DOM.setFileInputFiles` via a RemoteObject (`Runtime.evaluate`
    returnByValue=False → objectId) — text targets + hidden inputs OK; a non-input target resolves
    to the first file input inside it / its `<label>`.
  - download: browser-level `Browser.setDownloadBehavior(allow + downloadPath + eventsEnabled)`
    BEFORE the click; success = NEW size-stable file (`.crdownload` ignored); empty / HTML-page
    files rejected by default. NB: browser-wide until changed.
  - wait_for_tab: polls RAW `Target.getTargets` — `list_tabs()` hides about:blank startup
    placeholders (helpers.py `_is_agent_startup_placeholder`), so a fresh popup is invisible there
    (live root cause of selftest c18). exclude = list_tabs() snapshot before the trigger; the
    daemon's current tab is auto-excluded.
  - frame_eval "#css": parent `contentDocument` + expr evaluated with `document` BOUND to the
    frame's document (function-parameter shadow; no `new Function`, CSP-safe); expr errors /
    not-ready frames retried until timeout (live root cause of E2E b20). "url-substr": OOPIF
    target else Page.getFrameTree + isolated world.
  - closed shadow roots: `DOM.getDocument(depth=-1, pierce=True)` → host → `describeNode`
    shadowRoots → inner node; click = `DOM.getBoxModel` center + real mouse (with D-007
    re-activate). INTERFACES §3's "cannot pierce" note is superseded.
  - network: passive `drain_events()` of the daemon buffer (active session only); request URL is
    `params.request.url`, NOT top-level (live root cause of E2E b19).
- Tests extended: selftest c16–c21 (21/21), E2E b12–b21 (21/21); `#sc-btn` now logs `EV|sc-btn|ok`
  (app.js) so the closed-shadow click is verifiable; verify_site step10 = 3-round
  re-activate/flush/accept/log loop with per-round diagnostics (D-007 hardening, replaces the
  single-retry version).
- Live evidence: `REGRESSION OK` 7/7 ×2 (2026-10-12) — selftest 21/21 · verify_site 11/11
  (step10 `r1:ok(blocked=True,handled=True,vis=visible)`) · E2E 21/21 (trace 615 valid JSON lines,
  16 action kinds).

## D-010 (2026-10-12) — T-208: durable browser_exec bootstrap + deploy

- **Global seed:** installer gains `-GlobalHelpers` — writes the §4 bootstrap template to
  `%LOCALAPPDATA%\hermes\lib\agent_helpers.py` (parent of TargetDir). Additive param; idempotent;
  no behavior change without the flag. `__pycache__` now excluded from the copy set (stale-pyc
  hygiene).
- **Hermes-side seeding (small core patch):** `tools/browser_use_cli.py` `_workspace_dir()` calls a
  new `_seed_agent_helpers()` — every NEW browser_exec workspace gets the global template copied in
  (never overwrites an existing file, never raises; marker `hermes-browser-kit T-208`). If a Hermes
  upgrade replaces the file, the skill's self-heal recipe (write the bootstrap when `import bhkit`
  fails) still covers.
- **Deploy verified 2026-10-12:** installer `-GlobalHelpers` → `lib/bhkit` = 0.3.0 (5 files) +
  global seed written; seed unit-check `_workspace_dir('t208-seed-test')` → workspace created WITH
  agent_helpers.py (test dir cleaned); browser_exec call → `bhkit ready 0.3.0` banner +
  upload/download/net_wait/shadow_click all present.
- **Skill `browser-control` → v1.6.0:** M1 ops recipes + M1 pitfalls inline; case recipes (§8/§8b/
  §8c/§10) moved to `references/case-recipes.md` (body slimming per skill lint).

## D-011 (2026-10-12, night) — M2 wave: lanes, frozen surfaces, concurrency protocol

- Scope & lanes: T-209 observability (`observe.py` + offline inspector + redaction) → Cline;
  T-210 bounded network interception (`intercept.py`, CDP Fetch domain) → Devin (exploratory);
  T-211 session pin (`session.py`, tab-drift guard) → OpenCode. Worktrees T-209/T-210/T-211
  branched from main at the pre-wave commit; parallel-safe by construction.
- Frozen pre-wave (INTERFACES §2.6/§2.7/§2.8 + §3 M2 additions): the 3 modules are the ONLY M2
  surface. No task edits `selftest.py` / `__init__.py` / `regression.sh` — prep edits (selftest
  module-case hook `selftest_cases()`, fail-soft M2 imports in `__init__`) landed on main by
  Hermes (selftest re-verified 21/21 live).
- Concurrency protocol (shared Chrome :9222 + active user session): one daemon per task
  (`bhkit-t209/-t210/-t211`); site ports 8811/8812 reserved to T-210 alone this wave; agents do
  NOT run `scripts/regression.sh` (Hermes runs it at integration); `activate_tab` immediately
  before coordinate clicks (D-007) and tolerate verify-retries — the window may be shared.
- Integration (Hermes): merge order T-210 → T-209 → T-211, regression.sh wiring (steps for
  verify_observe/verify_pin + count-agnostic selftest assert), deploy via installer, version
  0.4.0, skill `browser-control` update, live acceptance, RUNS.jsonl + agent-matrix rows.

## D-012 (2026-10-13) — M3 wave: agent-loop resilience (task persistence + click clean-point scan)

- Evidence (live, 2026-10-13 morning): (1) deployed 0.4.0 — `task_note`/`task_end` called from a
  later browser_exec call are no-ops (task state in-process only) and the manifest is left
  unfinalized; (2) a covered button center routed a click into an overlay during the Binance
  Square posting flow — recovery needed a manual clean-point scan; 0.4.0 offers only the
  synthetic-JS fallback.
- Scope & lanes: T-212 task persistence (`observe.py` + `verify_observe.py` + `OBSERVABILITY.md`)
  → OpenCode (closest analog T-211 pin persistence, 1/1 clean; Cline wall-timed-out on observe
  work before). T-213 click clean-point scan (`core.py` + `selftest.py` + `tests/site/**` +
  E2E + `KIT.md`) → Devin (core-primitive lane; T-201/T-210 precedents clean). Worktrees
  T-212/T-213 branched from this freeze commit; parallel-safe by construction (disjoint files).
- Frozen pre-wave: INTERFACES §2.9 (click amendment — signatures unchanged, additive result
  keys), §2.10 (task persistence — §2.6 "in-process only" superseded), §3 M3 site addition.
  T-213 owns `selftest.py` (c22); T-212 uses the module hook only. Neither task touches
  `__init__.py` or `regression.sh` (count-agnostic asserts already tolerate growth).
- Concurrency protocol (shared Chrome :9222 + active user session): one daemon per task
  (`bhkit-t212` / `bhkit-t213`); site ports 8811/8812 reserved to T-213; agents do NOT run
  `scripts/regression.sh` (Hermes runs it serially at integration); `activate_tab` after goto
  before site clicks (D-007); never touch `binance.com` tabs.
- Integration (Hermes, tracked as T-214): verify + merge T-212 → T-213 → regression 9/9 ×2 →
  release 0.5.0 → deploy via installer → browser_exec live acceptance (cross-call task
  lifecycle + click scan) → skill `browser-control` update.

## D-013 (2026-10-17) — M4 plan: Reliable Browser Autonomy (GPT design round 3)

- **Inputs:** verified M1→M3 state (bhkit 0.5.0, regression 9/9 ×2, deploy + live acceptance) put to
  the GPT design channel; reply archived as `chatgpt_reply_m4.txt` (thread `6ad314fd…`).
- **Decision:** do NOT adopt Agent Browser / Browser Use / Stagehand / Steel / Lightpanda. Build a
  thin safety + verification layer over bhkit; 0.5.0 stays the production baseline, 0.6.0 ships M4
  behind feature flags. No second planner, no Playwright sidecar (T-206 deferred), no Redis/MQ/
  scheduler, no full replay, no vector memory. Multi-profile → M5; Lightpanda → benchmark-gated only.
- **Scope order:** M4-A benchmark first (stateful fixture server, 24-task suite, oracles, baseline) →
  M4-B concurrency safety (SQLite tab lease + monotonic epoch/fencing + action guard + focus mutex) →
  M4-C verified actions + scoped state-diff (ActionSpec, PREPARE/EXECUTE/VERIFY, trace schema v2) →
  M4-D vision fallback (annotated crops, revision checks, DPI calibration) → M4-E release 0.6.0
  (atomic deploy shim, capability probe, release manifest).
- **Adjustments to the GPT proposal:** suite 36×5×6 → 24×3×3 (right-size for one user, hard runtime
  cap); external-tool comparison limited to an Agent Browser action-driver sanity set on 12
  signature tasks; deployment keeps the existing auto-import (`lib/bhkit` remains the import path,
  `current.json` pointer selects the release dir); new modules live in `kit/bhkit/`.
- **Gates:** G4-0 baseline locked; G4-1 zero wrong-target writes in stress + 100% crash recovery;
  G4-2 verified-action policy pass; G4-3 visual ≥90%; G4-4 deterministic ≥95%, p95 ≤ +15%, tokens
  ≤ +10%, retries down; G4-5 existing 9-step regression ×2 + canary/rollback. Silent failures = 0.
  Existing verification gates are kept, never replaced.
- **Plan doc:** `docs/M4-PLAN.md`; queued tasks T-215…T-219.

## D-014 — 2026-10-17 — M4-A baseline locked (gate G4-0)

- **Inputs:** T-215 fixture server + `tests/verify_fixture.py` (49 checks, live ×2 on 8813/8814);
  T-220 harness (`benchmark/`, 24 tasks / 6 groups, 8 oracle kinds, runner, report, 19 offline tests);
  `docs/M4-A-BASELINE.md`.
- **Decision:** the baseline is **bhkit 0.5.0 + the benchmark driver**, locked at
  `benchmark/tasks.json` schema 1 with fixture determinism `state_hash 55603054316ee3ce…` (seed 1),
  measured 24 tasks × 3 runs on Chrome 155 / debug :9222.
  Result: **72/72 passed, 0 silent failures, p50 1.38 s, p95 2.47 s** (final tree `ba330df`).
- **Honesty clause (binding for M4-B/C):** the driver carries three workarounds that are *not*
  bhkit capability — `Page.bringToFront` (background tabs swallow mouse clicks silently),
  worker-thread click + `Page.handleJavaScriptDialog` (native `confirm()` blocks the renderer),
  and `frame_eval` with a URL substring (bhkit cannot cross a frame boundary by itself).
  Any claim of "100 %" that hides these three is invalid. M4-C must absorb all three into
  `kit/bhkit/` before 0.6.0; until then the baseline describes the assembled stack.
- **Evidence of the failure class:** the very first Chrome run (no focus management) scored
  **10/24 with 12 silent failures** — clicks reported ok while the page never changed. Kept as
  `benchmark/results/v0-run1-hidden-tab`; this is why `silent_failure` is a first-class metric.
- **Fixture-suite rule:** the frozen E2E owns `/api/gated` (must stay `200 LIVE` without cookies);
  any gated-cookie behaviour belongs on a new route (`/api/gated-secure`). The fixture server must
  refuse a duplicate bind (`SO_EXCLUSIVEADDRUSE`) — three stale servers had silently served an old
  build on 8813/8814 during verification.
- **Regression:** `bash scripts/regression.sh` **9/9 PASS** on the merged tree
  (`verify_site`, `verify_bhkit_site 27/27`, observe, pin).

## D-015 (2026-11-08) — Khóa skill browser-control vào kit (SKILL.LOCK)

**Yêu cầu:** Sếp — "khóa các skill hoàn chỉnh vào hermes-orchestrator / hermes-browser-kit".

**Vì sao:** kit sở hữu skill `browser-control` (mọi release bhkit đều cập nhật skill này:
v1.6.0 / v1.8.0 / v2.3.0) nhưng file skill nằm ngoài git (`%LOCALAPPDATA%\hermes\skills`).
Khóa bản canonical vào repo để drift giữa skill và kit bị phát hiện, và để restore được.

**Cách làm:** `skills/web/browser-control/` (17 file, 141,023 B — body + references + scripts)
+ `.orchestrator/skill-lock.json` (sha256 từng file) + `scripts/verify-skill-lock.py`.
`.gitattributes`: `skills/** -text` để blob giữ đúng bytes (tránh drift giả khi restore).

**Verify:** `SKILL LOCK OK — 17 file(s) verified, no drift`; blob sha == installed sha.

**Hoàn tác:** `git revert` + xoá `.orchestrator/skill-lock.json`.

## D-016 (2026-11-09) — M4-B freeze với hiệu chỉnh phản biện claude.ai (vòng 1) + CI offline + E-pull-forward

**Yêu cầu:** Sếp — "thống kê hiện trạng, phân tích chi tiết hermes-browser-kit, claude.ai cùng
phân tích phản biện phát triển tốt nhất" (tự chủ quyết định).

**Bối cảnh:** T-216 (M4-B: lease + action_guard + focus mutex + stress) deps thỏa từ 2026-10-17
nhưng chưa dispatch. Vòng phản biện claude.ai (chat `7df4e7f3-8808-4cad-a6de-feba8b4a6db9`)
bác bỏ 4 điểm trong đề xuất của Hermes và chuẩn hóa lại thiết kế:

1. **Lease ≠ ổn định target.** Lease chỉ loại trừ lẫn nhau giữa agent hợp tác (đi qua bhkit);
   trang (reload/302/pushState), user, hay client ngoài vẫn đổi target. → Freeze bổ sung: bind
   document identity (`loaderId` + nav counter khi SPA) và re-check TRƯỚC + SAU dispatch; đếm
   wrong-target bằng oracle phía SERVER (write-log fixture §6.5), không phải client tự chấm.
2. **Fencing chỉ là cooperative.** Chrome không kiểm token → check-then-act vẫn có cửa sổ TOCTOU
   → thêm pause hook tất định (§6.4) để stress chứng minh đúng biên, thay vì sample.
3. **Gate "0/300 write" thống kê yếu** (cận trên ~1% ở 95%) → dùng race tất định + oracle log.
4. **Rủi ro #1 = version skew:** process còn nạp bhkit 0.5.0 không xin lease → "ảo giác an toàn"
   khi chuyển giao. → Phần atomic deploy + probe + rollback của E phải xong TRƯỚC khi bật guard
   live (ghi chú vào T-219; điều kiện của B go-live, không chỉ của release).
5. **CI:** tiền đề "runner GitHub không có Chrome" SAI (Ubuntu/Windows runner đều có Chrome sẵn)
   → CI offline (py_compile + unittest + shellcheck + skill-lock) làm NGAY (T-221, Hermes);
   CI headless-benchmark (windows-latest) là follow-up riêng, để sau.
6. **M4-D (vision) hoãn:** DOM-first đạt 72/72, chưa có dữ liệu DOM fail; coordinate click + DPI
   là nguồn wrong-target MỚI, đi ngược "Reliable". → Bỏ D khỏi M4; release 0.6.0 sau C; quyết
   lại D dựa trên số liệu sự cố + K-001.

**Quyết định:**
1. Freeze `INTERFACES.md` **§6** (M4-B contract) đúng các hiệu chỉnh trên; T-216 implement đúng
   bề mặt đó; seam B/C = một choke point `_dispatch_input` (C tái dùng, không chồng wrapper).
2. Dispatch **T-216** qua Devin CLI (lane `swe-2-flash-max`, D-034) — worktree
   `E:/hermes-browser-kit-worktrees/T-216`.
3. Thêm **T-221** CI offline (Hermes) — chạy ngay cùng lượt.
4. T-219 ghi rõ atomic-deploy/probe/rollback là điều kiện tiên quyết của B go-live.
5. Benchmark: cần thêm task đối kháng (overlay muộn, reload giữa action, mạng chậm, concurrent)
   TRƯỚC khi dùng làm gate G4-2 cho C — ghi chú vào T-217; "regression ×2" không đủ cho code
   concurrency, stress dùng N lần có jitter + race tất định.
6. Browser-lane cho autopilot (phía orchestrator): chỉ mở khi đủ B + C + E-rollback + diễn tập
   restore; chốt 3 điều kiện thành quyết định riêng trước.

**Verify khi T-216 về:** stress harness exit 0 (0 wrong-target theo SERVER log, typed outcomes,
recovery 100%) + selftest `l_*`/`g_*` + regression 9/9 ×2 (Hermes chạy) + K-001 20-run record.

**Hoàn tác:** revert freeze commit; bỏ worktree; TASKS.json quay lại queued.

## D-017 (2026-11-09) - Tach T-219: deploy mechanism (219a) TRUOC M4-C (219b)

**Yeu cau:** Sep - "phan tich xong cho devin cli code" (sau vong phan bien claude.ai #3).

**Boi canh:** Do live: production lib `%LOCALAPPDATA%\hermes\lib\bhkit\` = **0.5.0**, KHONG co
`lease.py`/`action_guard.py` (diff -rq voi kit: core.py/ops.py/selftest.py khac) → M4-B (T-216)
da merge nhung **CHUA go-live**. Claude.ai vong 3 xac nhan: "B co the chua co mat o production";
"C→E sai thu tu"; xep E sau C = B nam im suot thoi gian lam C.

**Quyet dinh:**
1. Tach T-219 thanh **T-219a** (atomic deploy mechanism: shim, `current.json`,
   `lib/bhkit-releases/<version>/`, manifest dung lai SKILL.LOCK, `probe.py`, registry,
   version-pin per action + kill-switch trong `_dispatch_input`) va **T-219b** (release 0.6.0).
   **219a lam TRUOC C.**
2. Dispatch **T-219a** qua Devin CLI ngay (lane `swe-2-max`), worktree rieng.
3. KHONG canary (mot may vai agent → canary = "deploy roi probe").
4. Regression ghi chu hermeticity: chay 9/9 PASS tren may ranh (~44s); mot lan chay FAIL 6/9 khi
   co browser_exec song song → KHONG chay regression voi lane trinh duyet khac dang chay.

## D-018 (2026-11-09) - Gate cho M4-C: oracle lam grader + task "client signal lies"

**Boi canh:** Claude.ai vong 3: "Oracle lam grader" chua du; benchmark 24 task KHONG co task nao
bai dong hanh vi da co trong fixture (`#btn-toast`: click bao ok roi ~300ms hien toast loi;
`/api/flaky`, `/api/slow`, `/api/gated` 401).

**Quyet dinh:**
1. Gate C = oracle lam grader (khong dung nhan "page hien thanh cong") + **ma tran nham lan**
   (false-OK=0, false-FAIL=0, UNVERIFIED reported) + **holdout task doi khang** + task
   **"client signal lies"** (optimistic UI, HTTP 200 + error body, server no-commit, polling
   URL collision).
2. CI benchmark headless tren Windows la dieu kien cua C.
3. Spec holdout dat o cho card C khong thay.

## D-019 (2026-11-09) - Drain 0.5.0 -> deploy B duoi dang 0.6.0-rc1

**Boi canh:** Production = 0.5.0, khong co lease/guard. Version skew la rui ro #1 (D-016). Ban cu
khong check per-action → "ao giac an toan" khi chuyen giao.

**Quyet dinh:**
1. Sau khi 219a xong + drill rollback PASS: **drain 0.5.0 → deploy B (lease+action_guard) duoi
   dang `0.6.0-rc1`** qua duong ong atomic deploy da chung minh.
2. Tu thoi diem do production moi co lease. Truoc do, khong bao gio bao "an toan".
3. Giu >= 2 release; KHONG GC release con pid song.

## D-020 (2026-11-09) - Graph-gate fail-closed + mutation test

**Boi canh:** Do live: `postprocess` da chay (flows 61→75) nhung duong MCP `build_or_update_graph`
van de cache cu (orchestrator D-001). Em chi chay postprocess thu cong = sua trieu chung.

**Quyet dinh:**
1. Gate: flow cache HEAD != HEAD that → **STALE** (fail-closed), khong chi "canh bao".
2. **Mutation test**: sua mot file trong flow, do lai → flow phai doi; hoan nguyen.
3. Chi dung 1 chieu: co flow → phai test; **0 flow KHONG phai bang chung**.
4. Freeze scan "0 def/class bi xoa" qua yeu → dung `ast` so chu ky + contract test INTERFACES §6.

## D-021 (2026-11-09) - Do lai K-002 tren HEAD + dong nhiem restore drill

**Boi canh:** K-002 (:9222 contention) chua do lai sau 0.5.0; Claude.ai: "do re, khong chiem lane
Devin" → lam song song.

**Quyet dinh:**
1. Do K-002 **tren HEAD** (da co B): p50/p95 lenh CDP, so event roi, loi attach khi N client →
   chot phan bo port/profile (prod / lane / test-Devin moi cai mot instance).
2. Restore drill len **P0** cua orchestrator (D-043(c)), lam song song voi T-219a.
3. Placeholder D-001 trong KNOWN_ISSUES: dien hoac xoa; LICENSE bo khoi danh sach.


## D-022 (2026-11-17) - Khong deploy 0.6.0rc1: rig khong tai lap baseline

**Boi canh:** Sandbox deploy 0.6.0rc1 PASS (probe 5/5, 2 release giu duoc). Nhung benchmark: 0.6.0rc1 = 8/24,
0.5.0 doi chung = 6/24, trong khi baseline M4-A ghi 72/72. Chenh 8 vs 6 la nhieu.

**Quyet dinh:**
1. KHONG flip prod. 0.6.0rc1 dong bang tiep; sandbox giu lam bang chung duong atomic.
2. Gate benchmark vo nghia khi rig khong tai lap baseline => mo T-240 (rig tai lap) truoc moi gate.
3. Uu tien kien truc: tach 2 Chrome instance/profile thay vi lease (go K-002 + co lap credential);
   action_guard chi la audit, KHONG phai sandbox vi browser_cdp raw di vong duoc.
4. Gate thoi gian: p50 <= +25%, p95 chi bao cao.
5. Them cong: import hygiene, atomicity cua flip, lease fail-mode (fail-closed), 24 task voi BH_GUARD=1.


## D-023 (2026-11-17) - SUA D-022: 0.6.0rc1 dat cong khi rig tach rieng; nguyen nhan la tranh tab

**Boi canh:** D-022 ket luan "khong deploy vi rig khong tai lap". Do lai voi Chrome rieng :9333 + profile sach:
0.6.0rc1 = 24/24 (0 silent, p50 1,1228s, p95 2,084s); 0.5.0 doi chung = 24/24 (p50 1,162s, p95 2,2863s).
Nhom dom_form: 4/4 tren :9333 vs 0/4 tren :9222.

**Ket luan dung:**
1. Nguyen nhan that cua 8/24 va 6/24 la **tranh tab tren :9222 chung** (K-002), khong phai hoi quy cua 0.6.0rc1.
2. 0.6.0rc1 **dat** G1 (probe 5/5), G2 (24/24, 0 silent), G3 (nhanh hon 0.5.0 o ca p50 va p95).
3. Quy tac van hanh moi: **benchmark va lane phai dung Chrome instance rieng** (port rieng + profile rieng);
   khong bao gio do tren :9222 dang mo tab nguoi dung. Gate dung rig sai = ket luan sai.
4. Flip prod 0.6.0rc1 lam o **cua so bao tri** (khong giua phien): build lai bang installer, probe, smoke 3 lenh,
   rollback bang `-Mode Rollback -ReleaseId 0.5.0+legacy.*` neu smoke fail.
