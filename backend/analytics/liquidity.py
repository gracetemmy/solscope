"""Liquidity sustainability: retention, drawdown, volatility, deterioration and a liquidity time-to-event outcome.

Only SOLSCOPE's live panel has liquidity history: CoinGecko returns current liquidity, not past liquidity, so every
number here comes from SOLSCOPE's own timestamped snapshots (`market_observations`, endpoints new_pools and
pools_multi). Definitions (all per pool):

  initial liquidity      first observed reserve_usd (time origin = that first SOLSCOPE observation)
  retention(t) %         100 * liquidity at t / initial liquidity                    (blueprint formula)
  retention at H         retention at the last snapshot taken at or before origin + H, used only if that snapshot
                         is within H_TOLERANCE of the horizon; otherwise "not observed" (never interpolated)
  max drawdown           largest fall from a running peak to a later snapshot, 0..1
  liquidity volatility   std of log changes between consecutive snapshots (zero-liquidity snapshots excluded)
  deterioration rate     change in log liquidity per hour, first -> last snapshot, as % per hour
  liquidity event        first snapshot with retention < EVENT_RETENTION (default 50%). Pools without one are
                         right-censored at their last snapshot. Launchpad bonding-curve pools are censored when
                         their token graduates (liquidity moves to the new pool; that is not a withdrawal).

Pools whose initial liquidity is below MIN_BASE_USD are excluded: retention against a tiny base is noise.
Missing snapshots stay missing. Nothing is interpolated, forward-filled or zero-filled.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MIN_BASE_USD = 1000.0
EVENT_RETENTION = 0.5
HORIZONS_H = (6, 24, 168)
H_TOLERANCE = {6: 1.5, 24: 4.0, 168: 24.0}  # hours a snapshot may fall short of the horizon
# bonding-curve venues: their liquidity moves to an AMM pool when the token graduates
LAUNCHPAD_DEXES = {"pump-fun", "meteora-dbc", "raydium-launchlab", "bags-fm", "letsbonk-fun", "stonkfun"}


def split_graduations(events: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(real falls, graduations) from liquidity falls with columns observed_at, dex_id, graduated_at.

    A fall in a bonding-curve pool seen at or after its token's graduation is the liquidity moving to the new pool,
    not a withdrawal. The same fall in an ordinary AMM pool is never excused."""
    moved = (events.dex_id.isin(LAUNCHPAD_DEXES) & events.graduated_at.notna()
             & (events.observed_at >= events.graduated_at))
    return events[~moved], events[moved]


def retention(liquidity_t: float, initial: float) -> float | None:
    """Liquidity retention = liquidity at t / initial observed liquidity x 100."""
    if initial is None or liquidity_t is None or not np.isfinite(initial) or initial <= 0 or not np.isfinite(liquidity_t):
        return None
    return 100.0 * liquidity_t / initial


