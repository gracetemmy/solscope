"""Historical cohort backfill from CoinGecko OHLCV history.

Why this is legitimate: the megafilter index keeps Solana pools at a roughly constant density up to ~7 days of
age (measured 2026-12-10; see docs/DATA_NOTES.md), so a random sample of pools aged 1–7 days is close to unbiased.
Beyond ~10 days, the index retains only a small fraction, so older pools are NOT sampled (survivorship bias).

Sampling design (random_hour_page_v1)
- Draw a random creation-age hour h ∈ [min_age_h, max_age_h) and a random megafilter page within it.
- Take every pool on that page (20 consecutive launches).
- Unit of analysis = token launch. Pools that are a launchpad's *migration destination* are excluded as
  launches (their token's launch pool is sampled separately); they are fetched as the continuation of a launch.

Per launch: tokens/multi (graduation info, batched), 15-min OHLCV (full life), 1-min OHLCV (first ~16.7 h),
the same for the migration pool if any, token info (holders/GT score, as of now), and current pool state.
All of this is historical API data, labelled as such. Nothing is interpolated.
"""
from __future__ import annotations

import logging
import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

from sqlalchemy import select

from backend.config import Settings, get_settings
from backend.database.models import (LaunchCheck, MarketObservation, OhlcvCandle, Pool, Token, TokenInfoSnapshot,
                                     TokenObservation)
from backend.database.session import db_call_logger, init_db, session, utcnow
from backend.services.coingecko import MULTI_POOL_MAX, CoinGeckoOnchain
from backend.services.collector import QUOTE_MINTS, subject_token
from backend.services.parsing import (is_solana_address, parse_included_tokens, parse_observation, parse_ohlcv,
                                      parse_pool, parse_token_info, parse_token_observation)

log = logging.getLogger("solscope.backfill")
SELECTION = "random_hour_page_v1"
PAGE_MAX = 100  # megafilter pages probed per hour (≈2,000 pools); an empty page falls back to a lower one


