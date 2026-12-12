"""SOLSCOPE scheduled collector.

Each tick, in priority order:
  1. Pool snapshots for the monitored panel that are due (pools/multi, 30 per call)
     + token-level snapshots for the same tokens (tokens/multi), following launchpad migrations.
  2. Lifecycle milestones (trades, token info/holders, OHLCV backfills) at fixed token ages.
  3. Discovery of new pools (new_pools). Every discovered pool is recorded (census) with its first
     observation; a random quota per hour is sampled into the monitored panel (unbiased by time-of-hour).
  4. Solana RPC mint verification for monitored tokens (getMultipleAccounts, 100 per call).

Design notes
- Snapshot cadence decays with pool age (5 min for the first hour → 3 h after 3 days).
- A soft daily call budget protects the Analyst allowance; panel continuity is prioritised over discovery.
- Nothing is backfilled or interpolated: a pool missing from a response is a recorded miss, not a zero.
"""
from __future__ import annotations

import logging
import random
import sys
import time
from datetime import datetime, timedelta

from sqlalchemy import func, select

from backend.config import Settings, get_settings
from backend.database.models import (ApiCall, MarketObservation, OhlcvCandle, Pool, SolanaVerification, Token,
                                     TokenInfoSnapshot, TokenObservation, TradeObservation)
from backend.database.session import db_call_logger, init_db, session, utcnow
from backend.services.coingecko import MULTI_POOL_MAX, CoinGeckoOnchain
from backend.services.parsing import (is_solana_address, parse_included_tokens, parse_observation, parse_ohlcv,
                                      parse_pool, parse_token_info, parse_token_observation, parse_trades)
from backend.services.solana_rpc import SolanaRpc, parse_mint_account

log = logging.getLogger("solscope.collector")

