# Gửi tin nhắn vào ChatGPT qua CDP mà không phá thread và không mất draft

## Vì sao phải theo đúng file này

Trang ChatGPT có **nhiều** `div[contenteditable="true"]` / `.ProseMirror` cùng lúc: mỗi tin nhắn cũ, các khối "Viết" (document editor), một composer ẩn, và composer thật. Chọn sai node = ghi vào tài liệu của người dùng hoặc xoá nội dung họ đang soạn, **không có lỗi nào được báo**.

## 1. Chọn composer: visible-size + trong form + node CUỐI

```js
const es = [...document.querySelectorAll('div.ProseMirror[contenteditable="true"], div[contenteditable="true"]')]
  .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !!e.closest('form'); });
const composer = es[es.length - 1];           // KHÔNG dùng .find()
```

- `.find(e => e.closest('form'))` là **chưa đủ**: tồn tại một ProseMirror **0×0 nằm trong `<form>`** đứng đầu DOM. `.find()` trả node ẩn đó → `insertText` vẫn vào composer thật, nhưng readback trên node ẩn trả `0` ký tự và bạn tưởng "chèn thất bại" rồi chèn lần nữa (nội dung gấp đôi).
- Luôn **in ra** `{len, rect.w, rect.h, inForm}` của node đã chọn TRƯỚC khi gõ. Composer thật: `w>0`, `inForm:true`, `len` 0 hoặc ~1.
- Không bao giờ dùng `document.querySelector('div[contenteditable="true"]')` trần — đó là node đầu DOM (thường là tin nhắn cũ / khối "Viết").

## 2. Dọn composer: bàn phím, không dùng Range

```python
js("...composer.focus(); return 'ok'")   # focus đúng node đã chọn
cdp('Input.dispatchKeyEvent', type='keyDown', modifiers=2, key='a', code='KeyA',
    windowsVirtualKeyCode=65, nativeVirtualKeyCode=65)
cdp('Input.dispatchKeyEvent', type='keyUp',   modifiers=2, key='a', code='KeyA',
    windowsVirtualKeyCode=65, nativeVirtualKeyCode=65)
cdp('Input.dispatchKeyEvent', type='keyDown', key='Backspace', code='Backspace',
    windowsVirtualKeyCode=8, nativeVirtualKeyCode=8)
cdp('Input.dispatchKeyEvent', type='keyUp',   key='Backspace', code='Backspace',
    windowsVirtualKeyCode=8, nativeVirtualKeyCode=8)
```

- Readback ngay: composer rỗng = `len == 1` (ProseMirror render `\n`), không phải `0`.
- `Range.selectNodeContents(c)` + `selection.addRange(r)` rồi `Input.insertText` **KHÔNG thay thế** nội dung: ProseMirror khôi phục selection, `insertText` **nối đuôi** → nội dung gấp đôi mà không lỗi. Chỉ keyboard select-all + Backspace mới dọn sạch.
- ProseMirror có thể remount sau khi xoá → mọi tham chiếu node cũ thành stale; chọn lại node trước mỗi bước ghi.

## 3. Draft của người dùng trong composer — lưu trước khi xoá

Composer có thể đang chứa câu hỏi người dùng tự gõ dở. Trước khi clear:

```python
full = js("<innerText của composer đã chọn>")
leftover = full.split("<4-6 từ đầu brief của bạn>")[0].strip()
```

- `leftover` khác rỗng → ghi ra file (workspace hoặc `.orchestrator/`), rồi mới dọn.
- Báo lại cho người dùng biết đã xoá gì và file lưu ở đâu. Mất draft im lặng là lỗi không sửa được.

## 4. Chèn + readback HAI ĐẦU

- `cdp('Input.insertText', text=brief)` **một lần** (newlines giữ nguyên).
- Readback: normalize whitespace cả hai phía rồi so **toàn văn**.
- Bắt buộc in **head (~100 ký tự)** và **tail (~100 ký tự)**, không chỉ `len`: head bắt được "draft cũ còn sót phía trước" (nội dung nối đuôi làm `len` vẫn lớn, dễ tưởng đúng); tail bắt được "nuốt đoạn cuối".

## 5. Gửi

```js
[...document.querySelectorAll('button')]
  .find(b => b.getAttribute('aria-label') === 'Gửi' && b.offsetParent !== null)?.click()
```

- Enter thường không gửi trên build hiện tại; nút "Gửi" là đường chắc chắn. Chỉ chọn nút đang hiển thị (`offsetParent !== null`) — trang có nhiều nút cùng nhãn ở các message cũ.

## 6. Verify sau khi gửi — so ID thread, không chỉ "URL đổi"

