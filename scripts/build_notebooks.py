"""Generate and execute the research notebooks in notebooks/ against the live database.

  python -m scripts.build_notebooks           # build + execute all
  python -m scripts.build_notebooks --no-exec # build only

Narrative cells describe method and caveats only; every number and chart is produced by code from stored data.
"""
from __future__ import annotations

import argparse
import sys

import nbformat as nbf
from nbclient import NotebookClient

from backend.config import ROOT

NB_DIR = ROOT / "notebooks"

SETUP = """\
import sys, json, warnings
from pathlib import Path
ROOT = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
sys.path.insert(0, str(ROOT))
warnings.filterwarnings("ignore")
import numpy as np, pandas as pd, matplotlib.pyplot as plt
from sqlalchemy import text
from backend.database.session import get_engine
pd.set_option("display.width", 160); pd.set_option("display.max_columns", 40)
PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
plt.rcParams.update({"figure.figsize": (9, 4), "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": "#e7e7e7", "axes.edgecolor": "#c2c2c2",
                     "axes.prop_cycle": plt.cycler(color=PALETTE), "font.size": 10})
eng = get_engine()
q = lambda sql: pd.read_sql(text(sql), eng)
"""


def md(s): return nbf.v4.new_markdown_cell(s)
def code(s): return nbf.v4.new_code_cell(s)


