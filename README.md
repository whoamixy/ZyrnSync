# Telegram Music Bot + Mini App + Admin (aiogram v3 · FastAPI · SQLAlchemy · Redis)

A compliant, modular music bot. It delivers **public-domain, Creative-Commons and operator-licensed audio only**
(Jamendo, Audius, Internet Archive, optional self-hosted library). Spotify / Apple Music links are used purely as
*metadata* to identify a track and route it to a licensed copy. **No DRM bypass, no decryption, no unauthorised scraping.**

## Layout

```
telegram-bot/
├─ app/
│  ├─ main.py · runtime.py · config.py · db.py · models.py · security.py
│  ├─ bot/         handlers (/start /quality /cancel /premium /privacy /dmca, search+links), keyboards, progress
│  ├─ providers/   base interface · jamendo · audius · internet_archive · library · spotify* · apple* · router
│  ├─ services/    quality (presets, ranking, fallback) · licence classifier · users/quota · queue · cache · jobs
│  ├─ media/       ffmpeg (probe, remux/transcode, tags, cover, spectrogram, zip) · uploader (Local API/MTProto hook) · pipeline
│  ├─ worker/      Redis worker pool + crash recovery · rate-limited broadcast
│  └─ web/         FastAPI (/api/me, /api/settings, /api/admin/*, webhook) + static /app (Mini App), /admin
├─ tests/ · Dockerfile · docker-compose.yml · Caddyfile · .env.example · requirements.txt
```
\* metadata-only providers.

## Quick start

```bash
cd telegram-bot
cp .env.example .env        # set BOT_TOKEN, PUBLIC_BASE_URL, DOMAIN, ADMIN_TOKEN, JAMENDO_CLIENT_ID …
docker compose up -d --build
```
Caddy obtains an HTTPS certificate for `DOMAIN` automatically (ports 80/443 must reach the host).
Then in @BotFather: `/setdomain` → your domain, and set the menu button / Web App URL to `https://DOMAIN/app/`.

* Mini App: `https://DOMAIN/app/` (preview the UI outside Telegram with `/app/index.html?demo=1`)
* Legal: `/app/legal.html` · Admin: `/admin` (enter `ADMIN_TOKEN`)
* Health: `/api/health`
* Tables are created on startup (`init_db`). For evolving schemas, point Alembic at `app.models.Base`.

See [docs/RAILWAY.md](docs/RAILWAY.md) for Railway (Postgres + Redis + webhook).

Local dev without Docker: `pip install -r requirements.txt`, have `ffmpeg` + Redis installed, `python -m app.main`.
Tests: `pip install pytest && pytest -q`.

### Scaling & roles
`ROLE=all` (default) runs API + bot + `WORKER_CONCURRENCY` workers. For more throughput:
`docker compose --profile scale up -d --scale worker=3` and switch to Postgres (`--profile postgres`,
`DATABASE_URL=postgresql+asyncpg://bot:bot@postgres:5432/bot`). Use `USE_WEBHOOK=true` when running several web replicas.

### Large files
`--profile local-api` starts a Local Bot API server (needs `TELEGRAM_API_ID/HASH`). Set
`LOCAL_BOT_API_URL=http://telegram-bot-api:8081` and `MAX_UPLOAD_MB=1999`. For MTProto, subclass
`app.media.uploader.Uploader` and point `UPLOADER_CLASS` at it.

## How the key requirements are met