- Composer phải về `len == 1`.
- `js('location.href')` → phải là `/c/<id>` **đúng id thread đích**. Gửi từ trang thread vẫn có thể **tạo thread MỚI**: URL đổi sang `/c/<id-khác>` mà không có lỗi nào. Kiểm bằng so sánh id, không bằng regex "có /c/ là xong".
- Lệch thread → nói rõ với người dùng (lịch sử bị tách), và đọc reply ở thread mới; đừng gửi lại vào thread cũ (nhân đôi câu hỏi).

## 7. Đọc phản hồi dài

- `[data-message-author-role="assistant"]` **có thể trả 0 node** dù reply đã render — đừng kết luận "chưa có trả lời".
- Fallback: lấy `main.innerText`, cắt từ **marker cuối của brief bạn vừa gửi** (4-6 từ cuối) tới `"ChatGPT có thể mắc lỗi"`. Lưu ra file workspace ngay trong cùng call (reply có thể 10K+ ký tự và trang có thể reload).
- Bảng trong `innerText` bị làm phẳng thành cột rời — đọc theo dòng, đừng giả định có `|`.

## 8. Nếu đã lỡ ghi vào sai node

- `Page.reload(ignoreCache=True)` để xem trạng thái server thật: nội dung chưa submit thường không được lưu.
- Không "sửa" tiếp bằng select-all/delete khi chưa chắc node nào — dễ xoá thêm nội dung thật.
- Báo ngay khối nào có thể bị ảnh hưởng.


## 9. Consult-mode extras (merged from chatgpt-consult-via-cdp.md)

# ChatGPT consult via debug-Chrome CDP (verified end-to-end)

