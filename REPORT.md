# ZyrnSync: audit / upgrade sign-off report

Scope: the uploaded `telegram-bot-and-mini-app (2).zip` (FastAPI + aiogram bot, 6 providers, Mini App, Admin panel,
plus a Next.js showcase scaffold). Real contracts were read from the code first; nothing was stubbed over existing code.

## (a) Files changed (vs. the uploaded zip)
Modified: `telegram-bot/app/{config,db,models,runtime}.py`, `app/bot/{handlers,keyboards,progress}.py`,
`app/media/{pipeline,uploader}.py`, `app/providers/{base,http,router}.py`, `app/services/{jobs,users}.py`,
`app/web/api.py`, `app/worker/{worker,broadcast}.py`, `app/web/static/app/{index.html,app.css,app.js,legal.html}`,
`app/web/static/admin/index.html`, `.env.example`, `README.md`, `public/miniapp-demo/*`, `src/app/{layout,page}.tsx`.
New: `app/bot/fmt.py`, `app/services/resilience.py`, `tests/{static_check,run_stdlib,browser_check,mock_server,_shims,conftest}.py`,
`tests/test_{resilience,fmt,router,http,migration,contract,callback_data,integration}.py`.
No routes, auth headers, or response keys were removed; additions are additive (`/api/me` gained `limits`, `prices`,
`caption_style`, `caption_custom`, `results_view`; `/api/public-config` gained `brand`, `bot_username`, `support_email`,
`support_telegram`).

## (b) Root causes fixed
1. **Search stalls / "Something went wrong"**: one 25 s `wait_for` wrapped `gather()` of all providers, so one slow source
   killed the whole search (and the `TimeoutError` was unhandled). Now each source has its own timeout + circuit breaker; if all
   are down the user gets an honest "sources unreachable" message instead of "no results".
2. **Retry storms / long waits**: linear backoff, no jitter, no `Retry-After`, no breaker. Replaced with full-jitter
   exponential backoff, per-host breaker, long `Retry-After` fails fast (found by a test: it used to block ~16 s).
3. **No failover**: a dead/blocked source failed the track. Now closest licensed copy on other enabled sources (ISRC, then
   title/artist/duration); licence policy and user source prefs still apply; caption says where the file came from.
4. **Duplicate work**: identical in-flight requests are serialised so the 2nd is served from the `file_id` cache.
   Downloads/ffmpeg are bounded; per-file stall timeout; one jittered retry; Telegram 429 flood waits are honoured.
5. **Dishonest results**: a ZIP that was too large / failed to upload still left items marked "delivered"; a job with zero
   deliveries was marked "done". Fixed; summary now says "Nothing delivered" and offers **Retry failed (n)**.
6. **Latent bugs**: fire-and-forget `create_task` results could be garbage-collected mid-run (webhook updates, broadcasts);
   circuit-breaker sentinel `0.0` bug (caught by a test); callbacks answered after slow work (now answered first).
7. **UI/API contract drift**: Admin `UserAction` payload is now exactly `{action, days}` (my earlier admin sent
   `{premium, banned}` which would 422); Mini App now speaks the real `/api/me`/`/api/settings` shapes (quality locks come
   from `presets[].locked`; languages = backend's 8; provider order/enable via `provider_prefs`).
8. **Features requested but missing in backend**: caption presets + custom template and Buttons/List results, added with
   additive DB migration (`db.migrate_sync`) that preserves users who had captions off.
9. **Brand**: ZyrnSync everywhere (bot texts, Mini App, legal, admin, API title, UA); `[YOUR_NAME]`/Zynex removed.

## (c) Commands run and results (sandbox has no network: backend deps could not be installed)
```
python tests/static_check.py     -> checked 34 files, 0 findings (also resolves every internal import; negative test confirmed it catches breakage)
python -m compileall -q app tests -> ok
node --check app.js / admin / legal inline scripts -> ok
python tests/run_stdlib.py       -> 42 passed, 0 failed  (resilience, fmt, router fallback, http retry/breaker, migration SQL, callback_data<=64B (19 sites, worst 22B), UI<->API contract)
python tests/browser_check.py    -> 48 passed, 0 failed  (headless mobile Chromium, real fetch path against a contract-faithful mock API,
                                    Telegram WebApp stubbed; /app/?demo=1 and /admin?demo=1 render with zero console/page errors)
```
Browser checks cover: Authorization header path, locked presets, MainButton text/progress, triple-tap save = 1 POST, diff-only
payloads, caption validation + escaped preview, source ordering/prefs, invoice flow (`{days:30}` -> `openInvoice` -> paid),
XSS in user name, `visualViewport` keyboard resize, 320 px overflow, reduced motion, legal page config precedence
(localStorage > `/api/public-config`), admin sign-in/401, paging/search, grant/ban/revoke payloads, broadcast payload and tag
validation, branding persistence + JSON export/import round-trip.

## (d) Not verified / blockers
* **Backend runtime was NOT executed.** aiogram, FastAPI, SQLAlchemy, Redis, httpx are not installable offline here.
  `pipeline.py` (`_produce/_attempt`), `worker.py`, `handlers.py`, `uploader.py`, `api.py` and `db.migrate_sync` via
  SQLAlchemy were checked statically (syntax, names, imports, signatures) but never run. Unit tests used tiny shims for
  `pydantic_settings`/`httpx` (only when the real packages are absent). `tests/test_integration.py` and `tests/test_core.py`
  need `pip install -r requirements.txt pytest`; run them first in your environment.
* No live Telegram, no real provider network, no Redis/Postgres, no load test, no ffmpeg end-to-end on real audio.
* Custom emoji (`CUSTOM_EMOJI_IDS`) is implemented but unverified on a real bot; off by default.
* Dedupe lock is per process; across replicas it is best-effort (the `file_id` cache covers most repeats).
* `lang` is stored but bot/app text is English only. `/api/admin/branding` does not exist and was not added; branding
  stays in `localStorage` (`tma.config.v1`) with JSON export/import as specified.
* The earlier "Files & codecs", filename template, per-service quality and "Search on" screens were dropped: the backend
  has no such settings, so they would have been fake. The **Sources** view replaces them.
* "Every song ever" is impossible: results depend on open/licensed catalogues. Misses are reported, never faked.

## (e) Verdict
**Not yet "public-traffic ready"; solid beta candidate.** The reliability design and UI/API contracts are implemented and
verified as far as this sandbox allows, but the Python runtime paths have not been executed. Before public launch:
1) run `pytest` + the stdlib/browser suites in an environment with dependencies; 2) smoke-test on a staging bot with Redis +
Postgres (search, single, album, ZIP, links, retry, cancel, premium invoice, broadcast); 3) run a small load test of
concurrent jobs against real providers; 4) review the legal copy with counsel.
