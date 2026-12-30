from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", env_prefix="R2A_", extra="ignore")

    database_url: str = "postgresql+psycopg://rain2action:rain2action@localhost:5433/rain2action"
    jwt_secret: str = "change-me-in-production-please-use-a-long-random-string"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60 * 8
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    data_dir: Path = BACKEND_DIR / "data"
    model_store: Path = BACKEND_DIR / "model_store"
    rules_dir: Path = BACKEND_DIR / "app" / "rules"

    # Demo mode: the platform is running on simulated rainfall / impact data.
    demo_mode: bool = True
    # "Today" for the demo. Assessments are issued for this date unless one is given.
    reference_date: str = "2026-12-08"

    # Assessments older than this many hours are shown as stale (NFR-007).
    stale_after_hours: int = 36

    # Real climate data (Phase 1). The scheduler runs inside the API process; use scripts/sync_climate.py for cron.
    scheduler_enabled: bool = False
    climate_sync_hours: int = 12
    meteo_rwanda_url: str | None = None
    meteo_rwanda_token: str | None = None

    # Community reports (Phase 4)
    public_reporting: bool = True

    # External notifications (Phase 5). "dry_run" records what would be sent without contacting anyone.
    app_url: str = "http://localhost:5173"
    email_provider: str = "dry_run"  # dry_run, smtp
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    sms_provider: str = "dry_run"  # dry_run, africastalking, twilio
    sms_username: str | None = None  # Africa's Talking username, or Twilio account SID
    sms_api_key: str | None = None  # Africa's Talking API key, or Twilio auth token
    sms_sender: str | None = None
    webhook_token: str | None = None  # shared secret in delivery-report callback URLs

    # Security (Phase 7)
    login_max_failures: int = 8
    login_window_minutes: int = 15

    def check_production(self) -> None:
        """Refuse to serve real data with development secrets."""
        weak = self.jwt_secret.startswith("change-me") or len(self.jwt_secret) < 32
        if not self.demo_mode and weak:
            raise RuntimeError("Set R2A_JWT_SECRET to a random value of at least 32 characters when demo mode is off.")


@lru_cache
def get_settings() -> Settings:
    return Settings()
