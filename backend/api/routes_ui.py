"""Interactive-UI endpoints: market table, filtered cohort, live charts, search, clusters, liquidity, anomalies.

Provenance rules carried into every payload:
- `source: "coingecko_live"` means fetched from the CoinGecko on-chain API during this request (cached <= 60 s);
- `source: "stored"` means read from SOLSCOPE's database, with its own `as_of` timestamp;
- nothing is interpolated or synthesised. Missing values are returned as null.
"""
from __future__ import annotations

import json
import math
import threading
import time
from functools import lru_cache

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import text

from backend.analytics.dataset import stitch
from backend.analytics.liquidity import split_graduations
from backend.analytics.pipeline import SUMMARY_PATH
from backend.analytics.profile import bundle, find_launch
from backend.api.routes import _records, _row, _summary, launches_df, token as token_profile
from backend.config import get_settings
from backend.database.session import data_now, get_engine, session, utcnow
from backend.services.coingecko import CoinGeckoOnchain
from backend.services.parsing import (is_solana_address, parse_ohlcv, parse_observation, parse_pool,
                                      parse_token_observation, parse_trades)

router = APIRouter(prefix="/api")

# ------------------------------------------------------------------------------------------- shared helpers
_cg_lock = threading.Lock()
_cg: CoinGeckoOnchain | None = None
_cache: dict[tuple, tuple[float, object]] = {}
LIVE_TTL = 60
UI_RPM = 60  # the API process shares the key with the collector and backfill


def cg() -> CoinGeckoOnchain:
    global _cg
    with _cg_lock:
        if _cg is None:
            s = get_settings()
            _cg = CoinGeckoOnchain(s, usage_label=f"{s.source_label}:ui", rpm=UI_RPM)
        return _cg


