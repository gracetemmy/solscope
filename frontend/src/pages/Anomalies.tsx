import { useMemo } from "react";
import { Link, useSearchParams } from "react-router-dom";
import EChart, { EC, axis } from "../components/EChart";
import PriceChart from "../components/PriceChart";
import { Avatar, Drawer, Empty, Pager, Skeleton, SortTh } from "../components/ui";
import { type Any, Card, FEATURE_NAMES, SERIES, Tag, num, price, usd, useApi, when } from "../lib";

const TYPES = ["Volume spike", "Price collapse", "Unusual early profile", "Liquidity drop"];
const SEV = ["high", "medium", "low"];
const NONE: number[] = [];
const NO_CANDLES: never[] = [];
const SEV_ICON: Record<string, string> = { high: "▲", medium: "!", low: "•" };

function fmtVal(a: Any, v: number | null) {
  if (v == null) return "—";
  if (a.metric?.includes("price")) return price(v);
  if (a.method?.startsWith("isolation")) return num(v, 3);
  return usd(v);
}
function deviation(a: Any) {
  if (a.deviation == null) return "—";
  if (a.method.startsWith("isolation")) return `score ${num(a.deviation, 2)}`;
  if (a.method.startsWith("rolling")) return `${num(a.deviation, 1)}× baseline`;
  return `${a.deviation >= 0 ? "+" : ""}${(a.deviation * 100).toFixed(1)}%`;
}

function Investigation({ id }: { id: number }) {
  const { data, error } = useApi<Any>(`/api/anomaly-centre/${id}`);
  if (error) return <Empty title="Could not load this anomaly">{error}</Empty>;
  if (!data) return <Skeleton h={400} />;
  const a = data.anomaly;
  const t = Math.floor(Date.parse(a.observation_ts.endsWith("Z") ? a.observation_ts : a.observation_ts + "Z") / 1000);
  const isLiq = a.metric === "reserve_usd";
  const flagged = (isLiq ? data.liquidity : data.series).find((c: Any) => c.t === t) ? [t] : NONE;
  const metric = a.metric === "volume_15m_usd" ? "volume" : "price";
  return (
    <div>
      <div className="tok" style={{ marginBottom: 10 }}><Avatar src={a.image_url} label={a.symbol} size={32} />
        <div><b style={{ fontSize: 16 }}>{a.name}</b><div className="mono muted small">{a.token_address}</div></div></div>
      <div className="kv">
        <div>Type</div><div>{a.type}</div>
        <div>Severity</div><div><span className={`sev ${a.severity}`}>{SEV_ICON[a.severity]} {a.severity}</span></div>
        <div>Observation time</div><div className="num">{when(a.observation_ts)}</div>
        <div>Detected</div><div className="num">{when(a.detected_at)}</div>
        <div>Metric</div><div className="mono">{a.metric}</div>
        <div>Expected baseline</div><div className="num">{fmtVal(a, a.baseline_value)}</div>
        <div>Observed value</div><div className="num">{fmtVal(a, a.observed_value)}</div>
        <div>Deviation</div><div className="num">{deviation(a)}</div>
        <div>Detection method</div><div className="mono">{a.method}</div>
      </div>
      <div className="callout info" style={{ marginTop: 12 }}><b>Why it was flagged.</b> {a.reason}</div>
      {a.details?.top_features && (
        <table style={{ marginBottom: 10 }}><thead><tr><th>Feature</th><th className="r">Deviation (SD)</th><th>Direction</th></tr></thead>
          <tbody>{a.details.top_features.map((f: Any) => <tr key={f.feature}><td>{FEATURE_NAMES[f.feature] ?? f.feature}</td><td className="r num">{f.z}</td><td>{f.direction}</td></tr>)}</tbody></table>)}
      <div className="small muted" style={{ margin: "10px 0 6px" }}>Metric history around the observation ({isLiq ? `${data.liquidity.length} snapshots` : `${data.resolution_min}-min candles`}). {data.metric_note}</div>
      {isLiq ? (data.liquidity.length > 1 ? <PriceChart candles={NO_CANDLES} liquidity={data.liquidity} metric="liquidity" kind="line" height={280} resolutionMin={15} markers={flagged} />
        : <Empty title="Only one snapshot of this pool is stored" />)
        : data.series.length ? <PriceChart candles={data.series} metric={metric} kind={metric === "price" ? "candle" : "line"} height={280}
                                        resolutionMin={data.resolution_min} markers={flagged} />
        : <Empty title="No stored candles around this observation" />}
      <div className="note">An anomaly is a statistically unusual observation. It is not evidence of fraud or manipulation.</div>
      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <Link className="chip" to={`/token/${a.token_address}?tab=behaviour`}>Open token profile →</Link>
        <a className="chip" href={`https://solscan.io/account/${a.pool_address}`} target="_blank" rel="noreferrer">Pool on Solscan ↗</a>
      </div>
    </div>
  );
}

