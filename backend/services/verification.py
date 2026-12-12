"""Solana on-chain verification panel.

Verified directly on-chain (Solana RPC):
  1. Mint: the address is an initialised SPL mint; token program, decimals, supply, mint/freeze authority.
  2. Pool: the pool account exists; the program that owns it, compared with CoinGecko's DEX attribution
     (only for programs listed in KNOWN_PROGRAMS; otherwise the owner is shown without a label).
  3. Activity: recent transaction signatures touching the pool (time of latest, error count).
  4. One recent successful transaction: slot, block time, fee, programs invoked, and the net change of this
     mint's token balances across the accounts in that transaction.
Not verified: swap economics, wallet identities, ownership concentration, or complete trade history.
"""
from __future__ import annotations

from datetime import datetime, timezone

from backend.database.models import SolanaVerification
from backend.database.session import db_call_logger, session, utcnow
from backend.services.solana_rpc import SolanaRpc, parse_mint_account

# Program ids for well-known Solana DEX programs (public, widely documented).
KNOWN_PROGRAMS = {
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P": "pump-fun",
    "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA": "pumpswap",
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8": "raydium",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C": "raydium-cpmm",
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK": "raydium-clmm",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc": "orca",
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo": "meteora",
}
EXPLORER_TX = "https://solscan.io/tx/{}"
EXPLORER_ACCOUNT = "https://solscan.io/account/{}"


def _ts(block_time: int | None) -> str | None:
    return datetime.fromtimestamp(block_time, tz=timezone.utc).isoformat() if block_time else None


def verify(mint: str, pool_address: str | None, coingecko_dex: str | None = None, persist: bool = True) -> dict:
    rpc = SolanaRpc(call_logger=db_call_logger)
    checked_at = utcnow()
    out: dict = {"checked_at": checked_at.isoformat() + "Z", "rpc_endpoint": "Solana mainnet RPC", "checks": []}
    rows: list[SolanaVerification] = []
    try:
        # 1. mint
        m = parse_mint_account(mint, rpc.get_account_info(mint))
        status = "verified" if m["is_spl_mint"] else ("not_found" if not m["exists"] else "not_a_mint")
        out["checks"].append({"check": "mint_account", "status": status, "address": mint,
                              "explorer": EXPLORER_ACCOUNT.format(mint), "details": m,
                              "summary": (f"SPL mint · {m['decimals']} decimals · mint authority "
                                          f"{'revoked' if m['mint_authority'] is None else 'SET'} · freeze authority "
                                          f"{'revoked' if m['freeze_authority'] is None else 'SET'}")
                              if m["is_spl_mint"] else "Address is not an SPL mint on-chain"})
        rows.append(SolanaVerification(address=mint, address_role="mint", checked_at=checked_at,
                                       rpc_method="getAccountInfo", status=status, details=m))
        if pool_address:
            # 2. pool account + owner program
            acct = rpc.get_account_info(pool_address)
            owner = acct.get("owner") if acct else None
            label = KNOWN_PROGRAMS.get(owner)
            consistent = None if (label is None or coingecko_dex is None) else coingecko_dex.startswith(label.split("-")[0])
            pstatus = "verified" if acct else "not_found"
            pdet = {"exists": acct is not None, "owner_program": owner, "owner_label": label,
                    "coingecko_dex": coingecko_dex, "dex_attribution_consistent": consistent,
                    "lamports": acct.get("lamports") if acct else None}
            out["checks"].append({"check": "pool_account", "status": pstatus, "address": pool_address,
                                  "explorer": EXPLORER_ACCOUNT.format(pool_address), "details": pdet,
                                  "summary": (f"Pool account exists, owned by {label or owner}"
                                              + ("" if consistent is None else
                                                 (" — matches CoinGecko DEX" if consistent else " — differs from CoinGecko DEX")))
                                  if acct else "Pool account not found (closed or never existed)"})
            rows.append(SolanaVerification(address=pool_address, address_role="pool", checked_at=checked_at,
                                           rpc_method="getAccountInfo", status=pstatus, details=pdet))
            # 3. activity
            sigs = rpc.get_signatures_for_address(pool_address, limit=25)
            latest = sigs[0] if sigs else None
            adet = {"n_signatures": len(sigs), "errors": sum(1 for x in sigs if x.get("err")),
                    "latest_signature": latest["signature"] if latest else None,
                    "latest_block_time": _ts(latest.get("blockTime")) if latest else None,
                    "oldest_in_sample_block_time": _ts(sigs[-1].get("blockTime")) if sigs else None}
            out["checks"].append({"check": "recent_activity", "status": "verified" if sigs else "no_activity",
                                  "address": pool_address, "details": adet,
                                  "summary": f"{len(sigs)} most recent transactions sampled; latest at "
                                             f"{adet['latest_block_time']}" if sigs else "No transactions found"})
            rows.append(SolanaVerification(address=pool_address, address_role="pool", checked_at=checked_at,
                                           rpc_method="getSignaturesForAddress",
                                           status="verified" if sigs else "no_activity",
                                           signature=adet["latest_signature"], details=adet))
            # 4. one transaction
            ok = next((x for x in sigs if not x.get("err")), None)
            if ok:
                tx = rpc.get_transaction(ok["signature"])
                if tx:
                    meta = tx.get("meta") or {}
                    def bal(lst):
                        return sum(float((b.get("uiTokenAmount") or {}).get("uiAmount") or 0)
                                   for b in lst or [] if b.get("mint") == mint)
                    keys = tx["transaction"]["message"].get("instructions", [])
                    programs = sorted({i.get("programId") for i in keys if i.get("programId")})
                    tdet = {"signature": ok["signature"], "slot": tx.get("slot"), "block_time": _ts(tx.get("blockTime")),
                            "success": meta.get("err") is None, "fee_lamports": meta.get("fee"),
                            "version": tx.get("version"),
                            "programs_invoked": [{"id": p, "label": KNOWN_PROGRAMS.get(p)} for p in programs],
                            "mint_balance_accounts": sum(1 for b in meta.get("postTokenBalances") or [] if b.get("mint") == mint),
                            "mint_net_balance_change": bal(meta.get("postTokenBalances")) - bal(meta.get("preTokenBalances"))}
                    out["checks"].append({"check": "transaction", "status": "verified", "address": ok["signature"],
                                          "explorer": EXPLORER_TX.format(ok["signature"]), "details": tdet,
                                          "summary": f"Slot {tdet['slot']} · {'success' if tdet['success'] else 'failed'}"
                                                     f" · {tdet['mint_balance_accounts']} token accounts of this mint touched"})
                    rows.append(SolanaVerification(address=pool_address, address_role="pool", checked_at=checked_at,
                                                   rpc_method="getTransaction", status="verified",
                                                   signature=ok["signature"], slot=tx.get("slot"), details=tdet))
    except Exception as e:
        out["checks"].append({"check": "rpc_error", "status": "error", "summary": str(e)[:300]})
    finally:
        rpc.close()
    out["not_verified"] = ["swap economics", "wallet identities or ownership concentration",
                           "complete trade history"]
    if persist and rows:
        with session() as s:
            s.add_all(rows)
            s.commit()
    return out
