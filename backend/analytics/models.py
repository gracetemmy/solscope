"""Behavioural fingerprinting, anomaly detection, survival analysis and dormancy prediction."""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from sklearn.cluster import HDBSCAN, KMeans
from sklearn.ensemble import HistGradientBoostingClassifier, IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (adjusted_rand_score, average_precision_score, brier_score_loss,
                             davies_bouldin_score, f1_score, precision_score, recall_score, roc_auc_score,
                             silhouette_score)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.analytics.features import FEATURES

warnings.filterwarnings("ignore", category=FutureWarning)

# Behaviour is only clusterable if there was trading. Launches below this early volume form a rule-based
# segment ("no meaningful early trading") instead of being forced into clusters.
MIN_ACTIVE_VOLUME_USD = 100.0
CLUSTER_FEATURES = FEATURES

FEATURE_WORDS = {
    "log_volume": ("high early volume", "low early volume"),
    "active_share": ("continuous trading", "sparse trading"),
    "volume_cv": ("bursty volume", "steady volume"),
    "front_load": ("front-loaded", "back-loaded"),
    "log_return": ("rising price", "falling price"),
    "max_drawdown": ("deep drawdown", "shallow drawdown"),
    "volatility": ("volatile", "calm price"),
    "peak_time": ("late peak", "early peak"),
    "fade_share": ("early fade", "active to window end"),
}


# ---------------------------------------------------------------------------------------------- preprocessing
def prepare_matrix(df: pd.DataFrame, cols=CLUSTER_FEATURES) -> pd.DataFrame:
    X = df[cols].astype(float).copy()
    X["log_return"] = X["log_return"].clip(-5, 5)
    X["volatility"] = np.log1p(X["volatility"].clip(lower=0))
    X["volume_cv"] = np.log1p(X["volume_cv"].clip(lower=0))
    return X


def fit_scaler(X: pd.DataFrame):
    imp = SimpleImputer(strategy="median").fit(X)
    sc = StandardScaler().fit(imp.transform(X))
    return imp, sc


