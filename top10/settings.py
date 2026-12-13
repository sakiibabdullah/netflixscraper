"""Application settings. Every credential comes from environment variables (or .env)."""

from __future__ import annotations

import re
from datetime import date, datetime, time
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    # Netflix
    netflix_email: str = ""
    netflix_password: SecretStr = SecretStr("")
    netflix_profile: str = ""

    # Mail
    mail_imap_host: str = ""
    mail_imap_port: int = 993
    mail_smtp_host: str = ""
    mail_smtp_port: int = 587
    mail_user: str = ""
    mail_app_password: SecretStr = SecretStr("")
    alert_to: str = ""
    daily_summary: bool = False

    # Schedule
    collect_time: str = "10:00"
    timezone: str = "America/New_York"

    # Storage
    data_dir: Path = Path("./data")
    database_url: str = "postgresql+psycopg://top10:top10@localhost:5432/top10"

    # Optional
    site_url: str = ""
    # Public website: hide run error details / debug paths and database errors from visitors
    public_site: bool = False
    # Shared secret EdgeFront sends as X-Internal-Token on /api/v1/*; empty = API refuses everyone
    edgefront_internal_token: SecretStr = SecretStr("")
    headless: bool = True
    action_delay_min: float = Field(default=2.0, ge=0)
    action_delay_max: float = Field(default=5.0, ge=0)
    log_level: str = "INFO"

    @field_validator("collect_time")
    @classmethod
    def _check_time(cls, v: str) -> str:
        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", v.strip()):
            raise ValueError("COLLECT_TIME must be HH:MM")
        return v.strip()

    @field_validator("database_url")
    @classmethod
    def _psycopg_driver(cls, v: str) -> str:
        # Hosts like Railway/Heroku hand out "postgres://" or "postgresql://" URLs; SQLAlchemy
        # would pick psycopg2 for those, but this app ships psycopg (v3).
        v = v.strip()
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix) :]
        return v

    @field_validator("timezone")
    @classmethod
    def _check_tz(cls, v: str) -> str:
        ZoneInfo(v)  # raises if unknown
        return v

    # --- helpers -------------------------------------------------------
    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def run_time(self) -> time:
        h, m = self.collect_time.split(":")
        return time(int(h), int(m))

    def today(self) -> date:
        return datetime.now(self.tz).date()

    @property
    def session_path(self) -> Path:
        return self.data_dir / "session.json"

    @property
    def login_state_path(self) -> Path:
        return self.data_dir / "login_state.json"

    @property
    def debug_dir(self) -> Path:
        return self.data_dir / "debug"

    def secret_values(self) -> list[str]:
        """Values that must never appear in logs."""
        vals = [
            self.netflix_password.get_secret_value(),
            self.mail_app_password.get_secret_value(),
            self.edgefront_internal_token.get_secret_value(),
        ]
        return [v for v in vals if v]


@lru_cache
def get_settings() -> Settings:
    return Settings()
