"""What backs the largest reported liquidity figures?

  python -m scripts.liquidity_outliers      # -> data/processed/liquidity_outliers.json

CoinGecko's `reserve_in_usd` values both sides of a pool. For a new token the token side is priced at the token's own last
trade, so a pool holding billions of unsold tokens can report billions of "liquidity". This script takes every cohort
launch whose stored reserve is at least $1M, asks CoinGecko for the pool composition, and separates the launched token's
side from the counter-asset side (USDC, SOL, ...): what a seller could at most take out.
"""
from __future__ import annotations

import json

from backend.api.routes_ui import cg, market_table
from backend.config import ROOT
from backend.database.session import utcnow

MIN_RESERVE = 1e6
HEADLINE_RESERVE = 1e8  # the group quoted on the site
OUT = ROOT / "data" / "processed" / "liquidity_outliers.json"


def split_sides(attrs: dict, token_is_base: bool) -> tuple[float | None, float | None]:
    """(launched token's side, counter-asset side) in USD; None when CoinGecko omits a side."""
    b, q = (attrs.get(f"{s}_token_liquidity_usd") for s in ("base", "quote"))
    b, q = (None if v is None else float(v) for v in (b, q))
    return (b, q) if token_is_base else (q, b)


def headline(ok: list[dict], total: float) -> dict:
    top = [x for x in ok if x["stored_reserve_usd"] >= HEADLINE_RESERVE]
    return {"min_reserve_usd": HEADLINE_RESERVE, "n_pools": len(top),
            "share_of_total": sum(x["stored_reserve_usd"] for x in top) / total if total else None,
            "reported_usd": sum(x["own_token_side_usd"] + x["counter_asset_side_usd"] for x in top),
            "counter_asset_usd": sum(x["counter_asset_side_usd"] for x in top)}


def main() -> None:
    df = market_table()
    big = df[df.reserve_usd >= MIN_RESERVE].sort_values("reserve_usd", ascending=False)
    total = float(df.reserve_usd.sum())
    rows, addrs = [], big.pool_address.tolist()
    got: dict[str, dict] = {}
    for i in range(0, len(addrs), 30):
        path = f"networks/solana/pools/multi/{','.join(addrs[i:i + 30])}"
        for d in cg()._get(path, "pools_multi", {"include_composition": "true"}).get("data") or []:
            got[d["attributes"]["address"]] = d
    for r in big.itertuples():
        d = got.get(r.pool_address)
        if d is None:
            continue
        base = d["relationships"]["base_token"]["data"]["id"].removeprefix("solana_")
        own, counter = split_sides(d["attributes"], base == r.token_address)
        rows.append({"symbol": r.symbol, "pool_address": r.pool_address, "token_address": r.token_address, "dex_id": r.dex_id,
                     "stored_reserve_usd": float(r.reserve_usd), "reserve_usd_now": float(d["attributes"]["reserve_in_usd"]),
                     "own_token_side_usd": own, "counter_asset_side_usd": counter})
    ok = [x for x in rows if x["own_token_side_usd"] is not None and x["counter_asset_side_usd"] is not None]
    out = {"generated_at": utcnow().isoformat() + "Z", "min_reserve_usd": MIN_RESERVE, "cohort_launches": int(len(df)),
           "cohort_reported_usd": total, "n_pools": len(big), "n_with_composition": len(ok),
           "stored_share_of_total": float(big.reserve_usd.sum()) / total if total else None,
           "reported_usd": sum(x["own_token_side_usd"] + x["counter_asset_side_usd"] for x in ok),
           "counter_asset_usd": sum(x["counter_asset_side_usd"] for x in ok), "pools": rows,
           "headline": headline(ok, total),
           "source": "CoinGecko networks/solana/pools/multi?include_composition=true"}
    OUT.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for x in rows:
        print(f"{x['symbol']:<12} reported {x['reserve_usd_now']:>18,.0f}   counter-asset {x['counter_asset_side_usd'] or 0:>12,.0f}")
    print({k: v for k, v in out.items() if k != "pools"})


if __name__ == "__main__":
    main()
