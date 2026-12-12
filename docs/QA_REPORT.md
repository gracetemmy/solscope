# QA report

Run on 12 December 2026 against the live local build. Every result below comes from a script in this repository.

| Suite | What it covers | Result |
|---|---|---|
| `pytest` | Formulas checked by hand, parsing, survival maths, clean-database setup, path-traversal guard | 34 of 34 |
| `scripts.ui_acceptance` | Navigation, charts, filters, search, watchlist, comparison, responsive layout (Edge) | 68 of 68 |
| `scripts.live_acceptance` | SOL price on every page, collector status, outage handling, gaps in the pulse chart | 25 of 25 |
| `scripts.qa_browser` | Values on screen match the API, chart behaviour, filters, snapshot labelling | 20 of 20 |
| `scripts.qa_audit` | Database, pipeline and API evidence | 40 pass, 1 partial, 0 fail |

## Known gaps

- **Liquidity retention at 6 hours and 7 days has no observations yet.** The collector was offline around the 6-hour mark of the first panel, and the panel is younger than 7 days. The site shows these horizons as not observed.
- **The collector runs on one PC**, so it stops when that PC is off. Charts draw those periods as gaps.
- **The hosted site is a frozen snapshot.** It is labelled on every page.

## Audit evidence

| Area | Check | Result | Evidence |
|---|---|---|---|
| Data infrastructure | Recurring collector stores new observations | PASS | 4 new market observations and 2 collector API calls in 60s; newest row: {'id': 27140, 'address': '9nQL1Z3NMmLh2xR9PpDtYtJySGaW77MDkALJrR6HDBfc', 'observed_at': '2026-12-12 04:02:32.831052', 'source': 'coingecko_pro', 'endpoint': 'pools_multi', 'reserve_usd': 1284.6237} |
| Data infrastructure | History accumulates without overwriting | PASS | oldest 500 observation rows byte-identical before/after (sha256 194e04d32f11…); ids only grow (27136 → 27140) |
| Data infrastructure | Every observation has timestamp and source | PASS | rows missing timestamp or source per table: {'market_observations': 0, 'token_observations': 0, 'ohlcv_data': 0, 'trade_observations': 0, 'token_info_snapshots': 0} |
| Data infrastructure | Raw records separate from cleaned data and features | PASS | share of rows keeping the raw CoinGecko JSON, by endpoint: {'megafilter': 1.0, 'new_pools': 0.0, 'pools_multi': 1.0} (the new_pools census keeps parsed values only); typed columns hold the parsed values; engineered features live in token_features ([{'feature_version': 'early_v1', 'feature_window': '1h', 'n': 10013}, {'feature_version': 'early_v1', 'feature_window': '6h', 'n': 10013}]) |
| Data infrastructure | Duplicates handled consistently | PASS | duplicate groups: {'market_observations (pool, time, endpoint)': 0, 'ohlcv (pool, tf, agg, ts) [unique constraint]': 0, 'trades (pool, trade_id) [unique constraint]': 0, 'pools (network, address) [unique constraint]': 0} |
| Data infrastructure | API failures and collector downtime are logged | PASS | 48854 calls logged, 1009 non-200 (latest: {'ts': '2026-12-11 21:18:57.005751', 'provider': 'coingecko_pro', 'endpoint': 'token_info', 'status': 429, 'error': 'HTTP 429'}); 4 collector offline periods derived from the call log, e.g. [[1796932800, 1796936400], [1796943600, 1796972400]] |
| Data infrastructure | Missing observations remain missing, not zero | PASS | 174 null liquidity values kept null; 1005 zero values; reserve in the raw CoinGecko payload: {'0.0': 831, 'raw payload not stored': 174}; 28 unobserved pulse intervals returned as null |
| Data infrastructure | Multiple pools use documented aggregation rules | PASS | docs/DATA_NOTES.md documents launch + migration pool stitching (volume summed, price from the dominant pool per candle; unit-tested in tests/test_analytics.py::test_stitch_sums_volume_across_launch_and_migration_pool) |
| Data infrastructure | Historical snapshots accumulate per pool | PASS | 1144 panel pools, median 2 and max 26 snapshots each |
| EDA & features | Notebooks executed end to end without errors | PASS | 01_data_collection.ipynb: 6/6 cells, 0 errors; 02_data_cleaning.ipynb: 9/9 cells, 0 errors; 03_exploratory_analysis.ipynb: 7/7 cells, 0 errors; 04_feature_engineering.ipynb: 4/4 cells, 0 errors; 05_behavioral_clustering.ipynb: 4/4 cells, 0 errors; 06_anomaly_detection.ipynb: 5/5 cells, 0 errors; 07_survival_analysis.ipynb: 6/6 cells, 0 errors; 08_liquidity_sustainability.ipynb: 5/5 cells, 0 errors |
| EDA & features | Profile rows, tokens, pools, coverage, missingness | PASS | notebook 02: dataset profile table (rows, distinct keys, first/last time per table) and missing share by endpoint |
| EDA & features | Distributions and extreme values inspected | PASS | notebooks 02 (largest liquidity/volume rows, percentiles to 99.9%), 03 (volume and active-life histograms), 04 (feature describe()) |
| EDA & features | Units and currency conventions | PASS | all money fields USD from CoinGecko; negative USD values: 0; non-positive prices: 0 |
| EDA & features | Timestamp consistency and intervals | PASS | 176997 candles, 0 off their minute grid; 0 observations before their pool's creation; all stored as naive UTC |
| EDA & features | Correlations investigated without causal claims | PASS | notebook 04 Spearman matrix of all features; notebook 03 early volume vs active life (rho); notebook 07 states hazard ratios are associations |
| EDA & features | Versioned, reproducible feature dataset saved | PASS | feature_version=early_v1; files: ['features_early_v1_6h.csv (10013 rows)', 'features_early_v1_1h.csv (10013 rows)']; definitions in backend/analytics/features.py (docstring), leakage guard unit-tested |
| Liquidity sustainability | Retention from a defined baseline | PASS | 100 x liquidity at t / initial observed liquidity (first SOLSCOPE snapshot); 326 pools, median retention now 97.4% (hand-verified: tests/test_qa.py::test_retention_blueprint_example, $50k→$30k = 60%) |
| Liquidity sustainability | Retention at 6h / 24h / 7d where observations permit | PARTIAL | n with an observation near the horizon: 6h=0, 24h=91, 7d=0; missing horizons are reported as not observed (collector downtime around the 6h mark; panel younger than 7 days) |
| Liquidity sustainability | Drawdown and deterioration over documented windows | PASS | median max drawdown 5.6%, deterioration -0.16%/h, liquidity volatility 0.027; snapshot-to-snapshot events at 25/50/75/90% thresholds on /api/liquidity |
| Liquidity sustainability | Comparison within launch venue and age cohorts | PASS | by DEX: [('meteora-damm-v2', 11), ('meteora-dbc', 3), ('other', 14), ('pump-fun', 273), ('pumpswap', 25)]; by age at first observation: [('< 1h', 318), ('6-24h', 2), ('> 24h', 6)] |
| Liquidity sustainability | Sample size and observation coverage shown | PASS | 669 observed, 343 excluded for a base under $1000; median observed 9.2h; n shown per horizon and per venue in the UI |
| Liquidity sustainability | Deterioration vs activity decline investigated | PASS | {'liquidity fell first': 60, 'no activity decline observed': 11, 'same snapshot': 9, 'activity declined first': 2} (snapshot resolution, association only) |
| Liquidity sustainability | No safety labels or guarantees | PASS | Retention measures change against a baseline. It does not establish why liquidity changed, and it is not a forecast or a safety label. |
| Behavioural fingerprinting | Features scaled appropriately | PASS | saved scaler applied to the saved features (7238 active launches): max \|mean\| 0.000, SD 1.000–1.000; median imputation + StandardScaler; log1p on volatility/volume_cv, log_return clipped (backend/analytics/models.py::prepare_matrix, fit_scaler) |
| Behavioural fingerprinting | Baseline model and evaluated cluster counts | PASS | K-Means k=2..8 + HDBSCAN compared; selected k=4 by a fixed rule (silhouette 0.395, Davies–Bouldin 1.23, bootstrap ARI 0.980, smallest cluster 3.2%) |
| Behavioural fingerprinting | Cluster size, stability and interpretability reviewed | PASS | sizes {'Rising price, shallow drawdown': 4269, 'Back-loaded, late peak': 231, 'Active to window end, high early volume': 857, 'Falling price, volatile': 1881}; stability ARI 0.980 |
| Behavioural fingerprinting | Versioned assignment pipeline; profiles explain each group | PASS | behavior_clusters model_version=['v1'], 10013 assignments; centroid z-scores per feature drive each label (describe_clusters); cluster drill-down endpoint /api/clusters/{id} |
| Anomaly & survival | Anomaly baselines and thresholds defined | PASS | [{'method': 'candle_drop_50pct', 'n': 532}, {'method': 'isolation_forest_2pct', 'n': 145}, {'method': 'rolling_mean_x10', 'n': 172}, {'method': 'snapshot_drop_50pct', 'n': 16}]; every event stores metric, baseline, observed value and reason |
| Anomaly & survival | Each alert traces to the observations that triggered it | PASS | sampled stored events recomputed from raw candles (reviewed, reproduced, false positives): {'candle_drop_50pct': (25, 25, 0), 'rolling_mean_x10': (25, 25, 0)} |
| Anomaly & survival | False positives and threshold sensitivity reviewed | PASS | volume-spike counts [(5, 500, 321), (5, 1000, 240), (5, 5000, 109), (10, 500, 172), (10, 1000, 172), (10, 5000, 81), (20, 500, 80), (20, 1000, 80), (20, 5000, 48)]; isolation forest seed stability 0.93 |
| Anomaly & survival | Trading inactivity and liquidity events defined separately | PASS | trading: last 15-min candle with >= $50 volume, followed by >= 24h without one (as of observation); liquidity: liquidity below 50% of its initial observed level |
| Anomaly & survival | Time origin and right-censoring defined | PASS | trading: origin = pool creation, launches active within the last 24h are right-censored at their last meaningful candle; liquidity: origin = first SOLSCOPE observation of the pool, pools without the event are censored at their last snapshot; launchpad bonding-curve pools are censored at graduation, when liquidity moves to the migration pool |
| Anomaly & survival | Kaplan–Meier verified against event records | PASS | refit from 10013 survival_records (9901 events): max \|ΔS(t)\| at 1/6/24/72h = 0.00e+00; hand-calculated example in tests/test_qa.py::test_kaplan_meier_hand_calculation |
| Anomaly & survival | Cox fitted only where data and assumptions allow | PASS | landmark cohort n=376, events=279, concordance 0.630; PH test violations (p<0.01): ['max_drawdown'] (disclosed in the UI) |
| Product integration | Analytical results exposed through backend endpoints | PASS | {'/api/overview': 200, '/api/launches': 200, '/api/fingerprints': 200, '/api/survival': 200, '/api/anomaly-centre': 200, '/api/liquidity': 200, '/api/liquidity/sustainability': 200, '/api/compare': 200, '/api/methodology': 200, '/api/model': 200, '/api/sol/market': 200, '/api/collector/status': 200} |
| Product integration | One token traced source → storage → features → model → API | PASS | token 3eruzsxd…: 6 stored candles (first 1-min: {'ts': '2026-12-08 16:44:00.000000', 'open': 1.65667964363866e-06, 'close': 8.417578583031186e-07, 'volume_usd': 58.95162882739274, 'source': 'coingecko_pro', 'fetched_at': '2026-12-10 20:46:25.058338'}) → token_features 6h (10 numeric features, e.g. log_volume 5.4173) → cluster 'Falling price, volatile' (v1) → /api/token returns identical feature values (True) and clus… |
| Product integration | Source and last-updated timestamps exposed | PASS | token payload carries source + observed_at/as_of; SOL payload carries last_updated + fetched_at + stale |
| Product integration | Model versions and feature explanations exposed | PASS | model_version=v1, feature_version=early_v1, trained 2026-12-11T21:23:20.534546Z; Methodology page lists feature definitions |
| Product integration | Demo data clearly labelled | PASS | /api/health dataset={'mode': 'live', 'database': 'solscope.db', 'note': None}; the UI shows a 'Snapshot data' banner and top-bar label whenever the snapshot database is served (verified in scripts/live_acceptance.py against a second server) |
| Technical quality | Secrets not committed or exposed in bundles | PASS | API key (length 27) searched across dist bundle, sources, notebooks, docs, data/processed: 0 hits []; .env git-ignored: True; tracked by git: False |
| Technical quality | API rate limits and caching | PASS | two immediate SOL requests served from one CoinGecko fetch (2026-12-12T04:03:38.100837Z); configured rpm=300, daily collector budget=20000; HTTP 429 responses logged: 842 |
