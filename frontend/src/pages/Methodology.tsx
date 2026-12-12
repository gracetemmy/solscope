import { type Any, Card, ErrorBox, FEATURE_NAMES, Loading, Tag, num, pct, useApi } from "../lib";

const DEFS: Record<string, string> = {
  log_volume: "log(1 + total USD volume in the window)",
  active_share: "share of minutes with at least one trade (a candle exists)",
  volume_cv: "coefficient of variation of 5-minute volume buckets, empty buckets counted as 0",
  front_load: "share of window volume traded in the first 10% of the window",
  log_return: "log(last close ÷ first open)",
  max_drawdown: "largest fall from a running high to a later close (0–1)",
  volatility: "standard deviation of 1-minute log returns between traded minutes",
  peak_time: "time of the highest high, as a share of the window",
  fade_share: "time from the last trade to the window end, as a share of the window",
};

export default function Methodology() {
  const m = useApi<Any>("/api/model");
  const meta = useApi<Any>("/api/methodology");
  if (m.error) return <ErrorBox error={m.error} />;
  if (!m.data || !meta.data) return <Loading />;
  const cov = meta.data.coverage;
  return (
    <div>
      <div className="page-head"><div className="eyebrow">Reference · How SOLSCOPE works</div>
        <h1>Methodology &amp; model evaluation</h1>
        <p>Everything SOLSCOPE shows can be traced back to stored API responses. These are the definitions, the data coverage and the model results,
          including where the models do not beat a simple baseline.</p>
      </div>

      <div className="grid g2">
        <Card title="Data and sampling">
          <ul className="small" style={{ paddingLeft: 18, margin: 0 }}>
            <li><b>Historical cohort</b> <Tag k="cg" />: random creation hours and random pages from CoinGecko <code>pools/megafilter</code>, for pools 1–7 days old.
              Measured index density is flat up to about 7 days, then falls sharply, so older pools are not sampled (survivorship bias).</li>
            <li><b>Unit = token launch.</b> Launchpad migration pools (pump.fun → PumpSwap) are stitched onto the launch, so a graduation is never mistaken for a collapse.
              Migration destination pools are excluded as launches.</li>
            <li><b>Series</b> <Tag k="cg" />: 1-minute OHLCV for the first ~16.7h and 15-minute OHLCV for the full life, plus token info (holders, GT score).</li>
            <li><b>Live panel</b> <Tag k="obs" />: every new pool from <code>new_pools</code> is recorded, and a random hourly quota is snapshotted every 5 min → 3 h for 7 days via <code>pools/multi</code> and <code>tokens/multi</code>.</li>
            <li><b>On-chain</b> <Tag k="rpc" />: mint accounts (SPL program, authorities), pool account owner program, signatures and transactions via Solana RPC.</li>
            <li>Missing values stay missing. Nothing is interpolated, zero-filled or simulated.</li>
          </ul>
          <div className="kv small" style={{ marginTop: 10 }}>
            <div>Launches analysed</div><div className="num">{cov.launches_featured_6h?.toLocaleString()}</div>
            <div>Launch period</div><div>{cov.launch_time_range?.join(" → ")}</div>
            <div>Census observations</div><div className="num">{cov.census_observations?.toLocaleString()}</div>
          </div>
        </Card>
        <Card title="First-6-hour features">
          <table><tbody>{Object.entries(DEFS).map(([k, d]) => <tr key={k}><td style={{ whiteSpace: "nowrap" }}>{FEATURE_NAMES[k]}</td><td className="small muted">{d}</td></tr>)}</tbody></table>
          <div className="note">Leakage guard: a candle counts only if it closed before the window ended. Prediction populations use only information known at prediction time.</div>
        </Card>
      </div>

      <Card className="section" title={<>Dormancy prediction: honest evaluation <Tag k="model" /></>}
            sub={<>{m.data.note} Chronological train/validation/test split (60/20/20) by launch time. Threshold tuned on validation, metrics on test.</>}>
        {m.data.specs.map((s: Any, i: number) => (
          <div key={i} style={{ marginBottom: 18 }}>
            <h3>Predict from the first {s.window_h}h: does activity end before {s.horizon_h}h?</h3>
            {s.status !== "ok" ? <div className="muted small">Insufficient labelled launches yet (n={s.n}).</div> : (<>
              <div className="small muted">n train/val/test = {s.n_train}/{s.n_val}/{s.n_test} · positive rate (test) {pct(s.positive_rate.test)} · test period {s.test_period?.[0]?.slice(0, 16)} → {s.test_period?.[1]?.slice(0, 16)}
                · selected: <b>{s.selected}</b> · {s.beats_baseline ? "beats" : <b>does not beat</b>} the volume-only baseline on PR-AUC</div>
              <table style={{ marginTop: 6 }}><thead><tr><th>Model</th><th className="r">ROC-AUC</th><th className="r">PR-AUC</th><th className="r">Brier</th><th className="r">Precision</th><th className="r">Recall</th><th className="r">F1</th></tr></thead>
                <tbody>{Object.entries(s.models).map(([k, v]: Any) => (
                  <tr key={k}><td>{k.replace(/_/g, " ")}</td><td className="r num">{num(v.roc_auc, 3)}</td><td className="r num">{num(v.pr_auc, 3)}</td>
                    <td className="r num">{num(v.brier, 3)}</td><td className="r num">{num(v.precision, 3)}</td><td className="r num">{num(v.recall, 3)}</td><td className="r num">{num(v.f1, 3)}</td></tr>))}</tbody></table>
              {s.permutation_importance && <div className="small" style={{ marginTop: 6 }}>Permutation importance (test PR-AUC drop):{" "}
                {s.permutation_importance.slice(0, 5).map((p: Any) => `${FEATURE_NAMES[p.feature] ?? p.feature} ${num(p.importance, 3)}`).join(" · ")}</div>}
            </>)}
          </div>))}
      </Card>

      <Card className="section" title="Where each number in the interface comes from">
        <ul className="small" style={{ paddingLeft: 18, margin: 0 }}>
          <li><b>Token price charts</b> are fetched from CoinGecko's on-chain OHLCV endpoint when you pick a timeframe (cached for 60 s). Resolution follows the
            timeframe: 1H uses 1-min candles, 24H 5-min, 7D 15-min, 14D hourly, 30D 4-hourly, 90D 12-hourly, 1Y daily. ALL uses the finest
            resolution that fits the token's whole life in 1,000 candles. Launch and migration pools are stitched. Intervals without trades have no candle, and nothing is interpolated.
            Timeframes longer than the token's life are disabled.</li>
          <li><b>Market cap / FDV charts</b> are price × the supply CoinGecko reports. FDV is shown when CoinGecko reports no circulating market cap.</li>
          <li><b>Liquidity history</b> exists only for pools in SOLSCOPE's live panel, which SOLSCOPE snapshots on a fixed schedule. CoinGecko does not publish historical liquidity.</li>
          <li><b>Explorer and dashboard</b> price, liquidity, FDV, 24h volume and 24h change are each launch's latest stored CoinGecko pool snapshot, shown with its timestamp.</li>
          <li><b>Behaviour radar</b> axes are percentile ranks (0–100) within active historical launches (≥ $100 first-6h volume): early volume, trading activity,
            volume consistency (inverse CV), price volatility, price resilience (inverse drawdown), late-window activity (inverse quiet share) and liquidity depth.
            Liquidity-stability, liquidity-change and pool-concentration axes are not shown, because they cannot be computed without historical liquidity.</li>
          <li><b>Anomaly severity</b> is rule-based. Volume spikes: ≥ 50× the trailing mean is high, ≥ 20× medium. Price collapses: ≥ 95% fall is high, ≥ 75% medium.
            Unusual early profiles: largest feature deviation ≥ 8 SD is high, ≥ 5 SD medium.</li>
          <li><b>Liquidity deterioration events</b> are falls between consecutive live-panel snapshots at or above the threshold you choose. A graduation migration also appears as a drop.</li>
          <li><b>Watchlist, recently viewed and saved comparisons</b> are stored only in your browser (localStorage).</li>
        </ul>
      </Card>

      <Card className="section" title="Responsible interpretation">
        <ul className="small" style={{ paddingLeft: 18, margin: 0 }}>
          <li>Correlation is not causation. Hazard ratios and feature importances are associations.</li>
          <li>Anomalies are statistical outliers, not findings of fraud or manipulation.</li>
          <li>Trading activity ending is not the same as a project failing. Liquidity in a pool is not wallet ownership.</li>
          <li>The trades endpoint returns recent trades only. Holder data is a CoinGecko snapshot at the stated time.</li>
          <li>The assessment ranks a launch against the historical cohort. It is not a guarantee, and not a recommendation to buy or sell.</li>
        </ul>
      </Card>
    </div>
  );
}
