"""End-to-end analysis: features → fingerprints → anomalies → survival → prediction → assessments.

Outputs
- DB tables: token_features, behavior_clusters, anomaly_events, survival_records, model_predictions
- models/solscope_models.joblib: fitted scaler/clusterer/anomaly model/dormancy model + reference set (kNN)
- data/processed/analysis_summary.json: everything the dashboard needs (evaluations, curves, coverage)
"""
from __future__ import annotations

import json
import logging

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sqlalchemy import delete, func, select

from backend.analytics import models as M
from backend.analytics.liquidity import LAUNCHPAD_DEXES
from backend.analytics.dataset import load_candles, load_launches, load_panel_observations, stitch
from backend.analytics.features import (ACTIVITY_MIN_USD, DORMANCY_HOURS, FEATURE_VERSION, FEATURES,
                                        build_feature_table)
from backend.config import ROOT
from backend.database.models import (AnomalyEvent, ApiCall, BehaviorCluster, MarketObservation, ModelPrediction,
                                     Pool, SurvivalRecord, TokenFeature)
from backend.database.session import init_db, session, utcnow

log = logging.getLogger("solscope.pipeline")
MODEL_VERSION = "v1"
MODEL_PATH = ROOT / "models" / "solscope_models.joblib"
SUMMARY_PATH = ROOT / "data" / "processed" / "analysis_summary.json"
WINDOW_H = 6
INACTIVE_LABEL = "No meaningful early trading"

ASSESSMENT_DIMS = {  # dimension: (feature, higher_is_better)
    "early_volume_depth": ("log_volume", True),
    "volume_consistency": ("volume_cv", False),
    "trading_continuity": ("active_share", True),
    "price_resilience": ("max_drawdown", False),
    "activity_at_window_end": ("fade_share", False),
    "holder_dispersion": ("top10_holder_pct", False),
}
STILL_TRADING_MIN = 30  # a trade in the final 30 min of the window = still trading at assessment time


def _pct_rank(ref: np.ndarray, v: float, higher_better: bool) -> float | None:
    ref = ref[~np.isnan(ref)]
    if v is None or np.isnan(v) or len(ref) == 0:
        return None
    p = (np.sum(ref < v) + 0.5 * np.sum(ref == v)) / len(ref)
    return float(100 * (p if higher_better else 1 - p))


def assess(row: dict, ref: dict[str, np.ndarray], p_dormant: float | None) -> dict:
    dims = {}
    for name, (feat, hb) in ASSESSMENT_DIMS.items():
        v = row.get(feat)
        dims[name] = {"feature": feat, "value": None if v is None or pd.isna(v) else float(v),
                      "percentile": _pct_rank(ref[feat], np.nan if v is None or pd.isna(v) else float(v), hb)}
    vals = [d["percentile"] for d in dims.values() if d["percentile"] is not None]
    score = float(np.mean(vals)) if vals else None
    flags, model_note = [], None
    fade = row.get("fade_share")
    if fade is not None and not pd.isna(fade) and fade * WINDOW_H * 60 > STILL_TRADING_MIN:
        quiet_h = fade * WINDOW_H
        flags.append(f"No trades in the last {quiet_h:.1f}h of the first {WINDOW_H}h: early activity had already "
                     f"stopped, so strong volume figures earlier in the window describe a burst, not sustained trading.")
        model_note = "Not applicable: the dormancy model only covers launches still trading at the 6h mark."
        p_dormant = None
        if score is not None:
            score = min(score, 33.0)  # cannot rank as stronger/mixed if trading had already stopped
    if (row.get("total_volume_usd") or 0) < 100:
        flags.append("Less than $100 traded in the first 6h: too little activity to profile.")
    band = None if score is None else ("Stronger early profile" if score >= 67 else
                                       "Mixed early profile" if score >= 33 else "Weaker early profile")
    return {"dimensions": dims, "score": score, "band": band, "flags": flags,
            "method": "mean of available dimension percentiles vs historical active launches (equal weights); "
                      "capped at 33 if trading had stopped before the window ended",
            "model_p_activity_ends_before_24h": p_dormant, "model_note": model_note}


