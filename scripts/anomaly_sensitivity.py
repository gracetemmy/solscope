"""Anomaly threshold sensitivity and a false-positive review, on the analysed cohort.

    python -m scripts.anomaly_sensitivity            # writes data/processed/anomaly_sensitivity.json

1. Sensitivity: how many events each rule flags as its threshold moves (the shipped threshold is marked).
2. Isolation forest: flags at 1% / 2% / 5% contamination on the stored feature matrix, and overlap with 2%.
3. Review: a fixed random sample (seed 0) of stored events per method is recomputed from the raw candles and checked
   for known artefacts. An event is counted as a false positive if it does not reproduce from stored data, or if it
   is an artefact of how the data was assembled rather than unusual trading:
     - volume spike: baseline window falls before the pool's first candle (too little history to be a baseline)
     - price drop:   the "previous" traded candle is more than 6h earlier (a stale reference, not a sudden move)
   Events whose launch has since left the cohort (e.g. re-validated as a secondary pool) are reported as stale results,
   not as detector errors.
"""
from __future__ import annotations

import json

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sqlalchemy import text

from backend.analytics.dataset import load_candles, load_launches, stitch
from backend.config import ROOT
from backend.database.session import get_engine

OUT = ROOT / "data" / "processed" / "anomaly_sensitivity.json"
SAMPLE = 25


def spike_events(s15: pd.DataFrame, t0, mult: float, floor_usd: float) -> list:
    s = s15
    full = pd.date_range(s.index.min(), s.index.max(), freq="15min")
    vol = s["volume_usd"].reindex(full).fillna(0.0)
    base = vol.shift(1).rolling(24, min_periods=8).mean()
    out, last = [], None
    for ts, v in vol.items():
        b = base.get(ts)
        if b is None or pd.isna(b) or (ts - t0) < pd.Timedelta(hours=2):
            continue
        ref = max(float(b), 100.0)
        if v >= mult * ref and v >= floor_usd:
            if last is None or ts - last > pd.Timedelta(hours=2):
                out.append(ts)
            last = ts
    return out


def drop_events(s15: pd.DataFrame, frac: float, min_vol: float) -> list:
    close, prev = s15["close"], s15["close"].shift(1)
    return [ts for ts in s15.index[1:] if prev.get(ts) and close.get(ts) and prev.get(ts) > 0
            and close.get(ts) / prev.get(ts) <= 1 - frac and (s15["volume_usd"].get(ts) or 0) >= min_vol]


