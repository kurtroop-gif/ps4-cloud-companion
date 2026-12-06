import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DONATION_NETWORKS = ("TON", "TRON", "SOL", "EVM", "BTC")
CHUNK_SIZE = 64 * 1024
MAX_UPLOAD_SIZE = 30 * 1024**2
USER_QUOTA = 500 * 1024**2
FREE_GAME_LIMIT = 5
LINK_TTL = 600
# Matches the default host port in deploy/docker-compose.yml.
DEFAULT_PUBLIC_BASE_URL = "http://127.0.0.1:8080"


def project_path(variable: str, default: str) -> Path:
    return (PROJECT_ROOT / os.getenv(variable, default)).resolve()


def stars_price(variable: str) -> int:
    value = int(os.getenv(variable, "").strip() or "0")
    if value < 0:
        raise ValueError(f"{variable} must be a non-negative Stars amount")
    return value


@dataclass(frozen=True)
class Settings:
    bot_token: str
    db_path: Path
    storage_path: Path
    dashboard_base_url: str = DEFAULT_PUBLIC_BASE_URL
    admin_ids: frozenset[int] = frozenset()
    admin_contact: str = ""
    installer_pkg_url: str = ""
    title_regions_url: str = ""
    cheats_url: str = ""
    allow_http_restore: bool = False
    secret_key: str = field(default="", repr=False)

    beta_donate_mode: bool = True
    donation_wallets: tuple[tuple[str, str], ...] = ()
    admin_telegram_id: int = 7447435293

    pro_stars_30d: int = 0
    pro_stars_365d: int = 0
    pro_stars_lifetime: int = 0

    @classmethod
    def load(cls) -> "Settings":
        env_file = PROJECT_ROOT / ".env"
        # Donation destinations are read literally from the local file.
        file_settings = dotenv_values(env_file, interpolate=False)
        load_dotenv(env_file)
        return cls(
            beta_donate_mode=os.getenv("BETA_DONATE_MODE", "true").strip().lower() == "true",
            donation_wallets=tuple(
                (network, address) for network in DONATION_NETWORKS
                if (address := (file_settings.get(f"DONATE_{network}") or "").strip())
            ),
            admin_telegram_id=int(os.getenv("ADMIN_TELEGRAM_ID", "").strip() or "7447435293"),
            pro_stars_30d=stars_price("PRO_STARS_30D"),
            pro_stars_365d=stars_price("PRO_STARS_365D"),
            pro_stars_lifetime=stars_price("PRO_STARS_LIFETIME"),
            secret_key=os.getenv("SECRET_KEY", "").strip(),
            bot_token=os.getenv("BOT_TOKEN", "").strip(),
            db_path=project_path("DB_PATH", "data/companion.db"),
            storage_path=project_path("STORAGE_PATH", "storage"),
            dashboard_base_url=(os.getenv("PUBLIC_BASE_URL", "").strip()
                                or os.getenv("DASHBOARD_BASE_URL", "").strip()
                                or DEFAULT_PUBLIC_BASE_URL).rstrip("/"),
            admin_ids=frozenset(int(item.strip()) for item in os.getenv("ADMIN_TELEGRAM_IDS", os.getenv("TELEGRAM_ADMIN_IDS", "")).split(",")
                                if item.strip()),
            installer_pkg_url=os.getenv("INSTALLER_PKG_URL", "").strip(),
            admin_contact=" ".join(os.getenv("ADMIN_CONTACT", "").split())[:80],
            title_regions_url=os.getenv("TITLE_REGIONS_URL", "").strip(),
            cheats_url=os.getenv("CHEATS_URL", "").strip(),
            allow_http_restore=os.getenv("ALLOW_HTTP_RESTORE", "").strip().lower() == "true",
        )
