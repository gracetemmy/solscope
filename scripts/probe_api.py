"""Probe every endpoint SOLSCOPE depends on, save raw samples, and report field coverage.

Usage:  python -m scripts.probe_api
Run again once the Analyst key is in .env (COINGECKO_API_TIER=pro) to verify entitlements.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone

from backend.config import ROOT, get_settings
from backend.services.coingecko import CoinGeckoOnchain
from backend.services.http import AuthError
from backend.services.parsing import (is_solana_address, parse_observation, parse_ohlcv, parse_pool,
                                      parse_trades)
from backend.services.solana_rpc import SolanaRpc, parse_mint_account

OUT = ROOT / "data" / "samples"


def save(name: str, payload) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.json").write_text(json.dumps(payload, indent=1)[:2_000_000], encoding="utf-8")


def main() -> int:
    s = get_settings()
    net = s.network
    print(f"Tier: {s.coingecko_api_tier}  base: {s.cg_base_url}  client rpm: {s.cg_rpm}")
    cg, rpc = CoinGeckoOnchain(s), SolanaRpc(s)
    results: dict[str, str] = {}

    def run(label, fn):
        t = time.perf_counter()
        try:
            out = fn()
            results[label] = f"OK ({(time.perf_counter() - t) * 1000:.0f} ms)"
            save(label, out)
            return out
        except AuthError as e:
            results[label] = f"AUTH FAILED: {e}"
        except Exception as e:  # report and continue
            results[label] = f"FAILED: {e}"
        return None

    newp = run("new_pools", lambda: cg.new_pools(net))
    if not newp:
        print(results)
        return 1
    pools = [parse_pool(p) for p in newp["data"]]
    obs = [parse_observation(p) for p in newp["data"]]
    print(f"\nnew_pools page 1: {len(pools)} pools, {len(newp.get('included', []))} included objects")
    print("  created range:", min(p["pool_created_at"] for p in pools), "->", max(p["pool_created_at"] for p in pools))
    print("  dexes:", sorted({p["dex_id"] for p in pools}))
    bad = [p["address"] for p in pools if not is_solana_address(p["address"])]
    print("  invalid pool addresses:", bad or "none")
    print("  field coverage (non-null share):")
    for k in obs[0]:
        share = sum(o[k] is not None for o in obs) / len(obs)
        if share < 1:
            print(f"    {k:24s} {share:.0%}")

    # Prefer a non-bonding-curve pool with liquidity for deeper probes
    pick = next((p for p, o in zip(pools, obs) if o["reserve_usd"]), pools[0])
    addr, mint = pick["address"], pick["base_token_address"]
    print(f"\nProbe pool: {pick['name']} ({pick['dex_id']}) {addr}")

    run("pools_multi", lambda: cg.pools_multi(net, [p["address"] for p in pools[:10]]))
    run("pool", lambda: cg.pool(net, addr))
    ohl = run("ohlcv_minute_5", lambda: cg.ohlcv(net, addr, "minute", 5, 1000))
    if ohl:
        c = parse_ohlcv(ohl)
        print(f"  ohlcv candles: {len(c)}" + (f" ({c[-1]['ts']} -> {c[0]['ts']})" if c else ""))
    tr = run("trades", lambda: cg.trades(net, addr))
    if tr:
        t = parse_trades(tr)
        print(f"  trades: {len(t)}" + (f" ({min(x['block_timestamp'] for x in t)} -> {max(x['block_timestamp'] for x in t)})" if t else ""))
    run("token", lambda: cg.token(net, mint))
    run("token_info", lambda: cg.token_info(net, mint))
    run("token_pools", lambda: cg.token_pools(net, mint))
    run("trending_pools", lambda: cg.trending_pools(net))

    # --- Solana RPC ---
    mints = list({p["base_token_address"] for p in pools if p["base_token_address"]})[:20]
    accts = run("rpc_getMultipleAccounts", lambda: rpc.get_multiple_accounts(mints))
    if accts:
        parsed = [parse_mint_account(m, a) for m, a in zip(mints, accts)]
        print(f"\nRPC mint check on {len(parsed)} mints: "
              f"spl_mint={sum(p['is_spl_mint'] for p in parsed)}, "
              f"mint_authority_set={sum(p['mint_authority'] is not None for p in parsed)}, "
              f"freeze_authority_set={sum(p['freeze_authority'] is not None for p in parsed)}, "
              f"token2022={sum(p['token_program'] == 'TokenzQdBNbLqP5VEhdkAS6EPFLC1PQnoQRhKWZZF8m' for p in parsed)}")
    sigs = run("rpc_getSignaturesForAddress", lambda: rpc.get_signatures_for_address(addr, limit=10))
    if sigs:
        run("rpc_getTransaction", lambda: rpc.get_transaction(sigs[0]["signature"]))

    print("\nEndpoint results:")
    for k, v in results.items():
        print(f"  {k:30s} {v}")
    (OUT / "_probe_summary.json").write_text(json.dumps(
        {"probed_at": datetime.now(timezone.utc).isoformat(), "tier": s.coingecko_api_tier, "results": results},
        indent=1), encoding="utf-8")
    cg.close(); rpc.close()
    return 0 if all(v.startswith("OK") for v in results.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