def pool_metrics(g: pd.DataFrame, graduated_at: pd.Timestamp | None = None, event_retention: float = EVENT_RETENTION) -> dict:
    """Metrics for one pool. `g` has columns observed_at (sorted), reserve_usd and optionally volume_h1."""
    g = g.dropna(subset=["reserve_usd"]).sort_values("observed_at")
    if graduated_at is not None and not pd.isna(graduated_at):
        g = g[g.observed_at < graduated_at]  # after graduation the liquidity lives in the migration pool
    out: dict = {"n_snapshots": int(len(g))}
    if len(g) < 2:
        return out
    t0, r0 = g.observed_at.iloc[0], float(g.reserve_usd.iloc[0])
    hrs = (g.observed_at - t0) / pd.Timedelta(hours=1)
    r = g.reserve_usd.astype(float).to_numpy()
    out.update(origin=t0, initial_usd=r0, last_usd=float(r[-1]), observed_h=float(hrs.iloc[-1]),
               retention_now=retention(r[-1], r0))
    for h in HORIZONS_H:
        idx = np.where(hrs.to_numpy() <= h)[0]
        ok = len(idx) and hrs.iloc[idx[-1]] >= h - H_TOLERANCE[h]
        out[f"retention_{h}h"] = retention(r[idx[-1]], r0) if ok else None
    peak = np.maximum.accumulate(r)
    with np.errstate(divide="ignore", invalid="ignore"):
        out["max_drawdown"] = float(np.max(np.where(peak > 0, 1 - r / np.where(peak > 0, peak, 1), 0)))
    pos = r[r > 0]
    lr = np.diff(np.log(pos)) if len(pos) > 2 else np.array([])
    out["liquidity_volatility"] = float(np.std(lr)) if len(lr) > 1 else None
    if r0 > 0 and r[-1] > 0 and out["observed_h"] > 0:
        out["deterioration_pct_per_h"] = float(100 * (np.exp(np.log(r[-1] / r0) / out["observed_h"]) - 1))
    else:
        out["deterioration_pct_per_h"] = None
    below = np.where(r < event_retention * r0)[0]
    if len(below):
        i = below[0]
        out.update(event=True, event_h=float(hrs.iloc[i]), event_ts=g.observed_at.iloc[i])
    else:
        out.update(event=False, event_h=float(hrs.iloc[-1]), event_ts=None)
    out["censored_by_graduation"] = bool(graduated_at is not None and not pd.isna(graduated_at) and not out["event"])
    # did trading activity decline before, alongside or after the liquidity event?
    if "volume_h1" in g and out["event"]:
        v = g.volume_h1.to_numpy(float)
        run = np.fmax.accumulate(np.nan_to_num(v, nan=0.0))
        decl = np.where((run >= 100) & (np.nan_to_num(v, nan=np.inf) <= 0.5 * run))[0]
        ie = below[0]
        if not len(decl):
            out["activity_vs_liquidity"] = "no activity decline observed"
        elif decl[0] < ie:
            out["activity_vs_liquidity"] = "activity declined first"
        elif decl[0] == ie:
            out["activity_vs_liquidity"] = "same snapshot"
        else:
            out["activity_vs_liquidity"] = "liquidity fell first"
    return out


def _summ(x: pd.Series) -> dict:
    x = x.dropna().astype(float)
    if not len(x):
        return {"n": 0}
    return {"n": int(len(x)), "median": float(x.median()), "p25": float(x.quantile(0.25)), "p75": float(x.quantile(0.75)),
            "share_below_50": float((x < 50).mean()), "share_above_100": float((x > 100).mean())}


