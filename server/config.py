import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHUNK_SIZE = 64 * 1024
MAX_UPLOAD_SIZE = 30 * 1024**2
USER_QUOTA = 500 * 1024**2
FREE_GAME_LIMIT = 5
LINK_TTL = 600
# Matches the default host port in deploy/docker-compose.yml.
DEFAULT_PUBLIC_BASE_URL = "http://127.0.0.1:8080"


def project_path(variable: str, default: str) -> Path:
    return (PROJECT_ROOT / os.getenv(variable, default)).resolve()


@dataclass(frozen=True)
class Settings:
    bot_token: str
    db_path: Path
    storage_path: Path
    dashboard_base_url: str = DEFAULT_PUBLIC_BASE_URL
    admin_ids: frozenset[int] = frozenset()
    admin_contact: str = ""
    title_regions_url: str = ""
    cheats_url: str = ""
    allow_http_restore: bool = False
    secret_key: str = field(default="", repr=False)

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv(PROJECT_ROOT / ".env")
        return cls(
            secret_key=os.getenv("SECRET_KEY", "").strip(),
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            db_path=project_path("DB_PATH", "data/companion.db"),
            storage_path=project_path("STORAGE_PATH", "storage"),
            dashboard_base_url=(os.getenv("PUBLIC_BASE_URL", "").strip()
                                or os.getenv("DASHBOARD_BASE_URL", "").strip()
                                or DEFAULT_PUBLIC_BASE_URL).rstrip("/"),
            admin_ids=frozenset(int(item.strip()) for item in os.getenv("ADMIN_TELEGRAM_IDS", os.getenv("TELEGRAM_ADMIN_IDS", "")).split(",")
                                if item.strip()),
            admin_contact=" ".join(os.getenv("ADMIN_CONTACT", "").split())[:80],
            title_regions_url=os.getenv("TITLE_REGIONS_URL", "").strip(),
            cheats_url=os.getenv("CHEATS_URL", "").strip(),
            allow_http_restore=os.getenv("ALLOW_HTTP_RESTORE", "").strip().lower() == "true",
        )