QUOTE_MINTS = {
    "So11111111111111111111111111111111111111112",   # wSOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}

# (max pool age in seconds, snapshot interval in seconds)
SNAPSHOT_SCHEDULE = [(3600, 300), (6 * 3600, 900), (24 * 3600, 1800), (72 * 3600, 3600), (float("inf"), 3 * 3600)]

# (milestone name, min pool age in seconds)
MILESTONES = [
    ("token_info_1h", 3600),
    ("trades_1h", 3600),
    ("ohlcv_m1_16h", 16 * 3600),   # 1000 one-minute candles ≈ first 16.7 h
    ("token_info_24h", 24 * 3600),
    ("trades_24h", 24 * 3600),
    ("token_info_7d", 7 * 24 * 3600),
    ("ohlcv_m15_7d", 7 * 24 * 3600),  # 1000 fifteen-minute candles ≈ 10.4 days
]
MAX_MISSES = 6
SELECTION_METHOD = "random_hourly_quota_v1"


def subject_token(base: str | None, quote: str | None) -> str | None:
    if base in QUOTE_MINTS and quote and quote not in QUOTE_MINTS:
        return quote
    return base


def snapshot_interval(age_s: float) -> int:
    for max_age, interval in SNAPSHOT_SCHEDULE:
        if age_s < max_age:
            return interval
    return SNAPSHOT_SCHEDULE[-1][1]


def pool_age_s(p: Pool, now: datetime) -> float:
    return (now - (p.pool_created_at or p.discovered_at)).total_seconds()


def keep_awake() -> bool:
    """Ask Windows not to idle-sleep while this process runs. It changes no power settings and ends with the
    process; it does not stop a manual sleep, a closed lid or a shutdown."""
    if sys.platform != "win32":
        return False
    import ctypes
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    ok = bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
    log.info("keep-awake while collecting: %s", "on" if ok else "failed")
    return ok


class Collector:
    def __init__(self, settings: Settings | None = None, seed: int | None = None):
        self.s = settings or get_settings()
        init_db()
        self.cg = CoinGeckoOnchain(self.s, db_call_logger)
        self.rpc = SolanaRpc(self.s, db_call_logger)
        self.net = self.s.network
        self.rng = random.Random(seed)
        self.last_discovery: datetime | None = None
        self.quota_carry = 0.0

    # ------------------------------------------------------------------ budget
    def calls_today(self) -> int:
        midnight = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        with session() as s:
            return s.scalar(select(func.count()).select_from(ApiCall)
                            .where(ApiCall.provider == self.cg.source, ApiCall.ts >= midnight)) or 0

    # ------------------------------------------------------------------ helpers
    def _upsert_tokens(self, s, tokens: list[dict], now: datetime) -> None:
        for t in tokens:
            if not is_solana_address(t["address"]):
                continue
            row = s.scalar(select(Token).where(Token.network == self.net, Token.address == t["address"]))
            if row is None:
                s.add(Token(network=self.net, first_seen_at=now, source=self.cg.source, **t))
            elif row.name is None and t.get("name"):
                row.name, row.symbol, row.decimals = t["name"], t["symbol"], t["decimals"]

    def _ensure_token(self, s, address: str, now: datetime) -> Token:
        row = s.scalar(select(Token).where(Token.network == self.net, Token.address == address))
        if row is None:
            row = Token(network=self.net, address=address, first_seen_at=now, source=self.cg.source)
            s.add(row)
            s.flush()
        return row

    def _add_observation(self, s, pool: Pool, item: dict, now: datetime, endpoint: str, keep_raw: bool) -> None:
        rec = parse_observation(item)
        age = pool_age_s(pool, now) if pool.pool_created_at else None
        s.add(MarketObservation(pool_id=pool.id, observed_at=now, pool_age_seconds=age, source=self.cg.source,
                                endpoint=endpoint, raw=item.get("attributes") if keep_raw else None, **rec))

    # ------------------------------------------------------------------ 3. discovery
    def discover(self) -> dict:
        now = utcnow()
        elapsed = (now - self.last_discovery).total_seconds() if self.last_discovery else self.s.discovery_interval_seconds
        self.last_discovery = now
        new_ids: list[int] = []
        seen = 0
        for page in range(1, self.s.discovery_pages + 1):
            payload = self.cg.new_pools(self.net, page)
            fetched = utcnow()
            with session() as s:
                self._upsert_tokens(s, parse_included_tokens(payload), fetched)
                for item in payload.get("data") or []:
                    p = parse_pool(item)
                    if not is_solana_address(p["address"]):
                        continue
                    seen += 1
                    exists = s.scalar(select(Pool.id).where(Pool.network == self.net, Pool.address == p["address"]))
                    if exists:
                        continue
                    pool = Pool(network=self.net, discovered_at=fetched, discovery_source="new_pools",
                                monitor_status="unmonitored", milestones_done={},
                                token_address=subject_token(p["base_token_address"], p["quote_token_address"]), **p)
                    s.add(pool)
                    s.flush()
                    # census observation: first market state at discovery (no raw, to bound storage)
                    self._add_observation(s, pool, item, fetched, "new_pools", keep_raw=False)
                    new_ids.append(pool.id)
                s.commit()
        # Random quota sampling into the monitored panel
        # Only time the collector was actually polling earns quota. After a sleep/outage `elapsed` can be hours; letting
        # it accrue would sample hundreds of pools from the single wake-up batch and bias the panel (seen 2026-12-11).
        credited = min(elapsed, 2 * self.s.discovery_interval_seconds)
        self.quota_carry = min(self.quota_carry + self.s.monitor_new_pools_per_hour * credited / 3600,
                               self.s.monitor_new_pools_per_hour / 6)
        k = min(int(self.quota_carry), len(new_ids))
        self.quota_carry -= k
        chosen = self.rng.sample(new_ids, k) if k else []
        if chosen:
            with session() as s:
                for p in s.scalars(select(Pool).where(Pool.id.in_(chosen))):
                    # discovery already recorded an observation; next one follows the age-based cadence
                    p.monitor_status, p.selection_method = "monitored", SELECTION_METHOD
                    p.next_observation_at = now + timedelta(seconds=snapshot_interval(pool_age_s(p, now)))
                s.commit()
        return {"seen": seen, "new": len(new_ids), "sampled": len(chosen)}

    # ------------------------------------------------------------------ 1. snapshots
    def snapshot_due(self, max_batches: int = 20) -> dict:
        now = utcnow()
        with session() as s:
            due = list(s.scalars(select(Pool).where(Pool.monitor_status == "monitored",
                                                     Pool.next_observation_at <= now)
                                 .order_by(Pool.next_observation_at).limit(MULTI_POOL_MAX * max_batches)))
        n_obs = n_miss = n_follow = 0
        for i in range(0, len(due), MULTI_POOL_MAX):
            chunk = due[i:i + MULTI_POOL_MAX]
            payload = self.cg.pools_multi(self.net, [p.address for p in chunk])
            fetched = utcnow()
            by_addr = {(it.get("attributes") or {}).get("address"): it for it in payload.get("data") or []}
            with session() as s:
                for p in chunk:
                    p = s.merge(p)
                    item = by_addr.get(p.address)
                    if item is None:
                        p.consecutive_misses += 1
                        n_miss += 1
                        if p.consecutive_misses >= MAX_MISSES:
                            p.monitor_status = "lost"
                    else:
                        if p.pool_created_at is None:
                            p.pool_created_at = parse_pool(item)["pool_created_at"]
                        self._add_observation(s, p, item, fetched, "pools_multi", keep_raw=True)
                        p.consecutive_misses = 0
                        p.observation_count += 1
                        p.last_observed_at = fetched
                    age = pool_age_s(p, fetched)
                    p.next_observation_at = fetched + timedelta(seconds=snapshot_interval(age))
                    if age >= self.s.monitor_max_age_hours * 3600 and \
                            all(m in (p.milestones_done or {}) for m, _ in MILESTONES):
                        p.monitor_status = "completed"
                n_obs += len(by_addr)
                s.commit()
            n_follow += self._token_snapshots({p.token_address for p in chunk if p.token_address})
        return {"due": len(due), "observed": n_obs, "missed": n_miss, "migrations_followed": n_follow}

    def _token_snapshots(self, addresses: set[str]) -> int:
        addrs = [a for a in addresses if is_solana_address(a)][:MULTI_POOL_MAX]
        if not addrs:
            return 0
        payload = self.cg.tokens_multi(self.net, addrs)
        fetched = utcnow()
        followed = 0
        with session() as s:
            for item in payload.get("data") or []:
                rec = parse_token_observation(item)
                tok = self._ensure_token(s, rec.pop("address"), fetched)
                s.add(TokenObservation(token_id=tok.id, observed_at=fetched, source=self.cg.source,
                                       endpoint="tokens_multi", raw=item.get("attributes"), **rec))
                mig = rec["migrated_pool_address"]
                if mig and is_solana_address(mig) and not s.scalar(
                        select(Pool.id).where(Pool.network == self.net, Pool.address == mig)):
                    s.add(Pool(network=self.net, address=mig, token_address=tok.address, discovered_at=fetched,
                               discovery_source="launchpad_migration", monitor_status="monitored",
                               selection_method="migration_follow", next_observation_at=fetched,
                               milestones_done={}))
                    followed += 1
            s.commit()
        return followed

    # ------------------------------------------------------------------ 2. milestones
    def run_milestones(self, max_actions: int = 30) -> dict:
        now = utcnow()
        with session() as s:
            pools = list(s.scalars(select(Pool).where(Pool.monitor_status == "monitored")))
        todo = [(p, m) for p in pools for m, min_age in MILESTONES
                if pool_age_s(p, now) >= min_age and m not in (p.milestones_done or {})]
        todo.sort(key=lambda pm: pm[0].discovered_at)
        done = errors = 0
        for p, m in todo[:max_actions]:
            try:
                status = self._milestone(p, m)
            except Exception as e:  # record and move on; never block the panel
                log.warning("milestone %s failed for %s: %s", m, p.address, e)
                status, errors = f"error: {str(e)[:120]}", errors + 1
            with session() as s:
                row = s.get(Pool, p.id)
                md = dict(row.milestones_done or {})
                md[m] = {"at": utcnow().isoformat(), "status": status}
                row.milestones_done = md
                s.commit()
            done += 1
        return {"pending": len(todo), "done": done, "errors": errors}

    def _milestone(self, p: Pool, m: str) -> str:
        if m.startswith("trades"):
            rows = parse_trades(self.cg.trades(self.net, p.address))
            fetched = utcnow()
            with session() as s:
                have = set(s.scalars(select(TradeObservation.trade_id).where(TradeObservation.pool_id == p.id)))
                new = [r for r in rows if r["trade_id"] and r["trade_id"] not in have]
                s.add_all(TradeObservation(pool_id=p.id, fetched_at=fetched, source=self.cg.source, **r) for r in new)
                s.commit()
            return f"ok:{len(rows)} trades ({len(new)} new)"
        if m.startswith("ohlcv"):
            agg = 1 if m == "ohlcv_m1_16h" else 15
            rows = parse_ohlcv(self.cg.ohlcv(self.net, p.address, "minute", agg, 1000))
            fetched = utcnow()
            with session() as s:
                have = set(s.scalars(select(OhlcvCandle.ts).where(OhlcvCandle.pool_id == p.id,
                                                                  OhlcvCandle.aggregate == agg)))
                s.add_all(OhlcvCandle(pool_id=p.id, timeframe="minute", aggregate=agg, fetched_at=fetched,
                                      source=self.cg.source, **r) for r in rows if r["ts"] not in have)
                s.commit()
            return f"ok:{len(rows)} candles"
        if m.startswith("token_info"):
            if not p.token_address:
                return "skipped:no token"
            payload = self.cg.token_info(self.net, p.token_address)
            fetched = utcnow()
            with session() as s:
                tok = self._ensure_token(s, p.token_address, fetched)
                s.add(TokenInfoSnapshot(token_id=tok.id, milestone=m.split("_")[-1], observed_at=fetched,
                                        source=self.cg.source, raw=(payload.get("data") or {}).get("attributes"),
                                        **parse_token_info(payload)))
                s.commit()
            return "ok"
        raise ValueError(m)

    # ------------------------------------------------------------------ 4. Solana RPC
    def verify_mints(self, limit: int = 100) -> dict:
        with session() as s:
            addrs = list(s.scalars(
                select(Token.address).join(Pool, Pool.token_address == Token.address)
                .where(Pool.monitor_status.in_(["monitored", "completed"]), Token.onchain_checked_at.is_(None))
                .distinct().limit(limit)))
        if not addrs:
            return {"checked": 0}
        accts = self.rpc.get_multiple_accounts(addrs)
        now = utcnow()
        with session() as s:
            for addr, acct in zip(addrs, accts):
                v = parse_mint_account(addr, acct)
                tok = s.scalar(select(Token).where(Token.network == self.net, Token.address == addr))
                tok.onchain_checked_at, tok.onchain_exists = now, v["exists"]
                tok.token_program, tok.supply_raw = v["token_program"], v["supply_raw"]
                tok.mint_authority, tok.freeze_authority = v["mint_authority"], v["freeze_authority"]
                if tok.decimals is None:
                    tok.decimals = v["decimals"]
                status = "verified" if v["is_spl_mint"] else ("not_found" if not v["exists"] else "not_a_mint")
                s.add(SolanaVerification(address=addr, address_role="mint", checked_at=now,
                                         rpc_method="getMultipleAccounts", status=status, details=v))
            s.commit()
        return {"checked": len(addrs)}

    # ------------------------------------------------------------------ loop
    def tick(self) -> dict:
        used, budget = self.calls_today(), self.s.coingecko_daily_call_budget
        out: dict = {"calls_today": used}
        out["snapshots"] = self.snapshot_due() if used < budget * 1.1 else "skipped:budget"
        out["milestones"] = self.run_milestones() if used < budget else "skipped:budget"
        now = utcnow()
        if self.last_discovery is None or (now - self.last_discovery).total_seconds() >= self.s.discovery_interval_seconds:
            out["discovery"] = self.discover() if used < budget * 0.9 else "skipped:budget"
        try:
            out["rpc"] = self.verify_mints()
        except Exception as e:
            out["rpc"] = f"error: {e}"
        return out

    def run_forever(self, tick_seconds: int = 20, max_minutes: float | None = None) -> None:
        keep_awake()
        start = time.monotonic()
        while max_minutes is None or (time.monotonic() - start) < max_minutes * 60:
            t0 = time.monotonic()
            try:
                log.info("tick %s", self.tick())
            except Exception:
                log.exception("tick failed; continuing")
            time.sleep(max(1.0, tick_seconds - (time.monotonic() - t0)))
