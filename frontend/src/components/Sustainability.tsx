import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import EChart, { EC, axis } from "./EChart";
import { Empty, Skeleton } from "./ui";
import { KMChart } from "../charts";
import { type Any, Card, DOWN, SERIES, Tag, UP, hours, pct, usd, useApi, when } from "../lib";

const r1 = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${v.toFixed(1)}%`);

function RetTile({ label, s, foot }: { label: string; s: Any; foot?: string }) {
  return (
    <div className="card tile ret-tile">
      <div className="label">{label}</div>
      <div className="value num">{s?.n ? r1(s.median) : "—"}</div>
      <div className="foot">{s?.n ? <>IQR {r1(s.p25)}–{r1(s.p75)} · n={s.n}</> : foot ?? "Not observed yet: no snapshot near this horizon"}</div>
    </div>
  );
}

/** Retention, drawdown, deterioration and the activity-vs-liquidity ordering, for the live panel. */
export function LiquiditySustainability() {
  const [ev, setEv] = useState("0.5");
  const [base, setBase] = useState("1000");
  const { data: d, error, loading } = useApi<Any>(`/api/liquidity/sustainability?event=${ev}&min_base=${base}`);
  const ord = d?.activity_vs_liquidity;
  const ordOpt = useMemo(() => ord?.n && {
    tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { left: 190, right: 40, top: 6, bottom: 20 },
    xAxis: { type: "value", ...axis({ axisLabel: { show: false } }) },
    yAxis: { type: "category", inverse: true, data: Object.keys(ord.counts), ...axis({ axisLine: { show: false } }) },
    series: [{ type: "bar", name: "Pools", barWidth: 12, data: Object.values(ord.counts), itemStyle: { color: SERIES[1], borderRadius: [0, 4, 4, 0] },
      label: { show: true, position: "right", color: EC.text, fontSize: 11 } }],
  }, [ord]);
  const worst = (d?.pools ?? []).slice(0, 12);
  return (
    <section className="section sustain" aria-label="Liquidity sustainability">
      <div className="sec-label"><span className="sec-k">Liquidity sustainability</span><h2>Retention from each pool's first observed liquidity</h2>
        <p>Retention = liquidity at time t ÷ initial observed liquidity × 100, from SOLSCOPE's own snapshots of the live panel. A horizon with no
          snapshot near it is shown as not observed, never estimated.</p></div>
      <div className="filterbar slim">
        <label><span>Liquidity event</span><select value={ev} onChange={(e) => setEv(e.target.value)}>
          {[["0.25", "below 25% of initial"], ["0.5", "below 50% of initial"], ["0.75", "below 75% of initial"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label><span>Min initial liquidity</span><select value={base} onChange={(e) => setBase(e.target.value)}>
          {[["100", "$100"], ["1000", "$1K"], ["10000", "$10K"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        {d && <span className="muted small num" style={{ marginLeft: "auto" }}>{d.n_pools} pools · {d.n_excluded_small_base} excluded (smaller base) · as of {when(d.as_of)}</span>}
      </div>
      {error && <Empty title="Could not load liquidity sustainability">{error}</Empty>}
      {!d ? <Skeleton h={140} /> : (
        <div className={`grid g4 ${loading ? "busy" : ""}`}>
          <RetTile label="Retention now (latest snapshot)" s={d.retention.now} />
          <RetTile label="Retention at 6h" s={d.retention["6h"]} />
          <RetTile label="Retention at 24h" s={d.retention["24h"]} />
          <RetTile label="Retention at 7 days" s={d.retention["168h"]} foot="Not observed yet: the panel started 2026-12-10" />
          <div className="card tile"><div className="label">Max liquidity drawdown</div><div className="value num">{r1(d.max_drawdown.median)}</div>
            <div className="foot">median from running peak · IQR {r1(d.max_drawdown.p25)}–{r1(d.max_drawdown.p75)}</div></div>
          <div className="card tile"><div className="label">Deterioration rate</div><div className="value num">{d.deterioration_pct_per_h.n ? `${d.deterioration_pct_per_h.median.toFixed(2)}%/h` : "—"}</div>
            <div className="foot">median change per hour, first → last snapshot</div></div>
          <div className="card tile"><div className="label">Liquidity volatility</div><div className="value num">{d.liquidity_volatility.n ? d.liquidity_volatility.median.toFixed(3) : "—"}</div>
            <div className="foot">median std of log snapshot changes · n={d.liquidity_volatility.n}</div></div>
          <div className="card tile"><div className="label">Liquidity events</div><div className="value num" style={{ color: DOWN }}>{d.n_events}</div>
            <div className="foot">{d.definition.event} · {d.n_pools - d.n_events} censored</div></div>
        </div>)}
      {d && (
        <div className="grid g2 wide section" style={{ alignItems: "start" }}>
          <Card title={<>Retention by venue <Tag k="derived" /></>} sub="Pools compared within the same launch venue; n and observation coverage shown for each.">
            <div className="table-wrap"><table><thead><tr><th>DEX</th><th className="r">Pools</th><th className="r">Events</th><th className="r">Retention now</th><th className="r">At 24h (n)</th><th className="r">Median drawdown</th></tr></thead>
              <tbody>{d.by_dex.map((x: Any) => (
                <tr key={x.dex}><td>{x.dex}</td><td className="r num">{x.n}</td><td className="r num">{x.events}</td>
                  <td className="r num" style={{ color: x.median_retention_now < 50 ? DOWN : undefined }}>{r1(x.median_retention_now)}</td>
                  <td className="r num">{x.n_with_24h ? `${r1(x.median_retention_24h)} (${x.n_with_24h})` : "not observed"}</td>
                  <td className="r num">{pct(x.median_max_drawdown, 1)}</td></tr>))}</tbody></table></div>
            <div className="note">Age at first observation: median {hours(d.age_at_first_obs_h.median)}; {d.by_age.map((a: Any) => `${a.age_at_first_obs}: ${a.n}`).join(" · ")}.
              Observed for a median {hours(d.observation_h.median)} so far.</div>
          </Card>
          <Card title={<>Did activity or liquidity decline first? <Tag k="derived" /></>} sub={`Among the ${ord.n} pools with a liquidity event.`}>
            {ordOpt ? <EChart option={ordOpt} height={170} /> : <Empty title="No liquidity events at this threshold" />}
            <div className="note">{ord.definition}</div>
          </Card>
        </div>)}
      {d && (<div className="section">
        <Card title={<>Lowest retention in the panel <Tag k="obs" /></>} sub="Each row is one pool's first and latest SOLSCOPE snapshot. Click to open the token.">
          {!worst.length ? <Empty title="No pools yet" /> : (
            <div className="table-wrap" style={{ maxHeight: 340 }}><table><thead><tr><th>Pool</th><th>DEX</th><th className="r">Initial</th><th className="r">Latest</th><th className="r">Retention</th><th className="r">Max drawdown</th><th className="r">Observed</th><th>Event</th></tr></thead>
              <tbody>{worst.map((p: Any) => (
                <tr key={p.pool_id}><td className="small"><Link to={`/token/${p.token_address}?tab=liquidity`}>{p.name}</Link></td><td className="small">{p.dex_id}</td>
                  <td className="r num">{usd(p.initial_usd)}</td><td className="r num">{usd(p.last_usd)}</td>
                  <td className="r num" style={{ color: p.retention_now < 50 ? DOWN : p.retention_now > 100 ? UP : undefined }}>{r1(p.retention_now)}</td>
                  <td className="r num">{pct(p.max_drawdown, 1)}</td><td className="r num">{hours(p.observed_h)}</td>
                  <td className="small">{p.event ? `after ${hours(p.event_h)}` : "none (censored)"}</td></tr>))}</tbody></table></div>)}
          <div className="note">{d.definition.not_claimed} Launchpad pools are censored when their token graduates ({d.n_censored_by_graduation} so far).</div>
        </Card></div>)}
    </section>
  );
}

/** Liquidity time-to-event (a separate outcome from trading dormancy), for Survival lab. */
export function LiquiditySurvival() {
  const { data: d, error } = useApi<Any>("/api/liquidity/sustainability?event=0.5&min_base=1000");
  if (error) return <Empty title="Could not load the liquidity outcome">{error}</Empty>;
  if (!d) return <Skeleton h={260} />;
  const g = d.km.groups?.[0];
  return (
    <div className="grid g2 section">
      <Card title={<>Liquidity retained above 50% <Tag k="derived" /></>}
            sub={g ? `Kaplan–Meier, n=${g.n} live-panel pools, ${g.events} events. Median ${g.median_h == null ? "not reached" : hours(g.median_h)}. Shaded band: 95% CI.` : ""}>
        {g ? <KMChart km={d.km} maxH={48} /> : <Empty title="Not enough pools yet" />}
      </Card>
      <Card title="By launch venue" sub={d.km_by_dex.logrank ? `Log-rank test across venues: p = ${d.km_by_dex.logrank.p_value.toExponential(2)}` : "Groups with fewer than 10 pools are not drawn."}>
        <KMChart km={d.km_by_dex} maxH={48} showCI={false} />
        <div className="note"><b>Event:</b> {d.definition.event}. <b>Time origin:</b> {d.definition.time_origin}. <b>Censoring:</b> {d.definition.censoring}.
          The panel has been running since 2026-12-10, so curves beyond a day rest on few pools.</div>
      </Card>
    </div>
  );
}

/** Kaplan–Meier for a filtered cohort (computed by /api/cohort from the same survival records). */
export function CohortSurvival() {
  const [dex, setDex] = useState("");
  const [cluster, setCluster] = useState("");
  const [period, setPeriod] = useState("");
  const facets = useApi<Any>("/api/market?size=5");
  const q = new URLSearchParams();
  if (dex) q.set("dex", dex);
  if (cluster) q.set("cluster", cluster);
  if (period) q.set("launched_within_h", period);
  const { data: d, loading } = useApi<Any>(`/api/cohort?${q}`);
  const opt = useMemo(() => d?.km?.length && {
    tooltip: { ...EC.tooltip, trigger: "axis", formatter: (p: Any[]) => `${hours(p[0].data[0])} after launch<br/>Still trading: <b>${pct(p[0].data[1], 1)}</b><br/>At risk: ${p[0].data[2]}` },
    grid: { left: 48, right: 16, top: 12, bottom: 36 },
    xAxis: { type: "value", max: 48, name: "hours since launch", nameLocation: "middle", nameGap: 24, ...axis() },
    yAxis: { type: "value", min: 0, max: 1, ...axis({ axisLabel: { ...axis().axisLabel, formatter: (v: number) => `${v * 100}%` } }) },
    series: [{ type: "line", step: "end", symbol: "none", data: d.km.filter((p: Any) => p.t <= 48).map((p: Any) => [p.t, p.s, p.n]),
      lineStyle: { color: SERIES[0], width: 2 }, areaStyle: { color: "rgba(31,184,137,.10)" } }],
  }, [d]);
  return (
    <Card title={<>Filter the cohort <Tag k="derived" /></>} sub="Kaplan–Meier recomputed for the selected launches (same event and censoring definitions).">
      <div className="filterbar slim surv-filter">
        <label><span>DEX</span><select value={dex} onChange={(e) => setDex(e.target.value)}><option value="">All</option>
          {(facets.data?.facets.dex ?? []).map((x: string) => <option key={x}>{x}</option>)}</select></label>
        <label><span>Behaviour group</span><select value={cluster} onChange={(e) => setCluster(e.target.value)}><option value="">All</option>
          {(facets.data?.facets.clusters ?? []).map((x: string) => <option key={x}>{x}</option>)}</select></label>
        <label><span>Launch period</span><select value={period} onChange={(e) => setPeriod(e.target.value)}>
          {[["", "All launches"], ["72", "Last 3 days"], ["168", "Last 7 days"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
      </div>
      <div className={`cohort-surv ${loading ? "busy" : ""}`}>
        {d && <div className="kpis small num" role="status">
          <span><b>{d.km_n.toLocaleString()}</b> launches</span><span><b>{d.km_events.toLocaleString()}</b> events</span>
          <span>{(d.km_n - d.km_events).toLocaleString()} censored</span><span>median active life <b>{hours(d.km_median_h)}</b></span></div>}
        {opt ? <EChart option={opt} height={240} merge /> : d ? <Empty title="No launches match these filters" /> : <Skeleton h={240} />}
      </div>
    </Card>
  );
}
