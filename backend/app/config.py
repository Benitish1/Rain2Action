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


@lru_cache
def get_settings() -> Settings:
    return Settings()
