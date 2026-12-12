"""Central configuration. All secrets come from environment variables / .env (never hard-coded)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent

BASE_URLS = {
    # Same JSON:API payloads; CoinGecko prefixes on-chain routes with /onchain.
    "pro": "https://pro-api.coingecko.com/api/v3/onchain",
    "demo": "https://api.coingecko.com/api/v3/onchain",
    "public": "https://api.geckoterminal.com/api/v2",
}
KEY_HEADERS = {"pro": "x-cg-pro-api-key", "demo": "x-cg-demo-api-key"}
DEFAULT_RPM = {"pro": 400, "demo": 25, "public": 8}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    coingecko_api_tier: str = "public"
    coingecko_api_key: str = ""
    coingecko_rate_limit_rpm: int | None = None
    coingecko_daily_call_budget: int = 20000

    solana_rpc_url: str = "https://api.mainnet-beta.solana.com"
    solana_rpc_rate_limit_rpm: int = 60

    database_url: str = f"sqlite:///{(ROOT / 'data' / 'solscope.db').as_posix()}"

    network: str = "solana"
    discovery_interval_seconds: int = 120
    discovery_pages: int = 3
    monitor_new_pools_per_hour: int = 60
    monitor_max_age_hours: int = 168

    @property
    def is_snapshot(self) -> bool:
        """True when serving a frozen export (scripts/export_demo_db.py) instead of the collector's own database."""
        return "demo" in self.database_url.rsplit("/", 1)[-1].lower()

    @property
    def cg_base_url(self) -> str:
        return BASE_URLS[self.coingecko_api_tier]

    @property
    def cg_rpm(self) -> int:
        return self.coingecko_rate_limit_rpm or DEFAULT_RPM[self.coingecko_api_tier]

    @property
    def cg_headers(self) -> dict[str, str]:
        h = {"Accept": "application/json", "User-Agent": "solscope-research/0.1"}
        if self.coingecko_api_tier in KEY_HEADERS:
            if not self.coingecko_api_key:
                raise RuntimeError(f"COINGECKO_API_TIER={self.coingecko_api_tier} requires COINGECKO_API_KEY")
            h[KEY_HEADERS[self.coingecko_api_tier]] = self.coingecko_api_key
        return h

    @property
    def source_label(self) -> str:
        return {"pro": "coingecko_pro", "demo": "coingecko_demo", "public": "geckoterminal_public"}[self.coingecko_api_tier]


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.database_url.startswith("sqlite:///") and not s.database_url.startswith("sqlite:////"):
        rel = s.database_url.removeprefix("sqlite:///")
        p = Path(rel)
        if not p.is_absolute():
            p = ROOT / p
        p.parent.mkdir(parents=True, exist_ok=True)
        s.database_url = f"sqlite:///{p.as_posix()}"
    return s