| Requirement | Implementation |
|---|---|
| initData HMAC | `security.verify_init_data` (HMAC-SHA256, `compare_digest`, `auth_date` expiry) on every `/api/me` & `/api/settings` call |
| Settings sync | Bot `/quality` and Mini App both write the same `users` row (`apply_settings`, premium gating enforced server-side) |
| 64-byte callback_data | Short ids + Redis blobs (`services/queue.put_blob`), asserted in `tests/test_core.py` |
| Pinned progress + Cancel | `bot/progress.py` (one message, throttled edits, pin/unpin); worker polls the cancel flag every second and aborts the running item (kills ffmpeg) |
| Limits / priority / sponsor | `services/users` (fresh row + `FOR UPDATE`), Redis ZSET priority queue (premium first), sponsor line re-reads the user after the batch |
| Restart safety | Job state + per-item results in DB; `recovery_loop` re-enqueues orphaned jobs (no queue entry & no heartbeat) |
| Cache-first | `cached_files (provider, track_id, quality_fmt) → file_id`; stale ids are dropped and rebuilt; optional archive channel |
| Honest quality | Options ranked per preset, real codec/bit-depth/bitrate re-measured with ffprobe, extension/MIME from the real codec, fallback note in caption |
| Licences | `services/licence` classifier; `REQUIRE_OPEN_LICENCE`, `COMMERCIAL_MODE`; ND licences are never transcoded; operator-licensed providers bypass the filter by design |
| Admin | `X-Admin-Token`/Bearer compared with `hmac.compare_digest`; stats, users, ban/unban, grant/revoke premium, rate-limited resumable broadcast |

## Notes / limitations
* Telegram's audio player only supports MP3/M4A, so FLAC/Opus/Ogg are sent as documents (with their true extension).
* Apple Music playlists are not exposed by Apple's public API; Spotify album/playlist/artist metadata requires
  `SPOTIFY_CLIENT_ID/SECRET`. Unmatched items are listed honestly instead of being faked.
* The language setting is stored and synced; bot/Mini App strings are English (add a catalogue to localise).
* You are responsible for the content of any self-hosted library and for acting on DMCA notices sent to `DMCA_EMAIL`.

---

## ZyrnSync reliability, formatting and tests (this release)

**Pipeline.** All provider HTTP goes through `providers/http.py`: one keep-alive pool, per-host concurrency
cap, jittered exponential backoff (`services/resilience.py`), `Retry-After` honoured (long waits fail fast
instead of stalling a user), a per-host circuit breaker and single-flight de-duplication of identical GETs.
`providers/router.py` gives every source its own timeout and breaker, so one slow or dead source can no
longer stall a search; if *every* source is down the user gets an honest "sources unreachable" message
instead of "no results". When a track cannot be fetched from its source, `MultiSourceRouter.find_alternatives`
looks for the closest licensed copy on the other enabled sources (ISRC first, then title/artist/duration);
only tracks that pass the licence policy are ever used, and the caption says where the file came from.
Identical in-flight downloads (same track + quality) are serialised so the second request is answered
from the `file_id` cache; downloads and ffmpeg runs are bounded; Telegram flood waits are honoured;
failed items are never counted as delivered (this includes ZIP bundles that could not be sent) and the
summary offers **Retry failed (n)**.

**What cannot be promised.** "Every song ever" is impossible by design and by law: availability depends on
what open/licensed catalogues contain, and this bot never bypasses DRM or pulls audio from Spotify/Apple.
A miss is reported plainly ("no downloadable file", "source timed out; tap Retry"), never as a success.

**Captions & results.** `/api/settings` accepts `caption_style` (`none|default|detailed|simple|custom`),
`caption_custom` (≤400 chars; keys `{title} {artist} {album} {duration} {format} {source} {licence}`) and
`results_view` (`buttons|list`). The legacy `captions` boolean still works and stays in sync. Existing
databases get the three new columns automatically on start (`db.migrate_sync`, additive and idempotent).

**Emoji.** Captions contain no emoji. Status messages use six fixed icons (`bot/fmt.py`). Unicode emoji do not
animate in chats; animated icons require Telegram *custom emoji* (`CUSTOM_EMOJI_IDS`), which Telegram only
renders for bots that are allowed to use them, so it is off by default. Mini App/Admin motion is
GPU-only (`transform`/`opacity`, `cubic-bezier(.22,1,.36,1)`) and respects `prefers-reduced-motion`.

**Tests.**

```bash
python tests/static_check.py          # syntax, unresolved names, unused imports (no deps needed)
python tests/run_stdlib.py            # resilience, formatting, router fallback, http retry, migration SQL,
                                      # callback_data<=64B, UI<->API contract (no deps needed)
python tests/browser_check.py         # headless mobile Chromium vs a contract-faithful mock API
pytest                                # full suite incl. tests/test_core.py and tests/test_integration.py
                                      # (needs `pip install -r requirements.txt pytest`)
```