def _curve_pools() -> set[int]:
    """Bonding-curve pools: their liquidity moves when the token graduates, so falls there are not anomalies."""
    with session() as s:
        return {p for p, in s.execute(select(Pool.id).where(Pool.dex_id.in_(LAUNCHPAD_DEXES)))}


def refresh_panel_anomalies() -> int:
    """Add liquidity falls seen since the last full analysis, with the same rule. Existing events and the fitted models
    are untouched, so this is safe to run every hour. Returns how many events were added."""
    events = M.panel_anomalies(load_panel_observations(), _curve_pools())
    now = utcnow()
    with session() as s:
        known = {(p, pd.Timestamp(t)) for p, t in s.execute(select(AnomalyEvent.pool_id, AnomalyEvent.observation_ts)
                                                            .where(AnomalyEvent.method == "snapshot_drop_50pct"))}
        new = [e for e in events if (int(e["pool_id"]), pd.Timestamp(e["ts"])) not in known]
        for e in new:
            s.add(AnomalyEvent(pool_id=int(e["pool_id"]), detected_at=now, observation_ts=pd.Timestamp(e["ts"]).to_pydatetime(),
                               metric=e["metric"], baseline_value=e["baseline"], observed_value=e["observed"], score=None,
                               method=e["method"], reason=e["reason"], details=None))
        s.commit()
    return len(new)


