"""Early-behaviour features and activity outcomes.

Leakage guard: features for window H use only candles that have fully closed by t0 + H
(a candle stamped ts covers [ts, ts + aggregate)). Outcomes use the full 15-minute history.

Feature definitions (window = [t0, t0+H), 1-minute candles; minutes without a candle had no trades)
  log_volume        log1p(total USD volume)
  active_share      share of minutes with at least one trade (trading-frequency proxy)
  volume_cv         coefficient of variation of 5-minute volume buckets, empty buckets = 0 (consistency)
  front_load        share of window volume traded in the first 10% of the window
  log_return        log(last close / first open)
  max_drawdown      largest fall from a running high to a later close, 0..1
  volatility        std of 1-minute log returns between consecutive traded minutes
  peak_time         time of the highest high, as a share of the window
  fade_share        time from last trade to window end, as a share of the window
  graduated_in_window   launchpad migration happened before t0+H (launchpad tokens only)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

FEATURES = ["log_volume", "active_share", "volume_cv", "front_load", "log_return", "max_drawdown",
            "volatility", "peak_time", "fade_share"]
FEATURE_VERSION = "early_v1"

ACTIVITY_MIN_USD = 50.0      # a 15-minute candle with at least this volume counts as meaningful activity
DORMANCY_HOURS = 24.0        # quiet for this long after the last meaningful candle = dormancy event


def early_features(s1: pd.DataFrame, t0: pd.Timestamp, hours: float, graduated_at=None) -> dict:
    cutoff = t0 + pd.Timedelta(hours=hours)
    w = s1[(s1.index >= t0 - pd.Timedelta(minutes=1)) & (s1.index + pd.Timedelta(minutes=1) <= cutoff)]
    minutes = hours * 60
    f: dict = {"window_h": hours, "n_candles": int(len(w))}
    vol = w["volume_usd"].fillna(0)
    total = float(vol.sum())
    f["log_volume"] = float(np.log1p(total))
    f["active_share"] = float((vol > 0).sum() / minutes)
    if len(w) == 0 or total <= 0:
        f.update(volume_cv=np.nan, front_load=np.nan, log_return=np.nan, max_drawdown=np.nan,
                 volatility=np.nan, peak_time=np.nan, fade_share=1.0)
    else:
        bucket = np.clip(((w.index - t0) / pd.Timedelta(minutes=5)).astype(int), 0, None)
        b = vol.groupby(bucket).sum().reindex(range(int(minutes // 5)), fill_value=0.0)
        f["volume_cv"] = float(b.std(ddof=0) / b.mean()) if b.mean() > 0 else np.nan
        early_cut = t0 + pd.Timedelta(minutes=minutes * 0.1)
        f["front_load"] = float(vol[w.index < early_cut].sum() / total)
        first_open = w["open"].dropna()
        last_close = w["close"].dropna()
        if len(first_open) and len(last_close) and first_open.iloc[0] > 0 and last_close.iloc[-1] > 0:
            f["log_return"] = float(np.log(last_close.iloc[-1] / first_open.iloc[0]))
        else:
            f["log_return"] = np.nan
        run_high = w["high"].cummax()
        dd = (1 - w["close"] / run_high).clip(lower=0, upper=1)
        f["max_drawdown"] = float(dd.max()) if dd.notna().any() else np.nan
        lr = np.log(w["close"].where(w["close"] > 0)).diff().dropna()
        f["volatility"] = float(lr.std(ddof=0)) if len(lr) > 1 else np.nan
        f["peak_time"] = float((w["high"].idxmax() - t0) / pd.Timedelta(hours=hours)) if w["high"].notna().any() else np.nan
        last_trade = vol[vol > 0].index.max()
        f["fade_share"] = float(max(0.0, (cutoff - (last_trade + pd.Timedelta(minutes=1))) / pd.Timedelta(hours=hours)))
    f["graduated_in_window"] = bool(graduated_at is not None and not pd.isna(graduated_at) and graduated_at < cutoff)
    f["total_volume_usd"] = total
    return f


def activity_outcome(s15: pd.DataFrame, t0: pd.Timestamp, obs_end: pd.Timestamp) -> dict:
    """Time to final dormancy as of `obs_end`.

    event_observed=True if the last meaningful 15-minute candle ended >= DORMANCY_HOURS before obs_end.
    Otherwise right-censored at the end of the last meaningful candle (we only know it was active until then).
    A launch that never had a meaningful candle and is older than DORMANCY_HOURS is dormant at ~0 h.
    """
    age_h = (obs_end - t0) / pd.Timedelta(hours=1)
    active = s15[s15["volume_usd"].fillna(0) >= ACTIVITY_MIN_USD]
    if active.empty:
        last_end = t0
    else:
        last_end = active.index.max() + pd.Timedelta(minutes=15)
    active_h = max((last_end - t0) / pd.Timedelta(hours=1), 0.25)
    quiet_h = (obs_end - last_end) / pd.Timedelta(hours=1)
    event = bool(quiet_h >= DORMANCY_HOURS)
    return {"age_h": float(age_h), "active_hours": float(active_h), "quiet_hours": float(quiet_h),
            "dormant": event, "duration_h": float(active_h), "n_active_15m": int(len(active)),
            "lifetime_volume_usd": float(s15["volume_usd"].fillna(0).sum())}


def build_feature_table(launches: pd.DataFrame, s1: dict[int, pd.DataFrame], s15: dict[int, pd.DataFrame],
                        hours: float) -> pd.DataFrame:
    rows = []
    for r in launches.itertuples():
        pid = int(r.pool_id)
        if pid not in s1 and pid not in s15:
            continue
        t0 = pd.Timestamp(r.t0)
        series15 = s15.get(pid)
        obs_end = series15["fetched_at"].max() if series15 is not None and len(series15) else None
        if obs_end is None or pd.isna(obs_end) or (obs_end - t0) < pd.Timedelta(hours=hours):
            continue  # window not complete yet
        one = s1.get(pid)
        if one is None:
            continue
        f = early_features(one, t0, hours, getattr(r, "graduated_at", None))
        o = activity_outcome(series15, t0, obs_end)
        rows.append({"pool_id": pid, "t0": t0, "obs_end": obs_end, **f, **o})
    return pd.DataFrame(rows)
