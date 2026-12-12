"""Check that each sampled launch pool is its token's first pool (tokens/{mint}/pools).

A pool created for a token that already traded elsewhere (e.g. a Meteora pool for a weeks-old pump.fun token)
is not a launch and would bias survival upward. Pools whose token had another, non-migration pool more than
TOLERANCE earlier are marked is_first_pool = False and excluded from the analysis cohort.

  python -m scripts.validate_launches            # check all unchecked launch pools that have OHLCV
"""
from __future__ import annotations

import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta

from sqlalchemy import select

from backend.database.models import LaunchCheck, OhlcvCandle, Pool
from backend.database.session import db_call_logger, init_db, session, utcnow
from backend.services.coingecko import CoinGeckoOnchain
from backend.services.parsing import parse_pool

TOLERANCE = timedelta(minutes=10)
log = logging.getLogger("solscope.validate")


def check(cg: CoinGeckoOnchain, pool: Pool, migration_addrs: set[str]) -> dict:
    payload = cg.token_pools("solana", pool.token_address)
    others = [parse_pool(x) for x in payload.get("data") or []]
    others = [o for o in others if o["address"] != pool.address and o["address"] not in migration_addrs
              and o["pool_created_at"] is not None]
    earliest = min(others, key=lambda o: o["pool_created_at"], default=None)
    is_first = earliest is None or earliest["pool_created_at"] >= pool.pool_created_at - TOLERANCE
    return {"pool_id": pool.id, "is_first_pool": is_first, "n_pools_seen": len(others) + 1,
            "earliest_other_pool": earliest["address"] if earliest else None,
            "earliest_other_created_at": earliest["pool_created_at"] if earliest else None,
            "note": "token_pools page 1 (top pools by liquidity)"}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    init_db()
    cg = CoinGeckoOnchain(call_logger=db_call_logger, usage_label="coingecko_pro:backfill", rpm=250)
    with session() as s:
        checked = set(s.scalars(select(LaunchCheck.pool_id)))
        has_ohlcv = set(s.scalars(select(OhlcvCandle.pool_id).distinct()))
        migs = set(s.scalars(select(Pool.address).where(Pool.discovery_source == "launchpad_migration")))
        pools = [p for p in s.scalars(select(Pool).where(Pool.discovery_source.in_(["megafilter_backfill", "new_pools"]),
                                                         Pool.pool_created_at.isnot(None)))
                 if p.id in has_ohlcv and p.id not in checked and p.token_address]
    log.info("checking %d launch pools", len(pools))
    done = secondary = 0
    with ThreadPoolExecutor(6) as ex:
        futs = {ex.submit(check, cg, p, migs): p for p in pools}
        for f in as_completed(futs):
            try:
                r = f.result()
            except Exception as e:
                r = {"pool_id": futs[f].id, "is_first_pool": None, "note": f"error: {str(e)[:150]}"}
            with session() as s:
                s.add(LaunchCheck(checked_at=utcnow(), **r))
                s.commit()
            done += 1
            secondary += r.get("is_first_pool") is False
            if done % 200 == 0:
                log.info("%d/%d checked, %d secondary", done, len(pools), secondary)
    log.info("DONE: %d checked, %d secondary pools excluded", done, secondary)


if __name__ == "__main__":
    main()