# ---------------------------------------------------------------------------------------------- clustering
def evaluate_clustering(Z: np.ndarray, ks=range(2, 9), seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    res = []
    sample = rng.choice(len(Z), size=min(len(Z), 3000), replace=False)
    for k in ks:
        km = KMeans(k, n_init=10, random_state=seed).fit(Z)
        lab = km.labels_
        # stability: ARI between fits on two random 80% subsamples, compared on the full set
        aris = []
        for b in range(5):
            idx = rng.choice(len(Z), size=int(0.8 * len(Z)), replace=False)
            m2 = KMeans(k, n_init=5, random_state=seed + b + 1).fit(Z[idx])
            aris.append(adjusted_rand_score(lab, m2.predict(Z)))
        res.append({"method": "kmeans", "k": k,
                    "silhouette": float(silhouette_score(Z[sample], lab[sample])),
                    "davies_bouldin": float(davies_bouldin_score(Z, lab)),
                    "stability_ari": float(np.mean(aris)),
                    "smallest_cluster_share": float(np.bincount(lab).min() / len(lab))})
    hd = HDBSCAN(min_cluster_size=max(15, len(Z) // 50)).fit(Z)
    lab = hd.labels_
    mask = lab >= 0
    n_cl = len(set(lab[mask]))
    res.append({"method": "hdbscan", "k": n_cl, "noise_share": float((~mask).mean()),
                "silhouette": float(silhouette_score(Z[mask], lab[mask])) if n_cl > 1 else None,
                "davies_bouldin": float(davies_bouldin_score(Z[mask], lab[mask])) if n_cl > 1 else None})
    return {"candidates": res}


def choose_k(evals: list[dict]) -> int:
    """Highest silhouette among stable (ARI>=0.8), non-degenerate (smallest cluster >=3%) k in 3..8;
    falls back to the best silhouette overall."""
    km = [e for e in evals if e["method"] == "kmeans"]
    ok = [e for e in km if e["k"] >= 3 and e["stability_ari"] >= 0.8 and e["smallest_cluster_share"] >= 0.03]
    pick = max(ok or km, key=lambda e: e["silhouette"])
    return int(pick["k"])


def describe_clusters(Z: np.ndarray, labels: np.ndarray, cols=CLUSTER_FEATURES) -> dict[int, dict]:
    out = {}
    for c in sorted(set(labels)):
        m = Z[labels == c].mean(axis=0)
        order = np.argsort(-np.abs(m))[:2]
        words = [FEATURE_WORDS[cols[i]][0 if m[i] > 0 else 1] for i in order]
        out[int(c)] = {"label": ", ".join(words).capitalize(),
                       "centroid_z": {cols[i]: round(float(m[i]), 3) for i in range(len(cols))},
                       "size": int((labels == c).sum())}
    return out


# ---------------------------------------------------------------------------------------------- anomalies
def isolation_anomalies(Z: np.ndarray, cols=CLUSTER_FEATURES, contamination: float = 0.02, seed: int = 0):
    iso = IsolationForest(n_estimators=300, contamination=contamination, random_state=seed).fit(Z)
    score = -iso.score_samples(Z)  # higher = more unusual
    flag = iso.predict(Z) == -1
    reasons = []
    for z in Z:
        top = np.argsort(-np.abs(z))[:3]
        reasons.append([{"feature": cols[i], "z": round(float(z[i]), 2),
                         "direction": "above" if z[i] > 0 else "below"} for i in top])
    return iso, score, flag, reasons


def series_anomalies(s15: pd.DataFrame, t0: pd.Timestamp, lookback: int = 24) -> list[dict]:
    """Rule-based events on the stitched 15-minute series. Each carries metric, baseline, observed, reason."""
    ev = []
    s = s15.copy()
    full = pd.date_range(s.index.min(), s.index.max(), freq="15min")
    vol = s["volume_usd"].reindex(full).fillna(0.0)  # no candle = no trades = $0 (true zero, not missing)
    base = vol.shift(1).rolling(lookback, min_periods=8).mean()
    last_flag = None
    for ts, v in vol.items():
        b = base.get(ts)
        if b is None or pd.isna(b) or (ts - t0) < pd.Timedelta(hours=2):
            continue
        ref = max(float(b), 100.0)  # floor: a revival after silence is only a spike against a $100 reference
        if v >= 10 * ref and v >= 1000:
            # report the onset of an episode, not every candle in it
            if last_flag is None or ts - last_flag > pd.Timedelta(hours=2):
                ev.append({"ts": ts, "metric": "volume_15m_usd", "baseline": float(b), "observed": float(v),
                           "method": "rolling_mean_x10",
                           "reason": f"15-min volume ${v:,.0f} was {v / ref:,.0f}x the trailing 6h average "
                                     f"(${b:,.0f}; reference floored at $100), above the $1,000 floor"})
            last_flag = ts
    close = s["close"]
    prev = close.shift(1)
    for ts in s.index[1:]:
        c, p, v = close.get(ts), prev.get(ts), s["volume_usd"].get(ts)
        if p and c and p > 0 and c / p <= 0.5 and (v or 0) >= 500:
            ev.append({"ts": ts, "metric": "price_change_15m", "baseline": float(p), "observed": float(c),
                       "method": "candle_drop_50pct",
                       "reason": f"Price fell {(1 - c / p):.0%} between consecutive traded 15-min candles "
                                 f"on ${v:,.0f} volume"})
    return ev


def panel_anomalies(obs: pd.DataFrame, migrated_pool_ids: set[int]) -> list[dict]:
    """Liquidity drops between consecutive SOLSCOPE snapshots (>50%), excluding launchpad bonding-curve pools
    whose token has migrated (liquidity moved, not withdrawn)."""
    ev = []
    for pid, g in obs[obs.endpoint == "pools_multi"].groupby("pool_id"):
        g = g.dropna(subset=["reserve_usd"])
        r = g["reserve_usd"].values
        for i in range(1, len(r)):
            if r[i - 1] >= 1000 and r[i] <= 0.5 * r[i - 1] and pid not in migrated_pool_ids:
                ev.append({"pool_id": int(pid), "ts": g["observed_at"].iloc[i], "metric": "reserve_usd",
                           "baseline": float(r[i - 1]), "observed": float(r[i]), "method": "snapshot_drop_50pct",
                           "reason": f"Pool liquidity fell from ${r[i - 1]:,.0f} to ${r[i]:,.0f} "
                                     f"({1 - r[i] / r[i - 1]:.0%}) between consecutive snapshots"})
    return ev


# ---------------------------------------------------------------------------------------------- survival
def km_curves(df: pd.DataFrame, group_col: str | None, max_h: float = 168) -> dict:
    from lifelines import KaplanMeierFitter
    from lifelines.statistics import multivariate_logrank_test
    grid = np.concatenate([np.arange(0, 6, 0.25), np.arange(6, 24, 1), np.arange(24, max_h + 1, 4)])
    out = {"grid_h": grid.tolist(), "groups": []}
    groups = [("All launches", df)] if group_col is None else list(df.groupby(group_col))
    out["dropped"] = 0
    for name, g in groups:
        if len(g) < 10:
            out["dropped"] += 1
            continue
        kmf = KaplanMeierFitter().fit(g["duration_h"], g["dormant"])
        sf = kmf.survival_function_at_times(grid).values
        ci = kmf.confidence_interval_survival_function_
        lo = np.interp(grid, ci.index.values, ci.iloc[:, 0].values)
        hi = np.interp(grid, ci.index.values, ci.iloc[:, 1].values)
        med = kmf.median_survival_time_
        out["groups"].append({"name": str(name), "n": int(len(g)), "events": int(g["dormant"].sum()),
                              "median_h": None if not np.isfinite(med) else float(med),
                              "survival": sf.round(4).tolist(), "ci_low": lo.round(4).tolist(),
                              "ci_high": hi.round(4).tolist(),
                              "s_at": {h: float(kmf.predict(h)) for h in (1, 6, 24, 72)}})
    if group_col is not None and df[group_col].nunique() > 1:
        lr = multivariate_logrank_test(df["duration_h"], df[group_col], df["dormant"])
        out["logrank"] = {"statistic": float(lr.test_statistic), "p_value": float(lr.p_value)}
    return out


def cox_model(df: pd.DataFrame, cols: list[str]) -> dict:
    """Cox PH on early features; reported as associations (hazard ratios), not causes."""
    from lifelines import CoxPHFitter
    from lifelines.statistics import proportional_hazard_test
    d = df[cols + ["duration_h", "dormant"]].dropna().copy()
    for c in cols:  # standardise so hazard ratios are per 1 SD
        sd = d[c].std()
        d[c] = (d[c] - d[c].mean()) / (sd if sd > 0 else 1)
    cph = CoxPHFitter(penalizer=0.01).fit(d, "duration_h", "dormant")
    s = cph.summary
    try:
        ph = proportional_hazard_test(cph, d, time_transform="rank").summary
        ph_viol = [c for c in cols if c in ph.index.get_level_values(0) and float(ph.loc[c, "p"].min()) < 0.01]
    except Exception:
        ph_viol = None
    return {"n": int(len(d)), "events": int(d["dormant"].sum()), "concordance": float(cph.concordance_index_),
            "terms": [{"feature": c, "hazard_ratio_per_sd": float(s.loc[c, "exp(coef)"]),
                       "ci_low": float(s.loc[c, "exp(coef) lower 95%"]),
                       "ci_high": float(s.loc[c, "exp(coef) upper 95%"]), "p": float(s.loc[c, "p"])}
                      for c in cols],
            "ph_assumption_violations": ph_viol}


# ---------------------------------------------------------------------------------------------- prediction
def dormancy_model(df: pd.DataFrame, cols: list[str], horizon_h: float = 24, window_h: float = 6) -> dict:
    """Predict: will activity end before `horizon_h`, using features from the first `window_h` hours?

    Population (all knowable at prediction time t0+window): launches old enough for the label to be known
    (age >= horizon + 24h quiet rule), with >= $100 volume in the window and a trade in its final 30 minutes
    (i.e. still trading when the prediction is made). Chronological split on launch time: 60/20/20.
    """
    still_trading = df["fade_share"] * window_h * 60 <= 30
    d = df[(df["age_h"] >= horizon_h + 24) & (df["total_volume_usd"] >= MIN_ACTIVE_VOLUME_USD)
           & still_trading].copy()
    d = d.sort_values("t0")
    d["y"] = (d["active_hours"] < horizon_h).astype(int)
    n = len(d)
    if n < 200 or d["y"].nunique() < 2:
        return {"status": "insufficient_data", "n": int(n)}
    i1, i2 = int(n * 0.6), int(n * 0.8)
    tr, va, te = d.iloc[:i1], d.iloc[i1:i2], d.iloc[i2:]
    X = lambda x: prepare_matrix(x, cols)
    models = {
        "baseline_volume_only": make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                                              LogisticRegression(max_iter=1000)),
        "logistic_regression": make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                                             LogisticRegression(max_iter=2000, C=1.0)),
        "gradient_boosting": HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=300,
                                                            l2_regularization=1.0, random_state=0),
    }
    res = {"status": "ok", "target": f"activity ends before {horizon_h:.0f}h (features: first {window_h:.0f}h)",
           "n_train": len(tr), "n_val": len(va), "n_test": len(te),
           "positive_rate": {"train": float(tr.y.mean()), "val": float(va.y.mean()), "test": float(te.y.mean())},
           "split": "chronological by launch time",
           "train_period": [str(tr.t0.min()), str(tr.t0.max())], "val_period": [str(va.t0.min()), str(va.t0.max())],
           "test_period": [str(te.t0.min()), str(te.t0.max())], "models": {}}
    fitted = {}
    for name, m in models.items():
        use = ["log_volume"] if name == "baseline_volume_only" else cols
        m.fit(X(tr)[use], tr.y)
        fitted[name] = (m, use)
        pv = m.predict_proba(X(va)[use])[:, 1]
        # threshold chosen on validation (max F1), then applied to test
        ths = np.linspace(0.05, 0.95, 91)
        th = float(ths[np.argmax([f1_score(va.y, pv >= t, zero_division=0) for t in ths])])
        p = m.predict_proba(X(te)[use])[:, 1]
        res["models"][name] = {
            "features": use, "threshold": th,
            "roc_auc": float(roc_auc_score(te.y, p)), "pr_auc": float(average_precision_score(te.y, p)),
            "brier": float(brier_score_loss(te.y, p)),
            "precision": float(precision_score(te.y, p >= th, zero_division=0)),
            "recall": float(recall_score(te.y, p >= th, zero_division=0)),
            "f1": float(f1_score(te.y, p >= th, zero_division=0))}
    best = max((k for k in res["models"] if k != "baseline_volume_only"), key=lambda k: res["models"][k]["pr_auc"])
    res["selected"] = best
    res["beats_baseline"] = res["models"][best]["pr_auc"] > res["models"]["baseline_volume_only"]["pr_auc"]
    m, use = fitted[best]
    pi = permutation_importance(m, X(te)[use], te.y, scoring="average_precision", n_repeats=10, random_state=0)
    res["permutation_importance"] = sorted(
        [{"feature": f, "importance": float(v), "std": float(s)} for f, v, s in
         zip(use, pi.importances_mean, pi.importances_std)], key=lambda r: -r["importance"])
    lr, lr_use = fitted["logistic_regression"]
    coefs = lr[-1].coef_[0]
    res["logistic_coefficients"] = sorted([{"feature": f, "coef_per_sd": float(c)} for f, c in zip(lr_use, coefs)],
                                          key=lambda r: -abs(r["coef_per_sd"]))
    # refit selected model on train+val for scoring new launches
    m.fit(X(pd.concat([tr, va]))[use], pd.concat([tr, va]).y)
    res["_model"] = m
    res["_features"] = use
    return res
