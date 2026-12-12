"""Hand-verified checks for the QA workbook: liquidity formulas, Kaplan-Meier, clean-database setup, SOL fallback."""
import numpy as np
import pandas as pd
import pytest
from fastapi import HTTPException

from backend.analytics.liquidity import pool_metrics, retention

T0 = pd.Timestamp("2026-12-10 00:00")


def snaps(points, vol=None):
    d = pd.DataFrame({"observed_at": [T0 + pd.Timedelta(hours=h) for h, _ in points], "reserve_usd": [r for _, r in points]})
    if vol is not None:
        d["volume_h1"] = vol
    return d


# ------------------------------------------------------------------------------------------------ liquidity
def test_retention_blueprint_example():
    # Blueprint: initial $50,000, later $30,000 -> retention 60%
    assert retention(30_000, 50_000) == pytest.approx(60.0)
    assert retention(30_000, 0) is None and retention(None, 50_000) is None


def test_pool_metrics_hand_verified():
    m = pool_metrics(snaps([(0, 10_000), (1, 12_000), (6, 6_000), (24, 3_000)]))
    assert m["initial_usd"] == 10_000 and m["last_usd"] == 3_000
    assert m["retention_now"] == pytest.approx(30.0)
    assert m["retention_6h"] == pytest.approx(60.0)
    assert m["retention_24h"] == pytest.approx(30.0)
    assert m["retention_168h"] is None                      # never observed: not estimated
    assert m["max_drawdown"] == pytest.approx(1 - 3_000 / 12_000)   # from the 12k peak
    assert m["event"] is True and m["event_h"] == pytest.approx(24)  # first snapshot below 50% of 10k
    # deterioration: (3000/10000)^(1/24) - 1 per hour
    assert m["deterioration_pct_per_h"] == pytest.approx(100 * ((0.3) ** (1 / 24) - 1))


def test_missing_horizon_is_not_interpolated():
    m = pool_metrics(snaps([(0, 10_000), (3, 9_000), (24, 8_000)]))
    assert m["retention_6h"] is None          # nearest snapshot before 6h is at 3h, outside the 1.5h tolerance
    assert m["retention_24h"] == pytest.approx(80.0)


def test_no_event_is_censored_at_last_snapshot():
    m = pool_metrics(snaps([(0, 10_000), (2, 9_000), (5, 7_000)]))
    assert m["event"] is False and m["event_h"] == pytest.approx(5)


def test_graduation_censors_bonding_curve_pool():
    # liquidity leaves the bonding curve at graduation (moves to the new pool): not a liquidity event
    m = pool_metrics(snaps([(0, 10_000), (1, 11_000), (2, 100)]), graduated_at=T0 + pd.Timedelta(hours=1.5))
    assert m["event"] is False and m["censored_by_graduation"] is True and m["n_snapshots"] == 2


def test_activity_vs_liquidity_order():
    first = pool_metrics(snaps([(0, 10_000), (1, 10_000), (2, 4_000)], vol=[1_000, 200, 100]))
    assert first["activity_vs_liquidity"] == "activity declined first"
    liq_first = pool_metrics(snaps([(0, 10_000), (1, 4_000), (2, 4_000)], vol=[1_000, 900, 100]))
    assert liq_first["activity_vs_liquidity"] == "liquidity fell first"


# ------------------------------------------------------------------------------------------------ survival
def test_kaplan_meier_hand_calculation():
    from lifelines import KaplanMeierFitter

    from backend.api.routes_ui import km
    d = np.array([1, 2, 2, 3, 4], float)
    e = np.array([1, 1, 0, 1, 0], float)
    # S(1) = 4/5 ; S(2) = 0.8 * 3/4 (one death, 4 at risk; the censored 2 is still at risk) ; S(3) = 0.6 * 1/2
    hand = {1: 0.8, 2: 0.6, 3: 0.3}
    curve = {p["t"]: p["s"] for p in km(d, e)}
    for t, s in hand.items():
        assert curve[t] == pytest.approx(s)
    lf = KaplanMeierFitter().fit(d, e)
    for t, s in hand.items():
        assert float(lf.predict(t)) == pytest.approx(s)


