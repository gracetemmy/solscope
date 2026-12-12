"""Token intelligence profiles: built from the database, or live from CoinGecko for any Solana mint/pool."""
from __future__ import annotations

import time
from functools import lru_cache

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import or_, select

from backend.analytics import models as M
from backend.analytics.dataset import stitch
from backend.analytics.features import activity_outcome, early_features
from backend.analytics.pipeline import MODEL_PATH, WINDOW_H, assess
from backend.config import get_settings
from backend.database.models import (AnomalyEvent, BehaviorCluster, MarketObservation, ModelPrediction,
                                     OhlcvCandle, Pool, SolanaVerification, SurvivalRecord, Token,
                                     TokenFeature, TokenInfoSnapshot, TradeObservation)
from backend.database.session import session, utcnow
from backend.services.coingecko import CoinGeckoOnchain
from backend.services.parsing import (is_solana_address, parse_ohlcv, parse_pool, parse_token_info,
                                      parse_token_observation)

_LIVE_CACHE: dict[tuple, tuple[float, dict]] = {}
LIVE_TTL_S = 600


@lru_cache(maxsize=1)
def _bundle_cached(mtime: float) -> dict | None:
    return joblib.load(MODEL_PATH) if MODEL_PATH.exists() else None


def bundle() -> dict | None:
    return _bundle_cached(MODEL_PATH.stat().st_mtime) if MODEL_PATH.exists() else None


def _clean(v):
    if isinstance(v, (np.floating, float)):
        return None if not np.isfinite(v) else float(v)
    if isinstance(v, np.integer):
        return int(v)
    if isinstance(v, (pd.Timestamp,)):
        return v.isoformat()
    return v


def series_payload(s: pd.DataFrame | None, t0: pd.Timestamp, max_points: int = 1200) -> list[dict]:
    if s is None or s.empty:
        return []
    s = s.tail(max_points)
    return [{"ts": ts.isoformat(), "h": round((ts - t0) / pd.Timedelta(hours=1), 3), "o": _clean(r.open),
             "hi": _clean(r.high), "lo": _clean(r.low), "c": _clean(r.close), "v": _clean(r.volume_usd)}
            for ts, r in s.iterrows()]


def fingerprint(feats: dict, b: dict | None) -> dict:
    """Assign cluster + nearest historical launches (similarity, not prediction)."""
    if b is None or feats.get("window_h") != b["window_h"]:
        return {"status": "unavailable", "reason": f"fingerprints use the first {WINDOW_H}h"}
    if feats.get("total_volume_usd", 0) < M.MIN_ACTIVE_VOLUME_USD:
        return {"status": "ok", "cluster_id": -1, "cluster_label": "No meaningful early trading", "neighbours": []}
    X = M.prepare_matrix(pd.DataFrame([feats]))
    z = b["scaler"].transform(b["imputer"].transform(X))[0]
    c = int(b["kmeans"].predict(z.reshape(1, -1))[0])
    d = np.linalg.norm(b["reference"]["Z"] - z, axis=1)
    nn = np.argsort(d)[:11]
    pids = b["reference"]["pool_ids"][nn]
    out = b["reference"]["outcomes"].set_index("pool_id").loc[pids]
    iso = float(-b["isolation_forest"].score_samples(z.reshape(1, -1))[0])
    top = np.argsort(-np.abs(z))[:3]
    return {"status": "ok", "cluster_id": c, "cluster_label": b["clusters"][c]["label"],
            "z": {f: round(float(z[i]), 3) for i, f in enumerate(M.CLUSTER_FEATURES)},
            "isolation_score": iso,
            "unusual_features": [{"feature": M.CLUSTER_FEATURES[i], "z": round(float(z[i]), 2)} for i in top],
            "neighbour_pool_ids": [int(p) for p in pids if True],
            "neighbour_distance": [round(float(x), 3) for x in d[nn]],
            "neighbour_outcomes": {"n": int(len(out)), "dormant_share": float(out["dormant"].mean()),
                                   "median_active_hours": float(out["active_hours"].median())}}


