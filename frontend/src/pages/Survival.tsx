import { KMChart } from "../charts";
import { CohortSurvival, LiquiditySurvival } from "../components/Sustainability";
import { type Any, CHART, Card, ErrorBox, FEATURE_NAMES, Loading, SERIES, Tag, hours, num, pct, useApi } from "../lib";

function Forest({ terms }: { terms: Any[] }) {
  const lo = Math.min(0.5, ...terms.map(t => t.ci_low)), hi = Math.max(2, ...terms.map(t => t.ci_high));
  const x = (v: number) => ((Math.log(v) - Math.log(lo)) / (Math.log(hi) - Math.log(lo))) * 100;
  return (
    <div>
      {terms.map(t => (
        <div key={t.feature} style={{ display: "grid", gridTemplateColumns: "minmax(90px, 190px) minmax(60px, 1fr) minmax(150px, 190px)", gap: 10, alignItems: "center", margin: "8px 0" }}>
          <span className="small">{FEATURE_NAMES[t.feature] ?? t.feature}</span>
          <div style={{ position: "relative", height: 14 }}>
            <div style={{ position: "absolute", left: `${x(1)}%`, top: -2, bottom: -2, width: 1, background: CHART.axis }} />
            <div style={{ position: "absolute", left: `${x(t.ci_low)}%`, width: `${x(t.ci_high) - x(t.ci_low)}%`, top: 6, height: 2, background: SERIES[0] }} />
            <div style={{ position: "absolute", left: `calc(${x(t.hazard_ratio_per_sd)}% - 5px)`, top: 2, width: 10, height: 10, borderRadius: "50%", background: SERIES[0], boxShadow: `0 0 0 2px ${CHART.surface}` }} />
          </div>
          <span className="small num" style={{ whiteSpace: "nowrap" }}>HR {num(t.hazard_ratio_per_sd, 2)} [{num(t.ci_low, 2)}–{num(t.ci_high, 2)}]{t.p < 0.05 ? "" : " ns"}</span>
        </div>))}
      <div className="legend"><span>← lower hazard (longer activity)</span><span style={{ marginLeft: "auto" }}>higher hazard (activity ends sooner) →</span></div>
    </div>
  );
}

export default function Survival() {
  const { data: s, error } = useApi<Any>("/api/survival");
  if (error) return <ErrorBox error={error} />;
  if (!s) return <Loading />;
  const all = s.overall.groups[0];
  const cox = s.cox;
  return (
    <div>
      <div className="page-head"><div className="eyebrow">Research · Time-to-dormancy</div>
        <h1>Survival lab</h1>
        <p>How long launches keep trading meaningfully. <b>Event:</b> {s.definition.event}. <b>Censoring:</b> {s.definition.censoring}.
          Activity ending is not the same as a project failing. It describes on-chain trading only.</p>
      </div>
      <div className="grid g4">
        {[1, 6, 24, 72].map(h => (
          <div key={h} className="card tile"><div className="label">Still trading {h}h after launch</div>
            <div className="value num">{pct(all.s_at[String(h)], 1)}</div><div className="foot">Kaplan–Meier, n={all.n.toLocaleString()} <Tag k="derived" /></div></div>))}
      </div>
      <div className="section"><CohortSurvival /></div>
      <div className="grid g2 section">
        <Card title="All launches" sub={`Median active life ${hours(all.median_h)}. Shaded band: 95% confidence interval.`}>
          <KMChart km={s.overall} maxH={48} />
        </Card>
        <Card title="By launch venue (DEX)" sub={s.by_dex.logrank ? `Log-rank test across venues: p = ${s.by_dex.logrank.p_value.toExponential(2)}` : ""}>
          <KMChart km={s.by_dex} maxH={48} showCI={false} />
        </Card>
        <Card title={`Graduation within the first ${s.landmark.at_h}h (landmark)`}
              sub={`Among the ${s.landmark.n.toLocaleString()} launches still active at ${s.landmark.at_h}h (${pct(s.landmark.share_of_launches, 1)} of all), with time from the landmark.`}>
          <KMChart km={{ ...s.by_graduation, landmark: true }} maxH={72} showCI={false} />
        </Card>
        <Card title={<>Cox proportional hazards <Tag k="model" /></>}
              sub={cox.terms ? `${cox.note}. n=${cox.n}, events=${cox.events}, concordance ${num(cox.concordance, 3)}. Hazard ratio per 1 SD of each feature.` : ""}>
          {cox.terms ? <>
            <Forest terms={cox.terms} />
            <div className="note">These are associations, not causes. {cox.ph_assumption_violations?.length
              ? `Proportional-hazards assumption questionable (p<0.01) for: ${cox.ph_assumption_violations.map((f: string) => FEATURE_NAMES[f] ?? f).join(", ")}. Interpret those hazard ratios as time-averaged.`
              : "No proportional-hazards violations at p<0.01."}</div>
          </> : <div className="muted">{cox.status}</div>}
        </Card>
      </div>
      <div className="sec-label"><span className="sec-k">Separate outcome</span><h2>Time until liquidity falls below half its initial level</h2>
        <p>Trading dormancy (above) and liquidity loss are different events: a pool can keep its liquidity after trading stops, or lose it while
          still trading. This outcome uses SOLSCOPE's live-panel liquidity snapshots.</p></div>
      <LiquiditySurvival />
    </div>
  );
}
