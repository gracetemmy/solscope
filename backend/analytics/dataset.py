"""Load launches and their stitched OHLCV series from the database.

A *launch* is a token's first pool (the sampled launch pool). If the token graduated from a launchpad, the
migration pool's candles are stitched onto the same series: volumes are summed per timestamp and the close is
taken from whichever pool traded more in that candle. This prevents a migration from looking like a collapse.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sqlalchemy import text

from backend.database.session import get_engine

LAUNCH_SOURCES = ("megafilter_backfill", "new_pools")


def load_launches() -> pd.DataFrame:
    """One row per launch that has OHLCV history."""
    q = text("""
        SELECT p.id AS pool_id, p.address AS pool_address, p.name, p.dex_id, p.token_address,
               p.pool_created_at AS t0, p.discovery_source, p.monitor_status, p.selection_method,
               t.id AS token_id, t.name AS token_name, t.symbol, t.mint_authority, t.freeze_authority,
               t.onchain_checked_at
        FROM pools p
        LEFT JOIN tokens t ON t.network = p.network AND t.address = p.token_address
        WHERE p.discovery_source IN ('megafilter_backfill', 'new_pools')
          AND p.pool_created_at IS NOT NULL
          AND EXISTS (SELECT 1 FROM ohlcv_data o WHERE o.pool_id = p.id)
          -- exclude secondary pools of older tokens (scripts/validate_launches.py)
          AND NOT EXISTS (SELECT 1 FROM launch_checks c WHERE c.pool_id = p.id AND c.is_first_pool = 0)
    """)
    df = pd.read_sql(q, get_engine(), parse_dates=["t0", "onchain_checked_at"])
    if df.empty:
        return df
    chk = pd.read_sql(text("SELECT pool_id, is_first_pool FROM launch_checks"), get_engine())
    df = df.merge(chk, on="pool_id", how="left")
    df["launch_checked"] = df["is_first_pool"].notna()
    # migration continuation pools
    mig = pd.read_sql(text("""
        SELECT id AS mig_pool_id, address AS mig_pool_address, token_address, dex_id AS mig_dex_id
        FROM pools WHERE discovery_source = 'launchpad_migration'"""), get_engine())
    mig = mig.drop_duplicates("token_address")
    df = df.merge(mig, on="token_address", how="left")
    # latest token observation (graduation info) and token info (holders, as of observation)
    tobs = pd.read_sql(text("""
        SELECT o.token_id, o.observed_at AS tobs_at, o.launchpad_completed, o.graduation_pct,
               o.total_reserve_usd, o.raw
        FROM token_observations o
        JOIN (SELECT token_id, MAX(observed_at) m FROM token_observations GROUP BY token_id) x
          ON x.token_id = o.token_id AND x.m = o.observed_at"""), get_engine())
    if not tobs.empty:
        def completed_at(raw):
            import json
            r = json.loads(raw) if isinstance(raw, str) else (raw or {})
            v = (r.get("launchpad_details") or {}).get("completed_at")
            return pd.Timestamp(v).tz_localize(None) if v else pd.NaT
        tobs["graduated_at"] = tobs["raw"].map(completed_at)
        tobs = tobs.drop(columns=["raw"]).drop_duplicates("token_id")
        df = df.merge(tobs, on="token_id", how="left")
    info = pd.read_sql(text("""
        SELECT i.token_id, i.holders_count, i.top10_holder_pct, i.gt_score, i.developer_holding_pct,
               i.is_honeypot, i.observed_at AS info_at
        FROM token_info_snapshots i
        JOIN (SELECT token_id, MAX(observed_at) m FROM token_info_snapshots GROUP BY token_id) x
          ON x.token_id = i.token_id AND x.m = i.observed_at"""), get_engine())
    if not info.empty:
        df = df.merge(info.drop_duplicates("token_id"), on="token_id", how="left")
    # current pool state (latest observation of launch and migration pool)
    cur = pd.read_sql(text("""
        SELECT m.pool_id, m.reserve_usd, m.volume_h24, m.observed_at
        FROM market_observations m
        JOIN (SELECT pool_id, MAX(observed_at) mx FROM market_observations GROUP BY pool_id) x
          ON x.pool_id = m.pool_id AND x.mx = m.observed_at"""), get_engine(), parse_dates=["observed_at"])
    cur = cur.drop_duplicates("pool_id")
    df = df.merge(cur.rename(columns={"reserve_usd": "launch_reserve_now", "volume_h24": "launch_vol24_now",
                                      "observed_at": "launch_obs_at"}), on="pool_id", how="left")
    df = df.merge(cur.rename(columns={"pool_id": "mig_pool_id", "reserve_usd": "mig_reserve_now",
                                      "volume_h24": "mig_vol24_now", "observed_at": "mig_obs_at"}),
                  on="mig_pool_id", how="left")
    # token-level liquidity now: launch + migration pool (NaN only if both unknown)
    df["reserve_now"] = df[["launch_reserve_now", "mig_reserve_now"]].sum(axis=1, min_count=1)
    df["graduated"] = df.get("launchpad_completed").fillna(False).astype(bool) if "launchpad_completed" in df else False
    df["cohort"] = np.where(df["discovery_source"] == "megafilter_backfill", "historical", "live_panel")
    return df.drop_duplicates("pool_id").reset_index(drop=True)


def load_candles(aggregate: int, pool_ids: list[int] | None = None) -> pd.DataFrame:
    q = "SELECT pool_id, ts, open, high, low, close, volume_usd, fetched_at FROM ohlcv_data WHERE aggregate = :agg"
    df = pd.read_sql(text(q), get_engine(), params={"agg": aggregate}, parse_dates=["ts", "fetched_at"])
    if pool_ids is not None:
        df = df[df.pool_id.isin(pool_ids)]
    return df


def stitch(launches: pd.DataFrame, candles: pd.DataFrame) -> dict[int, pd.DataFrame]:
    """Return {launch pool_id: DataFrame indexed by ts with open/high/low/close/volume_usd}, stitched across
    the launch pool and its migration pool."""
    by_pool = {pid: g.drop(columns="pool_id").set_index("ts").sort_index() for pid, g in candles.groupby("pool_id")}
    out: dict[int, pd.DataFrame] = {}
    for r in launches.itertuples():
        parts = [by_pool[p] for p in (r.pool_id, getattr(r, "mig_pool_id", None))
                 if p is not None and not pd.isna(p) and int(p) in by_pool]
        if not parts:
            continue
        if len(parts) == 1:
            s = parts[0].copy()
        else:
            a, b = parts
            allc = pd.concat([a.assign(_src=0), b.assign(_src=1)])
            vol = allc.groupby(level=0)["volume_usd"].sum(min_count=1)
            dom = allc.sort_values("volume_usd", ascending=False, na_position="last")
            dom = dom[~dom.index.duplicated(keep="first")].sort_index()
            s = dom[["open", "high", "low", "close", "fetched_at"]].copy()
            s["volume_usd"] = vol
        out[int(r.pool_id)] = s.sort_index()
    return out


def load_panel_observations(pool_ids: list[int] | None = None) -> pd.DataFrame:
    q = text("""SELECT pool_id, observed_at, pool_age_seconds, reserve_usd, volume_m5, volume_h1, volume_h24,
                       base_token_price_usd, price_change_m5, buys_m5, sells_m5, buyers_m5, sellers_m5,
                       buys_h1, sells_h1, endpoint
                FROM market_observations WHERE endpoint IN ('pools_multi', 'new_pools')""")
    df = pd.read_sql(q, get_engine(), parse_dates=["observed_at"])
    if pool_ids is not None:
        df = df[df.pool_id.isin(pool_ids)]
    return df.sort_values(["pool_id", "observed_at"])
