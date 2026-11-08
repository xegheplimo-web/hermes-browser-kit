# Known-good facts — browser-control (verified, do NOT re-investigate)

Extracted verbatim from SKILL.md (slim-down 2026-11-08).

- Probe other debug ports too when 9222 is silent: `curl -s http://127.0.0.1:<9223|9224|9333>/json/version`.
- `browser.use_real_profile: true` = attach-free alternative (snapshot copy of Sếp's default profile); bypassed while `browser.cdp_url` / `BROWSER_CDP_URL` is set. Profile locked by a running Chrome → `hermes browser close-profile` (DESTRUCTIVE, ask Sếp first).
- `🐴 ` before a tab title = cosmetic harness marker on agent-held tabs (auto-removed on release).
- chrome-debug auto-signs into the user's Google account (device-level sign-in) and syncs their extensions within ~30 s of first creation (headless-only profiles don't) — expected; the set matches their main Chrome (Free Download Manager, AdBlocker Ultimate, AdBlock Max, Kaption, Docs Offline…).
- Chrome ≥136 silently ignores `--remote-debugging-port` on a default profile — a separate `--user-data-dir` is mandatory; that is why the debug profile exists.
- `browser_cdp` / `browser_dialog` register in NEW sessions; `browser_exec` uses CDP immediately.
- `browser_exec(session='name')`: daemon RIÊNG (socket `tcp:bu-<name>`) + current-tab riêng — cho chat/phiên song song; nhưng khi attach vẫn CHUNG debug Chrome → kỷ luật verify tab/account giữ nguyên (verified 12/10/2026: daemon khác vẫn thấy đủ tab của user).
- WebDriver BiDi KHÔNG có trên debug port: `curl :9222/session` (GET/POST) → 404 (Chrome 154) — bề mặt duy nhất là CDP 1.3; đừng thử lại.
- Debug Chrome tự đóng/crash giữa task là BÌNH THƯỜNG (13/10/2026) — relaunch routine theo bước 1; CDP sống lại trong vài giây; profile `chrome-debug` giữ đăng nhập qua relaunch (ChatGPT… vẫn logged-in — verified 13/10/2026); tab cũ mất — mở lại tab, không phải sự cố.
