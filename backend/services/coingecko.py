"""CoinGecko on-chain (GeckoTerminal) API client.

Pro/Analyst:  https://pro-api.coingecko.com/api/v3/onchain/...
Demo:         https://api.coingecko.com/api/v3/onchain/...
Public:       https://api.geckoterminal.com/api/v2/...   (keyless, low rate limit)
All three return identical JSON:API payloads, so the same parsers work for each.
"""
from __future__ import annotations

from typing import Any, Iterable

from backend.config import Settings, get_settings
from backend.services.http import ApiClient, CallLogger

MULTI_POOL_MAX = 30  # documented max addresses per /pools/multi call


class CoinGeckoOnchain:
    def __init__(self, settings: Settings | None = None, call_logger: CallLogger | None = None,
                 usage_label: str | None = None, rpm: int | None = None):
        """`source` labels the data; `usage_label` labels API-usage accounting (e.g. keep backfill calls out of
        the live collector's daily budget)."""
        self.s = settings or get_settings()
        self.source = self.s.source_label
        self.api = ApiClient(usage_label or self.source, self.s.cg_base_url, self.s.cg_headers,
                             rpm or self.s.cg_rpm, call_logger)

    def _get(self, path: str, label: str, params: dict[str, Any] | None = None) -> Any:
        return self.api.request("GET", path, endpoint_label=label, params=params)

    # --- Analyst: megafilter (pool search by creation age etc.) ------------
    def megafilter(self, network: str, page: int = 1, **filters: Any) -> dict:
        params = {"networks": network, "page": page, "include": "base_token,quote_token,dex", **filters}
        return self._get("pools/megafilter", "megafilter", params)

    # --- discovery -------------------------------------------------------
    def new_pools(self, network: str, page: int = 1, include: str = "base_token,quote_token,dex") -> dict:
        return self._get(f"networks/{network}/new_pools", "new_pools", {"page": page, "include": include})

    def trending_pools(self, network: str, page: int = 1, duration: str = "24h") -> dict:
        return self._get(f"networks/{network}/trending_pools", "trending_pools",
                         {"page": page, "duration": duration, "include": "base_token,quote_token,dex"})

    # --- pools -----------------------------------------------------------
    def pool(self, network: str, address: str) -> dict:
        return self._get(f"networks/{network}/pools/{address}", "pool",
                         {"include": "base_token,quote_token,dex"})

    def pools_multi(self, network: str, addresses: Iterable[str]) -> dict:
        addrs = list(addresses)
        if not addrs or len(addrs) > MULTI_POOL_MAX:
            raise ValueError(f"pools_multi takes 1..{MULTI_POOL_MAX} addresses, got {len(addrs)}")
        return self._get(f"networks/{network}/pools/multi/{','.join(addrs)}", "pools_multi")

    def ohlcv(self, network: str, pool: str, timeframe: str = "minute", aggregate: int = 15,
              limit: int = 1000, before_timestamp: int | None = None, token: str = "base") -> dict:
        """`token` may be 'base', 'quote' or a token address (price is quoted for that token)."""
        params: dict[str, Any] = {"aggregate": aggregate, "limit": limit, "currency": "usd", "token": token}
        if before_timestamp:
            params["before_timestamp"] = before_timestamp
        return self._get(f"networks/{network}/pools/{pool}/ohlcv/{timeframe}", "ohlcv", params)

    def trades(self, network: str, pool: str, min_volume_usd: float | None = None) -> dict:
        params = {"trade_volume_in_usd_greater_than": min_volume_usd} if min_volume_usd else None
        return self._get(f"networks/{network}/pools/{pool}/trades", "trades", params)

    # --- tokens ----------------------------------------------------------
    def token(self, network: str, address: str) -> dict:
        return self._get(f"networks/{network}/tokens/{address}", "token", {"include": "top_pools"})

    def tokens_multi(self, network: str, addresses: Iterable[str]) -> dict:
        addrs = list(addresses)
        if not addrs or len(addrs) > MULTI_POOL_MAX:
            raise ValueError(f"tokens_multi takes 1..{MULTI_POOL_MAX} addresses, got {len(addrs)}")
        return self._get(f"networks/{network}/tokens/multi/{','.join(addrs)}", "tokens_multi")

    def token_info(self, network: str, address: str) -> dict:
        return self._get(f"networks/{network}/tokens/{address}/info", "token_info")

    def token_pools(self, network: str, address: str, page: int = 1) -> dict:
        return self._get(f"networks/{network}/tokens/{address}/pools", "token_pools",
                         {"page": page, "include": "base_token,quote_token,dex"})

    def close(self) -> None:
        self.api.close()