export default function Anomalies() {
  const [params, setParams] = useSearchParams();
  const get = (k: string, d = "") => params.get(k) ?? d;
  const set = (patch: Record<string, string | null>) => {
    const n = new URLSearchParams(params);
    Object.entries(patch).forEach(([k, v]) => (v ? n.set(k, v) : n.delete(k)));
    if (!("page" in patch) && !("id" in patch)) n.delete("page");
    setParams(n, { replace: true });
  };
  const toggle = (k: string, v: string) => {
    const cur = get(k) ? get(k).split("|") : [];
    set({ [k]: (cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v]).join("|") || null });
  };
  const sort = get("sort", "observation_ts"), desc = get("desc", "true") === "true";
  const page = Number(get("page", "1")), size = Number(get("size", "25"));
  const q = new URLSearchParams({ sort, desc: String(desc), page: String(page), size: String(size) });
  ["type", "severity", "date_from", "date_to", "search"].forEach((k) => get(k) && q.set(k, get(k)));
  const { data, error, loading } = useApi<Any>(`/api/anomaly-centre?${q}`);
  const th = { sort, desc, onSort: (k: string, d: boolean) => set({ sort: k, desc: String(d) }) };
  const id = get("id");

  const timeline = useMemo(() => {
    if (!data?.by_day?.length) return null;
    const days = [...new Set(data.by_day.map((d: Any) => d.day))].sort() as string[];
    const types = [...new Set(data.by_day.map((d: Any) => d.type))] as string[];
    return {
      tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" } },
      legend: { top: 0, textStyle: { color: EC.text, fontSize: 11 }, icon: "roundRect", itemWidth: 10, itemHeight: 10 },
      grid: { left: 40, right: 10, top: 30, bottom: 26 },
      xAxis: { type: "category", data: days, ...axis({ axisLabel: { ...axis().axisLabel, formatter: (v: string) => v.slice(5) } }) },
      yAxis: { type: "value", ...axis() },
      series: types.map((tp) => ({ name: tp, type: "bar", stack: "a", cursor: "pointer", itemStyle: { color: SERIES[TYPES.indexOf(tp) % SERIES.length] },
        data: days.map((d) => data.by_day.find((x: Any) => x.day === d && x.type === tp)?.n ?? 0) })),
    };
  }, [data]);

  return (
    <div>
      <div className="page-head"><div className="eyebrow">Research · Unusual activity</div>
        <h1>Anomaly centre</h1>
        <p>Statistically unusual observations from rule-based detectors on 15-minute candles and from an Isolation Forest on first-6h behaviour.
          Click any record to investigate it. An anomaly describes data; it is never presented as fraud or manipulation.</p>
      </div>

      <div className="grid g2">
        <Card title="Detections per day" sub="Click a day to filter the table to it. Click legend items to show or hide types.">
          {timeline ? <EChart option={timeline} height={200} onClick={(p) => set({ date_from: p.name, date_to: p.name })} /> : <Skeleton h={200} />}
        </Card>
        <Card title="Severity rules" sub="Severity is rule-based and documented, not a judgement about intent.">
          {data && <table><tbody>{Object.entries(data.severity_rules).map(([k, v]) => <tr key={k}><td className="small"><b>{k}</b></td><td className="small muted">{v as string}</td></tr>)}</tbody></table>}
        </Card>
      </div>

      <Card className="section">
        <div className="filters">
          <form className="fsearch" onSubmit={(e) => { e.preventDefault(); set({ search: (new FormData(e.currentTarget).get("q") as string) || null }); }}>
            <input name="q" defaultValue={get("search")} placeholder="Token name, symbol or mint" aria-label="Search anomalies" /><button>Search</button></form>
          <div className="chipset">{TYPES.map((tp) => <button key={tp} className={`chip ${get("type").split("|").includes(tp) ? "on" : ""}`} onClick={() => toggle("type", tp)}>
            {tp} <span className="muted">{data?.counts.type[tp] ?? 0}</span></button>)}</div>
          <div className="chipset">{SEV.map((s) => <button key={s} className={`chip ${get("severity").split("|").includes(s) ? "on" : ""}`} onClick={() => toggle("severity", s)}>
            <span className={`sev ${s}`}>{SEV_ICON[s]}</span> {s} <span className="muted">{data?.counts.severity[s] ?? 0}</span></button>)}</div>
          <label className="small muted">From <input type="date" value={get("date_from")} onChange={(e) => set({ date_from: e.target.value || null })} /></label>
          <label className="small muted">To <input type="date" value={get("date_to")} onChange={(e) => set({ date_to: e.target.value || null })} /></label>
          {["type", "severity", "date_from", "date_to", "search"].some((k) => get(k)) && <button className="ghost" onClick={() => setParams(new URLSearchParams(), { replace: true })}>Clear filters</button>}
        </div>
        {error ? <Empty title="Could not load anomalies">{error}</Empty> : !data ? <Skeleton h={400} /> : !data.rows.length ? <Empty title="No anomalies match these filters" /> : (<>
          <div className={`table-wrap ${loading ? "busy" : ""}`}><table>
            <thead><tr><th>Token</th><SortTh k="type" label="Type" {...th} /><SortTh k="observation_ts" label="Detected at (obs. time)" {...th} />
              <th className="r">Observed</th><th className="r">Expected baseline</th><SortTh k="deviation" label="Deviation" right {...th} />
              <th>Method</th><SortTh k="severity" label="Severity" {...th} /></tr></thead>
            <tbody>{data.rows.map((a: Any) => (
              <tr key={a.id} className={`clickable ${String(a.id) === id ? "sel" : ""}`} onClick={() => set({ id: String(a.id) })}>
                <td><div className="tok"><Avatar src={a.image_url} label={a.symbol} size={20} /><div><b>{a.symbol ?? a.name}</b><div className="muted small">{a.name}</div></div></div></td>
                <td className="small">{a.type}</td><td className="num small">{when(a.observation_ts)}</td>
                <td className="r num">{fmtVal(a, a.observed_value)}</td><td className="r num">{fmtVal(a, a.baseline_value)}</td>
                <td className="r num">{deviation(a)}</td><td className="mono small">{a.method}</td>
                <td><span className={`sev ${a.severity}`}>{SEV_ICON[a.severity]} {a.severity}</span></td></tr>))}</tbody></table></div>
          <Pager page={page} size={size} total={data.total} onPage={(p) => set({ page: String(p) })} onSize={(s) => set({ size: String(s), page: null })} />
        </>)}
        <div className="note"><Tag k="derived" /> Detection ran on stored CoinGecko OHLCV during the last analysis run; liquidity drops are re-checked each time the public site is refreshed.</div>
      </Card>

      <Sensitivity />

      <Drawer open={!!id} onClose={() => set({ id: null })} title="Anomaly investigation" width={620}>
        {id && <Investigation id={Number(id)} />}
      </Drawer>
    </div>
  );
}