def sustainability(obs: pd.DataFrame, pools: pd.DataFrame, graduation: pd.Series, min_base: float = MIN_BASE_USD,
                   event_retention: float = EVENT_RETENTION) -> dict:
    """Cohort-level liquidity sustainability for the live panel.

    obs: pool_id, observed_at, reserve_usd, volume_h1
    pools: pool_id, address, name, token_address, dex_id, pool_created_at
    graduation: token_address -> first time CoinGecko reported the launchpad as completed
    """
    rows = []
    for pid, g in obs.groupby("pool_id"):
        meta = pools.loc[pid] if pid in pools.index else None
        grad = None
        if meta is not None and meta["dex_id"] in LAUNCHPAD_DEXES:
            grad = graduation.get(meta["token_address"])
        m = pool_metrics(g, grad, event_retention)
        if m.get("initial_usd") is None:
            continue
        m["pool_id"] = int(pid)
        if meta is not None:
            m.update(address=meta["address"], name=meta["name"], token_address=meta["token_address"], dex_id=meta["dex_id"])
            ca = meta["pool_created_at"]
            m["age_at_first_obs_h"] = None if pd.isna(ca) else float((m["origin"] - ca) / pd.Timedelta(hours=1))
        rows.append(m)
    df = pd.DataFrame(rows)
    n_all = int(len(df))
    if not n_all:
        return {"n_pools": 0}
    df = df[df.initial_usd >= min_base].copy()
    from backend.analytics.models import km_curves  # lifelines KM with CI
    km_in = df.rename(columns={"event_h": "duration_h", "event": "dormant"})
    km_in["duration_h"] = km_in["duration_h"].clip(lower=1e-3)
    km = km_curves(km_in, None, max_h=72)
    top = df.dex_id.value_counts().index[:4]
    km_in["dex_group"] = np.where(km_in.dex_id.isin(top), km_in.dex_id, "other")
    by_dex_km = km_curves(km_in, "dex_group", max_h=72)
    age_bins = pd.cut(df.age_at_first_obs_h, [-np.inf, 1, 6, 24, np.inf], labels=["< 1h", "1-6h", "6-24h", "> 24h"])
    by_dex = []
    for d, g in df.groupby(df.dex_id.where(df.dex_id.isin(top), "other")):
        by_dex.append({"dex": d, "n": int(len(g)), "events": int(g.event.sum()),
                       "median_retention_now": float(g.retention_now.median()),
                       "median_retention_24h": None if g.retention_24h.isna().all() else float(g.retention_24h.median()),
                       "n_with_24h": int(g.retention_24h.notna().sum()),
                       "median_max_drawdown": float(g.max_drawdown.median())})
    by_age = [{"age_at_first_obs": str(a), "n": int(len(g)), "median_retention_now": float(g.retention_now.median()),
               "events": int(g.event.sum())} for a, g in df.groupby(age_bins, observed=True)]
    order = df.loc[df.event, "activity_vs_liquidity"].value_counts().to_dict() if "activity_vs_liquidity" in df else {}
    pools_out = df.sort_values("retention_now").to_dict("records")
    for p in pools_out:
        for k in ("origin", "event_ts"):
            p[k] = None if p.get(k) is None or pd.isna(p.get(k)) else pd.Timestamp(p[k]).isoformat()
        for k, v in list(p.items()):
            if isinstance(v, float) and not np.isfinite(v):
                p[k] = None
    return {
        "definition": {
            "retention": "100 x liquidity at t / initial observed liquidity (first SOLSCOPE snapshot)",
            "time_origin": "first SOLSCOPE observation of the pool",
            "horizons_h": list(HORIZONS_H), "horizon_tolerance_h": H_TOLERANCE,
            "event": f"liquidity below {event_retention:.0%} of its initial observed level",
            "censoring": "pools without the event are censored at their last snapshot; launchpad bonding-curve pools "
                         "are censored at graduation, when liquidity moves to the migration pool",
            "min_initial_usd": min_base,
            "not_claimed": "Retention measures change against a baseline. It does not establish why liquidity changed, "
                           "and it is not a forecast or a safety label."},
        "n_pools_observed": n_all, "n_pools": int(len(df)), "n_excluded_small_base": n_all - int(len(df)),
        "n_events": int(df.event.sum()), "n_censored_by_graduation": int(df.censored_by_graduation.sum()),
        "observation_h": _summ(df.observed_h),
        "age_at_first_obs_h": _summ(df.age_at_first_obs_h),
        "retention": {"now": _summ(df.retention_now), **{f"{h}h": _summ(df[f"retention_{h}h"]) for h in HORIZONS_H}},
        "max_drawdown": _summ(100 * df.max_drawdown),
        "liquidity_volatility": _summ(df.liquidity_volatility),
        "deterioration_pct_per_h": _summ(df.deterioration_pct_per_h),
        "km": km, "km_by_dex": by_dex_km, "by_dex": by_dex, "by_age": by_age,
        "activity_vs_liquidity": {"counts": order, "n": int(sum(order.values())),
                                  "definition": "activity decline = first snapshot where 1h volume is at most half its "
                                                "running peak (peak >= $100); compared with the snapshot of the "
                                                "liquidity event. Timing at snapshot resolution; association only."},
        "pools": pools_out,
    }
