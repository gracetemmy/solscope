from __future__ import annotations

import json
from functools import lru_cache

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select, text

from backend.analytics.pipeline import SUMMARY_PATH
from backend.analytics.profile import complete_profile, db_profile, find_launch, live_profile
from backend.config import get_settings
from backend.database.models import ApiCall, MarketObservation, Pool
from backend.database.session import data_now, get_engine, session, utcnow
from backend.services.parsing import is_solana_address
from backend.services.verification import verify

router = APIRouter(prefix="/api")


def _summary() -> dict:
    if not SUMMARY_PATH.exists():
        raise HTTPException(503, "Analysis has not been run yet: python -m scripts.run_analysis")
    return _summary_cached(SUMMARY_PATH.stat().st_mtime)


@lru_cache(maxsize=2)
def _summary_cached(mtime: float) -> dict:
    return json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=2)
def _launch_table(mtime: float) -> pd.DataFrame:
    q = text("""
        SELECT p.id AS pool_id, p.address AS pool_address, p.name, p.dex_id, p.token_address,
               p.pool_created_at AS created_at, p.discovery_source,
               t.symbol, t.name AS token_name,
               tf.features AS f6, bc.cluster_id, bc.cluster_label,
               sr.duration_hours, sr.event_observed,
               mp.prediction AS p_dormant, mp.explanation AS assessment
        FROM pools p
        JOIN token_features tf ON tf.pool_id = p.id AND tf.feature_window = '6h'
        LEFT JOIN tokens t ON t.address = p.token_address
        LEFT JOIN behavior_clusters bc ON bc.pool_id = p.id
        LEFT JOIN survival_records sr ON sr.pool_id = p.id
        LEFT JOIN model_predictions mp ON mp.pool_id = p.id AND mp.model_name = 'assessment'
    """)
    df = pd.read_sql(q, get_engine(), parse_dates=["created_at"]).drop_duplicates("pool_id")
    f6 = df["f6"].map(lambda x: json.loads(x) if isinstance(x, str) else (x or {}))
    df["early_volume_usd"] = f6.map(lambda d: d.get("total_volume_usd"))
    df["max_drawdown"] = f6.map(lambda d: d.get("max_drawdown"))
    df["active_share"] = f6.map(lambda d: d.get("active_share"))
    a = df["assessment"].map(lambda x: json.loads(x) if isinstance(x, str) else (x or {}))
    df["score"] = a.map(lambda d: d.get("score"))
    df["band"] = a.map(lambda d: d.get("band"))
    df["cohort"] = np.where(df.discovery_source == "megafilter_backfill", "historical", "live_panel")
    return df.drop(columns=["f6", "assessment"])


def launches_df() -> pd.DataFrame:
    return _launch_table(SUMMARY_PATH.stat().st_mtime if SUMMARY_PATH.exists() else 0)


def _row(r) -> dict:
    """Raw-SQL row -> JSON-safe dict (SQLite returns timestamps as strings, PostgreSQL as datetimes)."""
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in dict(r).items()}


def _records(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records", date_format="iso"))


@router.get("/health")
def health():
    s = get_settings()
    db = s.database_url.rsplit("/", 1)[-1]
    snapshot = s.is_snapshot
    return {"ok": True, "tier": s.coingecko_api_tier, "network": s.network, "time": utcnow().isoformat() + "Z",
            "dataset": {"mode": "snapshot" if snapshot else "live", "database": db,
                        "note": "Frozen export of SOLSCOPE's database: no live collection" if snapshot else None}}


@router.get("/collector/status")
def collector_status():
    """Is the live collector running? Judged only from its own logged CoinGecko calls (not the backfill's)."""
    now = utcnow()
    with session() as s:
        last = s.scalar(text("SELECT MAX(ts) FROM api_calls WHERE provider = :p"), {"p": get_settings().source_label})
        recent = s.scalar(text("SELECT COUNT(*) FROM api_calls WHERE provider = :p AND ts >= :a"),
                          {"p": get_settings().source_label, "a": now - pd.Timedelta(minutes=10)})
    last_ts = pd.Timestamp(last) if last else None
    age = (pd.Timestamp(now) - last_ts).total_seconds() if last_ts is not None else None
    # the collector calls CoinGecko several times a minute; discovery runs every 2 min
    state = "unknown" if age is None else "live" if age <= 180 else "delayed" if age <= 900 else "offline"
    return {"state": state, "last_call_at": last_ts.isoformat() + "Z" if last_ts is not None else None,
            "age_seconds": None if age is None else round(age), "calls_last_10m": int(recent or 0),
            "checked_at": now.isoformat() + "Z"}


@router.get("/overview")
def overview():
    summ = _summary()
    with session() as s:
        now = data_now()
        recent = s.execute(text("""
            SELECT p.address, p.name, p.dex_id, p.pool_created_at, p.monitor_status, m.reserve_usd, m.volume_h24,
                   m.observed_at
            FROM pools p JOIN market_observations m ON m.pool_id = p.id AND m.endpoint = 'new_pools'
            ORDER BY p.pool_created_at DESC LIMIT 25""")).mappings().all()
        hour = pd.Timestamp(now) - pd.Timedelta(hours=1)
        census_1h = s.scalar(select(func.count()).select_from(Pool).where(Pool.discovery_source == "new_pools",
                                                                           Pool.discovered_at >= hour.to_pydatetime()))
        panel = dict(s.execute(select(Pool.monitor_status, func.count()).where(Pool.discovery_source != "megafilter_backfill")
                               .group_by(Pool.monitor_status)).all())
        last_obs = s.scalar(select(func.max(MarketObservation.observed_at)))
        calls = dict(s.execute(select(ApiCall.provider, func.count()).group_by(ApiCall.provider)).all())
        anomalies = s.execute(text("""
            SELECT a.observation_ts, a.metric, a.method, a.reason, a.baseline_value, a.observed_value,
                   p.address AS pool_address, p.name, p.token_address
            FROM anomaly_events a JOIN pools p ON p.id = a.pool_id
            ORDER BY a.observation_ts DESC LIMIT 12""")).mappings().all()
    clusters = summ["fingerprints"]["outcomes"]
    return {"summary": {k: summ[k] for k in ("generated_at", "coverage", "eda", "model_version")},
            "survival_overall": summ["survival"]["overall"], "landmark": summ["survival"].get("landmark"),
            "cluster_outcomes": clusters,
            "live": {"discovered_last_hour": census_1h, "panel_status": panel,
                     "last_observation_at": str(last_obs) if last_obs else None,
                     "recent_discoveries": [_row(r) for r in recent]},
            "recent_anomalies": [_row(r) for r in anomalies],
            "api_calls": calls}


@router.get("/launches")
def launches(search: str | None = None, cluster: str | None = None, cohort: str | None = None,
             sort: str = "created_at", desc: bool = True, limit: int = Query(50, le=500), offset: int = 0):
    df = launches_df()
    if search:
        q = search.strip().lower()
        df = df[df.pool_address.str.lower().eq(q) | df.token_address.str.lower().eq(q)
                | df.name.fillna("").str.lower().str.contains(q, regex=False)
                | df.symbol.fillna("").str.lower().str.contains(q, regex=False)]
    if cluster:
        df = df[df.cluster_label == cluster]
    if cohort:
        df = df[df.cohort == cohort]
    if sort in df.columns:
        df = df.sort_values(sort, ascending=not desc, na_position="last")
    return {"total": int(len(df)), "rows": _records(df.iloc[offset:offset + limit])}


@router.get("/token/{address}")
def token(address: str, live: bool = False):
    address = address.strip()
    if not is_solana_address(address):
        raise HTTPException(400, "Not a valid Solana address")
    if not live:
        p = find_launch(address)
        if p is not None and p.pool_created_at is not None:
            return complete_profile(db_profile(p))
    try:
        return live_profile(address)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, f"Live analysis failed: {e}")