NOTEBOOKS = {
"01_data_collection.ipynb": [
    md("# 01 · Data collection\nSOLSCOPE has two data streams, both from the CoinGecko on-chain API (Analyst plan):\n\n"
       "1. **Live panel (prospective).** `new_pools` is polled every 2 minutes. Every pool is recorded (census) with its first market "
       "observation. A random hourly quota is snapshotted via `pools/multi` and `tokens/multi` on an age-decaying schedule for 7 days, "
       "with lifecycle milestones (trades, token info, OHLCV).\n"
       "2. **Historical cohort (retrospective).** Random creation hours and random pages of `pools/megafilter` for pools aged 1–7 days, "
       "each with 1-minute OHLCV (first ~16.7h) and 15-minute OHLCV (full life), stitched across launchpad migrations.\n\n"
       "Solana RPC verifies mints (and, on demand, pools and transactions). API usage is logged per call."),
    code(SETUP),
    code("q(\"SELECT discovery_source, monitor_status, COUNT(*) AS pools FROM pools GROUP BY 1,2 ORDER BY 3 DESC\")"),
    code("calls = q(\"SELECT provider, endpoint, status, COUNT(*) AS n, ROUND(AVG(latency_ms)) AS avg_ms FROM api_calls GROUP BY 1,2,3 ORDER BY 4 DESC\")\ncalls"),
    code("print('Total API calls logged:', int(calls.n.sum()))\nprint('Non-200 responses:', int(calls[calls.status != 200].n.sum()))"),
    md("### Index retention check (why the historical cohort stops at 7 days)\nDensity of indexed pools per minute of creation time, by pool age, "
       "was measured on 2026-12-10 (see `docs/DATA_NOTES.md`): roughly flat at 30–60 per minute up to 168h, then about 1 per minute at 240h. "
       "Sampling is therefore restricted to pools aged 24–168h, where the index is close to complete."),
    code("tab = q(\"SELECT o.endpoint, COUNT(*) n, MIN(o.observed_at) first, MAX(o.observed_at) last FROM market_observations o GROUP BY 1\")\ntab"),
    code("q(\"SELECT aggregate AS candle_minutes, COUNT(*) candles, COUNT(DISTINCT pool_id) pools FROM ohlcv_data GROUP BY 1\")"),
],
"02_data_cleaning.ipynb": [
    md("# 02 · Validation & cleaning\nChecks: address validity (base58, 32 bytes), timestamp sanity (UTC, creation ≤ observation), duplicates, "
       "missing values (kept as NULL, never zero-filled), and OHLCV integrity (low ≤ open/close ≤ high, non-negative volume)."),
    code(SETUP + "from backend.services.parsing import is_solana_address"),
    code("pools = q(\"SELECT * FROM pools\")\nprint('pools', len(pools))\nprint('invalid pool addresses:', (~pools.address.map(is_solana_address)).sum())\n"
         "print('invalid token addresses:', (~pools.token_address.dropna().map(is_solana_address)).sum())\n"
         "print('duplicate (network,address):', pools.duplicated(['network','address']).sum())"),
    code("pools['pool_created_at'] = pd.to_datetime(pools.pool_created_at); pools['discovered_at'] = pd.to_datetime(pools.discovered_at)\n"
         "lag = (pools.discovered_at - pools.pool_created_at).dt.total_seconds()/3600\nprint('created after discovery (should be 0):', (lag < -0.01).sum())\n"
         "lag.groupby(pools.discovery_source).describe().round(2)"),
    code("c = q(\"SELECT pool_id, aggregate, ts, open, high, low, close, volume_usd FROM ohlcv_data\")\n"
         "bad = (c.low > c[['open','close']].min(axis=1)*1.000001) | (c.high < c[['open','close']].max(axis=1)*0.999999)\n"
         "print('candles', len(c), '| OHLC-inconsistent', int(bad.sum()), '| negative volume', int((c.volume_usd<0).sum()), '| null close', int(c.close.isna().sum()))\n"
         "print('duplicate candles:', c.duplicated(['pool_id','aggregate','ts']).sum())"),
    code("obs = q(\"SELECT endpoint, reserve_usd, volume_h24, fdv_usd, market_cap_usd, buys_h24, base_token_price_usd FROM market_observations\")\n"
         "obs.drop(columns='endpoint').isna().groupby(obs.endpoint).mean().round(3).T.rename_axis('share missing')"),
    md("Missing `market_cap_usd` is expected for new tokens (no circulating supply data), so FDV is used where a size measure is needed. "
       "Missing values are kept as missing."),
    md("### Dataset profile\nRows, distinct tokens and pools, and the time span of every stored table."),
    code("prof = []\nfor t, tcol, idcol in [('pools','discovered_at','address'), ('tokens','first_seen_at','address'), ('market_observations','observed_at','pool_id'),\n"
         "                       ('token_observations','observed_at','token_id'), ('ohlcv_data','ts','pool_id'), ('trade_observations','block_timestamp','pool_id'),\n"
         "                       ('token_info_snapshots','observed_at','token_id'), ('api_calls','ts','endpoint')]:\n"
         "    r = q(f\"SELECT COUNT(*) n, COUNT(DISTINCT {idcol}) d, MIN({tcol}) first, MAX({tcol}) last FROM {t}\").iloc[0]\n"
         "    prof.append({'table': t, 'rows': r.n, f'distinct key': r.d, 'first': r['first'], 'last': r['last']})\npd.DataFrame(prof)"),
    md("### Units and currency\nAll money fields are USD as returned by CoinGecko (`*_usd`, `reserve_in_usd`). Checks: no negative USD values, "
       "positive prices, and FDV at least market cap where both exist. Zero liquidity is kept only where CoinGecko itself reported 0."),
    code("u = q(\"SELECT endpoint, reserve_usd, volume_h24, fdv_usd, market_cap_usd, base_token_price_usd, raw FROM market_observations\")\n"
         "print('negative USD values:', int((u[['reserve_usd','volume_h24','fdv_usd','market_cap_usd']] < 0).sum().sum()))\n"
         "print('non-positive prices:', int((u.base_token_price_usd <= 0).sum()))\n"
         "both = u.dropna(subset=['fdv_usd','market_cap_usd'])\nprint('market cap above FDV (beyond 1% rounding):', int((both.market_cap_usd > both.fdv_usd*1.01).sum()), 'of', len(both))\n"
         "z = u[u.reserve_usd == 0]\nraw_zero = z.raw.map(lambda r: str(((json.loads(r) if isinstance(r, str) else r) or {}).get('reserve_in_usd', 'payload not stored (new_pools census)')))\n"
         "print('zero-liquidity snapshots:', len(z), '| CoinGecko raw value for those:', raw_zero.value_counts().to_dict())"),
    md("### Timestamp consistency and intervals\nAll timestamps are stored as naive UTC. Candles must sit on their minute grid; snapshot spacing should follow the "
       "age-decaying schedule (5 min to 1h of age, then 15 min, 30 min, 1h, 3h). Longer gaps are collector downtime and stay as gaps."),
    code("c = q(\"SELECT aggregate, ts FROM ohlcv_data\")\nc['ts'] = pd.to_datetime(c.ts)\noff = (c.ts.astype('int64') // 10**9) % (c['aggregate'] * 60)\n"
         "print('candles off their grid:', int((off != 0).sum()), 'of', len(c))\n"
         "o = q(\"SELECT m.pool_id, m.observed_at, p.pool_created_at FROM market_observations m JOIN pools p ON p.id=m.pool_id WHERE m.endpoint='pools_multi' ORDER BY 1,2\")\n"
         "o['observed_at'] = pd.to_datetime(o.observed_at); o['pool_created_at'] = pd.to_datetime(o.pool_created_at)\n"
         "o['gap_min'] = o.groupby('pool_id').observed_at.diff().dt.total_seconds()/60\no['age_h'] = (o.observed_at - o.pool_created_at).dt.total_seconds()/3600\n"
         "o['age_band'] = pd.cut(o.age_h, [0,1,6,24,72,1e9], labels=['<1h','1-6h','6-24h','1-3d','>3d'])\n"
         "print('observations before pool creation:', int((o.age_h < -0.01).sum()))\no.groupby('age_band', observed=True).gap_min.describe(percentiles=[.5,.9]).round(1)"),
    md("### Extreme values\nThe largest values are inspected rather than trimmed: they are real pools (often established tokens' new pools or "
       "very active launches). Models use log transforms and clipping (see `prepare_matrix`) so a few extremes do not dominate."),
    code("x = q(\"SELECT p.name, p.dex_id, m.reserve_usd, m.volume_h24, m.observed_at FROM market_observations m JOIN pools p ON p.id=m.pool_id\")\n"
         "display(x.nlargest(5, 'reserve_usd')); display(x.nlargest(5, 'volume_h24'))\nx[['reserve_usd','volume_h24']].describe(percentiles=[.5,.9,.99,.999]).round(0)"),
],
"03_exploratory_analysis.ipynb": [
    md("# 03 · Exploratory analysis\nQuestions from the blueprint: how many pools launch, how much they trade early, how long activity lasts, "
       "and how venues and cohorts differ. Unit: token launch (historical cohort)."),
    code(SETUP + "from backend.analytics.dataset import load_launches, load_candles, stitch\nfrom backend.analytics.features import build_feature_table\n"
         "L = load_launches(); s1 = stitch(L, load_candles(1)); s15 = stitch(L, load_candles(15))\nF = build_feature_table(L, s1, s15, 6).merge(L[['pool_id','dex_id','cohort','graduated']], on='pool_id')\nprint(len(L), 'launches;', len(F), 'with complete 6h window')"),
    code("F.dex_id.value_counts().to_frame('launches').assign(share=lambda d: (d.launches/d.launches.sum()).round(3))"),
    code("fig, ax = plt.subplots()\nax.hist(np.log10(F.total_volume_usd.clip(lower=1)), bins=40)\nax.set_xlabel('log10 first-6h volume (USD)'); ax.set_ylabel('launches')\n"
         "ax.set_title('First-6h trading volume per launch'); plt.show()\nF.total_volume_usd.describe(percentiles=[.25,.5,.75,.9,.99]).round(0)"),
    code("fig, ax = plt.subplots()\nax.hist(F.active_hours.clip(upper=72), bins=72)\nax.set_yscale('log'); ax.set_xlabel('hours from launch to last ≥$50 15-min candle (capped at 72)'); ax.set_ylabel('launches (log)')\n"
         "ax.set_title('Active life of launches'); plt.show()\nprint('share with active life < 1h:', round((F.active_hours<1).mean(),3), '| > 24h:', round((F.active_hours>24).mean(),3))"),
    code("fig, ax = plt.subplots()\nax.scatter(F.log_volume, np.log1p(F.active_hours), s=6, alpha=.4)\nax.set_xlabel('log(1+first-6h volume)'); ax.set_ylabel('log(1+active hours)')\n"
         "ax.set_title('Early volume vs active life'); plt.show()\nprint('Spearman rho:', round(F[['log_volume','active_hours']].corr('spearman').iloc[0,1],3))"),
    code("F.groupby('dex_id').agg(n=('pool_id','size'), median_vol=('total_volume_usd','median'), median_active_h=('active_hours','median'),\n"
         "    share_active_6h=('active_hours', lambda x: (x>6).mean()), graduated=('graduated','mean')).sort_values('n', ascending=False).round(3)"),
    code("F['launch_hour'] = F.t0.dt.hour\nF.groupby('launch_hour').agg(n=('pool_id','size'), median_vol=('total_volume_usd','median'), share_active_6h=('active_hours', lambda x:(x>6).mean())).round(3).T"),
],
"04_feature_engineering.ipynb": [
    md("# 04 · Feature engineering\nNine first-window features (see `backend/analytics/features.py`). **Leakage guard:** a 1-minute candle counts only if it "
       "closed before t0+H. Outcomes use the full 15-minute series. Below: distributions, correlations, and a check that the 1h and 6h windows agree."),
    code(SETUP + "from backend.analytics.dataset import load_launches, load_candles, stitch\nfrom backend.analytics.features import build_feature_table, FEATURES\n"
         "L = load_launches(); s1 = stitch(L, load_candles(1)); s15 = stitch(L, load_candles(15))\nF6 = build_feature_table(L, s1, s15, 6); F1 = build_feature_table(L, s1, s15, 1)\nA = F6[F6.total_volume_usd >= 100]"),
    code("A[FEATURES].describe().T.round(3)"),
    code("corr = A[FEATURES].corr('spearman')\nfig, ax = plt.subplots(figsize=(7,6))\nim = ax.imshow(corr, cmap='RdBu_r', vmin=-1, vmax=1)\nax.set_xticks(range(len(FEATURES)), FEATURES, rotation=60, ha='right'); ax.set_yticks(range(len(FEATURES)), FEATURES)\n"
         "for i in range(len(FEATURES)):\n    for j in range(len(FEATURES)): ax.text(j, i, f'{corr.iloc[i,j]:.2f}', ha='center', va='center', fontsize=7)\nax.set_title('Spearman correlation, first-6h features (active launches)'); plt.colorbar(im); plt.grid(False); plt.show()"),
    code("m = F1.merge(F6, on='pool_id', suffixes=('_1h','_6h'))\npd.Series({f: m[f+'_1h'].corr(m[f+'_6h'], method='spearman') for f in FEATURES}).round(3).to_frame('rank corr 1h vs 6h')"),
    md("Highly correlated pairs are kept because clustering uses standardised features and the groups are interpreted through centroids. "
       "The dormancy models are compared against a volume-only baseline, so redundancy cannot inflate the reported results."),
],
"05_behavioral_clustering.ipynb": [
    md("# 05 · Behavioural fingerprinting\nK-Means for k = 2…8 compared on silhouette, Davies–Bouldin and bootstrap stability (ARI), plus HDBSCAN. "
       "The selection rule (highest silhouette among stable, non-degenerate solutions with k ≥ 3) was fixed before looking at outcomes."),
    code(SETUP + "s = json.loads((ROOT/'data/processed/analysis_summary.json').read_text())\nfp = s['fingerprints']\npd.DataFrame(fp['evaluation']).round(3)"),
    code("print('selected k =', fp['selected_k'])\npd.DataFrame({c['label']: c['centroid_z'] for c in fp['clusters'].values()}).round(2)"),
    code("pd.DataFrame(fp['outcomes']).round(3)"),
    code("P = pd.DataFrame(fp['projection']['points'])\nfig, ax = plt.subplots(figsize=(7,5))\nlabels = {int(k): v['label'] for k, v in fp['clusters'].items()}\n"
         "for c, g in P.groupby('c'): ax.scatter(g.x, g.y, s=6, alpha=.5, label=labels[c])\nax.set_xlabel(f\"PC1 ({fp['projection']['explained_variance'][0]:.0%})\"); ax.set_ylabel(f\"PC2 ({fp['projection']['explained_variance'][1]:.0%})\")\n"
         "ax.legend(markerscale=3); ax.set_title('First-6h behaviour, PCA projection (visualisation only)'); plt.show()"),
    md("Read the silhouette values as the degree of separation. Moderate values mean behaviour is a continuum with denser regions. "
       "Group outcomes are descriptive. Survival comparisons between groups use the 6h landmark (notebook 07) to avoid immortal-time bias."),
],
"06_anomaly_detection.ipynb": [
    md("# 06 · Anomaly detection\nThree detectors, each producing a metric, baseline, observed value and reason:\n"
       "* `rolling_mean_x10`: 15-min volume ≥ 10× trailing 6h mean (reference floored at $100) and ≥ $1,000; one alert per episode.\n"
       "* `candle_drop_50pct`: ≥ 50% price fall between consecutive traded 15-min candles on ≥ $500 volume.\n"
       "* `isolation_forest_2pct`: most unusual 2% of first-6h behaviour vectors.\n"
       "* `snapshot_drop_50pct` (live panel): ≥ 50% liquidity fall between SOLSCOPE snapshots, excluding bonding-curve pools (migration).\n\n"
       "No labelled ground truth exists, so precision cannot be computed. A sample of flagged events is listed for manual review instead."),
    code(SETUP + "a = q(\"SELECT a.*, p.name, p.dex_id FROM anomaly_events a JOIN pools p ON p.id=a.pool_id\")\na.method.value_counts()"),
    code("a.groupby('method').pool_id.nunique().to_frame('distinct launches flagged')"),
    code("a.sample(min(15, len(a)), random_state=0)[['name','dex_id','method','metric','baseline_value','observed_value','reason']]"),
    code("f = q(\"SELECT b.cluster_label, COUNT(DISTINCT a.pool_id) flagged FROM anomaly_events a JOIN behavior_clusters b ON b.pool_id=a.pool_id WHERE a.method='isolation_forest_2pct' GROUP BY 1\")\nf"),
    md("### Threshold sensitivity and false-positive review\nProduced by `python -m scripts.anomaly_sensitivity` from the stored candles: "
       "event counts as each threshold moves, isolation-forest contamination and seed stability, and a fixed random sample of stored events "
       "recomputed from raw candles and checked for artefacts."),
    code("sen = json.loads((ROOT/'data/processed/anomaly_sensitivity.json').read_text())\n"
         "display(pd.DataFrame(sen['rule_sensitivity']['volume_spike']).pivot(index='multiple', columns='floor_usd', values='events'))\n"
         "display(pd.DataFrame(sen['rule_sensitivity']['price_drop']).pivot(index='drop', columns='min_volume_usd', values='events'))\n"
         "display(pd.DataFrame(sen['isolation_forest']['contamination'])); print('seed stability:', round(sen['isolation_forest']['seed_stability_overlap'],3))\n"
         "pd.DataFrame({k: {x: v[x] for x in ('sampled','of','stale','reviewed','reproduced','artefacts','false_positives','false_positive_rate')} for k, v in sen['review'].items()}).T"),
    md("**Review protocol.** For each sampled alert, open the token profile, check the 15-minute series and the on-chain verification, "
       "and record whether the flagged change is visible in the raw candles. Alerts are reasons to investigate, not conclusions."),
],
"07_survival_analysis.ipynb": [
    md("# 07 · Survival analysis\n**Event:** the last 15-minute candle with ≥ $50 volume, followed by ≥ 24h without one (as of observation). "
       "**Censoring:** launches active in the last 24h are censored at their last meaningful candle. Kaplan–Meier from launch. Group comparisons "
       "and Cox PH use a **6h landmark** (launches still active at 6h, time measured from 6h)."),
    code(SETUP + "s = json.loads((ROOT/'data/processed/analysis_summary.json').read_text())\nsv = s['survival']\nprint(sv['definition'])\nprint('landmark:', sv['landmark'])"),
    code("def plot_km(km, title, maxh=72):\n    fig, ax = plt.subplots()\n    grid = np.array(km['grid_h'])\n    for g in km['groups']:\n        m = grid <= maxh\n        ax.step(grid[m], np.array(g['survival'])[m], where='post', label=f\"{g['name']} (n={g['n']})\")\n"
         "    ax.set_xscale('symlog', linthresh=1); ax.set_ylim(0,1); ax.set_xlabel('hours'); ax.set_ylabel('share still trading'); ax.set_title(title); ax.legend(fontsize=8); plt.show()\n"
         "plot_km(sv['overall'], 'Kaplan–Meier: all launches')\npd.DataFrame([{**{'group': g['name'], 'n': g['n'], 'events': g['events'], 'median_h': g['median_h']}, **{f'S({k}h)': v for k, v in g['s_at'].items()}} for g in sv['overall']['groups']]).round(4)"),
    code("plot_km(sv['by_dex'], 'By launch venue'); print(sv['by_dex'].get('logrank'))"),
    code("plot_km(sv['by_cluster'], 'By fingerprint group (6h landmark)'); print(sv['by_cluster'].get('logrank'))"),
    code("cox = sv['cox']\nprint({k: cox.get(k) for k in ('n','events','concordance','ph_assumption_violations','note')})\npd.DataFrame(cox.get('terms', [])).round(3)"),
    code("pd.DataFrame([{**{k: v for k, v in p.items() if k in ('window_h','horizon_h','status','n','n_train','n_test','selected','beats_baseline')}, 'pos_rate_test': (p.get('positive_rate') or {}).get('test'),\n"
         "  **{f'{m}_pr_auc': x['pr_auc'] for m, x in p.get('models', {}).items()}, **{f'{m}_roc_auc': x['roc_auc'] for m, x in p.get('models', {}).items()}} for p in s['prediction']['specs']]).round(3).T"),
    md("Hazard ratios are associations, not causes. Where the model does not beat the volume-only baseline, that is reported as a result: "
       "early volume alone then carries most of the available signal."),
],
"08_liquidity_sustainability.ipynb": [
    md("# 08 · Liquidity sustainability\nOnly SOLSCOPE's live panel has liquidity history (CoinGecko returns current liquidity only). "
       "**Retention** = liquidity at t ÷ initial observed liquidity × 100, time origin = first SOLSCOPE snapshot. Horizons (6h, 24h, 7d) use the "
       "last snapshot at or before the horizon within a tolerance, otherwise they are *not observed*. **Liquidity event** = retention below 50%; "
       "pools without one are censored at their last snapshot, launchpad pools at graduation. Pools with initial liquidity under $1,000 are excluded."),
    code(SETUP + "from backend.api.routes_ui import liquidity_sustainability\nd = liquidity_sustainability(event=0.5, min_base=1000)\n"
         "print({k: d[k] for k in ('n_pools_observed','n_pools','n_excluded_small_base','n_events','n_censored_by_graduation','as_of')})\n"
         "pd.DataFrame(d['retention']).T.round(2)"),
    code("pd.DataFrame({'max drawdown %': d['max_drawdown'], 'liquidity volatility': d['liquidity_volatility'], 'deterioration %/h': d['deterioration_pct_per_h'],\n"
         "              'observed hours': d['observation_h'], 'age at first obs (h)': d['age_at_first_obs_h']}).T.round(3)"),
    code("display(pd.DataFrame(d['by_dex']).round(2)); pd.DataFrame(d['by_age']).round(2)"),
    code("g = d['km']['groups'][0]\nfig, ax = plt.subplots()\ngrid = np.array(d['km']['grid_h']); m = grid <= 48\n"
         "ax.step(grid[m], np.array(g['survival'])[m], where='post', label=f\"n={g['n']}, events={g['events']}\")\n"
         "ax.fill_between(grid[m], np.array(g['ci_low'])[m], np.array(g['ci_high'])[m], step='post', alpha=.15)\n"
         "ax.set_ylim(0,1); ax.set_xlabel('hours since first observation'); ax.set_ylabel('share above 50% of initial liquidity'); ax.legend(); ax.set_title('Liquidity time-to-event (Kaplan–Meier)'); plt.show()"),
    code("print(d['activity_vs_liquidity']['definition']); pd.Series(d['activity_vs_liquidity']['counts']).to_frame('pools')"),
    md("Retention describes change against a baseline; it does not explain why liquidity changed, and it is not a forecast or a safety label. "
       "The ordering table is an association at snapshot resolution, not evidence that one causes the other."),
],
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-exec", action="store_true")
    a = ap.parse_args()
    NB_DIR.mkdir(exist_ok=True)
    for name, cells in NOTEBOOKS.items():
        nb = nbf.v4.new_notebook(cells=cells, metadata={"kernelspec": {"name": "python3", "display_name": "Python 3"}})
        if not a.no_exec:
            NotebookClient(nb, timeout=900, kernel_name="python3", resources={"metadata": {"path": str(NB_DIR)}}).execute()
        nbf.write(nb, NB_DIR / name)
        print("wrote", name, file=sys.stderr)


if __name__ == "__main__":
    main()
