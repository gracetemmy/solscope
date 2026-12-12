"""Minimal Solana JSON-RPC client for on-chain verification.

What this verifies (and what it does not):
- getMultipleAccounts / getAccountInfo (jsonParsed) on a mint: that the address is an SPL mint,
  its owning token program, decimals, supply, and whether mint/freeze authorities are set.
- getSignaturesForAddress: recent transaction signatures touching an address (activity evidence).
- getTransaction: a specific transaction's status, fee, and pre/post token balances.
It does NOT decode swap economics or reconstruct trade history; those claims are out of scope.
"""
from __future__ import annotations

from itertools import count
from typing import Any

from backend.config import Settings, get_settings
from backend.services.http import ApiClient, CallLogger

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PQnoQRhKWZZF8m"


class SolanaRpc:
    def __init__(self, settings: Settings | None = None, call_logger: CallLogger | None = None):
        self.s = settings or get_settings()
        self.api = ApiClient("solana_rpc", self.s.solana_rpc_url, {"Content-Type": "application/json"},
                             self.s.solana_rpc_rate_limit_rpm, call_logger)
        self._ids = count(1)

    def call(self, method: str, params: list[Any]) -> Any:
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params}
        resp = self.api.request("POST", self.s.solana_rpc_url, endpoint_label=method, json=body)
        if "error" in resp:
            raise RuntimeError(f"RPC {method} error: {resp['error']}")
        return resp["result"]

    def get_multiple_accounts(self, addresses: list[str]) -> list[dict | None]:
        if len(addresses) > 100:
            raise ValueError("getMultipleAccounts takes at most 100 addresses")
        res = self.call("getMultipleAccounts", [addresses, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        return res["value"]

    def get_account_info(self, address: str) -> dict | None:
        return self.call("getAccountInfo", [address, {"encoding": "jsonParsed", "commitment": "confirmed"}])["value"]

    def get_signatures_for_address(self, address: str, limit: int = 20, before: str | None = None) -> list[dict]:
        cfg: dict[str, Any] = {"limit": limit, "commitment": "confirmed"}
        if before:
            cfg["before"] = before
        return self.call("getSignaturesForAddress", [address, cfg])

    def get_transaction(self, signature: str) -> dict | None:
        return self.call("getTransaction", [signature, {"encoding": "jsonParsed", "commitment": "confirmed",
                                                        "maxSupportedTransactionVersion": 1}])

    def close(self) -> None:
        self.api.close()


def parse_mint_account(address: str, acct: dict | None) -> dict:
    """Summarise a jsonParsed mint account. Returns verification fields; never guesses missing data."""
    out: dict[str, Any] = {"address": address, "exists": acct is not None, "is_spl_mint": False,
                           "token_program": None, "decimals": None, "supply_raw": None,
                           "mint_authority": None, "freeze_authority": None, "is_initialized": None}
    if not acct:
        return out
    out["token_program"] = acct.get("owner")
    data = acct.get("data")
    if isinstance(data, dict) and data.get("parsed", {}).get("type") == "mint":
        info = data["parsed"]["info"]
        out.update(is_spl_mint=True, decimals=info.get("decimals"), supply_raw=info.get("supply"),
                   mint_authority=info.get("mintAuthority"), freeze_authority=info.get("freezeAuthority"),
                   is_initialized=info.get("isInitialized"))
    return out