# ------------------------------------------------------------------------------------------------ database
def test_schema_builds_on_a_clean_database(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, inspect

    from backend.database.models import Base, MarketObservation, Pool
    eng = create_engine(f"sqlite:///{tmp_path / 'clean.db'}")
    Base.metadata.create_all(eng)
    tables = set(inspect(eng).get_table_names())
    for t in ("tokens", "pools", "market_observations", "ohlcv_data", "token_features", "behavior_clusters",
              "anomaly_events", "survival_records", "model_predictions", "api_calls"):
        assert t in tables
    from sqlalchemy.orm import Session
    with Session(eng) as s:
        p = Pool(network="solana", address="X" * 44, discovered_at=pd.Timestamp("2026-12-10").to_pydatetime(),
                 discovery_source="test")
        s.add(p)
        s.flush()
        s.add(MarketObservation(pool_id=p.id, observed_at=pd.Timestamp("2026-12-10").to_pydatetime(), source="test",
                                endpoint="test", reserve_usd=None, volume_h24=None))
        s.commit()
        row = s.query(MarketObservation).one()
        assert row.reserve_usd is None and row.volume_h24 is None   # missing stays missing, never 0


# ------------------------------------------------------------------------------------------------ SOL fallback
def test_sol_cache_serves_stale_then_503(monkeypatch, tmp_path):
    from backend.api import routes_sol as R
    monkeypatch.setattr(R, "CACHE_FILE", tmp_path / "sol.json")
    monkeypatch.setattr(R, "_mem", {})

    def boom():
        raise ConnectionError("offline")
    with pytest.raises(HTTPException) as e:
        R._get_cached("k", 60, boom)
    assert e.value.status_code == 503          # nothing cached: no number is invented
    good = R._get_cached("k", 60, lambda: {"price": 56.2})
    assert good["stale"] is False and good["price"] == 56.2
    monkeypatch.setattr(R, "_now", lambda: 10 ** 12)   # cache expired
    stale = R._get_cached("k", 60, boom)
    assert stale["stale"] is True and stale["price"] == 56.2 and "offline" in stale["error"]


# ------------------------------------------------------------------------------------------------ static file serving
@pytest.mark.parametrize("path", ["../../requirements.txt", "../../.env", "..\\..\\requirements.txt", "/etc/passwd",
                                  "C:/Windows/win.ini", "../dist/../../README.md", "assets/../../../README.md", "a\x00b", "survival"])
def test_spa_fallback_never_leaves_dist(path):
    from backend.main import DIST, dist_file
    assert dist_file(path) == DIST / "index.html"


def test_empty_database_explains_what_to_run(monkeypatch):
    from backend.api import routes_ui as U
    monkeypatch.setattr(U, "launches_df", lambda: pd.DataFrame())
    with pytest.raises(HTTPException) as e:
        U.market_table()
    assert e.value.status_code == 503 and "backfill_history" in e.value.detail


def test_snapshot_windows_count_back_from_the_last_collector_call(monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace

    from backend.database import session as S
    last = datetime(2026, 12, 12, 3, 41, 8)

    class FakeSession:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def scalar(self, *a): return str(last)
    monkeypatch.setattr(S, "session", FakeSession)
    monkeypatch.setattr(S, "get_settings", lambda: SimpleNamespace(is_snapshot=True, source_label="coingecko_pro"))
    assert S.data_now() == last
    monkeypatch.setattr(S, "get_settings", lambda: SimpleNamespace(is_snapshot=False, source_label="coingecko_pro"))
    assert S.data_now() > last


# ------------------------------------------------------------------------------------------- acceptance-test fixes
def test_graduation_is_not_a_liquidity_fall():
    from backend.analytics.liquidity import split_graduations
    t = pd.Timestamp("2026-12-10 23:43")
    ev = pd.DataFrame([
        {"pool_id": 1, "dex_id": "pump-fun", "graduated_at": t, "observed_at": t + pd.Timedelta(hours=7)},   # curve emptied
        {"pool_id": 2, "dex_id": "pump-fun", "graduated_at": t, "observed_at": t - pd.Timedelta(hours=1)},   # fell before
        {"pool_id": 3, "dex_id": "pump-fun", "graduated_at": pd.NaT, "observed_at": t},                      # never graduated
        {"pool_id": 4, "dex_id": "pumpswap", "graduated_at": t, "observed_at": t + pd.Timedelta(hours=1)},   # ordinary pool
    ])
    real, moved = split_graduations(ev)
    assert moved.pool_id.tolist() == [1]
    assert real.pool_id.tolist() == [2, 3, 4]


def _bare_profile(age_h):
    return {"token": {"address": "M"}, "launch": {"pool_address": "P", "age_h": age_h}, "features": {}, "fingerprint": {},
            "assessment": None, "survival": None, "series_15m": [], "series_1m": [], "token_info": None, "anomalies": []}


def test_missing_analysis_gives_the_real_reason(monkeypatch):
    from backend.analytics import profile

    def no_api(*a, **k):
        raise TimeoutError("secret-bearing message")
    monkeypatch.setattr(profile, "live_profile", no_api)
    young = profile.complete_profile(_bare_profile(2.0))
    assert "2.0 hours old" in young["analysis"]["reason"]
    old = profile.complete_profile(_bare_profile(50.0))  # must not claim the token is too young
    assert old["analysis"]["source"] == "unavailable" and "could not be loaded" in old["analysis"]["reason"]
    assert "secret" not in old["analysis"]["reason"]


def test_panel_token_is_analysed_live(monkeypatch):
    from backend.analytics import profile
    live = {"features": {"6h": {"total_volume_usd": 500.0}}, "fingerprint": {"cluster_label": "X"}, "assessment": {"score": 1},
            "survival": {"activity_so_far": {}}, "series_15m": [{"c": 1}], "series_1m": [], "token_info": None,
            "anomalies": [], "generated_at": "2026-12-12T00:00:00Z"}
    monkeypatch.setattr(profile, "live_profile", lambda mint, pool: live)
    p = profile.complete_profile(_bare_profile(50.0))
    assert p["analysis"]["source"] == "live" and p["fingerprint"]["cluster_label"] == "X" and p["series_15m"]


def test_snapshot_base_plus_delta_rebuilds_the_export(tmp_path):
    import sqlite3
    from backend import snapshot as S

    def build(path, rows, logs):
        c = sqlite3.connect(path)
        c.execute("CREATE TABLE pools (id INTEGER PRIMARY KEY, address TEXT UNIQUE, v REAL)")
        c.execute("CREATE TABLE log (a TEXT, b TEXT, PRIMARY KEY (a, b))")  # no single integer key
        c.executemany("INSERT INTO pools VALUES (?,?,?)", rows)
        c.executemany("INSERT INTO log VALUES (?,?)", logs)
        c.commit(); c.close()
    old, new, delta, out = (tmp_path / n for n in ("old.db", "new.db", "delta.db", "out.db"))
    build(old, [(1, "A", 1.0), (2, "B", None), (3, "C", 3.0)], [("x", "1")])
    build(new, [(1, "A", 1.0), (2, "C", 9.0), (4, "D", None)], [("y", "2")])  # changed, deleted, added, unique value moved
    assert S.make_delta(old, new, delta)
    S.gzip_file(old, tmp_path / "b.gz"); S.gzip_file(delta, tmp_path / "d.gz")
    S.restore(tmp_path / "b.gz", tmp_path / "d.gz", out)
    assert S.differences(new, out) == {}
    assert S.differences(new, old) != {}
    c = sqlite3.connect(new); c.execute("ALTER TABLE pools ADD COLUMN w REAL"); c.commit(); c.close()
    assert not S.make_delta(old, new, delta)  # structure changed: a new base is required
