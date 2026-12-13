"""Central configuration (12-factor, everything comes from env / .env)."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- runtime -----------------------------------------------------------
    role: str = "all"  # all | web | worker
    host: str = "0.0.0.0"
    port: int = 8080
    log_level: str = "INFO"
    public_base_url: str = "http://localhost:8080"

    # --- telegram ----------------------------------------------------------
    bot_token: str = ""
    use_webhook: bool = False
    webhook_secret: str = "change-me-webhook"
    local_bot_api_url: str = ""  # e.g. http://telegram-bot-api:8081 (enables 2GB uploads)
    archive_channel_id: int = 0  # optional channel that also stores every uploaded file
    uploader_class: str = ""  # dotted path to a custom Uploader (MTProto hook)
    stars_price_30d: int = 250  # Telegram Stars for 30 days of Premium
    stars_price_90d: int = 600

    # --- storage -----------------------------------------------------------
    database_url: str = "sqlite+aiosqlite:///./data/app.db"
    redis_url: str = "redis://localhost:6379/0"
    tmp_dir: str = "/tmp/musicbot"
    library_dir: str = "./library"  # optional operator-licensed local catalogue

    # --- admin -------------------------------------------------------------
    admin_token: str = ""
    admin_ids: str = ""  # comma separated telegram ids (informational)
    broadcast_rps: float = 20.0

    # --- limits ------------------------------------------------------------
    free_daily_limit: int = 10
    premium_daily_limit: int = 500
    free_batch_cap: int = 5
    premium_batch_cap: int = 50
    free_max_quality: str = "high"  # low | high | lossless | hifi
    max_active_jobs_per_user: int = 2
    worker_concurrency: int = 3
    max_upload_mb: int = 49  # raise to 1999 with a Local Bot API server
    sponsor_text: str = ""  # optional post-batch line for free users

    # --- compliance / providers -------------------------------------------
    commercial_mode: bool = False  # only deliver licences that allow commercial use
    require_open_licence: bool = True  # only deliver CC / Public Domain (or operator-licensed)
    jamendo_client_id: str = ""
    audius_app_name: str = "zyrnsync"
    spotify_client_id: str = ""  # metadata only
    spotify_client_secret: str = ""
    apple_storefront: str = "us"  # metadata only (public iTunes lookup API)

    # --- reliability -------------------------------------------------------
    provider_timeout: float = 8.0  # seconds one provider may take for a search / lookup
    download_timeout: float = 300.0  # seconds for one file download (stall guard)
    max_parallel_downloads: int = 6  # bounded concurrency across all workers in this process
    max_parallel_encodes: int = 2  # ffmpeg is CPU bound
    fallback_providers: bool = True  # try other enabled licensed sources when one misses
    custom_emoji_ids: str = ""  # optional JSON {"ok": "<custom_emoji_id>", ...}; see bot/fmt.py

    # --- brand / legal -------------------------------------------------------
    brand_name: str = "ZyrnSync"
    bot_username: str = ""  # without @, shown in the Mini App/legal pages
    support_email: str = ""  # e.g. a Gmail address
    support_telegram: str = ""  # support handle without @
    operator_name: str = "The Operator"
    dmca_email: str = "dmca@example.com"
    privacy_email: str = "privacy@example.com"

    @property
    def admin_id_list(self) -> list[int]:
        return [int(x) for x in self.admin_ids.split(",") if x.strip().isdigit()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


def normalize_db_url(url: str) -> str:
    """Railway/Heroku style URLs (postgres://, postgresql://) -> async drivers."""
    url = url.strip()
    for old, new in (("postgres://", "postgresql+asyncpg://"), ("postgresql://", "postgresql+asyncpg://"),
                     ("sqlite://", "sqlite+aiosqlite://")):
        if url.startswith(old):
            return new + url[len(old):]
    return url


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.database_url = normalize_db_url(s.database_url)
    s.public_base_url = s.public_base_url.strip().rstrip("/")
    if not s.public_base_url.startswith(("http://", "https://")) and s.public_base_url:
        s.public_base_url = "https://" + s.public_base_url  # Railway domains are often given bare
    return s


settings = get_settings()
