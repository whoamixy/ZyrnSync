# Deploying on Railway

Services in the project: **ZyrnSync** (this repo, Dockerfile build), **Redis**, **Postgres**.
`railway.json` sets the start command, healthcheck (`/api/health`, 120 s) and restart policy.

## Variables (ZyrnSync service → Variables)
| Variable | Required | Value |
|---|---|---|
| `BOT_TOKEN` | yes | from @BotFather (format `123456:ABC…`) |
| `REDIS_URL` | yes | `${{Redis.REDIS_URL}}` |
| `DATABASE_URL` | yes (persistent) | `${{Postgres.DATABASE_URL}}` — auto-converted to the asyncpg driver. Without it SQLite on ephemeral disk is used and data is lost on redeploy |
| `PUBLIC_BASE_URL` | yes | `https://zyrnsync-production.up.railway.app` (HTTPS; used for Mini App buttons and the webhook) |
| `ADMIN_TOKEN` | yes | long random string for `/admin` |
| `USE_WEBHOOK` | no | `true` (recommended on Railway; required for >1 replica) or `false` (polling, single replica only) |
| `WEBHOOK_SECRET` | if webhook | long random string (the default is rejected) |
| `ROLE` | no | `all` (default) / `web` / `worker` |
| `WORKER_CONCURRENCY`, `LOG_LEVEL`, limits, brand/legal | no | see `.env.example` |

`PORT` is injected by Railway — do not set it. `DOMAIN` is only for docker-compose/Caddy.

## Startup behaviour
Config is validated first (malformed token, non-HTTPS webhook URL, default webhook secret → clear `CONFIG ERROR` and exit).
Database and Redis are retried with backoff, then fail loudly. Polling errors (bad token, 409 conflict) are logged and
the web API stays up. SIGTERM/SIGINT drain uvicorn (20 s) and cancel workers.

## Post-deploy checks
1. `curl https://zyrnsync-production.up.railway.app/api/health` → `{"ok":true,"db":"ok","redis":"ok"}`
2. Open `/app/` and `/admin`.
3. Send `/start` to the bot.
4. Webhook: `https://api.telegram.org/bot<TOKEN>/getWebhookInfo` shows your URL and no `last_error_message`.
   Polling: only one replica may run; logs must not show 409.
5. Redeploy: logs show `Shutting down` / `Application shutdown complete`.
