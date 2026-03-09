from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./wishlist.db"

    # Email
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    NOTIFY_EMAIL: str = ""

    # Optional Discord / Slack webhook
    WEBHOOK_URL: Optional[str] = None

    # Scraping
    CHECK_INTERVAL_HOURS: int = 6
    REQUEST_DELAY_SECONDS: float = 1.5

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