def run() -> dict:
    init_db()
    t_start = utcnow()
    L = load_launches()
    log.info("launches with OHLCV: %d", len(L))
    c1, c15 = load_candles(1), load_candles(15)
    s1, s15 = stitch(L, c1), stitch(L, c15)
    F6 = build_feature_table(L, s1, s15, WINDOW_H)
    F1 = build_feature_table(L, s1, s15, 1)
    meta_cols = ["pool_id", "pool_address", "name", "dex_id", "token_address", "symbol", "token_name", "cohort",
                 "graduated", "graduated_at", "reserve_now", "holders_count", "top10_holder_pct", "gt_score",
                 "developer_holding_pct", "mig_pool_id", "mig_pool_address"]
    F6 = F6.merge(L[[c for c in meta_cols if c in L.columns]], on="pool_id", how="left")
    F6["active"] = F6["total_volume_usd"] >= M.MIN_ACTIVE_VOLUME_USD
    A = F6[F6.active].reset_index(drop=True)
    log.info("6h feature rows: %d (active %d)", len(F6), len(A))

    # ---------------- fingerprints
    XA = M.prepare_matrix(A)
    imp, sc = M.fit_scaler(XA)
    Z = sc.transform(imp.transform(XA))
    ev = M.evaluate_clustering(Z)
    k = M.choose_k(ev["candidates"])
    km = KMeans(k, n_init=20, random_state=0).fit(Z)
    desc = M.describe_clusters(Z, km.labels_)
    A["cluster_id"] = km.labels_
    A["cluster_label"] = A["cluster_id"].map(lambda c: desc[c]["label"])
    A["dist_to_centroid"] = np.linalg.norm(Z - km.cluster_centers_[km.labels_], axis=1)
    F6 = F6.merge(A[["pool_id", "cluster_id", "cluster_label", "dist_to_centroid"]], on="pool_id", how="left")
    F6["cluster_id"] = F6["cluster_id"].fillna(-1).astype(int)
    F6["cluster_label"] = F6["cluster_label"].fillna(INACTIVE_LABEL)

    # ---------------- anomalies
    iso, iso_score, iso_flag, iso_reasons = M.isolation_anomalies(Z)
    A["iso_score"], A["iso_flag"] = iso_score, iso_flag
    series_events = []
    for r in F6.itertuples():
        if r.pool_id in s15:
            for e in M.series_anomalies(s15[r.pool_id], r.t0):
                series_events.append({"pool_id": r.pool_id, **e})
    panel_obs = load_panel_observations()
    panel_events = M.panel_anomalies(panel_obs, _curve_pools())

    # ---------------- survival
    F6["launch_day"] = F6["t0"].dt.strftime("%Y-%m-%d")
    top_dex = F6["dex_id"].value_counts().index[:4]
    F6["dex_group"] = np.where(F6["dex_id"].isin(top_dex), F6["dex_id"], "other")
    F6["graduated_6h"] = np.where(F6["graduated_in_window"], "Graduated within 6h", "Not graduated within 6h")
    surv = {"definition": {"activity_threshold_usd_per_15m": ACTIVITY_MIN_USD, "dormancy_hours": DORMANCY_HOURS,
                           "event": f"last 15-min candle with >= ${ACTIVITY_MIN_USD:.0f} volume, followed by "
                                    f">= {DORMANCY_HOURS:.0f}h without one (as of observation)",
                           "censoring": "launches active within the last 24h are right-censored at their last "
                                        "meaningful candle"},
            "overall": M.km_curves(F6, None),
            "by_dex": M.km_curves(F6, "dex_group")}
    # Landmark analysis at 6h: groups defined by first-6h behaviour are compared only among launches still
    # active at 6h, with time measured from the landmark (avoids immortal-time bias).
    LM = F6[F6["active_hours"] > WINDOW_H].copy()
    LM["duration_h"] = LM["duration_h"] - WINDOW_H
    surv["landmark"] = {"at_h": WINDOW_H, "n": int(len(LM)), "share_of_launches": float(len(LM) / max(len(F6), 1))}
    surv["by_cluster"] = M.km_curves(LM, "cluster_label")
    surv["by_graduation"] = M.km_curves(LM, "graduated_6h")
    try:
        surv["cox"] = M.cox_model(LM[LM.active], ["log_volume", "active_share", "volume_cv", "front_load",
                                                  "max_drawdown", "fade_share"])
        surv["cox"]["note"] = f"landmark at {WINDOW_H}h: launches active at {WINDOW_H}h, time from landmark"
    except Exception as e:
        surv["cox"] = {"status": f"failed: {e}"}

    # ---------------- prediction (several pre-specified targets, all reported)
    specs = [(F1, 1, 6), (F6, 6, 24), (F1, 1, 24)]
    pred = {"specs": []}
    dorm_model = dorm_feats = None
    for F, w, h in specs:
        r_ = M.dormancy_model(F, FEATURES, horizon_h=h, window_h=w)
        mdl, feats = r_.pop("_model", None), r_.pop("_features", None)
        r_["window_h"], r_["horizon_h"] = w, h
        pred["specs"].append(r_)
        if (w, h) == (WINDOW_H, 24):
            dorm_model, dorm_feats = mdl, feats
    pred["note"] = ("Positive class = activity ends before the horizon. Label balance is disclosed per spec; "
                    "a model is only useful where it beats the volume-only baseline.")

    # 2-D projection of fingerprints for visualisation only
    from sklearn.decomposition import PCA
    pca = PCA(2, random_state=0).fit(Z)
    P = pca.transform(Z)
    rng = np.random.default_rng(0)
    idx = rng.choice(len(Z), size=min(len(Z), 2500), replace=False)
    proj = {"explained_variance": pca.explained_variance_ratio_.round(4).tolist(),
            "loadings": {f: pca.components_[:, i].round(3).tolist() for i, f in enumerate(M.CLUSTER_FEATURES)},
            "points": [{"x": round(float(P[i, 0]), 3), "y": round(float(P[i, 1]), 3), "c": int(km.labels_[i]),
                        "pool_id": int(A.pool_id.iloc[i]), "iso": bool(iso_flag[i])} for i in idx]}

    # ---------------- assessments
    ref = {feat: A[feat].astype(float).values for feat, _ in ASSESSMENT_DIMS.values() if feat in A}
    ref.setdefault("top10_holder_pct", np.array([np.nan]))
    if dorm_model is not None:
        F6["p_dormant_24h"] = dorm_model.predict_proba(M.prepare_matrix(F6, dorm_feats))[:, 1]
    else:
        F6["p_dormant_24h"] = np.nan

    # ---------------- persist
    now = utcnow()
    with session() as s:
        s.execute(delete(TokenFeature).where(TokenFeature.feature_version == FEATURE_VERSION))
        s.execute(delete(BehaviorCluster).where(BehaviorCluster.model_version == MODEL_VERSION))
        s.execute(delete(AnomalyEvent))
        s.execute(delete(SurvivalRecord))
        s.execute(delete(ModelPrediction).where(ModelPrediction.model_version == MODEL_VERSION))
        for F, w in ((F6, "6h"), (F1, "1h")):
            for r in F.to_dict("records"):
                feats = {k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in r.items()
                         if k in FEATURES + ["total_volume_usd", "graduated_in_window", "n_candles"]}
                s.add(TokenFeature(pool_id=int(r["pool_id"]), feature_window=w, feature_version=FEATURE_VERSION,
                                   as_of=(r["t0"] + pd.Timedelta(hours=float(w[:-1]))).to_pydatetime(),
                                   features=feats, computed_at=now))
        for r in F6.itertuples():
            s.add(BehaviorCluster(pool_id=int(r.pool_id), model_version=MODEL_VERSION, feature_window="6h",
                                  cluster_id=int(r.cluster_id), cluster_label=r.cluster_label,
                                  distance_to_centroid=None if pd.isna(r.dist_to_centroid) else float(r.dist_to_centroid),
                                  assigned_at=now))
            s.add(SurvivalRecord(pool_id=int(r.pool_id), event_definition=f"activity_dormancy_{DORMANCY_HOURS:.0f}h_"
                                 f"{ACTIVITY_MIN_USD:.0f}usd", baseline_reserve_usd=None,
                                 duration_hours=float(r.duration_h), event_observed=bool(r.dormant), computed_at=now))
            rowd = F6.loc[F6.pool_id == r.pool_id].iloc[0].to_dict()
            p = None if pd.isna(r.p_dormant_24h) else float(r.p_dormant_24h)
            s.add(ModelPrediction(pool_id=int(r.pool_id), model_name="assessment", model_version=MODEL_VERSION,
                                  feature_window="6h", as_of=(r.t0 + pd.Timedelta(hours=WINDOW_H)).to_pydatetime(),
                                  prediction=p if p is not None else -1.0,
                                  explanation=json.loads(json.dumps(assess(rowd, ref, p), default=float)),
                                  created_at=now))
        for r, sc_, fl, rs in zip(A.itertuples(), iso_score, iso_flag, iso_reasons):
            if fl:
                txt = "; ".join(f"{x['feature']} {x['direction']} typical ({x['z']:+.1f} SD)" for x in rs)
                s.add(AnomalyEvent(pool_id=int(r.pool_id), detected_at=now,
                                   observation_ts=(r.t0 + pd.Timedelta(hours=WINDOW_H)).to_pydatetime(),
                                   metric="early_behaviour_vector", baseline_value=0.0, observed_value=float(sc_),
                                   score=float(sc_), method="isolation_forest_2pct",
                                   reason=f"Unusual first-{WINDOW_H}h profile: {txt}", details={"top_features": rs}))
        for e in series_events + panel_events:
            s.add(AnomalyEvent(pool_id=int(e["pool_id"]), detected_at=now, observation_ts=pd.Timestamp(e["ts"]).to_pydatetime(),
                               metric=e["metric"], baseline_value=e["baseline"], observed_value=e["observed"],
                               score=None, method=e["method"], reason=e["reason"], details=None))
        s.commit()

    # reproducible, versioned feature dataset (the exact matrix the models were trained on)
    for F, w in ((F6, "6h"), (F1, "1h")):
        cols = [c for c in ["pool_id", "t0", "obs_end"] + FEATURES + ["total_volume_usd", "graduated_in_window", "n_candles",
                                                                     "active_hours", "dormant", "duration_h", "age_h"] if c in F]
        F[cols].to_csv(SUMMARY_PATH.parent / f"features_{FEATURE_VERSION}_{w}.csv", index=False)

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"version": MODEL_VERSION, "feature_version": FEATURE_VERSION, "window_h": WINDOW_H,
                 "imputer": imp, "scaler": sc, "kmeans": km, "clusters": desc, "isolation_forest": iso,
                 "dormancy_model": dorm_model, "dormancy_features": dorm_feats,
                 "reference": {"pool_ids": A["pool_id"].values, "Z": Z,
                               "outcomes": A[["pool_id", "active_hours", "dormant", "duration_h", "age_h"]]},
                 "assessment_ref": ref, "trained_at": now.isoformat()}, MODEL_PATH)

    # ---------------- summary for the dashboard
    with session() as s:
        calls = dict(s.execute(select(ApiCall.provider, func.count()).group_by(ApiCall.provider)).all())
        panel = dict(s.execute(select(Pool.monitor_status, func.count()).group_by(Pool.monitor_status)).all())
        census = s.execute(select(func.min(MarketObservation.observed_at), func.max(MarketObservation.observed_at),
                                  func.count()).where(MarketObservation.endpoint == "new_pools")).one()
    summary = {
        "generated_at": now.isoformat() + "Z", "model_version": MODEL_VERSION, "feature_version": FEATURE_VERSION,
        "feature_files": [f"data/processed/features_{FEATURE_VERSION}_{w}.csv" for w in ("6h", "1h")],
        "coverage": {
            "launches_with_ohlcv": int(len(L)), "launches_featured_6h": int(len(F6)), "active_6h": int(len(A)),
            "by_cohort": F6["cohort"].value_counts().to_dict(),
            "launch_time_range": [str(F6.t0.min()), str(F6.t0.max())],
            "pool_status_counts": panel, "census_observations": int(census[2]),
            "census_range": [str(census[0]), str(census[1])], "api_calls_by_label": calls},
        "eda": {
            "dex_share": F6["dex_id"].value_counts(normalize=True).round(4).to_dict(),
            "active_share_6h": float(F6.active.mean()),
            "graduated_share": float(F6["graduated"].fillna(False).astype(bool).mean()),
            "graduated_within_6h_share": float(F6["graduated_in_window"].mean()),
            "early_volume_quantiles_usd": {q: float(F6.total_volume_usd.quantile(q)) for q in (0.25, 0.5, 0.75, 0.9, 0.99)},
            "dormant_share": float(F6.dormant.mean()),
            "active_hours_quantiles": {q: float(F6.active_hours.quantile(q)) for q in (0.25, 0.5, 0.75, 0.9)},
            "reserve_now_quantiles_usd": {q: float(F6.reserve_now.quantile(q)) for q in (0.25, 0.5, 0.75, 0.9)},
            "early_volume_hist": np.histogram(np.log10(F6.total_volume_usd.clip(lower=1)), bins=24, range=(0, 7))[0].tolist(),
            "launches_per_hour_of_day": F6["t0"].dt.hour.value_counts().sort_index().to_dict(),
        },
        "fingerprints": {"features": FEATURES, "window_h": WINDOW_H, "min_active_volume_usd": M.MIN_ACTIVE_VOLUME_USD,
                         "evaluation": ev["candidates"], "selected_k": k, "clusters": desc, "projection": proj,
                         "inactive_segment": {"label": INACTIVE_LABEL, "size": int((~F6.active).sum())},
                         "outcomes": F6.groupby("cluster_label").agg(
                             n=("pool_id", "size"), dormant_share=("dormant", "mean"),
                             median_active_hours=("active_hours", "median"),
                             graduated_share=("graduated", lambda x: float(pd.Series(x).fillna(False).astype(bool).mean())),
                             median_reserve_now=("reserve_now", "median")).reset_index().to_dict("records")},
        "anomalies": {"isolation_forest_flagged": int(iso_flag.sum()), "series_events": len(series_events),
                      "panel_events": len(panel_events),
                      "by_method": pd.Series([e["method"] for e in series_events + panel_events]
                                             + ["isolation_forest_2pct"] * int(iso_flag.sum())).value_counts().to_dict()},
        "survival": surv,
        "prediction": pred,
        "runtime_s": (utcnow() - t_start).total_seconds(),
    }
    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_PATH.write_text(json.dumps(summary, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)),
                            encoding="utf-8")
    log.info("pipeline done in %.1fs: k=%d, model=%s", summary["runtime_s"], k, pred.get("selected"))
    return summary
