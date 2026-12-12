# SOLSCOPE

**Solana token intelligence & liquidity sustainability analytics**, built on CoinGecko on-chain data.
Submission for the CoinGecko *Long Tail: Analytics, Data & Media* track, built during the hackathon in December 2026.

**Live site: https://solscope-phi.vercel.app** · [Powered by CoinGecko API](https://www.coingecko.com/en/api/)

![Market overview](docs/screenshots/overview.png)

| Behaviour clusters | Liquidity analytics | Token profile |
|---|---|---|
| ![Behaviour clusters](docs/screenshots/fingerprints.png) | ![Liquidity analytics](docs/screenshots/liquidity.png) | ![Token profile](docs/screenshots/token.png) |

> Tens of thousands of Solana tokens launch every day. A price and a volume number tell you almost nothing about
> whether trading in a new token will last. SOLSCOPE measures how launches actually behave in their first hours,
> fingerprints that behaviour, and shows, with evidence, how similar launches turned out.

SOLSCOPE is a **research tool**. It does not recommend buying or selling, does not predict that a token will succeed, and
does not label any token fraudulent.

---

## What it found (headline results)

Measured on a random sample of Solana launches aged 1–7 days (see *Sampling*). Exact current figures are on the
dashboard's **Market overview** and in [`notebooks/`](notebooks/).

- **Most launches stop trading almost immediately.** About 92% of launches have no meaningful trading
  (a 15-minute candle with ≥ $50 volume) after their first hour, and only about 4% are still trading 6 hours after launch.
- **Early volume is not the same as staying power.** First-6h volume and active life are only moderately related
  (Spearman ρ ≈ 0.5). A token can trade millions of dollars in its first hour and then stop completely.
  SOLSCOPE's assessment flags this burst pattern explicitly rather than rewarding the volume.
- **Reported liquidity can be almost entirely the token itself.** Eight launches account for 98% of the cohort's reported
  liquidity: $13.9B between them. CoinGecko's pool composition shows about $185K of USDC and SOL on the other side.
  The rest is the launched token valued at its own last price, so SOLSCOPE leads with the median ($1,312 per launch).
  Reproduce with `python -m scripts.liquidity_outliers`.
- **Launchpad migration would corrupt naive liquidity analysis.** About 5% of pools that megafilter returns are
  pump.fun → PumpSwap *migration destinations*. When a token graduates, its original pool's liquidity drops to about $0
  because the liquidity moved, not because it collapsed. SOLSCOPE stitches each token's launch and migration pools.

## Features

| Page | What it does |
|---|---|
| **Market overview** | “Solana Market Intelligence”, in three sections. **A · Token intelligence:** headline statistics (new pools in the last hour with its exact window, live-panel liquidity with its snapshot times) and a provenance note. **B · Market pulse:** new pools, liquidity at discovery, panel still-trading share and panel liquidity (6H–All). Collector downtime is drawn as a labelled, shaded gap, never as zero, and a change is shown only between two fully observed intervals. **C · Analytical insights:** survival, launches by DEX, behavioural patterns, liquidity deterioration, early volume and launches per day. Below that: a market-activity table and research insights. Filters: launch period, DEX, min liquidity, min first-6h volume, behaviour group, anomaly status |
| **Token explorer** | Sortable table (price, 24h %, liquidity, volume, FDV, age, active life, flags) with search, filters (behaviour group, DEX, age, liquidity range, anomaly status, cohort), pagination, adjustable rows per page, sparklines and watchlist stars |
| **Token profile** | Header with logo, live price and 24h change, Solscan/Explorer links and watchlist. Market stats strip, plus tabs: Overview · Chart · Liquidity · Trading activity · Behavioural analysis · On-chain data. The **financial chart** (TradingView Lightweight Charts) fetches CoinGecko OHLCV for 1H/24H/7D/14D/30D/90D/1Y/ALL and offers line/area/candles, Price/FDV/Volume/Liquidity metrics, a crosshair tooltip, wheel zoom, drag pan, reset, log scale and a volume pane. Also: buy/sell flow, recent trades, behaviour radar, live Solana verification and a downloadable report. Tokens not in the database are analysed **live** |
| **Behavioural intelligence** | Interactive PCA cluster map (zoom, pan, legend toggles, search highlight, click to open). Cluster drill-down with real statistics and representative launches, a multi-token behaviour radar, cluster profiles, landmark survival by group and model selection |
| **Liquidity analytics** | **Liquidity sustainability** for the live panel: retention (liquidity at t ÷ initial observed × 100) now and at 6h / 24h / 7d where a snapshot exists near the horizon, max drawdown, deterioration rate, liquidity volatility, comparisons by venue and by age at first observation (with n), whether activity or liquidity declined first, and the lowest-retention pools. Also: liquidity history per pool (click a point for the snapshot), snapshot-to-snapshot changes, adjustable deterioration events, liquidity vs volume scatter, concentration, distribution and DEX breakdown |
| **Anomaly centre** | Filter by type, severity (documented rules) and date. A clickable per-day timeline. Each record opens an investigation panel with baseline, observed value, deviation, method, reason and the metric history with the flagged candle marked. A **threshold-sensitivity** table and a **false-positive review** (a fixed random sample of stored events recomputed from raw candles) show how much each result depends on its threshold |
| **Watchlist & Compare** | Browser-stored watchlist, recently viewed tokens and saved comparisons. Compare 2–4 tokens on a shared hours-since-launch axis (indexed price, volume, radar, side-by-side metrics) |
| **Survival lab** | Trading dormancy: Kaplan–Meier with a cohort filter (DEX, behaviour group, launch period; n, events and censored shown), by venue and graduation, and Cox PH hazard ratios (6h landmark) with PH-assumption checks. **Liquidity loss as a separate outcome:** time until liquidity falls below 50% of its first observed level, censored at the last snapshot or at launchpad graduation |
| **Methodology** | Definitions, data provenance for every interface number, coverage, and an honest model evaluation against a volume-only baseline |