def _p_dormant(feats: dict, b: dict | None) -> float | None:
    if b is None or b.get("dormancy_model") is None or feats.get("window_h") != WINDOW_H:
        return None
    return float(b["dormancy_model"].predict_proba(M.prepare_matrix(pd.DataFrame([feats]),
                                                                    b["dormancy_features"]))[:, 1][0])


# ---------------------------------------------------------------------------------------------- DB profile
def find_launch(address: str) -> Pool | None:
    with session() as s:
        p = s.scalar(select(Pool).where(Pool.address == address))
        if p is not None and p.discovery_source == "launchpad_migration":
            p = s.scalar(select(Pool).where(Pool.token_address == p.token_address,
                                            Pool.discovery_source != "launchpad_migration")) or p
        if p is None:
            p = s.scalar(select(Pool).where(Pool.token_address == address,
                                            Pool.discovery_source != "launchpad_migration")
                         .order_by(Pool.pool_created_at))
        return p


def db_profile(pool: Pool) -> dict:
    b = bundle()
    with session() as s:
        tok = s.scalar(select(Token).where(Token.address == pool.token_address))
        pools = list(s.scalars(select(Pool).where(or_(Pool.id == pool.id, (Pool.token_address == pool.token_address)
                                                      & (Pool.discovery_source == "launchpad_migration")))))
        pids = [p.id for p in pools]
        candles = pd.DataFrame([{"pool_id": c.pool_id, "ts": c.ts, "open": c.open, "high": c.high, "low": c.low,
                                 "close": c.close, "volume_usd": c.volume_usd, "fetched_at": c.fetched_at,
                                 "aggr": c.aggregate}
                                for c in s.scalars(select(OhlcvCandle).where(OhlcvCandle.pool_id.in_(pids)))])
        obs = [{"ts": o.observed_at.isoformat(), "pool": o.pool_id, "endpoint": o.endpoint, "reserve_usd": o.reserve_usd,
                "volume_m5": o.volume_m5, "volume_h1": o.volume_h1, "volume_h24": o.volume_h24,
                "price_usd": o.base_token_price_usd, "buys_m5": o.buys_m5, "sells_m5": o.sells_m5,
                "buys_h1": o.buys_h1, "sells_h1": o.sells_h1, "buyers_h24": o.buyers_h24, "sellers_h24": o.sellers_h24}
               for o in s.scalars(select(MarketObservation).where(MarketObservation.pool_id.in_(pids))
                                  .order_by(MarketObservation.observed_at))]
        trades = [{"ts": t.block_timestamp.isoformat() if t.block_timestamp else None, "kind": t.kind,
                   "volume_usd": t.volume_usd, "price_usd": t.price_usd, "tx_hash": t.tx_hash,
                   "from": t.tx_from_address}
                  for t in s.scalars(select(TradeObservation).where(TradeObservation.pool_id.in_(pids))
                                     .order_by(TradeObservation.block_timestamp.desc()).limit(300))]
        feats = {f.feature_window: f.features for f in s.scalars(select(TokenFeature).where(TokenFeature.pool_id == pool.id))}
        cl = s.scalar(select(BehaviorCluster).where(BehaviorCluster.pool_id == pool.id))
        pred = s.scalar(select(ModelPrediction).where(ModelPrediction.pool_id == pool.id))
        surv = s.scalar(select(SurvivalRecord).where(SurvivalRecord.pool_id == pool.id))
        anomalies = [{"ts": a.observation_ts.isoformat(), "metric": a.metric, "baseline": a.baseline_value,
                      "observed": a.observed_value, "method": a.method, "reason": a.reason, "score": a.score}
                     for a in s.scalars(select(AnomalyEvent).where(AnomalyEvent.pool_id.in_(pids))
                                        .order_by(AnomalyEvent.observation_ts))]
        info = s.scalar(select(TokenInfoSnapshot).where(TokenInfoSnapshot.token_id == (tok.id if tok else -1))
                        .order_by(TokenInfoSnapshot.observed_at.desc()))
        ver = [{"checked_at": v.checked_at.isoformat(), "address": v.address, "role": v.address_role,
                "method": v.rpc_method, "status": v.status, "signature": v.signature, "slot": v.slot,
                "details": v.details}
               for v in s.scalars(select(SolanaVerification).where(SolanaVerification.address.in_(
                   [pool.token_address] + [p.address for p in pools])).order_by(SolanaVerification.checked_at.desc()))]
    t0 = pd.Timestamp(pool.pool_created_at)
    L = pd.DataFrame([{"pool_id": pool.id, "mig_pool_id": next((p.id for p in pools if p.id != pool.id), None)}])
    s1 = stitch(L, candles[candles["aggr"] == 1].drop(columns="aggr")) if len(candles) else {}
    s15 = stitch(L, candles[candles["aggr"] == 15].drop(columns="aggr")) if len(candles) else {}
    f6 = feats.get("6h")
    fp = fingerprint({**f6, "window_h": WINDOW_H}, b) if f6 else {"status": "unavailable"}
    if cl is not None:
        fp["cluster_id"], fp["cluster_label"] = cl.cluster_id, cl.cluster_label
    return {
        "source": "database", "generated_at": utcnow().isoformat() + "Z",
        "token": {"address": pool.token_address, "name": tok.name if tok else None, "symbol": tok.symbol if tok else None,
                  "decimals": tok.decimals if tok else None, "image_url": tok.image_url if tok else None,
                  "mint_authority": tok.mint_authority if tok else None,
                  "freeze_authority": tok.freeze_authority if tok else None,
                  "token_program": tok.token_program if tok else None},
        "launch": {"pool_id": pool.id, "pool_address": pool.address, "name": pool.name, "dex_id": pool.dex_id,
                   "created_at": t0.isoformat(), "age_h": (pd.Timestamp(utcnow()) - t0) / pd.Timedelta(hours=1),
                   "cohort": "historical" if pool.discovery_source == "megafilter_backfill" else "live_panel",
                   "discovery_source": pool.discovery_source, "selection_method": pool.selection_method,
                   "monitor_status": pool.monitor_status},
        "pools": [{"pool_id": p.id, "address": p.address, "dex_id": p.dex_id, "name": p.name,
                   "role": "migration" if p.discovery_source == "launchpad_migration" else "launch",
                   "created_at": p.pool_created_at.isoformat() if p.pool_created_at else None} for p in pools],
        "series_15m": series_payload(s15.get(pool.id), t0), "series_1m": series_payload(
            s1.get(pool.id)[lambda d: d.index < t0 + pd.Timedelta(hours=WINDOW_H)] if pool.id in s1 else None, t0),
        "observations": obs, "trades": trades,
        "features": feats, "fingerprint": fp,
        "assessment": pred.explanation if pred else None,
        "survival": {"duration_h": surv.duration_hours, "dormant": surv.event_observed,
                     "definition": surv.event_definition} if surv else None,
        "anomalies": anomalies,
        "token_info": {"holders_count": info.holders_count, "top10_holder_pct": info.top10_holder_pct,
                       "gt_score": info.gt_score, "developer_holding_pct": info.developer_holding_pct,
                       "is_honeypot": info.is_honeypot, "observed_at": info.observed_at.isoformat(),
                       "milestone": info.milestone} if info else None,
        "verifications": ver,
    }