@router.post("/token/{address}/verify")
def verify_token(address: str):
    p = find_launch(address)
    if p is not None:
        mint, pool, dex = p.token_address, p.address, p.dex_id
        with session() as s:
            mig = s.scalar(select(Pool).where(Pool.token_address == mint, Pool.discovery_source == "launchpad_migration"))
            if mig is not None:  # after graduation the active pool is the migration pool
                pool, dex = mig.address, mig.dex_id or "pumpswap"
    else:
        prof = token(address)
        mint = prof["token"]["address"]
        active = max(prof["pools"], key=lambda x: x.get("reserve_usd") or 0)
        pool, dex = active["address"], active["dex_id"]
    return {"mint": mint, "pool": pool, **verify(mint, pool, dex)}


@router.get("/fingerprints")
def fingerprints():
    return _summary()["fingerprints"]


@router.get("/survival")
def survival():
    return _summary()["survival"]


@router.get("/model")
def model():
    return _summary()["prediction"]


@router.get("/anomalies")
def anomalies(limit: int = Query(100, le=1000), method: str | None = None):
    with session() as s:
        q = """SELECT a.observation_ts, a.metric, a.method, a.reason, a.baseline_value, a.observed_value, a.score,
                      p.address AS pool_address, p.name, p.token_address, p.dex_id
               FROM anomaly_events a JOIN pools p ON p.id = a.pool_id"""
        params = {}
        if method:
            q += " WHERE a.method = :m"
            params["m"] = method
        q += " ORDER BY a.observation_ts DESC LIMIT :lim"
        params["lim"] = limit
        rows = s.execute(text(q), params).mappings().all()
    return {"summary": _summary()["anomalies"], "rows": [_row(r) for r in rows]}


@router.get("/anomalies/sensitivity")
def anomaly_sensitivity():
    """Threshold sensitivity + false-positive review, produced by scripts/anomaly_sensitivity.py."""
    from backend.config import ROOT
    f = ROOT / "data" / "processed" / "anomaly_sensitivity.json"
    if not f.exists():
        raise HTTPException(404, "Run python -m scripts.anomaly_sensitivity to produce the review")
    d = json.loads(f.read_text(encoding="utf-8"))
    for r in d.get("review", {}).values():
        r["rows"] = r["rows"][:40]
    return d


@router.get("/compare")
def compare(ids: str):
    out = []
    for a in [x.strip() for x in ids.split(",") if x.strip()][:4]:
        try:
            p = token(a)
        except HTTPException as e:
            out.append({"address": a, "error": e.detail})
            continue
        out.append({"address": a, "token": p["token"], "launch": p["launch"], "features": p["features"],
                    "fingerprint": {k: p["fingerprint"].get(k) for k in ("cluster_label", "neighbour_outcomes")},
                    "assessment": p["assessment"], "survival": p["survival"], "analysis": p["analysis"], "series_15m": p["series_15m"],
                    "n_anomalies": len(p["anomalies"])})
    return {"tokens": out}


@router.get("/methodology")
def methodology():
    s = _summary()
    return {"survival_definition": s["survival"]["definition"], "fingerprints": {
        k: s["fingerprints"][k] for k in ("features", "window_h", "min_active_volume_usd", "selected_k")},
        "prediction_note": s["prediction"].get("note"), "coverage": s["coverage"]}