def cached(key: tuple, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def _f(v):
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _minute_bucket(n: int = 2) -> int:
    return int(time.time() // (60 * n))


def _summary_mtime() -> float:
    return SUMMARY_PATH.stat().st_mtime if SUMMARY_PATH.exists() else 0.0


# ------------------------------------------------------------------------------------------- market table
@lru_cache(maxsize=2)
def _snapshots(bucket: int) -> pd.DataFrame:
    """Latest CoinGecko pool snapshot per pool (any endpoint)."""
    q = text("""
        WITH m AS (
          SELECT pool_id, observed_at, endpoint, base_token_price_usd AS price, reserve_usd, fdv_usd, market_cap_usd,
                 volume_h24, price_change_h1, price_change_h24, buys_h24, sells_h24,
                 ROW_NUMBER() OVER (PARTITION BY pool_id ORDER BY observed_at DESC) AS rn
          FROM market_observations)
        SELECT * FROM m WHERE rn = 1""")
    return pd.read_sql(q, get_engine(), parse_dates=["observed_at"]).drop(columns="rn")


@lru_cache(maxsize=2)
def _market_table(mtime: float, bucket: int) -> pd.DataFrame:
    """Analysed launches (the research cohort) with their latest snapshot."""
    return _with_snapshots(launches_df().copy())


@lru_cache(maxsize=2)
def _panel_table(mtime: float, bucket: int) -> pd.DataFrame:
    """Live-panel launches with their latest snapshot. Behaviour columns are null: those are computed per token on
    request, not in bulk, so the table never shows a value that was not calculated."""
    base = launches_df()
    p = pd.read_sql(text("""
        SELECT p.id AS pool_id, p.address AS pool_address, p.name, p.dex_id, p.token_address,
               p.pool_created_at AS created_at, p.discovery_source
        FROM pools p
        WHERE p.monitor_status = 'monitored' AND p.discovery_source = 'new_pools'"""), get_engine(), parse_dates=["created_at"])
    names = pd.read_sql(text("SELECT address AS token_address, symbol, name AS token_name FROM tokens"), get_engine())
    p = p.merge(names.drop_duplicates("token_address"), on="token_address", how="left")  # faster than an unindexed SQL join
    p = p[~p.pool_id.isin(base.pool_id)].drop_duplicates("pool_id").reindex(columns=base.columns)
    p["cohort"] = "live_panel"
    return _with_snapshots(p)


def _with_snapshots(df: pd.DataFrame) -> pd.DataFrame:
    with session() as s:
        mig = pd.DataFrame(s.execute(text("""
            SELECT l.id AS pool_id, m.id AS mig_pool_id FROM pools l
            JOIN pools m ON m.token_address = l.token_address AND m.discovery_source = 'launchpad_migration'
            WHERE l.discovery_source != 'launchpad_migration'""")).mappings().all())
        toks = pd.DataFrame(s.execute(text("SELECT address AS token_address, image_url FROM tokens")).mappings().all())
        an = pd.DataFrame(s.execute(text("SELECT pool_id, COUNT(*) AS n_anomalies FROM anomaly_events GROUP BY pool_id"))
                          .mappings().all())
        vol = pd.DataFrame(s.execute(text("""SELECT pool_id, features FROM token_features WHERE feature_window='6h'"""))
                           .mappings().all())
    if len(mig):
        mig = mig.drop_duplicates("pool_id")
        df = df.merge(mig, on="pool_id", how="left")
    else:
        df["mig_pool_id"] = np.nan
    snap = _snapshots(_minute_bucket())
    snap_launch = snap.add_prefix("l_").rename(columns={"l_pool_id": "pool_id"})
    snap_mig = snap.add_prefix("m_").rename(columns={"m_pool_id": "mig_pool_id"})
    df = df.merge(snap_launch, on="pool_id", how="left")
    df = df.merge(snap_mig, on="mig_pool_id", how="left")
    use_mig = df["m_observed_at"].notna() & (df["m_observed_at"] >= df["l_observed_at"].fillna(pd.Timestamp(0)))
    for col in ("observed_at", "price", "reserve_usd", "fdv_usd", "market_cap_usd", "volume_h24", "price_change_h1",
                "price_change_h24", "buys_h24", "sells_h24"):
        df[col] = np.where(use_mig, df[f"m_{col}"], df[f"l_{col}"])
    df["active_pool"] = np.where(use_mig, "migration", "launch")
    df = df.drop(columns=[c for c in df.columns if c.startswith(("l_", "m_"))])
    df["observed_at"] = pd.to_datetime(df["observed_at"])
    if len(toks):
        df = df.merge(toks.drop_duplicates("token_address"), on="token_address", how="left")
    if "image_url" not in df:
        df["image_url"] = None
    df["image_url"] = df["image_url"].where(~df["image_url"].fillna("").str.contains("missing"), None)
    df["n_anomalies"] = df["pool_id"].map(an.set_index("pool_id")["n_anomalies"] if len(an) else {}).fillna(0).astype(int)
    f6 = vol.set_index("pool_id")["features"].map(lambda x: json.loads(x) if isinstance(x, str) else (x or {})) if len(vol) else {}
    df["volatility"] = df["pool_id"].map(lambda p: (f6.get(p) or {}).get("volatility") if len(vol) else None)
    now = pd.Timestamp(data_now())
    df["age_h"] = (now - df["created_at"]) / pd.Timedelta(hours=1)
    return df


def market_table() -> pd.DataFrame:
    if launches_df().empty:  # fresh install: say what to do instead of failing on empty joins
        raise HTTPException(503, "This database has no analysed launches yet. Run `python -m scripts.backfill_history "
                                 "--launches 200`, then `python -m scripts.run_analysis`.")
    return _market_table(_summary_mtime(), _minute_bucket())


def all_tokens_table() -> pd.DataFrame:
    """Research cohort + live panel, for browsing, search and comparison. Cohort statistics use market_table()."""
    full = market_table()  # raises a helpful 503 on an empty database
    return _all_tokens(_summary_mtime(), _minute_bucket()) if len(full) else full


@lru_cache(maxsize=2)
def _all_tokens(mtime: float, bucket: int) -> pd.DataFrame:
    full, panel = _market_table(mtime, bucket), _panel_table(mtime, bucket)
    if panel.empty:
        return full
    recs = full.to_dict("list")
    for c in full.columns:
        recs[c] += panel[c].tolist()
    out = pd.DataFrame(recs)
    for c in ("created_at", "observed_at"):
        out[c] = pd.to_datetime(out[c])
    for c in TABLE_SORTS - {"created_at", "symbol"}:
        out[c] = pd.to_numeric(out[c], errors="coerce")
    return out


def apply_filters(df: pd.DataFrame, *, search=None, cluster=None, cohort=None, dex=None, liq_min=None, liq_max=None,
                  vol_min=None, age_min_h=None, age_max_h=None, anomaly=None, launched_within_h=None,
                  tokens=None) -> pd.DataFrame:
    if search:
        q = search.strip().lower()
        df = df[df.pool_address.str.lower().eq(q) | df.token_address.str.lower().eq(q)
                | df.name.fillna("").str.lower().str.contains(q, regex=False)
                | df.symbol.fillna("").str.lower().str.contains(q, regex=False)
                | df.token_name.fillna("").str.lower().str.contains(q, regex=False)]
    if cluster:
        df = df[df.cluster_label.isin(cluster.split("|"))]
    if cohort:
        df = df[df.cohort == cohort]
    if dex:
        df = df[df.dex_id.isin(dex.split("|"))]
    if liq_min is not None:
        df = df[df.reserve_usd >= liq_min]
    if liq_max is not None:
        df = df[df.reserve_usd <= liq_max]
    if vol_min is not None:
        df = df[df.early_volume_usd >= vol_min]
    if age_min_h is not None:
        df = df[df.age_h >= age_min_h]
    if age_max_h is not None:
        df = df[df.age_h <= age_max_h]
    if launched_within_h is not None:
        df = df[df.age_h <= launched_within_h]
    if anomaly == "flagged":
        df = df[df.n_anomalies > 0]
    elif anomaly == "none":
        df = df[df.n_anomalies == 0]
    if tokens:
        want = set(tokens.split(","))
        df = df[df.token_address.isin(want) | df.pool_address.isin(want)]
    return df


def sparklines(pool_ids: list[int], mig: dict[int, int], points: int = 36) -> dict[int, list[float]]:
    ids = list({*pool_ids, *[m for m in mig.values() if m]})
    if not ids:
        return {}
    with session() as s:
        rows = s.execute(text(f"SELECT pool_id, ts, close FROM ohlcv_data WHERE aggregate = 15 AND pool_id IN "
                              f"({','.join(str(int(i)) for i in ids)}) ORDER BY ts")).all()
    back = {m: p for p, m in mig.items() if m}
    by: dict[int, list[float]] = {}
    for pid, _, c in rows:
        if c is not None:
            by.setdefault(back.get(pid, pid), []).append(float(c))
    out = {}
    for pid, vals in by.items():
        if len(vals) > points:
            idx = np.linspace(0, len(vals) - 1, points).round().astype(int)
            vals = [vals[i] for i in idx]
        out[pid] = vals
    return out


TABLE_SORTS = {"created_at", "price", "reserve_usd", "volume_h24", "price_change_h24", "fdv_usd", "market_cap_usd",
               "early_volume_usd", "score", "duration_hours", "age_h", "n_anomalies", "symbol"}


@router.get("/market")
def market(search: str | None = None, cluster: str | None = None, cohort: str | None = None, dex: str | None = None,
           liq_min: float | None = None, liq_max: float | None = None, vol_min: float | None = None,
           age_min_h: float | None = None, age_max_h: float | None = None, anomaly: str | None = None,
           tokens: str | None = None, sort: str = "created_at", desc: bool = True,
           page: int = Query(1, ge=1), size: int = Query(25, ge=5, le=200)):
    full = all_tokens_table()
    df = apply_filters(full, search=search, cluster=cluster, cohort=cohort, dex=dex, liq_min=liq_min,
                       liq_max=liq_max, vol_min=vol_min, age_min_h=age_min_h, age_max_h=age_max_h, anomaly=anomaly,
                       tokens=tokens)
    if sort not in TABLE_SORTS:
        raise HTTPException(400, f"sort must be one of {sorted(TABLE_SORTS)}")
    df = df.sort_values(sort, ascending=not desc, na_position="last")
    total = len(df)
    pg = df.iloc[(page - 1) * size: page * size]
    mig = {int(r.pool_id): (int(r.mig_pool_id) if pd.notna(r.mig_pool_id) else None) for r in pg.itertuples()}
    sp = sparklines(list(mig), mig)
    rows = _records(pg.drop(columns=["mig_pool_id"], errors="ignore"))
    for r in rows:
        r["spark"] = sp.get(r["pool_id"], [])
    return {"total": total, "page": page, "size": size, "rows": rows,
            "facets": {"clusters": sorted(full.cluster_label.dropna().unique().tolist()),
                       "dex": full.dex_id.value_counts().head(12).index.tolist()},
            "snapshot_note": "Price, liquidity, FDV, 24h volume and 24h change are the latest CoinGecko pool snapshot "
                             "SOLSCOPE stored for each launch (see observed_at). Sparklines are stored 15-minute closes. "
                             "Live-panel launches are not scored in bulk: open one to analyse its behaviour."}


# ------------------------------------------------------------------------------------------- filtered cohort overview
def km(durations: np.ndarray, events: np.ndarray) -> list[dict]:
    """Kaplan–Meier product-limit estimate."""
    if len(durations) == 0:
        return []
    order = np.argsort(durations)
    d, e = durations[order], events[order].astype(bool)
    times = np.unique(d[e])
    s, out = 1.0, [{"t": 0.0, "s": 1.0, "n": int(len(d))}]
    for t in times:
        at_risk = int((d >= t).sum())
        deaths = int(((d == t) & e).sum())
        if at_risk:
            s *= 1 - deaths / at_risk
        out.append({"t": float(t), "s": float(s), "n": at_risk})
    return out


def s_at(curve: list[dict], t: float) -> float | None:
    if not curve:
        return None
    v = curve[0]["s"]
    for p in curve:
        if p["t"] <= t:
            v = p["s"]
        else:
            break
    return v


def _liquidity_outliers() -> dict | None:
    """Full-cohort composition check of the largest reserves (scripts/liquidity_outliers.py), or None if never run."""
    f = SUMMARY_PATH.parent / "liquidity_outliers.json"
    if not f.exists():
        return None
    d = json.loads(f.read_text(encoding="utf-8"))
    return {**d["headline"], "cohort_launches": d["cohort_launches"], "generated_at": d["generated_at"], "source": d["source"]}


@router.get("/cohort")
def cohort(cluster: str | None = None, cohort: str | None = None, dex: str | None = None,
           liq_min: float | None = None, vol_min: float | None = None, anomaly: str | None = None,
           launched_within_h: float | None = None):
    full = market_table()
    df = apply_filters(full, cluster=cluster, cohort=cohort, dex=dex, liq_min=liq_min, vol_min=vol_min, anomaly=anomaly,
                       launched_within_h=launched_within_h)
    n = len(df)
    sv = df.dropna(subset=["duration_hours", "event_observed"])
    curve = km(sv.duration_hours.to_numpy(float), sv.event_observed.to_numpy(float))
    if len(curve) > 400:  # keep the curve light; every step in the first hour is kept
        early = [p for p in curve if p["t"] <= 1]
        late = [p for p in curve if p["t"] > 1]
        curve = early + late[::max(1, len(late) // 300)] + [curve[-1]]
    ev = df.early_volume_usd.dropna()
    bins = np.arange(0, 7.01, 7 / 28)
    hist, _ = np.histogram(np.log10(ev.clip(lower=1)), bins=bins)
    per_day = (df.assign(day=df.created_at.dt.strftime("%Y-%m-%d")).groupby(["day"]).size().reset_index(name="n"))
    clusters = (df.groupby("cluster_label", dropna=True)
                .agg(n=("pool_id", "size"), cluster_id=("cluster_id", "first"), dormant_share=("event_observed", "mean"),
                     median_active_hours=("duration_hours", "median"), median_liquidity=("reserve_usd", "median"),
                     median_early_volume=("early_volume_usd", "median")).reset_index())
    with session() as s:
        hour = (pd.Timestamp(data_now()) - pd.Timedelta(hours=1)).to_pydatetime()
        new_1h = s.scalar(text("SELECT COUNT(*) FROM pools WHERE discovery_source='new_pools' AND discovered_at >= :h"),
                          {"h": hour})
        monitored = s.scalar(text("SELECT COUNT(*) FROM pools WHERE monitor_status='monitored'"))
    det = liquidity_events(threshold=0.5, min_base=1000, within_h=None)
    return {
        "filters": {"cluster": cluster, "cohort": cohort, "dex": dex, "liq_min": liq_min, "vol_min": vol_min,
                    "anomaly": anomaly, "launched_within_h": launched_within_h},
        "n": n, "n_total": int(len(full)),
        "tiles": {
            "launches": n,
            "active_6h_share": float((df.early_volume_usd >= 100).mean()) if n else None,
            "s_1h": s_at(curve, 1), "s_6h": s_at(curve, 6), "s_24h": s_at(curve, 24),
            "median_active_h": float(sv.duration_hours.median()) if len(sv) else None,
            "total_liquidity": _f(df.reserve_usd.sum()) if n else None,
            "median_liquidity": _f(df.reserve_usd.median()) if n else None,
            "total_volume_h24": _f(df.volume_h24.sum()) if n else None,
            "flagged_launches": int((df.n_anomalies > 0).sum()),
            "monitored": int(monitored or 0), "new_pools_1h": int(new_1h or 0),
            "liquidity_deterioration_events": len(det["events"]),
            "snapshot_range": [str(df.observed_at.min()) if n else None, str(df.observed_at.max()) if n else None],
        },
        "liquidity_outliers": _liquidity_outliers(),
        "km": curve, "km_n": int(len(sv)), "km_events": int(sv.event_observed.sum()) if len(sv) else 0,
        "km_median_h": next((p["t"] for p in curve if p["s"] <= 0.5), None),
        "volume_hist": [{"lo": float(bins[i]), "hi": float(bins[i + 1]), "n": int(h)} for i, h in enumerate(hist)],
        "per_day": _records(per_day),
        "dex_mix": _records(df.dex_id.value_counts().head(8).rename_axis("dex").reset_index(name="n")),
        "clusters": _records(clusters),
    }


# ------------------------------------------------------------------------------------------- search & notifications
@router.get("/search")
def search(q: str, limit: int = Query(8, le=20)):
    q = q.strip()
    if len(q) < 2:
        return {"results": []}
    df = market_table()
    ql = q.lower()
    exact = df[df.token_address.str.lower().eq(ql) | df.pool_address.str.lower().eq(ql)]
    sym = df[df.symbol.fillna("").str.lower().eq(ql)]
    part = df[df.symbol.fillna("").str.lower().str.startswith(ql) | df.token_name.fillna("").str.lower().str.contains(ql, regex=False)
              | df.token_address.str.lower().str.startswith(ql) | df.pool_address.str.lower().str.startswith(ql)]
    hits = pd.concat([exact, sym, part]).drop_duplicates("pool_id")
    hits = hits.assign(_r=hits.reserve_usd.fillna(-1)).sort_values("_r", ascending=False).head(limit)
    res = [{"kind": "launch", "symbol": r.symbol, "name": r.token_name, "token_address": r.token_address,
            "pool_address": r.pool_address, "dex_id": r.dex_id, "image_url": r.image_url, "reserve_usd": _f(r.reserve_usd),
            "cluster_label": r.cluster_label, "matched": "address" if r.pool_id in set(exact.pool_id) else "name/symbol"}
           for r in hits.itertuples()]
    if len(res) < limit:  # tokens SOLSCOPE has seen but not featured (e.g. live census)
        with session() as s:
            more = s.execute(text("""SELECT t.address, t.symbol, t.name, t.image_url FROM tokens t
                WHERE lower(t.symbol) LIKE :p OR lower(t.name) LIKE :c OR t.address = :a LIMIT :n"""),
                             {"p": f"{ql}%", "c": f"%{ql}%", "a": q, "n": limit}).all()
        seen = {r["token_address"] for r in res}
        for a, sy, nm, img in more:
            if a not in seen and len(res) < limit:
                res.append({"kind": "token", "symbol": sy, "name": nm, "token_address": a, "image_url": img,
                            "matched": "census"})
    live = is_solana_address(q) and not any(r["token_address"] == q or r.get("pool_address") == q for r in res)
    return {"results": res, "offer_live": live}


@router.get("/notifications")
def notifications(limit: int = Query(20, le=100)):
    with session() as s:
        an = s.execute(text("""
            SELECT a.id, a.detected_at, a.observation_ts, a.method, a.reason, p.name, p.token_address
            FROM anomaly_events a JOIN pools p ON p.id = a.pool_id
            ORDER BY a.detected_at DESC, a.observation_ts DESC LIMIT :n"""), {"n": limit}).mappings().all()
        new = s.execute(text("""
            SELECT p.address, p.name, p.token_address, p.discovered_at, p.monitor_status FROM pools p
            WHERE p.discovery_source = 'new_pools' AND p.monitor_status = 'monitored'
            ORDER BY p.discovered_at DESC LIMIT :n"""), {"n": limit}).mappings().all()
        last = s.scalar(text("SELECT MAX(observed_at) FROM market_observations"))
    items = ([{"kind": "anomaly", "ts": str(r["detected_at"]), "title": f"{r['name']}: {r['method']}",
               "body": r["reason"], "token_address": r["token_address"], "anomaly_id": r["id"]} for r in an]
             + [{"kind": "panel", "ts": str(r["discovered_at"]), "title": f"{r['name']} joined the live panel",
                 "body": "Randomly sampled into SOLSCOPE's monitored panel; snapshots follow on a fixed schedule.",
                 "token_address": r["token_address"]} for r in new])
    items.sort(key=lambda x: x["ts"], reverse=True)
    return {"items": items[:limit], "last_observation_at": str(last) if last else None}


# ------------------------------------------------------------------------------------------- token: live market & chart
def _resolve(address: str) -> dict:
    """Mint, launch pool, migration pool (if any) and creation time."""
    if not is_solana_address(address):
        raise HTTPException(400, "Not a valid Solana address")
    p = find_launch(address)
    if p is not None and p.pool_created_at is not None:
        with session() as s:
            mig = s.execute(text("SELECT id, address, pool_created_at FROM pools WHERE token_address=:t AND "
                                 "discovery_source='launchpad_migration' ORDER BY pool_created_at LIMIT 1"),
                            {"t": p.token_address}).first()
        return {"mint": p.token_address, "launch_pool": p.address, "launch_pool_id": p.id,
                "mig_pool": mig[1] if mig else None, "mig_pool_id": mig[0] if mig else None,
                "graduated_at": pd.Timestamp(mig[2]) if mig and mig[2] else None,
                "created_at": pd.Timestamp(p.pool_created_at), "in_db": True}

    def live():
        c = cg()
        try:
            tp = c.token_pools("solana", address)
            mint = address
        except Exception:
            pp = parse_pool(c.pool("solana", address)["data"])
            from backend.services.collector import subject_token
            mint = subject_token(pp["base_token_address"], pp["quote_token_address"])
            tp = c.token_pools("solana", mint)
        pools = [parse_pool(x) for x in tp.get("data") or []]
        if not pools:
            raise HTTPException(404, "CoinGecko lists no Solana pools for this token")
        first = min((x for x in pools if x["pool_created_at"]), key=lambda x: x["pool_created_at"], default=pools[0])
        top = pools[0]  # token_pools is ordered by liquidity
        return {"mint": mint, "launch_pool": first["address"], "launch_pool_id": None,
                "mig_pool": top["address"] if top["address"] != first["address"] else None, "mig_pool_id": None,
                "created_at": pd.Timestamp(first["pool_created_at"]), "in_db": False}
    return cached(("resolve", address), 600, live)


TF = {  # label -> (resolution minutes, cg timeframe, aggregate, span hours)
    "1h": (1, "minute", 1, 1), "24h": (5, "minute", 5, 24), "7d": (15, "minute", 15, 168),
    "14d": (60, "hour", 1, 336), "30d": (240, "hour", 4, 720), "90d": (720, "hour", 12, 2160),
    "1y": (1440, "day", 1, 8760),
}
RES = [(1, "minute", 1), (5, "minute", 5), (15, "minute", 15), (60, "hour", 1), (240, "hour", 4), (720, "hour", 12),
       (1440, "day", 1)]


def _tf_params(tf: str, age_h: float):
    if tf == "all":
        span = max(age_h, 1 / 60)
        for res, frame, agg in RES:
            if span * 60 / res <= 1000:
                return res, frame, agg, span
        return 1440, "day", 1, span
    if tf not in TF:
        raise HTTPException(400, f"tf must be one of {list(TF) + ['all']}")
    return TF[tf]


def _stored_candles(r: dict, span_h: float, res_min: int) -> pd.DataFrame | None:
    ids = [i for i in (r["launch_pool_id"], r["mig_pool_id"]) if i]
    if not ids:
        return None
    agg = 1 if res_min < 15 else 15
    with session() as s:
        rows = s.execute(text(f"SELECT pool_id, ts, open, high, low, close, volume_usd, fetched_at FROM ohlcv_data "
                              f"WHERE aggregate=:a AND pool_id IN ({','.join(map(str, ids))})"), {"a": agg}).mappings().all()
    if not rows:
        return None
    c = pd.DataFrame(rows)
    c["ts"] = pd.to_datetime(c["ts"])
    st = stitch(pd.DataFrame([{"pool_id": ids[0], "mig_pool_id": ids[1] if len(ids) > 1 else None}]), c).get(ids[0])
    if st is None or st.empty:
        return None
    st = st[st.index >= pd.Timestamp(utcnow()) - pd.Timedelta(hours=span_h)]
    if res_min > agg:  # resample stored candles to the requested resolution
        st = st.resample(f"{res_min}min").agg({"open": "first", "high": "max", "low": "min", "close": "last",
                                               "volume_usd": "sum"}).dropna(subset=["close"])
    return st


@router.get("/token/{address}/chart")
def token_chart(address: str, tf: str = "24h"):
    r = _resolve(address)
    now = pd.Timestamp(utcnow())
    age_h = (now - r["created_at"]) / pd.Timedelta(hours=1)
    res, frame, agg, span = _tf_params(tf.lower(), age_h)
    limit = int(min(1000, math.ceil(span * 60 / res) + 2))

    def fetch():
        frames = []
        pools = [(1, r["launch_pool"])] + ([(2, r["mig_pool"])] if r["mig_pool"] else [])
        for pid, addr in pools:
            o = parse_ohlcv(cg().ohlcv("solana", addr, frame, agg, limit, token=r["mint"]))
            frames += [{"pool_id": pid, **x, "fetched_at": now} for x in o]
        if not frames:
            return None
        st = stitch(pd.DataFrame([{"pool_id": 1, "mig_pool_id": 2 if r["mig_pool"] else None}]), pd.DataFrame(frames)).get(1)
        return st
    source, err = "coingecko_live", None
    try:
        st = cached(("chart", address, tf, res), LIVE_TTL, fetch)
    except Exception as e:  # API failure only -> stored candles for the same window, clearly labelled
        st, err, source = _stored_candles(r, span, res), str(e)[:200], "stored"
    if st is not None and len(st):
        st = st[st.index >= now - pd.Timedelta(hours=span)]
    candles = [] if st is None else [
        {"t": int(ts.timestamp()), "o": _f(x.open), "h": _f(x.high), "l": _f(x.low), "c": _f(x.close), "v": _f(x.volume_usd)}
        for ts, x in st.iterrows() if _f(x.close) is not None]
    return {"tf": tf, "resolution_min": res, "span_h": span, "age_h": age_h, "source": source, "error": err,
            "fetched_at": now.isoformat() + "Z", "candles": candles,
            "note": None if candles else ("No trades in this window. CoinGecko returns no candles for intervals without "
                                          "trades; try a longer timeframe or ALL.")}


def _db_market(r: dict) -> dict | None:
    ids = [i for i in (r.get("mig_pool_id"), r.get("launch_pool_id")) if i]
    if not ids:
        return None
    with session() as s:
        row = s.execute(text(f"""SELECT * FROM market_observations WHERE pool_id IN ({','.join(map(str, ids))})
                                 ORDER BY observed_at DESC LIMIT 1""")).mappings().first()
        tok = s.execute(text("""SELECT o.* FROM token_observations o JOIN tokens t ON t.id = o.token_id
                                WHERE t.address=:a ORDER BY o.observed_at DESC LIMIT 1"""), {"a": r["mint"]}).mappings().first()
    if row is None:
        return None
    d = _row(row)
    return {"as_of": d["observed_at"], "price_usd": (tok or {}).get("price_usd") or d.get("base_token_price_usd"),
            "fdv_usd": (tok or {}).get("fdv_usd") or d.get("fdv_usd"),
            "market_cap_usd": (tok or {}).get("market_cap_usd") or d.get("market_cap_usd"),
            "reserve_usd": d.get("reserve_usd"),
            "volume": {w: d.get(f"volume_{w}") for w in ("m5", "h1", "h6", "h24")},
            "price_change": {w: d.get(f"price_change_{w}") for w in ("m5", "h1", "h6", "h24")},
            "txns": {w: {k: d.get(f"{k}_{w}") for k in ("buys", "sells", "buyers", "sellers")} for w in ("m5", "h1", "h24")}}


def _liquidity_series(r: dict) -> list[dict]:
    ids = [i for i in (r.get("launch_pool_id"), r.get("mig_pool_id")) if i]
    if not ids:
        return []
    with session() as s:
        rows = s.execute(text(f"""SELECT pool_id, observed_at, reserve_usd, volume_h24, base_token_price_usd AS price
                                  FROM market_observations WHERE pool_id IN ({','.join(map(str, ids))})
                                  AND reserve_usd IS NOT NULL ORDER BY observed_at""")).mappings().all()
    grad = r.get("graduated_at")  # from here on the migration pool holds the liquidity
    return [{"t": int(pd.Timestamp(x["observed_at"]).timestamp()), "pool": "migration" if x["pool_id"] == r.get("mig_pool_id")
             else "launch", "superseded": bool(grad is not None and x["pool_id"] == r["launch_pool_id"]
                                               and pd.Timestamp(x["observed_at"]) >= grad), "reserve_usd": x["reserve_usd"], "volume_h24": x["volume_h24"], "price": x["price"]} for x in rows]


@router.get("/token/{address}/market")
def token_market(address: str):
    r = _resolve(address)

    def fetch():
        c = cg()
        tp = c.token_pools("solana", r["mint"])
        pools = []
        for x in tp.get("data") or []:
            o, pp = parse_observation(x), parse_pool(x)
            pools.append({**pp, "pool_created_at": pp["pool_created_at"].isoformat() if pp["pool_created_at"] else None,
                          **{k: o.get(k) for k in ("reserve_usd", "volume_h24", "price_change_h24", "base_token_price_usd")}})
        top = (tp.get("data") or [None])[0]
        tok = (c.tokens_multi("solana", [r["mint"]]).get("data") or [{}])[0]
        ta = tok.get("attributes", {})
        to = parse_token_observation(tok) if tok else {}
        o = parse_observation(top) if top else {}
        return {"source": "coingecko_live", "as_of": utcnow().isoformat() + "Z",
                "name": ta.get("name"), "symbol": ta.get("symbol"), "image_url": ta.get("image_url"),
                "price_usd": to.get("price_usd") or o.get("base_token_price_usd"),
                "fdv_usd": to.get("fdv_usd"), "market_cap_usd": to.get("market_cap_usd"),
                "total_supply": _f(ta.get("normalized_total_supply")),
                "reserve_usd": sum((p["reserve_usd"] or 0) for p in pools) or to.get("total_reserve_usd"),
                "volume": {w: o.get(f"volume_{w}") for w in ("m5", "h1", "h6", "h24")},
                "price_change": {w: o.get(f"price_change_{w}") for w in ("m5", "h1", "h6", "h24")},
                "txns": {w: {k: o.get(f"{k}_{w}") for k in ("buys", "sells", "buyers", "sellers")} for w in ("m5", "h1", "h24")},
                "pools": pools, "top_pool": pools[0]["address"] if pools else None}
    try:
        m = cached(("market", r["mint"]), LIVE_TTL, fetch)
    except Exception as e:
        m = _db_market(r)
        if m is None:
            raise HTTPException(502, f"CoinGecko unavailable and no stored snapshot: {str(e)[:150]}")
        m = {**m, "source": "stored", "error": str(e)[:200], "pools": []}
    return {**m, "mint": r["mint"], "launch_pool": r["launch_pool"], "migration_pool": r["mig_pool"],
            "created_at": r["created_at"].isoformat(), "in_db": r["in_db"],
            "age_h": (pd.Timestamp(utcnow()) - r["created_at"]) / pd.Timedelta(hours=1),
            "liquidity_series": _liquidity_series(r)}


@router.get("/token/{address}/trades")
def token_trades(address: str):
    r = _resolve(address)
    hit = _cache.get(("market", r["mint"]))
    active = ((hit[1] if hit else None) or {}).get("top_pool") or r["mig_pool"] or r["launch_pool"]

    def fetch():
        return [{**t, "block_timestamp": t["block_timestamp"].isoformat() if t["block_timestamp"] else None}
                for t in parse_trades(cg().trades("solana", active))]
    try:
        rows, source = cached(("trades", active), LIVE_TTL, fetch), "coingecko_live"
    except Exception:
        rows, source = [], "stored"
    if not rows and r.get("launch_pool_id"):
        ids = [i for i in (r["launch_pool_id"], r["mig_pool_id"]) if i]
        with session() as s:
            rows = [_row(x) for x in s.execute(text(f"""SELECT block_timestamp, kind, volume_usd, price_usd, tx_hash,
                     tx_from_address FROM trade_observations WHERE pool_id IN ({','.join(map(str, ids))})
                     ORDER BY block_timestamp DESC LIMIT 300""")).mappings().all()]
        source = "stored" if rows else source
    return {"pool": active, "source": source, "trades": rows,
            "note": "CoinGecko returns up to the 300 most recent trades from the last 24 hours."}


# ------------------------------------------------------------------------------------------- behaviour intelligence
RADAR_AXES = [  # (key, label, source feature, invert, description)
    ("depth", "Early volume depth", "early_volume_usd", False, "First-6h USD volume, percentile"),
    ("activity", "Trading activity", "active_share", False, "Share of first-6h minutes with trades"),
    ("consistency", "Volume consistency", "volume_cv", True, "Inverse of volume burstiness (coefficient of variation)"),
    ("volatility", "Price volatility", "volatility", False, "1-minute return volatility (higher = more volatile)"),
    ("resilience", "Price resilience", "max_drawdown", True, "Inverse of maximum drawdown in the first 6h"),
    ("late", "Late-window activity", "fade_share", True, "Inverse of quiet time before the 6h mark"),
    ("liquidity", "Liquidity depth", "reserve_usd", False, "Latest stored CoinGecko pool liquidity, percentile"),
]


@lru_cache(maxsize=2)
def _radar_ref(mtime: float, bucket: int) -> pd.DataFrame:
    df = market_table()
    with session() as s:
        f = pd.DataFrame(s.execute(text("SELECT pool_id, features FROM token_features WHERE feature_window='6h'"))
                         .mappings().all())
    f6 = pd.DataFrame([{"pool_id": p, **(json.loads(x) if isinstance(x, str) else x)} for p, x in zip(f.pool_id, f.features)])
    keep = [c for c in ("pool_id", "volume_cv", "fade_share") if c in f6.columns]
    ref = df.merge(f6[keep], on="pool_id", how="left")
    ref = ref[ref.early_volume_usd >= 100].copy()  # the active cohort, as in the fingerprint model
    for key, _, col, inv, _ in RADAR_AXES:
        pctl = ref[col].rank(pct=True)
        ref[key] = (1 - pctl if inv else pctl) * 100
    return ref


def _radar_live(address: str, ref: pd.DataFrame) -> dict:
    """Percentile-rank a token that is outside the stored cohort against it, from its own first-6h features."""
    try:
        p = token_profile(address)
    except HTTPException as e:
        return {"address": address, "error": str(e.detail)}
    f6 = p["features"].get("6h")
    if not f6:
        return {"address": address, "error": p["analysis"]["reason"] or "No first-6h analysis for this token."}
    vol = _f(f6.get("total_volume_usd")) or 0.0
    if vol < 100:
        return {"address": address, "error": f"This token traded ${vol:,.0f} in its first 6 hours. The radar needs at least $100."}
    try:
        reserve = token_market(address).get("reserve_usd")
    except HTTPException:
        reserve = None
    vals = {}
    for key, _, col, inv, _ in RADAR_AXES:
        v = _f({"early_volume_usd": vol, "reserve_usd": reserve}.get(col, f6.get(col)))
        base = ref[col].dropna()
        pctl = None if v is None or base.empty else float((base <= v).mean())
        vals[key] = None if pctl is None else (1 - pctl if inv else pctl) * 100
    return {"address": p["token"]["address"], "symbol": p["token"]["symbol"],
            "cluster_label": p["fingerprint"].get("cluster_label"), "values": vals}


@router.get("/radar")
def radar(ids: str = ""):
    ref = _radar_ref(_summary_mtime(), _minute_bucket(5))
    keys = [a[0] for a in RADAR_AXES]
    out = []
    for a in [x.strip() for x in ids.split(",") if x.strip()][:6]:
        row = ref[(ref.token_address == a) | (ref.pool_address == a)]
        if row.empty:
            out.append(_radar_live(a, ref))
            continue
        r = row.iloc[0]
        out.append({"address": r.token_address, "symbol": r.symbol, "cluster_label": r.cluster_label,
                    "values": {k: _f(r[k]) for k in keys}})
    med = {k: _f(ref[k].median()) for k in keys}
    by_cluster = {c: {k: _f(g[k].median()) for k in keys} for c, g in ref.groupby("cluster_label")}
    return {"axes": [{"key": k, "label": l, "description": d} for k, l, _, _, d in RADAR_AXES], "tokens": out,
            "cohort_median": med, "cluster_median": by_cluster, "n_reference": int(len(ref)),
            "method": "Each axis is the token's percentile rank (0–100) within active historical launches "
                      "(≥ $100 first-6h volume). Inverted axes are 100 − percentile so outward always means more of the "
                      "named property. Liquidity-change, liquidity-stability and pool-concentration axes are not shown: "
                      "CoinGecko does not provide historical liquidity, so they cannot be computed for the historical cohort."}


@router.get("/projection")
def projection():
    fp = _summary()["fingerprints"]
    df = market_table().set_index("pool_id")
    pts = []
    for p in fp["projection"]["points"]:
        r = df.loc[p["pool_id"]] if p["pool_id"] in df.index else None
        pts.append({**p, "symbol": None if r is None else r.symbol, "token_address": None if r is None else r.token_address,
                    "cluster_label": None if r is None else r.cluster_label,
                    "early_volume_usd": None if r is None else _f(r.early_volume_usd),
                    "duration_hours": None if r is None else _f(r.duration_hours),
                    "reserve_usd": None if r is None else _f(r.reserve_usd)})
    labels = {int(k): v["label"] for k, v in fp["clusters"].items()}
    return {"points": pts, "clusters": labels, "explained_variance": fp["projection"]["explained_variance"],
            "loadings": fp["projection"].get("loadings")}


@router.get("/clusters/{cid}")
def cluster_detail(cid: int):
    fp = _summary()["fingerprints"]
    c = fp["clusters"].get(str(cid))
    if c is None:
        raise HTTPException(404, "Unknown cluster")
    df = market_table()
    g = df[df.cluster_label == c["label"]]
    reps = []
    b = bundle()
    if b is not None:
        ref = b["reference"]
        Z, pids = ref["Z"], np.asarray(ref["pool_ids"])
        centre = b["kmeans"].cluster_centers_[cid]
        lab = b["kmeans"].predict(Z)
        idx = np.where(lab == cid)[0]
        near = idx[np.argsort(np.linalg.norm(Z[idx] - centre, axis=1))[:8]]
        t = df.set_index("pool_id")
        for p in pids[near]:
            if p in t.index:
                r = t.loc[p]
                reps.append({"symbol": r.symbol, "token_address": r.token_address, "early_volume_usd": _f(r.early_volume_usd),
                             "duration_hours": _f(r.duration_hours), "reserve_usd": _f(r.reserve_usd), "image_url": r.image_url})
    return {"cluster_id": cid, "label": c["label"], "size": int(len(g)), "centroid_z": c["centroid_z"],
            "stats": {"p75_liquidity": _f(g.reserve_usd.quantile(0.75)), "median_liquidity": _f(g.reserve_usd.median()),
                      "mean_early_volume": _f(g.early_volume_usd.mean()), "median_early_volume": _f(g.early_volume_usd.median()),
                      "median_volatility": _f(g.volatility.median()), "median_drawdown": _f(g.max_drawdown.median()),
                      "stopped_share": _f(g.event_observed.mean()), "median_active_hours": _f(g.duration_hours.median()),
                      "graduated_share": _f(g.mig_pool_id.notna().mean()) if "mig_pool_id" in g else None},
            "representatives": reps,
            "note": "Representatives are the launches closest to the cluster centre in standardised feature space. "
                    "Liquidity is the latest stored CoinGecko snapshot."}


# ------------------------------------------------------------------------------------------- liquidity analytics
def liquidity_events(threshold: float = 0.5, min_base: float = 1000, within_h: float | None = None,
                     pool: str | None = None) -> dict:
    q = """SELECT m.pool_id, m.observed_at, m.reserve_usd, p.address, p.name, p.token_address, p.dex_id,
                  (SELECT MIN(g.pool_created_at) FROM pools g WHERE g.token_address = p.token_address
                   AND g.discovery_source = 'launchpad_migration') AS graduated_at
           FROM market_observations m JOIN pools p ON p.id = m.pool_id
           WHERE m.reserve_usd IS NOT NULL AND p.discovery_source != 'megafilter_backfill'"""
    params: dict = {}
    if pool:
        q += " AND (p.address = :p OR p.token_address = :p)"
        params["p"] = pool
    df = pd.read_sql(text(q + " ORDER BY m.pool_id, m.observed_at"), get_engine(), params=params,
                     parse_dates=["observed_at", "graduated_at"])
    if within_h:
        df = df[df.observed_at >= pd.Timestamp(data_now()) - pd.Timedelta(hours=within_h)]
    df["prev"] = df.groupby("pool_id").reserve_usd.shift()
    df["prev_ts"] = df.groupby("pool_id").observed_at.shift()
    df["chg"] = df.reserve_usd / df.prev - 1
    real, moved = split_graduations(df)  # a graduated curve's emptying is a migration, not a withdrawal
    fell = (df.prev >= min_base) & (df.chg <= -threshold)
    ev = real[fell.loc[real.index]]
    return {"events": [{"pool_address": r.address, "name": r.name, "token_address": r.token_address,
                        "from_ts": str(r.prev_ts), "ts": str(r.observed_at), "before_usd": _f(r.prev),
                        "after_usd": _f(r.reserve_usd), "change": _f(r.chg)} for r in ev.itertuples()],
            "graduations_excluded": int(fell.loc[moved.index].sum()),
            "changes": real.dropna(subset=["chg"])}


@router.get("/liquidity")
def liquidity(threshold: float = Query(0.5, gt=0, lt=1), min_base: float = 1000, within_h: float | None = None,
              liq_min: float | None = None):
    df = market_table()
    snap = df.dropna(subset=["reserve_usd"])
    if liq_min:
        snap = snap[snap.reserve_usd >= liq_min]
    r = snap.reserve_usd.sort_values(ascending=False).to_numpy()
    lorenz = []
    if len(r):
        cs = np.cumsum(r) / r.sum()
        for share in (0.001, 0.01, 0.05, 0.1, 0.25, 0.5, 1.0):
            k = max(1, int(round(share * len(r))))
            lorenz.append({"top_share": share, "n": k, "liquidity_share": float(cs[k - 1])})
    bins = np.arange(0, 7.01, 0.25)
    hist, _ = np.histogram(np.log10(snap.reserve_usd.clip(lower=1)), bins=bins)
    by_dex = (snap.groupby("dex_id").agg(n=("pool_id", "size"), total=("reserve_usd", "sum"), median=("reserve_usd", "median"))
              .sort_values("total", ascending=False).head(10).reset_index())
    sample = snap.dropna(subset=["volume_h24"])
    sample = sample[(sample.reserve_usd > 0) & (sample.volume_h24 > 0)]
    if len(sample) > 2500:
        sample = sample.sample(2500, random_state=0)
    scatter = [{"x": _f(x.reserve_usd), "y": _f(x.volume_h24), "symbol": x.symbol, "token_address": x.token_address,
                "cluster_label": x.cluster_label, "observed_at": str(x.observed_at)} for x in sample.itertuples()]
    ev = liquidity_events(threshold, min_base, within_h)
    ch = ev["changes"]
    ch_hist = []
    if len(ch):
        edges = [-1, -0.75, -0.5, -0.25, -0.1, -0.02, 0.02, 0.1, 0.25, 0.5, 1, np.inf]
        cnt = pd.cut(ch.chg.clip(upper=1e6), edges, right=False).value_counts().sort_index()
        ch_hist = [{"lo": float(i.left), "hi": None if not np.isfinite(i.right) else float(i.right), "n": int(n)}
                   for i, n in cnt.items()]
    with session() as s:
        panel = s.execute(text("""
            SELECT p.address, p.name, p.token_address, p.dex_id, p.discovery_source, COUNT(*) AS n_obs,
                   MIN(m.observed_at) AS first_at, MAX(m.observed_at) AS last_at
            FROM market_observations m JOIN pools p ON p.id = m.pool_id
            WHERE m.reserve_usd IS NOT NULL AND p.discovery_source != 'megafilter_backfill'
            GROUP BY p.id HAVING COUNT(*) >= 3 ORDER BY MAX(m.observed_at) DESC""")).mappings().all()
    return {"n_snapshot": int(len(snap)), "lorenz": lorenz,
            "reserve_hist": [{"lo": float(bins[i]), "hi": float(bins[i + 1]), "n": int(h)} for i, h in enumerate(hist)],
            "by_dex": _records(by_dex), "scatter": scatter, "change_hist": ch_hist,
            "events": ev["events"][-200:][::-1], "graduations_excluded": ev["graduations_excluded"], "panel_pools": [_row(x) for x in panel],
            "params": {"threshold": threshold, "min_base": min_base, "within_h": within_h, "liq_min": liq_min},
            "note": "Cross-sectional charts use the latest stored CoinGecko snapshot per launch. Liquidity history and "
                    "changes exist only for pools in SOLSCOPE's live panel, which SOLSCOPE snapshots on a fixed schedule; "
                    "CoinGecko does not provide historical liquidity."}


@router.get("/liquidity/sustainability")
def liquidity_sustainability(event: float = Query(0.5, gt=0, lt=1), min_base: float = Query(1000, ge=0)):
    """Retention, drawdown, volatility, deterioration and a liquidity time-to-event outcome for the live panel."""
    from backend.analytics.liquidity import sustainability

    def build():
        eng = get_engine()
        obs = pd.read_sql(text("""SELECT m.pool_id, m.observed_at, m.reserve_usd, m.volume_h1
                                  FROM market_observations m JOIN pools p ON p.id = m.pool_id
                                  WHERE p.monitor_status != 'unmonitored' AND p.discovery_source != 'megafilter_backfill'
                                    AND m.endpoint IN ('new_pools', 'pools_multi')
                                  ORDER BY m.pool_id, m.observed_at"""), eng, parse_dates=["observed_at"])
        pools = pd.read_sql(text("""SELECT id AS pool_id, address, name, token_address, dex_id, pool_created_at FROM pools
                                    WHERE monitor_status != 'unmonitored' AND discovery_source != 'megafilter_backfill'"""),
                            eng, parse_dates=["pool_created_at"]).set_index("pool_id")
        grad = pd.read_sql(text("""SELECT t.address AS token_address, MIN(o.observed_at) AS at FROM token_observations o
                                   JOIN tokens t ON t.id = o.token_id WHERE o.launchpad_completed = 1 GROUP BY t.address"""),
                           eng, parse_dates=["at"])
        # the migration pool's creation is the graduation itself; "completed" is only seen at the next token refresh
        mig = pd.read_sql(text("""SELECT token_address, MIN(pool_created_at) AS at FROM pools
                                  WHERE discovery_source = 'launchpad_migration' GROUP BY token_address"""),
                          eng, parse_dates=["at"])
        grad = pd.concat([grad, mig]).groupby("token_address")["at"].min()
        out = sustainability(obs, pools, grad, min_base=min_base, event_retention=event)
        out["as_of"] = str(obs.observed_at.max()) if len(obs) else None
        out["params"] = {"event": event, "min_base": min_base}
        return out
    return cached(("liq_sust", event, min_base, _minute_bucket(2)), 120, build)


@router.get("/liquidity/pool/{address}")
def liquidity_pool(address: str, within_h: float | None = None):
    with session() as s:
        rows = s.execute(text("""SELECT m.observed_at, m.reserve_usd, m.volume_h24, m.volume_h1, m.base_token_price_usd AS price,
                                        m.buys_h1, m.sells_h1, p.name, p.address
                                 FROM market_observations m JOIN pools p ON p.id = m.pool_id
                                 WHERE p.address = :a ORDER BY m.observed_at"""), {"a": address}).mappings().all()
    if not rows:
        raise HTTPException(404, "No stored observations for this pool")
    df = pd.DataFrame(rows)
    df["observed_at"] = pd.to_datetime(df["observed_at"])
    if within_h:
        df = df[df.observed_at >= pd.Timestamp(data_now()) - pd.Timedelta(hours=within_h)]
    df["change"] = df.reserve_usd.pct_change()
    return {"name": rows[0]["name"], "address": address, "series": [
        {"t": int(r.observed_at.timestamp()), "ts": str(r.observed_at), "reserve_usd": _f(r.reserve_usd),
         "volume_h24": _f(r.volume_h24), "volume_h1": _f(r.volume_h1), "price": _f(r.price), "change": _f(r.change),
         "buys_h1": r.buys_h1, "sells_h1": r.sells_h1} for r in df.itertuples()]}


# ------------------------------------------------------------------------------------------- anomaly centre
def severity(method: str, observed, baseline, details) -> str:
    """Documented, rule-based severity (see Methodology)."""
    o, b = _f(observed), _f(baseline)
    if method.startswith("rolling_mean"):
        ratio = (o or 0) / max(b or 0, 100)
        return "high" if ratio >= 50 else "medium" if ratio >= 20 else "low"
    if method.startswith("candle_drop") or method.startswith("snapshot_drop"):
        drop = 1 - (o or 0) / b if b else 0
        return "high" if drop >= 0.95 else "medium" if drop >= 0.75 else "low"
    if method.startswith("isolation"):
        try:
            z = max(abs(t["z"]) for t in json.loads(details)["top_features"])
        except Exception:
            return "low"
        return "high" if z >= 8 else "medium" if z >= 5 else "low"
    return "low"


ANOMALY_TYPES = {"rolling_mean_x10": "Volume spike", "candle_drop_50pct": "Price collapse",
                 "snapshot_drop_50pct": "Liquidity drop", "isolation_forest_2pct": "Unusual early profile"}


@lru_cache(maxsize=2)
def _anomaly_table(bucket: int) -> pd.DataFrame:
    q = text("""SELECT a.id, a.pool_id, a.detected_at, a.observation_ts, a.metric, a.method, a.reason, a.baseline_value,
                       a.observed_value, a.score, a.details, p.address AS pool_address, p.name, p.token_address, p.dex_id,
                       t.symbol, t.image_url
                FROM anomaly_events a JOIN pools p ON p.id = a.pool_id LEFT JOIN tokens t ON t.address = p.token_address""")
    df = pd.read_sql(q, get_engine(), parse_dates=["observation_ts", "detected_at"]).drop_duplicates("id")
    df["severity"] = [severity(m, o, b, d) for m, o, b, d in zip(df.method, df.observed_value, df.baseline_value, df.details)]
    df["type"] = df.method.map(lambda m: ANOMALY_TYPES.get(m, m))
    df["deviation"] = np.where(df.method.str.startswith("isolation"), df.score,
                               np.where(df.method.str.startswith("rolling"), df.observed_value / df.baseline_value.clip(lower=100),
                                        df.observed_value / df.baseline_value.replace(0, np.nan) - 1))
    return df


@router.get("/anomaly-centre")
def anomaly_centre(type: str | None = None, severity_: str | None = Query(None, alias="severity"),
                   date_from: str | None = None, date_to: str | None = None, search: str | None = None,
                   page: int = Query(1, ge=1), size: int = Query(50, le=200), sort: str = "observation_ts", desc: bool = True):
    df = _anomaly_table(_minute_bucket())
    allc = df
    if type:
        df = df[df.type.isin(type.split("|"))]
    if severity_:
        df = df[df.severity.isin(severity_.split("|"))]
    if date_from:
        df = df[df.observation_ts >= pd.Timestamp(date_from)]
    if date_to:
        df = df[df.observation_ts < pd.Timestamp(date_to) + pd.Timedelta(days=1)]
    if search:
        q = search.lower()
        df = df[df.name.fillna("").str.lower().str.contains(q, regex=False) | df.token_address.str.lower().eq(q)
                | df.symbol.fillna("").str.lower().str.contains(q, regex=False)]
    if sort in df.columns:
        df = df.sort_values(sort, ascending=not desc, na_position="last")
    by_day = (df.assign(day=df.observation_ts.dt.strftime("%Y-%m-%d")).groupby(["day", "type"]).size()
              .reset_index(name="n"))
    return {"total": int(len(df)), "rows": _records(df.iloc[(page - 1) * size: page * size].drop(columns=["details"])),
            "by_day": _records(by_day),
            "counts": {"type": allc.type.value_counts().to_dict(), "severity": allc.severity.value_counts().to_dict()},
            "date_range": [str(allc.observation_ts.min()), str(allc.observation_ts.max())] if len(allc) else None,
            "severity_rules": {
                "Volume spike": "ratio of 15-min volume to trailing 6h mean (floored at $100): ≥50× high, ≥20× medium, else low",
                "Price collapse": "fall between consecutive traded 15-min candles: ≥95% high, ≥75% medium, else low",
                "Unusual early profile": "largest feature deviation: ≥8 SD high, ≥5 SD medium, else low",
                "Liquidity drop": "fall between consecutive snapshots: ≥95% high, ≥75% medium, else low"}}


@router.get("/anomaly-centre/{aid}")
def anomaly_detail(aid: int):
    df = _anomaly_table(_minute_bucket())
    row = df[df.id == aid]
    if row.empty:
        raise HTTPException(404, "Unknown anomaly")
    a = row.iloc[0]
    with session() as s:
        mig = s.scalar(text("SELECT id FROM pools WHERE token_address=:t AND discovery_source='launchpad_migration'"),
                       {"t": a.token_address})
        ids = [int(a.pool_id)] + ([int(mig)] if mig else [])
        agg = 1 if a.method.startswith("isolation") else 15
        c = pd.DataFrame(s.execute(text(f"""SELECT pool_id, ts, open, high, low, close, volume_usd, fetched_at FROM ohlcv_data
                                         WHERE aggregate=:g AND pool_id IN ({','.join(map(str, ids))})"""), {"g": agg})
                         .mappings().all())
        created = s.scalar(text("SELECT pool_created_at FROM pools WHERE id=:i"), {"i": int(a.pool_id)})
    series = []
    if len(c):
        c["ts"] = pd.to_datetime(c["ts"])
        st = stitch(pd.DataFrame([{"pool_id": ids[0], "mig_pool_id": ids[1] if len(ids) > 1 else None}]), c).get(ids[0])
        if st is not None:
            ts0 = pd.Timestamp(a.observation_ts)
            win = (pd.Timedelta(hours=6) if agg == 1 else pd.Timedelta(hours=24))
            lo = pd.Timestamp(created) if agg == 1 else ts0 - win
            st = st[(st.index >= lo) & (st.index <= ts0 + win)]
            series = [{"t": int(t.timestamp()), "o": _f(x.open), "h": _f(x.high), "l": _f(x.low), "c": _f(x.close),
                       "v": _f(x.volume_usd)} for t, x in st.iterrows()]
    liq = []
    if a.metric == "reserve_usd":  # a liquidity fall is evidenced by SOLSCOPE's snapshots of that pool, not by candles
        with session() as s:
            liq = [{"t": int(pd.Timestamp(t).timestamp()), "v": _f(v)} for t, v in s.execute(text(
                "SELECT observed_at, reserve_usd FROM market_observations WHERE pool_id=:i AND reserve_usd IS NOT NULL "
                "ORDER BY observed_at"), {"i": int(a.pool_id)})]
    d = json.loads(a.drop(labels=["details"]).to_json(date_format="iso"))
    try:
        d["details"] = json.loads(a.details) if isinstance(a.details, str) else None
    except Exception:
        d["details"] = None
    return {"anomaly": d, "series": series, "liquidity": liq, "resolution_min": agg,
            "metric_note": {"volume_15m_usd": "15-minute USD volume (bars); the flagged candle is highlighted.",
                            "price_change_15m": "15-minute close; the flagged fall is highlighted.",
                            "reserve_usd": "SOLSCOPE's snapshots of this pool's liquidity; the flagged snapshot is highlighted.",
                            "early_behaviour_vector": "First-6h 1-minute candles the unusual profile was computed from."}
            .get(a.metric, "")}


# ------------------------------------------------------------------------------------------- market pulse (main chart)
PULSE_TF = {"6h": (6, "15min"), "24h": (24, "1h"), "3d": (72, "1h"), "7d": (168, "1h")}
PULSE_METRICS = {
    "new_pools": ("New pools discovered", "count", "Pools in CoinGecko new_pools first seen by the SOLSCOPE collector, per interval."),
    "discovery_liquidity": ("Median liquidity at discovery", "usd", "Median pool liquidity (CoinGecko reserve) at the moment SOLSCOPE first saw each new pool."),
    "panel_trading_share": ("Live panel still trading", "share", "Share of monitored pools whose latest snapshot in the interval shows trades in the past hour."),
    "panel_liquidity": ("Live panel median liquidity", "usd", "Median liquidity across monitored pools' latest snapshot in the interval."),
}


@router.get("/pulse")
def pulse(metric: str = "new_pools", tf: str = "24h"):
    if metric not in PULSE_METRICS:
        raise HTTPException(400, f"metric must be one of {list(PULSE_METRICS)}")
    now = pd.Timestamp(data_now())
    with session() as s:
        first = s.scalar(text("SELECT MIN(ts) FROM api_calls WHERE provider = :p"), {"p": get_settings().source_label})
    start_all = pd.Timestamp(first) if first else now - pd.Timedelta(hours=24)
    if tf == "all":
        span_h = max(1.0, (now - start_all) / pd.Timedelta(hours=1))
        freq = "15min" if span_h <= 8 else "1h" if span_h <= 336 else "6h"
    elif tf in PULSE_TF:
        span_h, freq = PULSE_TF[tf]
    else:
        raise HTTPException(400, f"tf must be one of {list(PULSE_TF) + ['all']}")
    start = max(now - pd.Timedelta(hours=span_h), start_all.floor(freq))
    params = {"a": start.to_pydatetime()}
    eng = get_engine()
    # collector uptime: an interval with no collector API calls is "offline" (unknown), never zero
    calls = pd.read_sql(text("SELECT ts FROM api_calls WHERE provider = :p AND ts >= :a"), eng,
                        params={**params, "p": get_settings().source_label}, parse_dates=["ts"])
    idx = pd.date_range(start.floor(freq), now.floor(freq), freq=freq)
    # an interval counts as observed only if the collector ran in EVERY 15 minutes of it; partly covered intervals
    # would undercount, so they become gaps too (the still-filling current quarter is ignored)
    qidx = pd.date_range(start.floor(freq), now.floor("15min"), freq="15min")
    q15 = calls.set_index("ts").resample("15min").size().reindex(qidx, fill_value=0) > 0
    if len(q15) and not q15.iloc[-1]:
        q15 = q15.iloc[:-1]
    online = (q15.astype(float).groupby(q15.index.floor(freq)).min().reindex(idx) == 1.0).fillna(False)
    if metric == "new_pools":
        d = pd.read_sql(text("SELECT discovered_at AS ts FROM pools WHERE discovery_source='new_pools' AND discovered_at >= :a"),
                        eng, params=params, parse_dates=["ts"])
        val = d.set_index("ts").resample(freq).size().reindex(idx, fill_value=0).astype(float)
        n = val.copy()
    elif metric == "discovery_liquidity":
        d = pd.read_sql(text("SELECT observed_at AS ts, reserve_usd AS v FROM market_observations "
                             "WHERE endpoint='new_pools' AND observed_at >= :a AND reserve_usd IS NOT NULL"),
                        eng, params=params, parse_dates=["ts"])
        g = d.set_index("ts").resample(freq).v
        val, n = g.median().reindex(idx), g.size().reindex(idx, fill_value=0)
    else:
        d = pd.read_sql(text("""SELECT m.pool_id, m.observed_at AS ts, m.reserve_usd, m.volume_h1 FROM market_observations m
                                JOIN pools p ON p.id = m.pool_id
                                WHERE m.endpoint='pools_multi' AND p.discovery_source='new_pools' AND m.observed_at >= :a"""),
                        eng, params=params, parse_dates=["ts"])
        if len(d):
            d["bucket"] = d.ts.dt.floor(freq)
            last = d.sort_values("ts").groupby(["bucket", "pool_id"]).tail(1)
            if metric == "panel_trading_share":
                g = last.groupby("bucket").volume_h1.apply(lambda x: float((x.fillna(0) > 0).mean()))
            else:
                g = last.groupby("bucket").reserve_usd.median()
            val, n = g.reindex(idx), last.groupby("bucket").size().reindex(idx, fill_value=0)
        else:
            val, n = pd.Series(np.nan, index=idx), pd.Series(0, index=idx)
    val = val.where(online)  # offline intervals become gaps
    # the current interval is still filling: flag it so the chart can mark it as partial
    series = [{"t": int(t.timestamp()), "v": _f(v), "n": int(n.get(t, 0) or 0), "online": bool(online.get(t, False)),
               "partial": bool(t == idx[-1])} for t, v in val.items()]
    offline, cur = [], None
    for p_ in series:
        if not p_["online"] and cur is None:
            cur = p_["t"]
        if p_["online"] and cur is not None:
            offline.append([cur, p_["t"]]); cur = None
    if cur is not None:
        offline.append([cur, series[-1]["t"]])
    complete = [p_ for p_ in series if p_["v"] is not None and not p_["partial"]]
    label, unit, desc = PULSE_METRICS[metric]
    with session() as s:
        last_obs = s.scalar(text("SELECT MAX(observed_at) FROM market_observations"))
    return {"metric": metric, "label": label, "unit": unit, "description": desc, "tf": tf, "interval": freq,
            "series": series, "offline": offline, "last_observation_at": str(last_obs) if last_obs else None,
            "latest": complete[-1] if complete else None,
            # a change is only reported between two adjacent observed intervals, never across a gap
            "previous": complete[-2] if len(complete) > 1 and complete[-1]["t"] - complete[-2]["t"] == int(pd.Timedelta(freq).total_seconds()) else None,
            "metrics": [{"key": k, "label": v[0], "unit": v[1]} for k, v in PULSE_METRICS.items()],
            "collector_started": str(start_all)}


@router.get("/headline")
def headline():
    """Trend context for the dashboard's key statistics (all computed from stored observations)."""
    now = pd.Timestamp(data_now())
    with session() as s:
        q = lambda sql, **kw: s.scalar(text(sql), kw)
        h1, h2, d1 = [(now - pd.Timedelta(hours=h)).to_pydatetime() for h in (1, 2, 24)]
        new_1h = q("SELECT COUNT(*) FROM pools WHERE discovery_source='new_pools' AND discovered_at >= :a", a=h1)
        new_prev = q("SELECT COUNT(*) FROM pools WHERE discovery_source='new_pools' AND discovered_at >= :a AND discovered_at < :b", a=h2, b=h1)
        # a trend is only shown when the collector covered every 15 minutes of BOTH hours (a partial hour would fake a jump)
        calls = [pd.Timestamp(r[0]) for r in s.execute(text("SELECT ts FROM api_calls WHERE provider=:p AND ts >= :a"),
                                                         {"p": get_settings().source_label, "a": h2})]
        quarters = {int((c - pd.Timestamp(h2)) / pd.Timedelta(minutes=15)) for c in calls}
        cur_covered = {4, 5, 6} <= quarters  # the current quarter (7) may still be filling
        prev_online = cur_covered and {0, 1, 2, 3} <= quarters
        joined_24h = q("SELECT COUNT(*) FROM pools WHERE discovery_source='new_pools' AND selection_method IS NOT NULL "
                       "AND selection_method != 'census' AND discovered_at >= :a", a=d1)
        monitored = q("SELECT COUNT(*) FROM pools WHERE monitor_status='monitored'")
        pl = s.execute(text("""SELECT SUM(r), COUNT(*), MIN(o), MAX(o) FROM (
                         SELECT m.reserve_usd AS r, m.observed_at AS o,
                                ROW_NUMBER() OVER (PARTITION BY m.pool_id ORDER BY m.observed_at DESC) rn
                         FROM market_observations m JOIN pools p ON p.id=m.pool_id WHERE p.monitor_status='monitored') WHERE rn=1""")).one()
        panel_liq = pl[0]
    return {"new_pools_1h": new_1h, "new_pools_1h_complete": cur_covered,
            "new_pools_prev_1h": new_prev if prev_online else None,
            "monitored": monitored, "panel_joined_24h": joined_24h, "panel_liquidity": _f(panel_liq),
            # provenance, so the UI can say exactly what each number covers
            "new_pools_window": [h1.isoformat() + "Z", now.isoformat() + "Z"],
            "panel_liquidity_pools": pl[1], "panel_snapshot_range": [str(pl[2]) if pl[2] else None, str(pl[3]) if pl[3] else None],
            "as_of": now.isoformat() + "Z"}