# ---------------------------------------------------------------------------------------------- live profile
def complete_profile(prof: dict) -> dict:
    """Stored profile + a first-6h analysis. Launches found by the live collector have snapshots but no stored candles,
    so their early behaviour is computed on request from CoinGecko candles with the same code and fitted models.
    `analysis` records where the result came from, or the real reason there is none."""
    w = f"{WINDOW_H}h"
    if prof["features"].get(w):
        prof["analysis"] = {"source": "stored", "reason": None}
        return prof
    age_h = prof["launch"]["age_h"]
    if age_h < WINDOW_H:
        reason = f"This token is {age_h:.1f} hours old. The analysis needs its first {WINDOW_H} hours to finish."
        prof["analysis"] = {"source": "unavailable", "reason": reason}
        prof["fingerprint"] = {"status": "unavailable", "reason": reason}
        return prof
    try:
        live = live_profile(prof["token"]["address"], prof["launch"]["pool_address"])
    except Exception as e:
        reason = f"CoinGecko candles could not be loaded just now ({type(e).__name__}). Reload to try again."
        prof["analysis"] = {"source": "unavailable", "reason": reason}
        prof["fingerprint"] = {"status": "unavailable", "reason": reason}
        return prof
    for k in ("features", "fingerprint", "assessment", "survival"):
        prof[k] = live[k]
    for k in ("series_15m", "series_1m"):
        prof[k] = live[k] or prof[k]
    prof["token_info"] = prof["token_info"] or live["token_info"]
    prof["anomalies"] = sorted(prof["anomalies"] + live["anomalies"], key=lambda a: a["ts"])
    if live["features"].get(w):
        prof["analysis"] = {"source": "live", "as_of": live["generated_at"], "reason": None}
    else:
        reason = f"CoinGecko returned no candles for this token's first {WINDOW_H} hours."
        prof["analysis"] = {"source": "unavailable", "reason": reason}
        prof["fingerprint"] = {"status": "unavailable", "reason": reason}
    return prof


