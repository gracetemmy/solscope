"""SOL market data from the CoinGecko core API (same key, backend only).

/api/sol/market  -> /coins/markets?ids=solana      (current price, 24h change, volume, market cap, 24h high/low)
/api/sol/chart   -> /coins/solana/market_chart      (historical prices + rolling 24h volume)

Every successful response is cached in memory (TTL per endpoint) and persisted to data/sol_cache.json. If CoinGecko
is unreachable the last good response is returned with `stale: true`, its original fetch time and the error. No value
is ever invented: with no good response at all the endpoint returns 503.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException

from backend.api.routes_ui import cg

router = APIRouter(prefix="/api/sol", tags=["sol"])

CACHE_FILE = Path(__file__).resolve().parents[2] / "data" / "sol_cache.json"
_lock = threading.Lock()
_mem: dict[str, dict] = {}

MARKET_TTL = 60
# timeframe -> (market_chart `days`, window seconds to keep or None, cache TTL)
# CoinGecko granularity: days=1 -> ~5-minute points, 2..90 -> hourly, >90 -> daily
SOL_TF = {
    "1h": ("1", 3600, 60), "24h": ("1", None, 60), "7d": ("7", None, 300), "30d": ("30", None, 900),
    "90d": ("90", None, 900), "1y": ("365", None, 3600), "all": ("max", None, 3600),
}


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def _load_disk() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_disk(key: str, entry: dict) -> None:
    try:
        d = _load_disk()
        d[key] = entry
        CACHE_FILE.write_text(json.dumps(d), encoding="utf-8")
    except Exception:
        pass  # persistence is best-effort; the in-memory copy still serves


def _core_base() -> str:
    c = cg()
    if c.s.coingecko_api_tier not in ("pro", "demo"):
        raise HTTPException(503, "SOL market data needs a CoinGecko Demo or Pro key (core API)")
    return c.s.cg_base_url.rsplit("/onchain", 1)[0]


def _get_cached(key: str, ttl: float, fetch) -> dict:
    """fresh cache -> live fetch -> last good (stale) -> 503"""
    with _lock:
        hit = _mem.get(key)
        if hit is None:
            hit = _load_disk().get(key)
            if hit:
                _mem[key] = hit
        if hit and _now() - hit["fetched"] < ttl and not hit.get("failed_at"):
            return {**hit["payload"], "fetched_at": _iso(hit["fetched"]), "stale": False, "error": None}
    try:
        payload = fetch()
    except HTTPException:
        raise
    except Exception as e:  # network, HTTP or parse error
        err = f"{type(e).__name__}: {str(e)[:160]}"
        if hit:
            return {**hit["payload"], "fetched_at": _iso(hit["fetched"]), "stale": True, "error": err}
        raise HTTPException(503, f"CoinGecko unavailable and no earlier SOL data cached ({err})")
    entry = {"fetched": _now(), "payload": payload}
    with _lock:
        _mem[key] = entry
    _save_disk(key, entry)
    return {**payload, "fetched_at": _iso(entry["fetched"]), "stale": False, "error": None}


@router.get("/market")
def sol_market():
    base = _core_base()

    def fetch():
        r = cg().api.request("GET", f"{base}/coins/markets", endpoint_label="coins_markets",
                             params={"vs_currency": "usd", "ids": "solana", "price_change_percentage": "1h,24h,7d"})
        m = r[0]
        return {
            "symbol": "SOL", "name": "Solana", "image": m.get("image"),
            "price": m["current_price"], "change_24h_pct": m.get("price_change_percentage_24h"),
            "change_24h_usd": m.get("price_change_24h"),
            "change_1h_pct": m.get("price_change_percentage_1h_in_currency"),
            "change_7d_pct": m.get("price_change_percentage_7d_in_currency"),
            "volume_24h": m.get("total_volume"), "market_cap": m.get("market_cap"),
            "market_cap_rank": m.get("market_cap_rank"), "high_24h": m.get("high_24h"), "low_24h": m.get("low_24h"),
            "ath": m.get("ath"), "circulating_supply": m.get("circulating_supply"),
            "last_updated": m.get("last_updated"), "source": "CoinGecko /coins/markets",
        }
    return _get_cached("market", MARKET_TTL, fetch)


@router.get("/chart")
def sol_chart(tf: str = "24h"):
    if tf not in SOL_TF:
        raise HTTPException(400, f"tf must be one of {list(SOL_TF)}")
    days, window, ttl = SOL_TF[tf]
    base = _core_base()

    def fetch():
        r = cg().api.request("GET", f"{base}/coins/solana/market_chart", endpoint_label="coins_market_chart",
                             params={"vs_currency": "usd", "days": days})
        vols = {int(t): v for t, v in r.get("total_volumes", [])}
        pts = [{"t": int(t) // 1000, "p": p, "v": vols.get(int(t))} for t, p in r.get("prices", []) if p is not None]
        pts.sort(key=lambda x: x["t"])
        # CoinGecko can repeat a timestamp (the latest point); keep the last value per second
        dedup: dict[int, dict] = {}
        for x in pts:
            dedup[x["t"]] = x
        return {"days": days, "points": list(dedup.values())}

    raw = _get_cached(f"chart:{days}", ttl, fetch)
    pts = raw["points"]
    if window and pts:
        cut = pts[-1]["t"] - window
        pts = [x for x in pts if x["t"] >= cut]
    out = {"tf": tf, "points": pts, "fetched_at": raw["fetched_at"], "stale": raw["stale"], "error": raw["error"],
           "source": "CoinGecko /coins/solana/market_chart",
           "volume_note": "Volume is CoinGecko's rolling 24h trading volume at each timestamp, not per-interval volume."}
    if len(pts) >= 2:
        step = sorted(b["t"] - a["t"] for a, b in zip(pts, pts[1:]))[len(pts) // 2]
        ps = [x["p"] for x in pts]
        out.update(interval_s=step, first=ps[0], last=ps[-1], high=max(ps), low=min(ps),
                   change_pct=(ps[-1] / ps[0] - 1) * 100 if ps[0] else None)
    return out
