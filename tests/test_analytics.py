import pandas as pd

from backend.analytics.dataset import stitch
from backend.analytics.features import activity_outcome, early_features
from backend.analytics.models import series_anomalies

T0 = pd.Timestamp("2026-12-05 00:00:00")


def candles(minutes, vol=100.0, price=1.0, freq="1min"):
    idx = pd.DatetimeIndex([T0 + pd.Timedelta(minutes=m) for m in minutes])
    return pd.DataFrame({"open": price, "high": price, "low": price, "close": price, "volume_usd": vol,
                         "fetched_at": T0 + pd.Timedelta(days=5)}, index=idx)


def test_leakage_guard_excludes_candles_after_window():
    s = candles(range(0, 60))                                 # first hour
    late = candles([120, 121], vol=1e9)                       # huge volume after a 1h window
    f = early_features(pd.concat([s, late]), T0, 1)
    assert f["total_volume_usd"] == 60 * 100.0                # late candles ignored
    assert f["n_candles"] == 60


def test_last_candle_must_close_before_cutoff():
    s = candles([59])                                         # covers [59, 60): closes exactly at cutoff
    assert early_features(s, T0, 1)["total_volume_usd"] == 100.0
    s = candles([60])                                         # starts at the cutoff: excluded
    assert early_features(s, T0, 1)["total_volume_usd"] == 0.0


def test_fade_share_and_active_share():
    f = early_features(candles(range(0, 30)), T0, 1)
    assert abs(f["active_share"] - 0.5) < 1e-9
    assert abs(f["fade_share"] - 0.5) < 1e-9                  # quiet for the second half


def test_activity_outcome_event_vs_censoring():
    s15 = candles([0, 15, 30], vol=100.0, freq="15min")       # active for 45 min
    obs_end = T0 + pd.Timedelta(hours=48)
    o = activity_outcome(s15, T0, obs_end)
    assert o["dormant"] and abs(o["duration_h"] - 0.75) < 1e-9
    o = activity_outcome(s15, T0, T0 + pd.Timedelta(hours=10))  # only 9h quiet: censored
    assert not o["dormant"] and abs(o["duration_h"] - 0.75) < 1e-9


def test_small_candles_do_not_count_as_activity():
    s15 = pd.concat([candles([0], vol=100.0), candles([60 * 30], vol=5.0)])  # $5 trade 30h later
    o = activity_outcome(s15, T0, T0 + pd.Timedelta(hours=72))
    assert o["dormant"] and o["duration_h"] == 0.25


def test_stitch_sums_volume_across_launch_and_migration_pool():
    a = candles([0, 1]).assign(pool_id=1).reset_index(names="ts")
    b = candles([1, 2], vol=50.0).assign(pool_id=2).reset_index(names="ts")
    L = pd.DataFrame([{"pool_id": 1, "mig_pool_id": 2}])
    s = stitch(L, pd.concat([a, b]))[1]
    assert list(s["volume_usd"]) == [100.0, 150.0, 50.0]


def test_volume_spike_needs_real_baseline():
    quiet = candles([i * 15 for i in range(8, 40)], vol=0.0)
    spike = candles([40 * 15], vol=500.0)                     # < $1,000 floor: not flagged
    assert series_anomalies(pd.concat([quiet, spike]), T0) == []
    big = candles([40 * 15], vol=5000.0)
    ev = series_anomalies(pd.concat([quiet, big]), T0)
    assert len(ev) == 1 and ev[0]["method"] == "rolling_mean_x10"