class Backfill:
    def __init__(self, settings: Settings | None = None, rpm: int = 300, workers: int = 8, seed: int = 42):
        self.s = settings or get_settings()
        init_db()
        self.cg = CoinGeckoOnchain(self.s, db_call_logger, usage_label=f"{self.s.source_label}:backfill", rpm=rpm)
        self.net = self.s.network
        self.rng = random.Random(seed)
        self.workers = workers

    # ------------------------------------------------------------------ sampling
    def sample_page(self, min_age_h: int, max_age_h: int) -> tuple[int, int, dict]:
        h = self.rng.randrange(min_age_h, max_age_h)
        page = self.rng.randint(1, PAGE_MAX)
        while True:
            payload = self.cg.megafilter(self.net, page=page, sort="pool_created_at_desc",
                                         pool_created_hour_min=h, pool_created_hour_max=h + 1)
            if payload.get("data") or page == 1:
                return h, page, payload
            page = max(1, page // 2)

    # ------------------------------------------------------------------ per-launch fetch (threaded)
    def _ohlcv_pair(self, pool_addr: str, token: str, start: datetime | None) -> dict:
        out = {"m15": parse_ohlcv(self.cg.ohlcv(self.net, pool_addr, "minute", 15, 1000, token=token))}
        if start:
            before = int((start + timedelta(minutes=1000)).timestamp()) if start.tzinfo else \
                int((start - datetime(1970, 1, 1)).total_seconds()) + 1000 * 60
            out["m1"] = parse_ohlcv(self.cg.ohlcv(self.net, pool_addr, "minute", 1, 1000,
                                                  before_timestamp=before, token=token))
        return out

    def fetch_launch(self, launch: dict) -> dict:
        res: dict = {"launch": launch}
        res["origin"] = self._ohlcv_pair(launch["address"], launch["token_address"], launch["pool_created_at"])
        mig = launch.get("migrated_pool_address")
        if mig:
            start = launch.get("completed_at") or launch["pool_created_at"]
            res["migrated"] = self._ohlcv_pair(mig, launch["token_address"], start)
        try:  # is the sampled pool the token's first pool? (secondary pools of old tokens are not launches)
            from scripts.validate_launches import check
            res["launch_check"] = check(self.cg, type("P", (), {"id": None, "address": launch["address"],
                                                                 "token_address": launch["token_address"],
                                                                 "pool_created_at": launch["pool_created_at"]})(),
                                        {launch["migrated_pool_address"]} if launch.get("migrated_pool_address") else set())
        except Exception as e:
            res["launch_check"] = {"is_first_pool": None, "note": f"error: {str(e)[:150]}"}
        try:
            res["token_info"] = parse_token_info(self.cg.token_info(self.net, launch["token_address"]))
        except Exception as e:  # informative but not essential
            res["token_info_error"] = str(e)[:200]
        return res

    # ------------------------------------------------------------------ persistence (main thread)
    def _pool_row(self, s, address: str, **kw) -> Pool:
        row = s.scalar(select(Pool).where(Pool.network == self.net, Pool.address == address))
        if row is None:
            row = Pool(network=self.net, address=address, milestones_done={}, **kw)
            s.add(row)
            s.flush()
        return row

    def _store_ohlcv(self, s, pool_id: int, series: dict, fetched: datetime) -> int:
        n = 0
        for key, agg in (("m15", 15), ("m1", 1)):
            rows = series.get(key) or []
            have = set(s.scalars(select(OhlcvCandle.ts).where(OhlcvCandle.pool_id == pool_id,
                                                              OhlcvCandle.aggregate == agg)))
            for r in rows:
                if r["ts"] not in have:
                    s.add(OhlcvCandle(pool_id=pool_id, timeframe="minute", aggregate=agg, fetched_at=fetched,
                                      source=self.cg.source, **r))
                    have.add(r["ts"])
                    n += 1
        return n

    def store(self, res: dict, mig_items: dict[str, dict]) -> None:
        L = res["launch"]
        fetched = utcnow()
        with session() as s:
            pool = s.scalar(select(Pool).where(Pool.network == self.net, Pool.address == L["address"]))
            self._store_ohlcv(s, pool.id, res["origin"], fetched)
            if L.get("migrated_pool_address"):
                mp = self._pool_row(s, L["migrated_pool_address"], token_address=L["token_address"],
                                    discovered_at=fetched, discovery_source="launchpad_migration",
                                    monitor_status="historical", selection_method="migration_of_sampled_launch")
                item = mig_items.get(L["migrated_pool_address"])
                if item:
                    p = parse_pool(item)
                    mp.name, mp.dex_id, mp.pool_created_at = p["name"], p["dex_id"], p["pool_created_at"]
                    mp.base_token_address, mp.quote_token_address = p["base_token_address"], p["quote_token_address"]
                    s.add(MarketObservation(pool_id=mp.id, observed_at=fetched, source=self.cg.source,
                                            endpoint="pools_multi", raw=item.get("attributes"),
                                            pool_age_seconds=((fetched - p["pool_created_at"]).total_seconds()
                                                              if p["pool_created_at"] else None),
                                            **parse_observation(item)))
                self._store_ohlcv(s, mp.id, res.get("migrated") or {}, fetched)
            if "token_info" in res:
                tok = s.scalar(select(Token).where(Token.network == self.net, Token.address == L["token_address"]))
                s.add(TokenInfoSnapshot(token_id=tok.id, milestone="backfill", observed_at=fetched,
                                        source=self.cg.source, **res["token_info"]))
            if res.get("launch_check"):
                lc = {k: v for k, v in res["launch_check"].items() if k != "pool_id"}
                s.add(LaunchCheck(pool_id=pool.id, checked_at=fetched, **lc))
            pool.milestones_done = {"backfill": {"at": fetched.isoformat(), "status": "ok"}}
            s.commit()

    # ------------------------------------------------------------------ driver
    def run(self, target_launches: int, min_age_h: int = 24, max_age_h: int = 168) -> dict:
        stats = {"pages": 0, "pools_seen": 0, "launches": 0, "skipped_existing": 0, "skipped_migration_pool": 0,
                 "skipped_invalid": 0, "errors": 0}
        while stats["launches"] < target_launches:
            h, page, payload = self.sample_page(min_age_h, max_age_h)
            stats["pages"] += 1
            fetched = utcnow()
            items = payload.get("data") or []
            stats["pools_seen"] += len(items)
            candidates = []
            with session() as s:
                tokens = parse_included_tokens(payload)
                for t in tokens:
                    if is_solana_address(t["address"]) and not s.scalar(
                            select(Token.id).where(Token.network == self.net, Token.address == t["address"])):
                        s.add(Token(network=self.net, first_seen_at=fetched, source=self.cg.source, **t))
                for it in items:
                    p = parse_pool(it)
                    tok = subject_token(p["base_token_address"], p["quote_token_address"])
                    if not (is_solana_address(p["address"]) and is_solana_address(tok)) or tok in QUOTE_MINTS:
                        stats["skipped_invalid"] += 1
                        continue
                    if s.scalar(select(Pool.id).where(Pool.network == self.net, Pool.address == p["address"])):
                        stats["skipped_existing"] += 1
                        continue
                    candidates.append((it, p, tok))
                s.commit()
            if not candidates:
                continue
            # graduation / migration info, batched
            tok_obs: dict[str, dict] = {}
            uniq = list({c[2] for c in candidates})
            for i in range(0, len(uniq), MULTI_POOL_MAX):
                tp = self.cg.tokens_multi(self.net, uniq[i:i + MULTI_POOL_MAX])
                for item in tp.get("data") or []:
                    rec = parse_token_observation(item)
                    rec["_raw"] = item.get("attributes")
                    tok_obs[rec["address"]] = rec
            launches = []
            with session() as s:
                for it, p, tok in candidates:
                    to = tok_obs.get(tok, {})
                    mig = to.get("migrated_pool_address")
                    if mig == p["address"]:
                        stats["skipped_migration_pool"] += 1  # this pool is a continuation, not a launch
                        continue
                    pool = Pool(network=self.net, token_address=tok, discovered_at=fetched,
                                discovery_source="megafilter_backfill", monitor_status="historical",
                                selection_method=f"{SELECTION}:h{h}:p{page}", milestones_done={}, **p)
                    s.add(pool)
                    s.flush()
                    s.add(MarketObservation(pool_id=pool.id, observed_at=fetched, source=self.cg.source,
                                            endpoint="megafilter", raw=it.get("attributes"),
                                            pool_age_seconds=((fetched - p["pool_created_at"]).total_seconds()
                                                              if p["pool_created_at"] else None),
                                            **parse_observation(it)))
                    tok_row = s.scalar(select(Token).where(Token.network == self.net, Token.address == tok))
                    if tok_row is None:
                        tok_row = Token(network=self.net, address=tok, first_seen_at=fetched, source=self.cg.source)
                        s.add(tok_row)
                        s.flush()
                    if to:
                        rec = {k: v for k, v in to.items() if k not in ("address", "_raw")}
                        s.add(TokenObservation(token_id=tok_row.id, observed_at=fetched, source=self.cg.source,
                                               endpoint="tokens_multi", raw=to["_raw"], **rec))
                    completed_at = None
                    lp = (to.get("_raw") or {}).get("launchpad_details") or {}
                    if lp.get("completed_at"):
                        completed_at = datetime.fromisoformat(lp["completed_at"].replace("Z", "+00:00")) \
                            .replace(tzinfo=None)
                    launches.append({"address": p["address"], "token_address": tok,
                                     "pool_created_at": p["pool_created_at"], "migrated_pool_address": mig,
                                     "completed_at": completed_at})
                s.commit()
            # current state of migration pools, batched
            mig_items: dict[str, dict] = {}
            migs = [l["migrated_pool_address"] for l in launches if l["migrated_pool_address"]
                    and is_solana_address(l["migrated_pool_address"])]
            for i in range(0, len(migs), MULTI_POOL_MAX):
                for item in self.cg.pools_multi(self.net, migs[i:i + MULTI_POOL_MAX]).get("data") or []:
                    mig_items[item["attributes"]["address"]] = item
            with ThreadPoolExecutor(self.workers) as ex:
                futs = [ex.submit(self.fetch_launch, l) for l in launches]
                for f in as_completed(futs):
                    try:
                        self.store(f.result(), mig_items)
                        stats["launches"] += 1
                    except Exception as e:
                        stats["errors"] += 1
                        log.warning("launch fetch failed: %s", e)
            log.info("page h=%d p=%d -> %s | calls=%d", h, page, stats, self.cg.api.calls_made)
        return stats