def live_profile(address: str, launch_pool: str | None = None) -> dict:
    """Analyse any Solana token/pool on demand from CoinGecko (not stored in the research cohort).

    `launch_pool` pins the pool SOLSCOPE saw launch; otherwise the oldest pool CoinGecko lists is used."""
    if not is_solana_address(address):
        raise ValueError("Not a valid Solana address")
    hit = _LIVE_CACHE.get((address, launch_pool))
    if hit and time.time() - hit[0] < LIVE_TTL_S:
        return hit[1]
    s = get_settings()
    cg = CoinGeckoOnchain(s, usage_label=f"{s.source_label}:live")
    net = s.network
    calls = []
    try:
        try:
            tp = cg.token_pools(net, address); calls.append("token_pools")
            mint = address
        except Exception:
            pool_item = cg.pool(net, address)["data"]; calls.append("pool")
            pp = parse_pool(pool_item)
            from backend.services.collector import subject_token
            mint = subject_token(pp["base_token_address"], pp["quote_token_address"])
            tp = cg.token_pools(net, mint); calls.append("token_pools")
        pools = [parse_pool(x) | {"reserve_usd": x["attributes"].get("reserve_in_usd"),
                                  "volume_h24": (x["attributes"].get("volume_usd") or {}).get("h24")}
                 for x in tp.get("data") or []]
        if not pools:
            raise LookupError("CoinGecko lists no Solana pools for this token")
        tobs_payload = cg.tokens_multi(net, [mint]); calls.append("tokens_multi")
        titem = (tobs_payload.get("data") or [{}])[0]
        tattr = titem.get("attributes", {})
        tobs = parse_token_observation(titem) if titem else {}
        mig = tobs.get("migrated_pool_address")
        pinned = next((p for p in pools if p["address"] == launch_pool and p["pool_created_at"]), None)
        if launch_pool and pinned is None:  # token_pools lists the top pools only; a drained launch pool can drop out
            pinned = parse_pool(cg.pool(net, launch_pool)["data"]) | {"reserve_usd": None, "volume_h24": None}
            calls.append("pool")
            pools.append(pinned)
        launch = pinned or min((p for p in pools if p["pool_created_at"] and p["address"] != mig),
                     key=lambda p: p["pool_created_at"], default=None) or pools[0]
        lp = tattr.get("launchpad_details") or {}
        grad_at = pd.Timestamp(lp["completed_at"]).tz_localize(None) if lp.get("completed_at") else None
        t0 = pd.Timestamp(launch["pool_created_at"])
        now = pd.Timestamp(utcnow())
        frames1, frames15 = [], []
        mig = mig if mig != launch["address"] else None
        series_pools = [(1, launch["address"], t0)] + ([(2, mig, grad_at or t0)] if mig else [])
        for pid, addr, start in series_pools:
            before = int((start + pd.Timedelta(minutes=1000) - pd.Timestamp("1970-01-01")).total_seconds())
            o1 = parse_ohlcv(cg.ohlcv(net, addr, "minute", 1, 1000, before_timestamp=before, token=mint)); calls.append("ohlcv_1m")
            o15 = parse_ohlcv(cg.ohlcv(net, addr, "minute", 15, 1000, token=mint)); calls.append("ohlcv_15m")
            frames1 += [{"pool_id": pid, **r, "fetched_at": now} for r in o1]
            frames15 += [{"pool_id": pid, **r, "fetched_at": now} for r in o15]
        L = pd.DataFrame([{"pool_id": 1, "mig_pool_id": 2 if mig else None}])
        s1 = stitch(L, pd.DataFrame(frames1)).get(1) if frames1 else None
        s15 = stitch(L, pd.DataFrame(frames15)).get(1) if frames15 else None
        try:
            info = parse_token_info(cg.token_info(net, mint)); calls.append("token_info")
        except Exception:
            info = None
    finally:
        cg.close()
    age_h = (now - t0) / pd.Timedelta(hours=1)
    b = bundle()
    feats = {}
    for w in (1, WINDOW_H):
        if s1 is not None and age_h >= w:
            feats[f"{w}h"] = {k: _clean(v) for k, v in early_features(s1, t0, w, grad_at).items()}
    f6 = feats.get(f"{WINDOW_H}h")
    fp = fingerprint(f6, b) if f6 else {"status": "unavailable",
                                         "reason": (f"This token is {age_h:.1f} hours old. The analysis needs its first "
                                                    f"{WINDOW_H} hours to finish.") if age_h < WINDOW_H else
                                                   f"CoinGecko returned no candles for this token's first {WINDOW_H} hours."}
    p = _p_dormant(f6, b) if f6 else None
    row = dict(f6 or {})
    if info:
        row["top10_holder_pct"] = info.get("top10_holder_pct")
    assessment = assess(row, b["assessment_ref"], p) if (b and f6) else None
    outcome = activity_outcome(s15, t0, now) if s15 is not None and len(s15) else None
    anomalies = [{"ts": e["ts"].isoformat(), **{k: v for k, v in e.items() if k != "ts"}}
                 for e in (M.series_anomalies(s15, t0) if s15 is not None and len(s15) > 10 else [])]
    result = {
        "source": "live", "generated_at": utcnow().isoformat() + "Z", "api_calls": calls,
        "token": {"address": mint, "name": tattr.get("name"), "symbol": tattr.get("symbol"),
                  "decimals": tattr.get("decimals"), "image_url": tattr.get("image_url"),
                  "launchpad": lp or None, "total_reserve_usd": tobs.get("total_reserve_usd")},
        "launch": {"pool_address": launch["address"], "name": launch["name"], "dex_id": launch["dex_id"],
                   "created_at": t0.isoformat(), "age_h": float(age_h), "cohort": "live_lookup"},
        "pools": [{"address": p["address"], "dex_id": p["dex_id"], "name": p["name"],
                   "created_at": p["pool_created_at"].isoformat() if p["pool_created_at"] else None,
                   "reserve_usd": _clean(float(p["reserve_usd"])) if p["reserve_usd"] else None,
                   "volume_h24": _clean(float(p["volume_h24"])) if p["volume_h24"] else None,
                   "role": "migration" if p["address"] == mig else ("launch" if p["address"] == launch["address"] else "other")}
                  for p in pools],
        "series_15m": series_payload(s15, t0),
        "series_1m": series_payload(s1[s1.index < t0 + pd.Timedelta(hours=WINDOW_H)] if s1 is not None else None, t0),
        "observations": [], "trades": [], "features": feats, "fingerprint": fp, "assessment": assessment,
        "survival": {"activity_so_far": outcome} if outcome else None,
        "anomalies": anomalies, "token_info": info, "verifications": [],
        "analysis": {"source": "live" if f6 else "unavailable", "as_of": utcnow().isoformat() + "Z",
                     "reason": None if f6 else fp["reason"]},
    }
    _LIVE_CACHE[(address, launch_pool)] = (time.time(), result)
    return result
