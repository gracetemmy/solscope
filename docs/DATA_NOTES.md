# Data notes and API findings

Empirical findings from probing the APIs (`python -m scripts.probe_api`). The script saves raw responses to `data/samples/` (not committed).
Re-verify these once the Analyst key is active.

## 2026-12-10: initial probe (keyless GeckoTerminal tier)

**Discovery volume.** 100 new Solana pools were created in about 2.5 minutes, roughly 40 per minute (~55k per day).
About 81% were `pump-fun` bonding-curve pools. The rest were `pumpswap`, `meteora-damm-v2`, `meteora-dbc`,
`raydium`, `bags-fm` and `stonkfun`.
→ Monitoring every new pool is impossible within the call budget. The collector records **every discovered pool**
(a census, with one observation each) and samples a **random hourly quota** into a monitored panel
(`selection_method = random_hourly_quota_v1`). Results describe that random sample, not the full population.

**Launchpad migration.** When a pump.fun token completes its bonding curve, its liquidity moves to a new AMM pool
(`launchpad_details.migrated_destination_pool_address` on the token endpoints).
→ A drop in liquidity at the original pool after graduation is **not** a liquidity collapse. The collector
snapshots tokens through `tokens/multi` and automatically adds the destination pool to the panel
(`selection_method = migration_follow`). Liquidity-survival analysis must stitch pools by token.

**Field coverage on fresh pools.**
| Field | Coverage |
|---|---|
| Pool `reserve_in_usd` (pool snapshots) | ~90–100%; occasionally null in the first seconds |
| Pool `market_cap_usd`, `locked_liquidity_percentage` | 0% (null) on new pools |
| Token `total_reserve_in_usd` (`tokens/multi`) | ~17% non-null for tokens minutes old |
| `token_info.holders` | null in the first minutes; collected at 1 h, 24 h and 7 d milestones |
| `token_info.mint_authority` / `freeze_authority` | populated (`"no"` for the pump.fun sample) |

**Solana RPC.** On all 63 sampled mints, `getMultipleAccounts` confirmed a valid SPL mint (classic Token program) with
mint **and** freeze authority revoked. This is a pump.fun launch convention, so for pump.fun tokens these fields
carry almost no signal. They are more informative for non-launchpad pools.
`getTransaction` now requires `maxSupportedTransactionVersion: 1` because v1 transactions are live.

**Rate limits.** The keyless tier returned HTTP 429 at well under 30 calls per minute, so the client limits itself to 8 calls per minute on that tier.

**OHLCV / trades.** The trades endpoint returns recent trades only (last 24 h, up to 300), **not** a complete history.
One-minute OHLCV with `limit=1000` covers about 16.7 h. The collector fetches it once at a pool age of 16 h to capture
first-day candles, and fetches 15-minute candles at 7 d.

## Provenance conventions
- Every observation row stores `source` (`coingecko_pro` / `geckoterminal_public` / …), `endpoint`, and the
  retrieval time `observed_at` (UTC).
- `market_observations.endpoint = new_pools` marks the census observation taken at discovery.
  `pools_multi` marks scheduled panel snapshots.
- `ohlcv_data` and `trade_observations` are **historical API data**. `market_observations` and
  `token_observations` are **observations collected by SOLSCOPE**.
- Missing values stay NULL. Pools absent from a response are counted in `consecutive_misses`. After 6 misses
  the pool is marked `lost`.

## 2026-12-10: Analyst key verified
- `/key` reports a 500 RPM limit and 500,000 monthly call credits. The client limits itself to 300 RPM, with a 20k/day soft budget.
- All 12 probed endpoints return 200 on the Pro base URL (`pro-api.coingecko.com/api/v3/onchain`).
- Analyst-only endpoints confirmed working: `tokens/{mint}/top_holders`, `tokens/{mint}/holders_chart`,
  `tokens/{mint}/trades` (trades across all of a token's pools, so they continue after a migration) and `pools/megafilter`.
  For a token only minutes old, the holder endpoints return empty lists. Holder data needs to be collected at later ages.
- Panel collection restarted on the Pro tier at 21:35 UTC with a sample of 40 pools per hour.

## 2026-12-10: historical cohort design checks
- **Index retention by pool age** (megafilter, `pool_created_hour_min/max`, pools per minute of creation time on pages 1–3):
  1h 50.7 · 3h 41.9 · 6h 51.4 · 12h 29.5 · 24h 38.3 · 36h 27.5 · 48h 35.6 · 72h 64.3 · 96h 33.6 · 120h 34.3 · 168h 39.6 · **240h 1.2**.
  The density is flat to 7 days (the variation follows launch volume by time of day) and then collapses. The historical cohort is restricted to 24–168h.
- **Migration destinations in the sample:** about 5.5% of megafilter pools are a launchpad's `migrated_destination_pool_address`
  (they are continuations, not launches) and are excluded as launches.
- **Secondary pools of older tokens:** some pools created in the window belong to tokens that already traded elsewhere
  (e.g. a Meteora pool for a weeks-old pump.fun token). They are few (about 0.5% of checked launches), but they cluster in
  the long-lived tail and would bias survival upward. `scripts/validate_launches.py` (and the backfill, inline) checks
  `tokens/{mint}/pools`. A launch is excluded when another non-migration pool existed more than 10 minutes earlier.
  Limitation: only the top pools (page 1) are checked.
- **A pump-then-stop case (ACR):** $4.3M traded in the first hour from a single pool, then no trading and about $0 liquidity.
  This shows early volume is not staying power, and it led the assessment to cap scores when trading had stopped
  inside the window.
- **Rate limits:** running several backfill processes against one key above about 500 RPM in total produced about 10% HTTP 429
  responses (retried with backoff), including on the live collector. Keep the combined client limits ≤ 450 RPM.
