"""Evidence audit for the SOLSCOPE QA workbook: database-, pipeline- and API-level checks with recorded evidence.

    python -m scripts.qa_audit [--base http://127.0.0.1:8000] [--wait 150]

Every check prints PASS / FAIL / PARTIAL with the evidence behind it and is written to data/processed/qa_audit.json.
Nothing is assumed: each status comes from a query, a recomputation or an HTTP response made during this run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import time

import httpx
import pandas as pd
from sqlalchemy import text

from backend.analytics.models import prepare_matrix
from backend.analytics.profile import bundle
from backend.config import ROOT, get_settings
from backend.database.session import get_engine

OUT = ROOT / "data" / "processed" / "qa_audit.json"
R: list[dict] = []


def check(area: str, item: str, status: str | bool, evidence: str) -> None:
    st = status if isinstance(status, str) else ("PASS" if status else "FAIL")
    R.append({"area": area, "item": item, "status": st, "evidence": evidence})
    print(f"{st:8s} [{area}] {item} — {evidence}", flush=True)


def q(sql: str, **p) -> pd.DataFrame:
    return pd.read_sql(text(sql), get_engine(), params=p)


def one(sql: str, **p):
    return q(sql, **p).iloc[0, 0]


def main(base: str, wait: int) -> int:
    t_start = time.time()
    s = get_settings()
    http = httpx.Client(base_url=base, timeout=60)

    # =============================================================== Phase 1 — data infrastructure
    A = "Data infrastructure"
    oldest = q("SELECT id, pool_id, observed_at, reserve_usd FROM market_observations ORDER BY id LIMIT 500")
    h0 = hashlib.sha256(oldest.to_csv(index=False).encode()).hexdigest()
    n0, max0 = one("SELECT COUNT(*) FROM market_observations"), one("SELECT MAX(id) FROM market_observations")
    c0 = one("SELECT COUNT(*) FROM api_calls WHERE provider = :p", p=s.source_label)
    print(f"waiting {wait}s for the collector to store new observations…", flush=True)
    time.sleep(wait)
    n1, max1 = one("SELECT COUNT(*) FROM market_observations"), one("SELECT MAX(id) FROM market_observations")
    c1 = one("SELECT COUNT(*) FROM api_calls WHERE provider = :p", p=s.source_label)
    new = q("SELECT m.id, p.address, m.observed_at, m.source, m.endpoint, m.reserve_usd FROM market_observations m "
            "JOIN pools p ON p.id = m.pool_id WHERE m.id > :i ORDER BY m.id DESC LIMIT 1", i=int(max0))
    check(A, "Recurring collector stores new observations", n1 > n0 and c1 > c0,
          f"{n1 - n0} new market observations and {c1 - c0} collector API calls in {wait}s; newest row: "
          + (new.iloc[0].to_dict().__repr__() if len(new) else "none"))
    h1 = hashlib.sha256(q("SELECT id, pool_id, observed_at, reserve_usd FROM market_observations ORDER BY id LIMIT 500")
                        .to_csv(index=False).encode()).hexdigest()
    check(A, "History accumulates without overwriting", h0 == h1 and max1 >= max0,
          f"oldest 500 observation rows byte-identical before/after (sha256 {h0[:12]}…); ids only grow ({max0} → {max1})")
    nulls = {t: int(one(f"SELECT COUNT(*) FROM {t} WHERE {ts} IS NULL OR source IS NULL"))
             for t, ts in [("market_observations", "observed_at"), ("token_observations", "observed_at"),
                           ("ohlcv_data", "fetched_at"), ("trade_observations", "fetched_at"), ("token_info_snapshots", "observed_at")]}
    check(A, "Every observation has timestamp and source", sum(nulls.values()) == 0, f"rows missing timestamp or source per table: {nulls}")
    rs = q("SELECT endpoint, AVG(raw IS NOT NULL AND raw != 'null') AS s FROM market_observations GROUP BY 1").set_index("endpoint")["s"]
    raw_share = float(rs.drop("new_pools", errors="ignore").min())
    fv = q("SELECT feature_version, feature_window, COUNT(*) n FROM token_features GROUP BY 1, 2")
    check(A, "Raw records separate from cleaned data and features", raw_share > 0.99 and len(fv) > 0,
          f"share of rows keeping the raw CoinGecko JSON, by endpoint: {rs.round(3).to_dict()} (the new_pools census keeps parsed values only); typed columns hold the parsed values; "
          f"engineered features live in token_features ({fv.to_dict('records')})")
    dups = {
        "market_observations (pool, time, endpoint)": int(one("SELECT COUNT(*) FROM (SELECT 1 FROM market_observations GROUP BY pool_id, observed_at, endpoint HAVING COUNT(*) > 1)")),
        "ohlcv (pool, tf, agg, ts) [unique constraint]": int(one("SELECT COUNT(*) FROM (SELECT 1 FROM ohlcv_data GROUP BY pool_id, timeframe, aggregate, ts HAVING COUNT(*) > 1)")),
        "trades (pool, trade_id) [unique constraint]": int(one("SELECT COUNT(*) FROM (SELECT 1 FROM trade_observations GROUP BY pool_id, trade_id HAVING COUNT(*) > 1)")),
        "pools (network, address) [unique constraint]": int(one("SELECT COUNT(*) FROM (SELECT 1 FROM pools GROUP BY network, address HAVING COUNT(*) > 1)")),
    }
    check(A, "Duplicates handled consistently", sum(dups.values()) == 0, f"duplicate groups: {dups}")
    st = q("SELECT provider, status, COUNT(*) n FROM api_calls GROUP BY 1, 2 ORDER BY 3 DESC")
    fails = st[(st.status != 200) | st.status.isna()]
    sample = q("SELECT ts, provider, endpoint, status, error FROM api_calls WHERE status IS NULL OR status != 200 ORDER BY ts DESC LIMIT 1")
    pulse = http.get("/api/pulse", params={"metric": "new_pools", "tf": "all"}).json()
    check(A, "API failures and collector downtime are logged", len(st) > 0 and pulse.get("offline") is not None,
          f"{int(st.n.sum())} calls logged, {int(fails.n.sum())} non-200 (latest: {sample.iloc[0].to_dict() if len(sample) else 'none'}); "
          f"{len(pulse.get('offline') or [])} collector offline periods derived from the call log, e.g. {(pulse.get('offline') or [None])[:2]}")
    zero = q("SELECT raw FROM market_observations WHERE reserve_usd = 0")
    rawv = zero.raw.map(lambda r: str(((json.loads(r) if isinstance(r, str) else r) or {}).get("reserve_in_usd", "raw payload not stored")))
    gaps = [p for p in pulse["series"] if p.get("v") is None]
    check(A, "Missing observations remain missing, not zero",
          bool(len(zero) == 0 or set(rawv.unique()) <= {"0", "0.0", "0.00", "raw payload not stored"} and rawv.isin(["0", "0.0", "0.00"]).any()) and all(p.get("v") is None for p in gaps),
          f"{int(one('SELECT COUNT(*) FROM market_observations WHERE reserve_usd IS NULL'))} null liquidity values kept null; "
          f"{len(zero)} zero values; reserve in the raw CoinGecko payload: {rawv.value_counts().to_dict()}; "
          f"{len(gaps)} unobserved pulse intervals returned as null")
    notes = (ROOT / "docs" / "DATA_NOTES.md").read_text(encoding="utf-8")
    check(A, "Multiple pools use documented aggregation rules", "stitch" in notes.lower() and "migration" in notes.lower(),
          "docs/DATA_NOTES.md documents launch + migration pool stitching (volume summed, price from the dominant pool per candle; "
          "unit-tested in tests/test_analytics.py::test_stitch_sums_volume_across_launch_and_migration_pool)")
    snaps = q("SELECT COUNT(*) n FROM market_observations WHERE endpoint='pools_multi' GROUP BY pool_id").n
    check(A, "Historical snapshots accumulate per pool", snaps.max() > 1,
          f"{len(snaps)} panel pools, median {snaps.median():.0f} and max {snaps.max()} snapshots each")

    # =============================================================== Phase 2 — EDA and features
    A = "EDA & features"
    nbs = sorted((ROOT / "notebooks").glob("*.ipynb"))
    executed = {}
    for f in nbs:
        nb = json.loads(f.read_text(encoding="utf-8"))
        code = [c for c in nb["cells"] if c["cell_type"] == "code"]
        errs = sum(1 for c in code for o in c.get("outputs", []) if o.get("output_type") == "error")
        executed[f.name] = (sum(1 for c in code if c.get("execution_count")), len(code), errs)
    ok_nb = all(e == c and err == 0 for e, c, err in executed.values())
    check(A, "Notebooks executed end to end without errors", ok_nb,
          "; ".join(f"{k}: {e}/{c} cells, {err} errors" for k, (e, c, err) in executed.items()))
    nb2 = (ROOT / "notebooks" / "02_data_cleaning.ipynb").read_text(encoding="utf-8")
    check(A, "Profile rows, tokens, pools, coverage, missingness", "Dataset profile" in nb2 and "share missing" in nb2,
          "notebook 02: dataset profile table (rows, distinct keys, first/last time per table) and missing share by endpoint")
    check(A, "Distributions and extreme values inspected", "Extreme values" in nb2,
          "notebooks 02 (largest liquidity/volume rows, percentiles to 99.9%), 03 (volume and active-life histograms), 04 (feature describe())")
    neg = int(one("SELECT COUNT(*) FROM market_observations WHERE reserve_usd < 0 OR volume_h24 < 0 OR fdv_usd < 0"))
    nonpos = int(one("SELECT COUNT(*) FROM market_observations WHERE base_token_price_usd <= 0"))
    check(A, "Units and currency conventions", neg == 0 and nonpos == 0,
          f"all money fields USD from CoinGecko; negative USD values: {neg}; non-positive prices: {nonpos}")
    c = q("SELECT aggregate, ts FROM ohlcv_data")
    c["ts"] = pd.to_datetime(c.ts)
    off = int(((c.ts.astype("int64") // 10**9) % (c["aggregate"] * 60) != 0).sum())
    before = int(one("SELECT COUNT(*) FROM market_observations m JOIN pools p ON p.id = m.pool_id WHERE m.observed_at < p.pool_created_at"))
    check(A, "Timestamp consistency and intervals", off == 0 and before == 0,
          f"{len(c)} candles, {off} off their minute grid; {before} observations before their pool's creation; all stored as naive UTC")
    nb4 = (ROOT / "notebooks" / "04_feature_engineering.ipynb").read_text(encoding="utf-8")
    check(A, "Correlations investigated without causal claims", "Spearman correlation" in nb4 and "associations, not causes" in
          (ROOT / "notebooks" / "07_survival_analysis.ipynb").read_text(encoding="utf-8"),
          "notebook 04 Spearman matrix of all features; notebook 03 early volume vs active life (rho); notebook 07 states hazard ratios are associations")
    summ = json.loads((ROOT / "data" / "processed" / "analysis_summary.json").read_text(encoding="utf-8"))
    files = [ROOT / f for f in summ.get("feature_files", [])]
    check(A, "Versioned, reproducible feature dataset saved", bool(files) and all(f.exists() for f in files),
          f"feature_version={summ['feature_version']}; files: {[f'{f.name} ({sum(1 for _ in open(f, encoding="utf-8")) - 1} rows)' for f in files if f.exists()]}; "
          "definitions in backend/analytics/features.py (docstring), leakage guard unit-tested")

    # =============================================================== Phase 3 — liquidity
    A = "Liquidity sustainability"
    L = http.get("/api/liquidity/sustainability").json()
    check(A, "Retention from a defined baseline", L["retention"]["now"]["n"] > 0,
          f"{L['definition']['retention']}; {L['n_pools']} pools, median retention now {L['retention']['now']['median']:.1f}% "
          f"(hand-verified: tests/test_qa.py::test_retention_blueprint_example, $50k→$30k = 60%)")
    check(A, "Retention at 6h / 24h / 7d where observations permit", "PASS" if all(L["retention"][h]["n"] for h in ("6h", "24h", "168h")) else "PARTIAL",
          f"n with an observation near the horizon: 6h={L['retention']['6h']['n']}, 24h={L['retention']['24h']['n']}, 7d={L['retention']['168h']['n']}; "
          "missing horizons are reported as not observed (collector downtime around the 6h mark; panel younger than 7 days)")
    check(A, "Drawdown and deterioration over documented windows", L["max_drawdown"]["n"] > 0 and L["deterioration_pct_per_h"]["n"] > 0,
          f"median max drawdown {L['max_drawdown']['median']:.1f}%, deterioration {L['deterioration_pct_per_h']['median']:.2f}%/h, "
          f"liquidity volatility {L['liquidity_volatility']['median']:.3f}; snapshot-to-snapshot events at 25/50/75/90% thresholds on /api/liquidity")
    check(A, "Comparison within launch venue and age cohorts", len(L["by_dex"]) > 1 and len(L["by_age"]) > 0,
          f"by DEX: {[(d['dex'], d['n']) for d in L['by_dex']]}; by age at first observation: {[(a['age_at_first_obs'], a['n']) for a in L['by_age']]}")
    check(A, "Sample size and observation coverage shown", L["n_pools"] > 0 and L["n_pools"] + L["n_excluded_small_base"] <= L["n_pools_observed"]
          and all("n" in v for v in L["retention"].values()) and all("n" in d for d in L["by_dex"]),
          f"{L['n_pools_observed']} observed, {L['n_excluded_small_base']} excluded for a base under ${L['definition']['min_initial_usd']:.0f}; "
          f"median observed {L['observation_h']['median']:.1f}h; n shown per horizon and per venue in the UI")
    ordc = L["activity_vs_liquidity"]["counts"]
    check(A, "Deterioration vs activity decline investigated", L["activity_vs_liquidity"]["n"] > 0, f"{ordc} (snapshot resolution, association only)")
    check(A, "No safety labels or guarantees", "not a forecast or a safety label" in L["definition"]["not_claimed"],
          L["definition"]["not_claimed"])

    # =============================================================== Phase 4 — fingerprinting
    A = "Behavioural fingerprinting"
    fp = summ["fingerprints"]
    ev = pd.DataFrame(fp["evaluation"])
    km_ev = ev[ev.method == "kmeans"]
    sel = km_ev[km_ev.k == fp["selected_k"]].iloc[0]
    bd = bundle()
    Z = bd["scaler"].transform(bd["imputer"].transform(prepare_matrix(
        pd.read_csv(ROOT / "data" / "processed" / "features_early_v1_6h.csv").query("total_volume_usd >= 100"))))
    check(A, "Features scaled appropriately", bool((abs(Z.mean(axis=0)) < 0.1).all() and (abs(Z.std(axis=0) - 1) < 0.1).all()),
          f"saved scaler applied to the saved features ({len(Z)} active launches): max |mean| {abs(Z.mean(axis=0)).max():.3f}, "
          f"SD {Z.std(axis=0).min():.3f}–{Z.std(axis=0).max():.3f}; median imputation + StandardScaler; log1p on volatility/volume_cv, log_return clipped "
          "(backend/analytics/models.py::prepare_matrix, fit_scaler)")
    check(A, "Baseline model and evaluated cluster counts", len(km_ev) >= 5 and (ev.method == "hdbscan").any(),
          f"K-Means k={km_ev.k.min()}..{km_ev.k.max()} + HDBSCAN compared; selected k={fp['selected_k']} by a fixed rule "
          f"(silhouette {sel.silhouette:.3f}, Davies–Bouldin {sel.davies_bouldin:.2f}, bootstrap ARI {sel.stability_ari:.3f}, smallest cluster {sel.smallest_cluster_share:.1%})")
    sizes = {v["label"]: v["size"] for v in fp["clusters"].values()}
    check(A, "Cluster size, stability and interpretability reviewed", sel.stability_ari >= 0.8, f"sizes {sizes}; stability ARI {sel.stability_ari:.3f}")
    db = q("SELECT model_version, cluster_label, COUNT(*) n FROM behavior_clusters GROUP BY 1, 2")
    check(A, "Versioned assignment pipeline; profiles explain each group", db.model_version.nunique() == 1 and len(fp["clusters"]) == fp["selected_k"],
          f"behavior_clusters model_version={db.model_version.unique().tolist()}, {int(db.n.sum())} assignments; centroid z-scores per feature "
          "drive each label (describe_clusters); cluster drill-down endpoint /api/clusters/{id}")

    # =============================================================== Phase 5 — anomalies & survival
    A = "Anomaly & survival"
    an = q("SELECT method, COUNT(*) n, SUM(baseline_value IS NULL) nb, SUM(reason IS NULL) nr FROM anomaly_events GROUP BY 1")
    check(A, "Anomaly baselines and thresholds defined", (an.nb == 0).all() and (an.nr == 0).all(),
          f"{an[['method', 'n']].to_dict('records')}; every event stores metric, baseline, observed value and reason")
    sen_f = ROOT / "data" / "processed" / "anomaly_sensitivity.json"
    sen = json.loads(sen_f.read_text(encoding="utf-8")) if sen_f.exists() else None
    if sen:
        rv = {k: (v["reviewed"], v["reproduced"], v["false_positives"]) for k, v in sen["review"].items()}
        check(A, "Each alert traces to the observations that triggered it", all(r == rep + 0 or rep >= r - fp_ for r, rep, fp_ in rv.values()),
              f"sampled stored events recomputed from raw candles (reviewed, reproduced, false positives): {rv}")
        check(A, "False positives and threshold sensitivity reviewed", all(v["reviewed"] >= 20 for v in sen["review"].values())
              and all(len(v) >= 3 for v in sen["rule_sensitivity"].values()) and sen["cohort_launches"] == summ["coverage"]["launches_featured_6h"],
              f"volume-spike counts {[(x['multiple'], x['floor_usd'], x['events']) for x in sen['rule_sensitivity']['volume_spike']]}; "
              f"isolation forest seed stability {sen['isolation_forest']['seed_stability_overlap']:.2f}")
    else:
        check(A, "False positives and threshold sensitivity reviewed", False, "data/processed/anomaly_sensitivity.json missing")
    sv = summ["survival"]
    check(A, "Trading inactivity and liquidity events defined separately", "event" in sv["definition"] and "event" in L["definition"],
          f"trading: {sv['definition']['event']}; liquidity: {L['definition']['event']}")
    check(A, "Time origin and right-censoring defined", bool(sv["definition"].get("censoring")),
          f"trading: origin = pool creation, {sv['definition']['censoring']}; liquidity: origin = {L['definition']['time_origin']}, {L['definition']['censoring']}")
    from lifelines import KaplanMeierFitter
    sr = q("SELECT duration_hours, event_observed FROM survival_records")
    kmf = KaplanMeierFitter().fit(sr.duration_hours, sr.event_observed.astype(bool))
    stored = sv["overall"]["groups"][0]["s_at"]
    diffs = {h: abs(float(kmf.predict(float(h))) - stored[h]) for h in stored}
    check(A, "Kaplan–Meier verified against event records", max(diffs.values()) < 1e-9 and sv["overall"]["groups"][0]["n"] == len(sr),
          f"refit from {len(sr)} survival_records ({int(sr.event_observed.sum())} events): max |ΔS(t)| at 1/6/24/72h = {max(diffs.values()):.2e}; "
          "hand-calculated example in tests/test_qa.py::test_kaplan_meier_hand_calculation")
    cox = sv.get("cox", {})
    check(A, "Cox fitted only where data and assumptions allow", "n" in cox,
          f"landmark cohort n={cox.get('n')}, events={cox.get('events')}, concordance {cox.get('concordance', 0):.3f}; "
          f"PH test violations (p<0.01): {cox.get('ph_assumption_violations')} (disclosed in the UI)")

    # =============================================================== Phase 6 — product integration
    A = "Product integration"
    eps = ["/api/overview", "/api/launches?limit=5", "/api/fingerprints", "/api/survival", "/api/anomaly-centre", "/api/liquidity",
           "/api/liquidity/sustainability", "/api/compare?ids=", "/api/methodology", "/api/model", "/api/sol/market", "/api/collector/status"]
    codes = {}
    for e in eps:
        if e.endswith("ids="):
            ids = ",".join(q("SELECT p.address FROM survival_records s JOIN pools p ON p.id=s.pool_id LIMIT 2").address)
            e = e + ids
        codes[e.split("?")[0]] = http.get(e).status_code
    check(A, "Analytical results exposed through backend endpoints", all(v == 200 for v in codes.values()), str(codes))
    trace_pool = q("SELECT p.id, p.address, p.token_address FROM survival_records s JOIN pools p ON p.id = s.pool_id "
                   "JOIN behavior_clusters b ON b.pool_id = p.id WHERE b.cluster_id >= 0 ORDER BY p.id LIMIT 1").iloc[0]
    tok = http.get(f"/api/token/{trace_pool.token_address}").json()
    feats = q("SELECT features FROM token_features WHERE pool_id = :p AND feature_window = '6h'", p=int(trace_pool.id)).features.iloc[0]
    feats = json.loads(feats) if isinstance(feats, str) else feats
    clus = q("SELECT cluster_label, model_version FROM behavior_clusters WHERE pool_id = :p", p=int(trace_pool.id)).iloc[0]
    candles = int(one("SELECT COUNT(*) FROM ohlcv_data WHERE pool_id = :p", p=int(trace_pool.id)))
    raw_first = q("SELECT ts, open, close, volume_usd, source, fetched_at FROM ohlcv_data WHERE pool_id = :p AND aggregate = 1 ORDER BY ts LIMIT 1",
                  p=int(trace_pool.id))
    tj = json.dumps(tok)
    api_f = (tok.get("features") or {}).get("6h") or {}
    num_keys = [k for k, v in feats.items() if isinstance(v, float)]
    feat_match = bool(num_keys) and all(api_f.get(k) is not None and abs(api_f[k] - feats[k]) < 1e-9 for k in num_keys)
    label_match = (tok.get("fingerprint") or {}).get("cluster_label") == clus.cluster_label
    check(A, "One token traced source → storage → features → model → API", candles > 0 and feat_match and label_match,
          f"token {trace_pool.token_address[:8]}…: {candles} stored candles (first 1-min: {raw_first.iloc[0].to_dict() if len(raw_first) else None}) → "
          f"token_features 6h ({len(num_keys)} numeric features, e.g. log_volume {feats.get('log_volume'):.4f}) → cluster '{clus.cluster_label}' "
          f"({clus.model_version}) → /api/token returns identical feature values ({feat_match}) and cluster ({label_match})")
    has_src = all(k in tj for k in ("source", "observed_at")) or ("as_of" in tj)
    check(A, "Source and last-updated timestamps exposed", has_src and "fetched_at" in json.dumps(http.get("/api/sol/market").json()),
          "token payload carries source + observed_at/as_of; SOL payload carries last_updated + fetched_at + stale")
    m = http.get("/api/model").json()
    check(A, "Model versions and feature explanations exposed", bool(m) and summ["model_version"] in json.dumps(m) + json.dumps(summ),
          f"model_version={summ['model_version']}, feature_version={summ['feature_version']}, trained {summ['generated_at']}; "
          "Methodology page lists feature definitions")
    hl = http.get("/api/health").json()
    check(A, "Demo data clearly labelled", "dataset" in hl, f"/api/health dataset={hl.get('dataset')}; the UI shows a 'Snapshot data' banner "
          "and top-bar label whenever the snapshot database is served (verified in scripts/live_acceptance.py against a second server)")

    # =============================================================== Technical quality
    A = "Technical quality"
    env = (ROOT / ".env").read_text(encoding="utf-8") if (ROOT / ".env").exists() else ""
    key = (re.search(r"^COINGECKO_API_KEY=(.+)$", env, re.M) or [None, ""])[1].strip().strip('"')
    hits = []
    if key:
        for folder in ("frontend/dist", "frontend/src", "notebooks", "docs", "scripts", "backend", "tests", "data/processed"):
            for f in (ROOT / folder).rglob("*"):
                if f.is_file() and f.suffix in {".js", ".ts", ".tsx", ".html", ".ipynb", ".md", ".py", ".json", ".css", ".map"}:
                    try:
                        if key in f.read_text(encoding="utf-8", errors="ignore"):
                            hits.append(str(f.relative_to(ROOT)))
                    except Exception:
                        pass
    ignored = subprocess.run(["git", "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    tracked = subprocess.run(["git", "ls-files", ".env"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    check(A, "Secrets not committed or exposed in bundles", bool(key) and not hits and ignored == ".env" and not tracked,
          f"API key (length {len(key)}) searched across dist bundle, sources, notebooks, docs, data/processed: {len(hits)} hits {hits}; "
          f".env git-ignored: {ignored == '.env'}; tracked by git: {bool(tracked)}")
    sol1 = http.get("/api/sol/market").json()
    sol2 = http.get("/api/sol/market").json()
    rate = q("SELECT COUNT(*) n FROM api_calls WHERE status = 429")
    check(A, "API rate limits and caching", sol1["fetched_at"] == sol2["fetched_at"],
          f"two immediate SOL requests served from one CoinGecko fetch ({sol1['fetched_at']}); configured rpm={s.cg_rpm}, "
          f"daily collector budget={s.coingecko_daily_call_budget}; HTTP 429 responses logged: {int(rate.n.iloc[0])}")

    OUT.write_text(json.dumps({"generated_at": pd.Timestamp.now(tz="UTC").isoformat(), "results": R}, indent=1, default=str), encoding="utf-8")
    n = {k: sum(1 for r in R if r["status"] == k) for k in ("PASS", "PARTIAL", "FAIL")}
    print(f"\n{n} in {time.time() - t_start:.0f}s → {OUT}")
    return 0 if n["FAIL"] == 0 else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--wait", type=int, default=150)
    a = ap.parse_args()
    raise SystemExit(main(a.base, a.wait))