Procedure for consulting chatgpt.com in the debug Chrome (127.0.0.1:9222) through `browser_exec` — use when the task needs a second-opinion review (GPT co-analysis step).
## Steps
1. Ensure CDP is up: `curl -s -m 3 http://127.0.0.1:9222/json/version`. If down, launch Chrome with `--remote-debugging-port=9222` in `terminal(background=true)`; a one-shot `cmd //c <launcher>.cmd` may not spawn Chrome (relaunch via PowerShell `Start-Process`).
2. `browser_exec`: open the tab with `t = new_tab('https://chatgpt.com/')` + `wait_for_load()` + `page_info()`.
3. Confirm logged-in via DOM, not guesswork:
`js("document.body.innerText.slice(0,200)")` — sidebar entries/“Trò chuyện mới” and NO login anchor ⇒ signed in. A title like `🐴 ChatGPT` is the harness tab marker; do not use it as a login signal.
4. Insert the brief into the composer:
- The composer is a `div[contenteditable="true"].ProseMirror` that may have NO id in some builds — select among candidates that are inside a `<form>` **and** have `getBoundingClientRect().width > 0`, then take the **LAST** one: `es = [...document.querySelectorAll('div[contenteditable="true"]')].filter(e => e.closest('form') && e.getBoundingClientRect().width > 0); c = es[es.length-1]`. ChatGPT keeps a hidden zero-size form composer at index 0 whose `innerText` is permanently `''` — taking `[0]` makes the insert-time readback (and every later length check) return 0 while the text actually landed in the visible composer, so you "retry" and end up with a doubled brief. Verified 03/11/2026. Use the SAME selector for the verification readback.
- Build ONE self-contained IIFE with the text embedded via `json.dumps(BRIEF)`; inside it use `c.focus()` + `document.execCommand('selectAll')` + `document.execCommand('delete')` (clear draft residue first — a 1-char leftover appends silently) + `document.execCommand('insertText', false, txt)`; return `'LEN=' + c.innerText.length` as the verification. Verified path: ~3KB brief lands in one shot and `press_key('Enter')` submits first try — verify submit by URL `chatgpt.com/c/<id>` + composer innerText length 1 + document.title becoming the conversation title.
- NEVER pass the text as the 2nd positional argument of `js(expr, text)` — the helper signature is `js(expression, target_id=None)`, so the text is treated as a CDP target id and the call dies with `No target with given id found`.
5. Submit: focus the composer, then `press_key('Enter')` (trusted CDP event works). IF Enter did not actually send (verified 01–02/11/2026: composer still holds the text, no response appears after minutes) → click the REAL send button instead: `[...document.querySelectorAll('button')].filter(b => (b.getAttribute('aria-label')||'').trim().toLowerCase()==='gửi')[0].click()`; verify submit by composer innerText length → 1. Reply may also sit behind an 'Xem thêm' expander in the DOM regardless of content length.
6b. NEW-pitfall (verified 01/11/2026): wrong-thread risk. The active tab can be a DIFFERENT ChatGPT thread (list_tabs may return id:null so Target.activateTarget fails). Recovery: navigate the CURRENT tab to the target thread URL via `js('location.href = "<thread url>"')`, verify `document.title`, and confirm the last message tail matches OUR topic BEFORE trusting an extraction — an old unrelated reply looks valid if matched by `rfind('ChatGPT đã nói:')` blindly. Confirm the answer references keywords from OUR question (else keep polling; generation can take >5 min with reasoning effort=Cao).
6. Poll completion: loop `js` for `url` prefix `https://chatgpt.com/c/` + `document.title` becoming a generated conversation title, plus `document.body.innerText.length` stabilizing.
7. Extract the reply: `broker = js("document.querySelector('main').innerText")`, save to a file, then page through it.
- **Helper 5 s response timeout ≠ insert thất bại** (verified 03/11/2026): `Input.insertText` với brief ~2,8KB và cả `document.execCommand('insertText')` có thể vượt timeout 5 s của `browser_exec` nhưng **văn bản vẫn vào đủ**. Đừng chèn lại mù — đọc `composer.innerText.length` trước; chèn lại lần 2 sẽ ra 5695 ký tự (gấp đôi brief 2815). Nếu đã lặp: `selectAll` + `delete` rồi chèn lại đúng 1 lần.
- **Đừng dùng chuỗi "Đang suy nghĩ"/"Đang phản hồi" làm tín hiệu duy nhất**: sau khi trả lời xong, trang vẫn chứa chuỗi đó ở control khác → poll theo `innerText.length` ổn định ≥3 vòng + kiểm tail kết luận, không poll theo busy-flag.
- **Lưu cả `document.body.innerText` là lãng phí** (hội thoại dài → 142KB): cắt từ `rfind('ChatGPT đã nói:')` lấy đoạn trả lời mới, và xác nhận đoạn đó chứa từ khoá trong câu hỏi của mình trước khi lưu/đọc.
## Pitfalls
- Current ChatGPT builds may render NO `[data-message-author-role]` markers — treat their absence as normal and fall back to the `main.innerText` tail; do not hard-code role attributes.
- A 60s `Page.captureScreenshot` timeout can leave the harness pointing at a stale target; recover by calling `page_info()` (cheap re-attach) before using `js()` again — do not open a replacement tab for it.
- Clicking the send button is unreliable while the page is still re-rendering (“Đang tải hồ sơ”): the draft can be cleared between insert and click. Press Enter AFTER verifying insert length.
- Writing the brief 3-4x into a re-rendering composer is normal; verify `LEN=` each time before submit.
- The CLI-side first token can take ~2–3 min (“Đã xử lý trong 1m 59s” header appears in the reply) — poll with sleep ≥3s and give it a full staging window before concluding failure.
- **Draft Sếp đang viết trong composer là thứ KHÔNG được xoá.** Trước khi `selectAll`/`delete`, đọc `c.innerText`; nếu khác rỗng và không phải brief của mình ⇒ lưu nguyên văn ra file (`.orchestrator/draft-sot-cua-Sep-<date>.txt` hoặc scratch dir), nói rõ trong reply đã cứu được gì, rồi mới xoá. Xoá im lặng = mất việc Sếp đang viết dở (đã xảy ra 03/11/2026) và Sếp chỉ biết khi đã muộn.
- **Submit có thể FORK sang thread mới** thay vì nối thread đang mở (UI tự tạo hội thoại mới sau reload/route change): sau khi submit, so id trong `location.href` (`/c/<id>`) với id đích; khác ⇒ brief đã đi vào hội thoại MỚI — nói đúng sự thật (kèm id mới), đừng ngầm hiểu thread cũ đã nhận.
- **Selection range không thay được nội dung ProseMirror**: `getSelection().selectNodeContents(c)` + `Input.insertText` chỉ APPEND vào cuối. Xoá bằng `c.focus()` + `document.execCommand('selectAll')` + `execCommand('delete')`, hoặc CDP Ctrl+A (modifiers=2) rồi Backspace; verify `innerText.length` ≈ 0 TRƯỚC khi insert.
## Legibility
- Never hand Sếp a raw 15K-char reply. Save the full transcript to the repo (`out/consult/<file>.md`), reply with: the verdict line (e.g. CONDITIONAL GO), a decision table, and the critical path — with per-question verdicts in ≤2 lines each.

### Legibility

- Never hand Sếp a raw 15K-char reply. Save the full transcript to the repo (`out/consult/<file>.md`), reply with: the verdict line (e.g. CONDITIONAL GO), a decision table, and the critical path — with per-question verdicts in ≤2 lines each.
