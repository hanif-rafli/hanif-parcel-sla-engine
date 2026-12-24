"""Environment-driven settings for PostgreSQL and dataset paths."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    """Runtime connection and filesystem configuration."""

    pg_host: str
    pg_port: int
    pg_db: str
    pg_user: str
    pg_password: str
    olist_data_dir: Path

    @property
    def dsn(self) -> str:
        return (
            f"host={self.pg_host} "
            f"port={self.pg_port} "
            f"dbname={self.pg_db} "
            f"user={self.pg_user} "
            f"password={self.pg_password}"
        )


def load_settings(env_file: Path | None = None) -> Settings:
    """Load configuration from `.env` (if present) and environment variables."""
    target_env = env_file if env_file is not None else REPO_ROOT / ".env"
    if target_env.exists():
        load_dotenv(dotenv_path=target_env, override=False)

    raw_data_dir = Path(os.getenv("OLIST_DATA_DIR", "data/raw/archive"))
    olist_data_dir = raw_data_dir if raw_data_dir.is_absolute() else REPO_ROOT / raw_data_dir

    return Settings(
        pg_host=os.getenv("POSTGRES_HOST", "localhost"),
        pg_port=int(os.getenv("POSTGRES_PORT", "5432")),
        pg_db=os.getenv("POSTGRES_DB", "parcel_sla_dw"),
        pg_user=os.getenv("POSTGRES_USER", "parcel_sla"),
        pg_password=os.getenv("POSTGRES_PASSWORD", "parcel_sla_dev"),
        olist_data_dir=olist_data_dir,
    )
