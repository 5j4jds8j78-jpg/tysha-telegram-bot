"""Settings from environment variables and an optional .env file (stdlib only)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


def load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines, # comments, optional quotes.

    Variables already set in the environment win, so production can override the file.
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


@dataclass(frozen=True)
class Settings:
    bot_token: str = ""
    anthropic_api_key: str = ""
    admin_chat_id: int | None = None
    claude_model: str = "claude-haiku-5-5"
    shop_url: str = "https://tysha.example"
    rate_limit_burst: int = 6
    rate_limit_per_minute: int = 12
    log_salt: str = "tysha-demo"
    wc_url: str = ""
    wc_key: str = ""
    wc_secret: str = ""

    @property
    def ai_enabled(self) -> bool:
        return bool(self.anthropic_api_key)

    @classmethod
    def from_env(cls, env_file: Path | None = ROOT / ".env") -> "Settings":
        if env_file is not None:
            load_dotenv(env_file)
        admin = os.environ.get("ADMIN_CHAT_ID", "").strip()
        return cls(
            bot_token=os.environ.get("BOT_TOKEN", "").strip(),
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", "").strip(),
            admin_chat_id=int(admin) if admin else None,
            claude_model=os.environ.get("CLAUDE_MODEL", "").strip() or cls.claude_model,
            shop_url=(os.environ.get("SHOP_URL", "").strip() or cls.shop_url).rstrip("/"),
            rate_limit_burst=_int("RATE_LIMIT_BURST", cls.rate_limit_burst),
            rate_limit_per_minute=_int("RATE_LIMIT_PER_MINUTE", cls.rate_limit_per_minute),
            log_salt=os.environ.get("LOG_SALT", "").strip() or cls.log_salt,
            wc_url=os.environ.get("WC_URL", "").strip().rstrip("/"),
            wc_key=os.environ.get("WC_KEY", "").strip(),
            wc_secret=os.environ.get("WC_SECRET", "").strip(),
        )