## How CoinGecko API is used

CoinGecko is the source of every market number in SOLSCOPE (Analyst plan, `pro-api.coingecko.com/api/v3/onchain`):

| Endpoint | Used for |
|---|---|
| `coins/markets?ids=solana` | SOL price in the top bar of every page (cached 60s; the last good price is shown, marked stale, during an outage) |
| `networks/solana/new_pools` | Live discovery census (polled every 2 min) |
| `pools/megafilter` *(Analyst)* | Random historical sampling by pool creation hour |
| `networks/solana/pools/{pool}/ohlcv/minute` | 1-minute candles (first ~16.7h) and 15-minute candles (full life): the basis of features, survival and anomalies |
| `networks/solana/pools/multi/{addrs}` | Live panel snapshots: liquidity, windowed volume, buys/sells, unique traders |
| `networks/solana/pools/multi?include_composition=true` | What backs the largest reported liquidity figures |
| `networks/solana/tokens/multi/{addrs}` | Launchpad graduation and migration-pool detection |
| `networks/solana/tokens/{mint}/pools` | Pool discovery for live lookups |
| `networks/solana/tokens/{mint}/info` | Holder count, top-10 holder share, GT score, authorities |
| `networks/solana/pools/{pool}/trades` | Recent trades at lifecycle milestones |

## How Solana is used

The **verification panel** on every token profile queries Solana mainnet RPC live:

1. **Mint** (`getAccountInfo`, jsonParsed): confirms an initialised SPL mint, its token program, decimals, supply, and mint/freeze authority.
2. **Pool account**: confirms it exists and which program owns it, then cross-checks that against CoinGecko's DEX attribution (e.g. PumpSwap, Raydium, Orca).
3. **Activity** (`getSignaturesForAddress`): recent transactions touching the pool, latest block time, failed transactions.
4. **Transaction** (`getTransaction`, v1): slot, status, fee, programs invoked, and the net change of the mint's token balances, with explorer links.

The collector also batch-verifies every monitored mint (`getMultipleAccounts`). **Not claimed:** swap economics,
wallet identities, ownership concentration or complete trade history.

## Methodology (short version)

- **Unit of analysis:** a token launch, with its launch pool and any launchpad migration pool stitched together.
- **Sampling:** random creation hours × random megafilter pages, for pools aged 24–168h. Index density was measured
  flat to about 7 days and then falls by more than 95% by 10 days, so older pools are excluded to avoid survivorship bias.
  A parallel **live panel** samples a random hourly quota of brand-new pools and snapshots them for 7 days. Quota credit
  is capped, so a collector that was offline (e.g. a sleeping PC) does not admit a burst of pools when it resumes. The
  316 pools admitted in one such burst on 2026-12-11 (18:30–18:50 UTC) are labelled `random_hourly_quota_v1_catchup`.
- **Features (first 6h, 1-minute candles):** log volume, share of minutes traded, volume burstiness, front-loading,
  log return, max drawdown, volatility, time of price peak, quiet time before window end. **Leakage guard:** only candles
  that closed before the window ended are used (unit-tested).
- **Activity survival:** event = the last 15-minute candle with ≥ $50 volume, followed by ≥ 24h without one. Launches
  still trading are right-censored. Group comparisons and Cox use a **6h landmark** to avoid immortal-time bias.
- **Fingerprints:** K-Means on standardised features, with k chosen by a pre-set rule (silhouette among stable
  solutions). Launches with < $100 early volume form a rule-based segment.
- **Prediction:** several pre-specified targets (e.g. "from the first 1h, does activity end before 6h?"). Each uses a
  chronological 60/20/20 split, compares logistic regression and gradient boosting with a **volume-only baseline**, and
  reports ROC-AUC, PR-AUC, Brier score, F1 and class balance.
- **Assessment:** percentile ranks on six dimensions against historical active launches, with equal weights. It is
  capped if trading had already stopped inside the window. Every dimension is shown.

Full detail: [`docs/DATA_NOTES.md`](docs/DATA_NOTES.md), the Methodology page, and notebooks
[`01`](notebooks/01_data_collection.ipynb)–[`08`](notebooks/08_liquidity_sustainability.ipynb).

## Run it