/** How event counts move with each rule's threshold, plus the false-positive review (scripts/anomaly_sensitivity.py). */
function Sensitivity() {
  const { data: d, error } = useApi<Any>("/api/anomalies/sensitivity");
  if (error) return <div className="section"><Empty title="Threshold review not available">{error}</Empty></div>;
  if (!d) return <div className="section"><Skeleton h={220} /></div>;
  const rv = d.review ?? {};
  const name: Record<string, string> = { rolling_mean_x10: "Volume spike", candle_drop_50pct: "Price collapse" };
  return (
    <div className="grid g2 wide section sensitivity">
      <Card title={<>Threshold sensitivity <Tag k="derived" /></>} sub={`Events flagged in the analysed cohort (${d.cohort_launches.toLocaleString()} launches) as each threshold changes. Shipped setting highlighted.`}>
        <div className="grid g2">
          <div className="table-wrap"><table><thead><tr><th>Volume spike</th><th className="r">≥ $500</th><th className="r">≥ $1K</th><th className="r">≥ $5K</th></tr></thead>
            <tbody>{[5, 10, 20].map((m) => (<tr key={m}><td className="num">{m}× trailing 6h</td>{[500, 1000, 5000].map((f) => {
              const c = d.rule_sensitivity.volume_spike.find((x: Any) => x.multiple === m && x.floor_usd === f);
              return <td key={f} className={`r num ${c?.shipped ? "shipped" : ""}`}>{c?.events ?? "—"}</td>; })}</tr>))}</tbody></table></div>
          <div className="table-wrap"><table><thead><tr><th>Price fall</th><th className="r">≥ $100</th><th className="r">≥ $500</th><th className="r">≥ $2K</th></tr></thead>
            <tbody>{[0.3, 0.5, 0.7].map((f) => (<tr key={f}><td className="num">≥ {f * 100}% in one candle</td>{[100, 500, 2000].map((v) => {
              const c = d.rule_sensitivity.price_drop.find((x: Any) => x.drop === f && x.min_volume_usd === v);
              return <td key={v} className={`r num ${c?.shipped ? "shipped" : ""}`}>{c?.events ?? "—"}</td>; })}</tr>))}</tbody></table></div>
        </div>
        <div className="note">Isolation forest: {d.isolation_forest.contamination.map((c: Any) => `${c.contamination * 100}% → ${c.flagged} flagged (${c.overlap_with_shipped} shared with the shipped 2%)`).join(" · ")}.
          Across 5 other random seeds, {num(d.isolation_forest.seed_stability_overlap * 100, 0)}% of the shipped flags recur.</div>
      </Card>
      <Card title={<>False-positive review <Tag k="derived" /></>} sub="A fixed random sample of stored events, recomputed from the raw candles and checked for known artefacts.">
        <div className="table-wrap"><table><thead><tr><th>Rule</th><th className="r">Sampled</th><th className="r">Reproduced</th><th className="r">Artefacts</th><th className="r">False-positive rate</th></tr></thead>
          <tbody>{Object.entries(rv).map(([k, r]: [string, Any]) => (
            <tr key={k}><td>{name[k] ?? k}</td><td className="r num">{r.reviewed} of {r.of}</td><td className="r num">{r.reproduced}</td>
              <td className="r num">{r.artefacts}</td><td className="r num">{num(r.false_positive_rate * 100, 0)}%</td></tr>))}</tbody></table></div>
        <div className="note" style={{ whiteSpace: "pre-line" }}>{d.review_criteria}</div>
        <div className="muted small num">Review generated {when(d.generated_at)}.</div>
      </Card>
    </div>
  );
}
