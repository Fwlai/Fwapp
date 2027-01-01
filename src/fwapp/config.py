from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_DEFAULT_MODEL = "openai/gpt-oss-120b"


@dataclass(frozen=True)
class Settings:
    soroush_bot_token: str
    ai_api_key: str
    ai_base_url: str
    ai_model: str
    ai_timeout_seconds: float
    database_path: Path
    database_url: str
    max_history_messages: int


def load_settings() -> Settings:
    load_dotenv()
    token = os.getenv("SOROUSH_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("SOROUSH_BOT_TOKEN is not set")

    return Settings(
        soroush_bot_token=token,
        ai_api_key=(os.getenv("OPENROUTER_API_KEY") or os.getenv("AI_API_KEY", "")).strip(),
        ai_base_url=os.getenv("AI_BASE_URL", OPENROUTER_BASE_URL).rstrip("/"),
        ai_model=os.getenv("AI_MODEL", OPENROUTER_DEFAULT_MODEL).strip(),
        ai_timeout_seconds=float(os.getenv("AI_TIMEOUT_SECONDS", "60")),
        database_path=Path(os.getenv("DATABASE_PATH", "data/fwapp.sqlite3")),
        database_url=os.getenv("DATABASE_URL", "").strip(),
        max_history_messages=max(2, int(os.getenv("MAX_HISTORY_MESSAGES", "16"))),
    )
