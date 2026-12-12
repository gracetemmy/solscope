# Three-minute demo script

Follow one real token from discovery to assessment. Use live data on screen and narrate only what is shown.

| Time | Screen | Say |
|---|---|---|
| 0:00–0:25 | Market overview, top tiles | "Tens of thousands of Solana tokens launch a day. SOLSCOPE measured a random sample of them on CoinGecko on-chain data. Only about 4% are still trading meaningfully six hours after launch." |
| 0:25–0:55 | Overview → live discovery feed, then survival chart | "This is CoinGecko's `new_pools` feed, live. A random sample is tracked for a week. The historical cohort comes from megafilter plus OHLCV history. Launchpad migrations are stitched, so a pump.fun graduation isn't counted as a collapse." |
| 0:55–1:25 | Paste a mint into search → token profile (1-min and 15-min charts) | "First six hours, minute by minute, then the full life. Every number is tagged by source: CoinGecko data, our own observation, a derived metric, or a model output." |
| 1:25–1:55 | Fingerprint card → Behaviour fingerprints page (centroid heatmap) | "Nine features of the first six hours place this launch in a behaviour group. Its 11 nearest historical launches, and what happened to them, are context, not a forecast." |
| 1:55–2:25 | Assessment card + anomaly history | "The assessment is transparent: six percentiles, with flags. For example, a token that traded $4M in its first hour and then stopped is not rated strong. Each anomaly shows its baseline, the observed value and the reason it was flagged." |
| 2:25–2:45 | Click **Verify on-chain now** | "Straight to Solana RPC: the mint is a real SPL mint with authorities revoked, the pool account is owned by the PumpSwap program, matching CoinGecko, and here is a recent transaction with an explorer link." |
| 2:45–3:00 | Methodology page (model table) | "We report where the models do and don't beat a volume-only baseline. Research, not advice. Open source, and runnable from the README." |

Before recording: run `python -m scripts.run_analysis`, start `uvicorn backend.main:app`, and pick a token that is 1–7 days old,
has a migration pool and a long active life (Explorer → sort by *Active life*). Confirm its verification panel passes.