Requirements: Python 3.11+, Node 18+ (only to rebuild the frontend).

```bash
git clone <repo> && cd solscope
python -m venv .venv
.venv\Scripts\activate                    # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt           # add -r requirements-dev.txt for tests, notebooks and browser checks
cp .env.example .env                      # add COINGECKO_API_KEY and set COINGECKO_API_TIER=pro (sampling uses megafilter, an Analyst endpoint)
```

**Quick start** (about 10 minutes, roughly 900 CoinGecko calls):
```bash
python -m scripts.backfill_history --launches 200   # a random historical cohort (about 4 calls per launch)
python -m scripts.run_analysis                      # features, clusters, anomalies, survival, models
python -m scripts.run_live                          # collector + site at http://localhost:8000 (Ctrl+C to stop)
```

Use `--launches 3000` or more to reproduce the published cohort size. `python -m scripts.probe_api` checks which endpoints
your key can use. The database is not in this repository, because CoinGecko's API terms restrict republishing its data.

On Windows you can double-click `start_solscope.bat` instead of running `scripts.run_live`.

Frontend development: `cd frontend && npm install && npm run dev` (proxies `/api` to :8000). `npm run build` writes
`frontend/dist`, which FastAPI serves.

Live checks (25 tests: top-bar SOL price equals CoinGecko on every page, collector status matches the backend and shows an offline collector, SOL outage with and without a cached price, pulse gaps stay null and are labelled, 900px/390px layouts, console errors): `python -m scripts.live_acceptance`.

`run_live` keeps the PC from idle-sleeping only while it runs (no power settings change). A closed lid, manual sleep
or shutdown still stops collection; the site's top bar then shows **Collector offline since …** and the charts show the gap.
Every page's top bar shows the SOL price and whether the collector is live.

QA workbook evidence: `python -m scripts.qa_audit` (database, pipeline and API checks with recorded evidence, written to
`data/processed/qa_audit.json`), `python -m scripts.qa_browser` (functional, chart and SOL tests in Edge, including a second
server on the snapshot database to confirm demo data is labelled) and `python -m scripts.anomaly_sensitivity` (threshold
sensitivity and false-positive review). Results: [`docs/QA_REPORT.md`](docs/QA_REPORT.md).

Other: `pytest -q` (tests) · `python -m scripts.build_notebooks` (re-execute notebooks) · `python -m scripts.collect --status`.

UI acceptance checks (68 interaction tests: timeframes, chart types, tooltips, zoom/pan, filters, search, watchlist, comparison, cluster map, anomaly investigation, responsive layout) drive the installed Microsoft Edge through Playwright against a running server. Animations respect the OS reduced-motion setting, and the latest-price pulse appears only on data fetched live: `pip install playwright` then `python -m scripts.ui_acceptance`.

### Environment variables
See [`.env.example`](.env.example). `COINGECKO_API_TIER` = `pro` | `demo` | `public` (the keyless public tier works at
about 8 calls/min). `DATABASE_URL` defaults to SQLite. PostgreSQL works via `postgresql+psycopg://…`.

## Architecture

```
CoinGecko on-chain API ─┐                       ┌─ analytics pipeline (pandas, scikit-learn, lifelines)
                        ├─► collectors ─► SQL DB ┤        └─► models/*.joblib + data/processed/analysis_summary.json
Solana mainnet RPC ─────┘  (live + backfill)    └─ FastAPI (/api/*) ─► React + TypeScript dashboard (Lightweight Charts, ECharts, Framer Motion)
```

**Hosted site.** Vercel functions cannot run a continuous collector, so the hosted copy serves a frozen export of the
database. Every page says so and gives the export time. The SOL price, token lookups, token charts and Solana verification are still
live. `python -m scripts.publish_site` refreshes it.

On Windows, `powershell -ExecutionPolicy Bypass -File scripts/setup_tasks.ps1` automates both halves: the collector starts when
you log in, and the public site is refreshed every hour while the PC is on (log: `logs/publish.log`). Add `-Remove` to undo it.
Each export is split into a base file and a small file of changes, and is checked row for row before it is uploaded.
To deploy your own: `python -m scripts.export_demo_db`, then `vercel deploy`, with `COINGECKO_API_KEY` and
`COINGECKO_API_TIER` set as server-side environment variables.

`backend/services` (API clients, collector, backfill, verification) · `backend/analytics` (dataset, features, models,
pipeline, profiles) · `backend/api` · `frontend/src` · `scripts/` · `notebooks/` · `tests/`.

## Limitations & responsible interpretation

- Results describe a **random sample** of launches from a specific week, not every Solana token.
- "Activity ended" describes on-chain trading only. It does not mean the project failed.
- Anomalies are statistical outliers, **not** evidence of manipulation. Holder data is a CoinGecko snapshot at the stated time.
- Historical liquidity cannot be reconstructed from the API, so liquidity trajectories come only from the live panel,
  which started on 2026-12-10.
- Correlations and hazard ratios are associations, not causes. Model results are reported even where a model does not beat the baseline.

## Security
The API key is read from `.env`, which is git-ignored. No key appears in code, notebooks, screenshots or history.
