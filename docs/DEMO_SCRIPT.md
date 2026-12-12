# Three-minute demo script

Record the public site, https://solscope-phi.vercel.app, or the local one. Both have the same pages.
The story: most launches die within hours, reported liquidity can mislead, and SOLSCOPE shows the evidence for both.
Read the numbers from the screen if they differ from the ones below, because the live ones keep changing.

| Time | Screen | Do | Say |
|---|---|---|---|
| 0:00–0:20 | **Market overview**, top tiles | Rest on *Tokens analysed* and *Still trading at 6h* | "More than a thousand new Solana pools appear every hour. SOLSCOPE analysed a random sample of 10,013 launches using CoinGecko's on-chain data. Only about 4% were still trading meaningfully after six hours." |
| 0:20–0:50 | Same page, **Research insights** | Scroll to the *$184.9K* insight | "This is the finding that surprised us. Eight launches report 13.9 billion dollars of liquidity between them. CoinGecko's own pool data shows only about 185 thousand dollars of that is SOL and USDC. The rest is the token itself, valued at its own last price." |
| 0:50–1:20 | **Search** → `mike` (baby mike) → *Overview* tab | Pick the result marked `7i1MNc…`, hover over the chart, switch to ALL | "Now one real token. The price, volume and chart come live from CoinGecko, and every number says where it came from." |
| 1:20–1:45 | *Behavioural analysis* tab | Point to the score, the group and the radar | "Its first six hours are turned into nine features and compared with the historical launches. We show its behaviour group, and what happened to the 11 most similar launches. That is context, not a prediction." |
| 1:45–2:10 | *Liquidity* tab | Follow the line past the jump | "CoinGecko gives current liquidity, not its history, so SOLSCOPE records its own. This token graduated from pump.fun to PumpSwap. A simple tool would report a 100% collapse. SOLSCOPE follows the liquidity to the new pool." |
| 2:10–2:30 | **Anomaly centre** → any *Liquidity drop* | Open the row | "When liquidity really does disappear, the alert shows the baseline, the observed value, the rule that fired and the readings behind it. It is never presented as proof of fraud." |
| 2:30–2:45 | **Survival lab** | Show the first curve | "The survival curve states its event, its sample size, and how launches that are still trading are handled." |
| 2:45–3:00 | **Methodology** | Scroll to the model table | "We also publish what the models cannot do. SOLSCOPE is research, not investment advice. It is open source, and powered by the CoinGecko API." |

## Before recording

1. Run `update_site.bat`, or check that the yellow banner shows a recent time.
2. Open each page in the table once, so it loads quickly on camera.
3. Never show `.env`, a terminal, or the Vercel or CoinGecko dashboards.
4. If `mike` has gone quiet, choose another token in Token explorer → *Live panel* that is 1–7 days old and says *migrated*.
