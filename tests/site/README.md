# tests/site — M4-A deterministic fixture server (T-215)

Stdlib-only stateful site + partner origin used by the M4-A benchmark. Contract:
`.orchestrator/INTERFACES.md` §5.1 (API) and §5.3 (pages / stable ids).

## Run

```bash
python tests/site/server.py --port 8811 --partner-port 8812   # contract ports
python tests/site/server.py --port 8813 --partner-port 8814   # dev lane
```

Two `ThreadingHTTPServer` instances in one process. Binding failure is **loud**
(`SERVER FAILED to bind: …`, exit 1) — there is no silent port fallback.
Prints `LISTENING <port>/<partner>` once both are bound.

## Determinism

`Store` (state.py) is in-memory and lock-guarded. No wall clock, no RNG: a reset
with a given `seed` always produces the same `state_hash` (sha256 over canonical
JSON of `seed, records, uploads, downloads, counters, flags`).

- Default seed 1 → 6 rows `alpha…zeta` (amounts 10…60).
- `seed % 10` is added to every amount, so seed 2 → first amount 12.

## API (§5.1)

| Method + path | Behaviour |
|---|---|
| `POST /__reset` `{"seed":1}` | clear + reseed → `{"ok":true,"seed":1,"state_hash":"…"}` |
| `GET /__state` | `{seed,records,uploads,downloads,counters,flags,state_hash}` |
| `GET /__health` | `{"ok":true,"port":<int>}` |
| `GET /api/records?q=&sort=&limit=` | `{items,total}` (`sort=-amount` for desc) |
| `POST /api/records` `{title,amount,status}` | 201 `{id,record}`; 422 on invalid |
| `PATCH /api/records/<id>` | 200 `{id,record}`; 404 unknown; 422 invalid |
| `DELETE /api/records/<id>` | 200 `{deleted:true,id}`; 404 unknown |
| `POST /api/upload` (multipart field `file`) | 201 `{id,name,bytes,sha256}`; 422 without file |
| `GET /api/report.csv` | CSV of current records, `Content-Disposition: report-<seed>.csv`, increments `download` |
| `GET /api/slow?ms=` | sleeps (default 1500 ms), `SLOW OK` |
| `GET /api/flaky?fail_times=N` | first N calls 500, then 200 (`flaky_calls` counter) |
| `GET /api/gated` | 401 until unlocked; 200 `{"state":"LIVE"}` after |
| `POST /api/unlock {"token":"letmein"}` | 200 + `Set-Cookie: unlocked=1`; 403 otherwise |
| `GET /api/redirect?to=/forms` | 302 + `Location` |

`counters` keys: `download, flaky_calls, gated_denied, gated_ok, record_create,
record_delete, record_patch, redirect, reset, slow, upload`.

## Pages and stable ids (§5.3)

| Page | ids | Behaviour |
|---|---|---|
| `/forms` | `f-title`, `f-amount`, `f-status`, `f-save`, `records` | save → POST/PATCH; rows `[data-record-id]` with `.rec-title/.rec-amount/.rec-status`, `button.rec-edit`, `button.rec-delete` |
| `/forms?fixture=stale-list` | same | `#records` re-rendered with **new nodes** after 800 ms (stale-locator trap) |
| `/forms?fixture=overlay` | + `save-overlay`, `save-cover-wrap` | `#save-overlay` covers only the **centre** of `#f-save` (edge clicks land) |
| `/dynamic` | `load-panel`, `delayed-panel`, `delayed-btn`, `flaky-btn`, `redirect-btn` | slow panel after 1.2 s; flaky 500,500,200; redirect 302 |
| `/frames` | `f-same`, `f-cross`, `shadow-open`, `shadow-closed`, `frame-log` | same-origin iframe, cross-origin partner iframe (`__PARTNER_ORIGIN__` substituted), open shadow root, closed shadow root |
| `/inner` | `inner-btn`, `inner-input`, `inner-log` | same-origin frame content |
| `/ops` | `up-file`, `up-submit`, `dl-report`, `open-popup`, `ask-confirm`, `ops-log` | upload, download, popup, `confirm()` |
| `/visual` | `cv` (`data-cx`/`data-cy`), `vstate`, `visual-log` | drawn button centre at (120,40) |
| `/concurrency` | `conc-field`, `conc-save`, `conc-log` | shared field/save target for lease tests |

Partner origin (`--partner-port`): `/partner.html`, `/partner-inner`, `/style.css`;
everything else 404.

## Legacy routes (must keep working)

`/` (index, `#btn-part-cover`), `/frames/child.html`, `/frames/child.js`,
`/popup.html`, `/downloads/report.csv`, `/style.css`, `/app.js`, `/upload`.

## Verifier

```bash
python tests/verify_fixture.py --base http://127.0.0.1:8813 --partner http://127.0.0.1:8814
```

49 checks: determinism, state shape, reset clearing, records CRUD/query, upload
+ sha256, download + counters, flaky/gated/redirect, every page 200 with all
stable ids, cross-origin wiring, legacy routes, partner origin, and a final
same-seed determinism check. Prints `FIXTURE OK (n=48)` and exits 0, otherwise
`FIXTURE FAIL (k/n) failed: …` and exits 1.