def main() -> None:
    eng = get_engine()
    cohort = set(pd.read_sql(text("SELECT pool_id FROM survival_records"), eng).pool_id)
    L = load_launches()
    L = L[L.pool_id.isin(cohort)]
    s15 = stitch(L, load_candles(15))
    t0 = dict(zip(L.pool_id, pd.to_datetime(L.t0)))
    print(f"cohort {len(L)} launches, {len(s15)} with 15-min series")

    # ---------------------------------------------------------------- 1. rule sensitivity
    sens = {"volume_spike": [], "price_drop": []}
    for mult in (5, 10, 20):
        for floor in (500, 1000, 5000):
            n = sum(len(spike_events(s, t0[p], mult, floor)) for p, s in s15.items())
            sens["volume_spike"].append({"multiple": mult, "floor_usd": floor, "events": n, "shipped": mult == 10 and floor == 1000})
    for frac in (0.3, 0.5, 0.7):
        for mv in (100, 500, 2000):
            n = sum(len(drop_events(s, frac, mv)) for s in s15.values())
            sens["price_drop"].append({"drop": frac, "min_volume_usd": mv, "events": n, "shipped": frac == 0.5 and mv == 500})
    print("sensitivity done")

    # ---------------------------------------------------------------- 2. isolation forest contamination
    bundle = joblib.load(ROOT / "models" / "solscope_models.joblib")
    Z = bundle["reference"]["Z"]
    base_flag = bundle["isolation_forest"].predict(Z) == -1
    iso = []
    for c in (0.01, 0.02, 0.05):
        f = IsolationForest(n_estimators=300, contamination=c, random_state=0).fit(Z).predict(Z) == -1
        iso.append({"contamination": c, "flagged": int(f.sum()), "overlap_with_shipped": int((f & base_flag).sum()),
                    "shipped": c == 0.02})
    seeds = [IsolationForest(n_estimators=300, contamination=0.02, random_state=s).fit(Z).predict(Z) == -1 for s in range(1, 6)]
    seed_stability = float(np.mean([(f & base_flag).sum() / max(base_flag.sum(), 1) for f in seeds]))

    # ---------------------------------------------------------------- 3. review of stored events
    ev = pd.read_sql(text("SELECT id, pool_id, observation_ts, metric, baseline_value, observed_value, method FROM anomaly_events "
                          "WHERE method IN ('rolling_mean_x10', 'candle_drop_50pct')"), eng, parse_dates=["observation_ts"])
    review = {}
    for method, g in ev.groupby("method"):
        smp = g.sample(min(SAMPLE, len(g)), random_state=0)
        rows = []
        for r in smp.itertuples():
            s = s15.get(r.pool_id)
            res = {"id": int(r.id), "pool_id": int(r.pool_id), "ts": str(r.observation_ts), "stored_baseline": r.baseline_value,
                   "stored_observed": r.observed_value}
            if s is None:
                res.update(reproduced=None, artefact=None, false_positive=False, stale="launch no longer in the cohort")
                rows.append(res)
                continue
            ts = pd.Timestamp(r.observation_ts)
            if method == "rolling_mean_x10":
                full = pd.date_range(s.index.min(), s.index.max(), freq="15min")
                vol = s["volume_usd"].reindex(full).fillna(0.0)
                b = vol.shift(1).rolling(24, min_periods=8).mean().get(ts)
                v = vol.get(ts)
                rep = b is not None and v is not None and np.isclose(b, r.baseline_value) and np.isclose(v, r.observed_value)
                hist_h = (ts - s.index.min()) / pd.Timedelta(hours=1)
                art = "baseline shorter than 2h of pool history" if hist_h < 2 else None
                res.update(recomputed_baseline=None if b is None else float(b), recomputed_observed=None if v is None else float(v),
                           history_h=float(hist_h))
            else:
                i = s.index.get_loc(ts) if ts in s.index else None
                prev_ts = s.index[i - 1] if i else None
                rep = i is not None and np.isclose(s["close"].iloc[i - 1], r.baseline_value) and np.isclose(s["close"].iloc[i], r.observed_value)
                gap_h = None if prev_ts is None else (ts - prev_ts) / pd.Timedelta(hours=1)
                art = None
                if gap_h is not None and gap_h > 6:
                    art = f"previous traded candle {gap_h:.1f}h earlier"
                res.update(gap_to_previous_h=None if gap_h is None else float(gap_h))
            res.update(reproduced=bool(rep), artefact=art, false_positive=bool((not rep) or art))
            rows.append(res)
        live = [x for x in rows if not x.get("stale")]
        n_fp = sum(x["false_positive"] for x in live)
        review[method] = {"sampled": len(rows), "of": int(len(g)), "stale": len(rows) - len(live),
                          "reviewed": len(live), "reproduced": int(sum(bool(x["reproduced"]) for x in live)),
                          "artefacts": int(sum(bool(x["artefact"]) for x in live)), "false_positives": int(n_fp),
                          "false_positive_rate": n_fp / max(len(live), 1), "rows": rows}
        print(method, {k: v for k, v in review[method].items() if k != "rows"})

    out = {"generated_at": pd.Timestamp.now(tz="UTC").isoformat(), "generated_from": "stored candles and anomaly_events (analysed cohort)", "cohort_launches": int(len(L)),
           "rule_sensitivity": sens, "isolation_forest": {"contamination": iso, "seed_stability_overlap": seed_stability},
           "review": review,
           "review_criteria": __doc__.split("3. Review:")[1].strip()}
    OUT.write_text(json.dumps(out, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
