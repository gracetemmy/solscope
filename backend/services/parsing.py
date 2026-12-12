"""Parse CoinGecko on-chain JSON:API payloads into flat records.

Rule: unknown/missing -> None. Never coerce missing values to 0.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_IDX = {c: i for i, c in enumerate(_B58)}


def is_solana_address(s: str | None) -> bool:
    """True if `s` is base58 and decodes to exactly 32 bytes (a valid Solana public key encoding)."""
    if not s or not (32 <= len(s) <= 44):
        return False
    n = 0
    for ch in s:
        i = _B58_IDX.get(ch)
        if i is None:
            return False
        n = n * 58 + i
    leading_zeros = len(s) - len(s.lstrip("1"))
    nbytes = leading_zeros + ((n.bit_length() + 7) // 8)
    return nbytes == 32


def num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def intval(v: Any) -> int | None:
    f = num(v)
    return int(f) if f is not None else None


def parse_ts(v: str | None) -> datetime | None:
    """ISO-8601 -> naive UTC."""
    if not v:
        return None
    dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def strip_network(rel_id: str | None) -> str | None:
    """'solana_So111...' -> 'So111...' (relationship ids are '{network}_{address}')."""
    if not rel_id:
        return None
    return rel_id.split("_", 1)[1] if "_" in rel_id else rel_id


def _rel(item: dict, name: str) -> str | None:
    d = (item.get("relationships") or {}).get(name, {}).get("data")
    return d.get("id") if isinstance(d, dict) else None


def parse_pool(item: dict) -> dict:
    a = item.get("attributes", {})
    return {
        "address": a.get("address"),
        "name": a.get("name"),
        "dex_id": _rel(item, "dex"),
        "base_token_address": strip_network(_rel(item, "base_token")),
        "quote_token_address": strip_network(_rel(item, "quote_token")),
        "pool_created_at": parse_ts(a.get("pool_created_at")),
    }


def parse_observation(item: dict) -> dict:
    a = item.get("attributes", {})
    vol = a.get("volume_usd") or {}
    pc = a.get("price_change_percentage") or {}
    tx = a.get("transactions") or {}
    rec: dict[str, Any] = {
        "base_token_price_usd": num(a.get("base_token_price_usd")),
        "quote_token_price_usd": num(a.get("quote_token_price_usd")),
        "reserve_usd": num(a.get("reserve_in_usd")),
        "fdv_usd": num(a.get("fdv_usd")),
        "market_cap_usd": num(a.get("market_cap_usd")),
        "locked_liquidity_pct": num(a.get("locked_liquidity_percentage")),
    }
    for w in ("m5", "m15", "m30", "h1", "h6", "h24"):
        rec[f"volume_{w}"] = num(vol.get(w))
    for w in ("m5", "h1", "h6", "h24"):
        rec[f"price_change_{w}"] = num(pc.get(w))
    for w in ("m5", "h1", "h24"):
        t = tx.get(w) or {}
        for k in ("buys", "sells", "buyers", "sellers"):
            rec[f"{k}_{w}"] = intval(t.get(k))
    return rec


def parse_included_tokens(payload: dict) -> list[dict]:
    out = []
    for inc in payload.get("included") or []:
        if inc.get("type") != "token":
            continue
        a = inc.get("attributes", {})
        out.append({
            "address": a.get("address"),
            "name": a.get("name"),
            "symbol": a.get("symbol"),
            "decimals": intval(a.get("decimals")),
            "image_url": a.get("image_url"),
            "coingecko_coin_id": a.get("coingecko_coin_id"),
            "raw": a,
        })
    return out


def parse_token_observation(item: dict) -> dict:
    a = item.get("attributes", {})
    lp = a.get("launchpad_details") or {}
    return {
        "address": a.get("address"),
        "price_usd": num(a.get("price_usd")),
        "total_reserve_usd": num(a.get("total_reserve_in_usd")),
        "volume_h24": num((a.get("volume_usd") or {}).get("h24")),
        "fdv_usd": num(a.get("fdv_usd")),
        "market_cap_usd": num(a.get("market_cap_usd")),
        "graduation_pct": num(lp.get("graduation_percentage")),
        "launchpad_completed": lp.get("completed") if isinstance(lp.get("completed"), bool) else None,
        "migrated_pool_address": lp.get("migrated_destination_pool_address"),
    }


def parse_token_info(payload: dict) -> dict:
    a = (payload.get("data") or {}).get("attributes", {})
    h = a.get("holders") or {}
    dist = h.get("distribution_percentage") or {}
    return {
        "holders_count": intval(h.get("count")),
        "top10_holder_pct": num(dist.get("top_10")),
        "gt_score": num(a.get("gt_score")),
        "developer_holding_pct": num(a.get("developer_holding_percentage")),
        "mint_authority": a.get("mint_authority"),
        "freeze_authority": a.get("freeze_authority"),
        "is_honeypot": str(a["is_honeypot"]) if a.get("is_honeypot") is not None else None,
    }


def parse_ohlcv(payload: dict) -> list[dict]:
    rows = (((payload.get("data") or {}).get("attributes") or {}).get("ohlcv_list")) or []
    out = []
    for r in rows:
        if len(r) < 6:
            continue
        out.append({
            "ts": datetime.fromtimestamp(int(r[0]), tz=timezone.utc).replace(tzinfo=None),
            "open": num(r[1]), "high": num(r[2]), "low": num(r[3]), "close": num(r[4]), "volume_usd": num(r[5]),
        })
    return out


def parse_trades(payload: dict) -> list[dict]:
    out = []
    for t in payload.get("data") or []:
        a = t.get("attributes", {})
        kind = a.get("kind")
        out.append({
            "trade_id": t.get("id"),
            "tx_hash": a.get("tx_hash"),
            "tx_from_address": a.get("tx_from_address"),
            "block_timestamp": parse_ts(a.get("block_timestamp")),
            "kind": kind,
            "volume_usd": num(a.get("volume_in_usd")),
            # price of the base token in USD for this trade
            "price_usd": num(a.get("price_to_in_usd") if kind == "buy" else a.get("price_from_in_usd")),
            "from_token_amount": num(a.get("from_token_amount")),
            "to_token_amount": num(a.get("to_token_amount")),
        })
    return out
