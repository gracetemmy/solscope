import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import EChart, { EC, axis } from "../components/EChart";
import { Empty, Segmented, Skeleton } from "../components/ui";
import { LiquiditySustainability } from "../components/Sustainability";
import { type Any, Card, DOWN, SERIES, Tag, UP, pct, pctSigned, usd, useApi, when } from "../lib";

const RANGE = [["", "All"], ["6", "6h"], ["24", "24h"], ["72", "3d"]] as const;

/** [t, v] points with a null inserted wherever the collector was not snapshotting, so the line breaks instead of bridging */
function withGaps(series: Any[]) {
  const dt = series.slice(1).map((d, i) => d.t - series[i].t).sort((a, b) => a - b);
  const med = dt.length ? dt[Math.floor(dt.length / 2)] : 0;
  const out: Any[] = [];
  series.forEach((d, i) => {
    if (i && d.t - series[i - 1].t > Math.max(2700, 4 * med)) out.push([(series[i - 1].t + 1) * 1000, null]);
    out.push([d.t * 1000, d.reserve_usd]);
  });
  return out;
}

export default function Liquidity() {
  const nav = useNavigate();
  const [within, setWithin] = useState<string>("");
  const [thr, setThr] = useState("0.5");
  const [minBase, setMinBase] = useState("1000");
  const [liqMin, setLiqMin] = useState("");
  const [pool, setPool] = useState<string>("");
  const [picked, setPicked] = useState<Any | null>(null);
  const [hl, setHl] = useState<string | null>(null);
  const q = new URLSearchParams({ threshold: thr, min_base: minBase });
  if (within) q.set("within_h", within);
  if (liqMin) q.set("liq_min", liqMin);
  const { data, error, loading } = useApi<Any>(`/api/liquidity?${q}`);
  // open on the best-observed pool (most snapshots) so the history chart has the most to show
  useEffect(() => {
    if (!pool && data?.panel_pools?.length)
      setPool([...data.panel_pools].sort((a: Any, b: Any) => b.n_obs - a.n_obs)[0].address);
  }, [data, pool]);
  const ps = useApi<Any>(pool ? `/api/liquidity/pool/${pool}${within ? `?within_h=${within}` : ""}` : null);
  useEffect(() => setPicked(null), [pool]);
  const series = (ps.data?.series ?? []) as Any[];

  const histOpt = useMemo(() => series.length > 1 && {
    tooltip: { ...EC.tooltip, trigger: "axis", formatter: (p: Any[]) => { const d = series.find((x) => x.t * 1000 === p[0].data[0]); if (!d) return "";
      return `<div style="color:#9ba6b3;font-size:11px">${d.ts.slice(0, 16)} UTC</div>Liquidity: <b>${usd(d.reserve_usd)}</b><br/>Change: <b style="color:${(d.change ?? 0) >= 0 ? UP : DOWN}">${d.change == null ? "—" : pctSigned(d.change * 100)}</b><br/>24h volume: ${usd(d.volume_h24)}<br/><span style="color:#9ba6b3">Click for details</span>`; } },
    grid: { left: 64, right: 16, top: 16, bottom: 60 },
    xAxis: { type: "time", ...axis({ splitLine: { show: false } }) },
    yAxis: { type: "value", scale: true, ...axis({ axisLabel: { ...axis().axisLabel, formatter: (v: number) => usd(v) } }) },
    dataZoom: [{ type: "inside" }, EC.slider({ bottom: 10 })],
    series: [{ type: "line", name: "Liquidity", data: withGaps(series), connectNulls: false, showSymbol: true, symbolSize: 5,
      lineStyle: { color: SERIES[0], width: 2 }, itemStyle: { color: SERIES[0] },
      areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: "rgba(31,184,137,.22)" }, { offset: 1, color: "rgba(31,184,137,0)" }] } },
      markPoint: hl ? { symbol: "pin", symbolSize: 38, itemStyle: { color: "#f0b429" }, label: { fontSize: 9, color: "#111", formatter: "drop" },
        data: series.filter((d) => d.ts.slice(0, 19) === hl.slice(0, 19)).map((d) => ({ coord: [d.t * 1000, d.reserve_usd] })) } : undefined }],
  }, [series, hl]);

  const chgOpt = useMemo(() => series.length > 1 && {
    tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" }, formatter: (p: Any[]) => `${series[p[0].dataIndex].ts.slice(0, 16)} UTC<br/><b>${pctSigned(p[0].value)}</b> vs previous snapshot` },
    grid: { left: 50, right: 16, top: 12, bottom: 28 },
    xAxis: { type: "category", data: series.map((d) => d.ts.slice(5, 16)), ...axis({ axisLabel: { ...axis().axisLabel, show: false } }) },
    yAxis: { type: "value", ...axis({ axisLabel: { ...axis().axisLabel, formatter: "{value}%" } }) },
    series: [{ type: "bar", data: series.map((d) => ({ value: d.change == null ? 0 : +(d.change * 100).toFixed(2), itemStyle: { color: (d.change ?? 0) >= 0 ? UP : DOWN } })) }],
  }, [series]);

  const scatterOpt = useMemo(() => data && {
    tooltip: { ...EC.tooltip, trigger: "item", formatter: (p: Any) => `<b>${p.data.s.symbol ?? "?"}</b> · ${p.data.s.cluster_label ?? ""}<br/>Liquidity: <b>${usd(p.data.s.x)}</b><br/>24h volume: <b>${usd(p.data.s.y)}</b><br/>Volume / liquidity: <b>${(p.data.s.y / p.data.s.x).toFixed(2)}×</b><br/><span style="color:#9ba6b3">snapshot ${p.data.s.observed_at.slice(0, 16)} · click to open</span>` },
    grid: { left: 60, right: 16, top: 16, bottom: 44 },
    xAxis: { type: "log", name: "Liquidity (USD)", nameLocation: "middle", nameGap: 26, ...axis({ axisLabel: { ...axis().axisLabel, formatter: (v: number) => usd(v) } }) },
    yAxis: { type: "log", name: "24h volume (USD)", nameLocation: "middle", nameGap: 46, ...axis({ axisLabel: { ...axis().axisLabel, formatter: (v: number) => usd(v) } }) },
    dataZoom: [{ type: "inside", xAxisIndex: 0, filterMode: "none" }, { type: "inside", yAxisIndex: 0, filterMode: "none" }],
    series: [{ type: "scatter", symbolSize: 5, cursor: "pointer", itemStyle: { color: SERIES[0], opacity: 0.55 },
      data: data.scatter.map((s: Any) => ({ value: [s.x, s.y], s })) }],
  }, [data]);

  const dexOpt = useMemo(() => data && {
    tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" }, formatter: (p: Any[]) => { const d = data.by_dex[p[0].dataIndex];
      return `<b>${d.dex_id}</b><br/>Total liquidity: <b>${usd(d.total)}</b><br/>Median: ${usd(d.median)}<br/>Launches: ${d.n.toLocaleString()}`; } },
    grid: { left: 110, right: 62, top: 6, bottom: 20 },
    xAxis: { type: "log", ...axis({ axisLabel: { show: false }, axisLine: { show: false } }) },
    yAxis: { type: "category", inverse: true, data: data.by_dex.map((d: Any) => d.dex_id), ...axis({ axisLine: { show: false } }) },
    series: [{ type: "bar", data: data.by_dex.map((d: Any) => Math.max(1, d.median)), barWidth: 12, name: "Median liquidity",
      itemStyle: { color: SERIES[2], borderRadius: [0, 4, 4, 0] }, showBackground: true, backgroundStyle: { color: "rgba(255,255,255,0.03)", borderRadius: 4 }, label: { show: true, position: "right", color: EC.text, fontSize: 10, formatter: (p: Any) => usd(data.by_dex[p.dataIndex].median) } }], // bars start at $1 (log axis); the label is the real median
  }, [data]);

  const resOpt = useMemo(() => data && {
    tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" }, formatter: (p: Any[]) => { const b = data.reserve_hist[p[0].dataIndex];
      return `${usd(10 ** b.lo)} – ${usd(10 ** b.hi)}<br/><b>${b.n.toLocaleString()}</b> launches`; } },
    grid: { left: 44, right: 10, top: 10, bottom: 28 },
    xAxis: { type: "category", data: data.reserve_hist.map((b: Any) => b.lo), ...axis({ axisLabel: { ...axis().axisLabel, interval: 0, formatter: (v: string) => (Number(v) % 2 === 0 ? usd(10 ** Number(v)) : "") } }) },
    yAxis: { type: "value", ...axis() },
    series: [{ type: "bar", data: data.reserve_hist.map((b: Any) => b.n), barCategoryGap: "8%", itemStyle: { color: SERIES[0], borderRadius: [3, 3, 0, 0] } }],
  }, [data]);

  const conOpt = useMemo(() => data?.lorenz?.length && {
    tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" }, formatter: (p: Any[]) => { const d = data.lorenz[p[0].dataIndex];
      return `Top <b>${pct(d.top_share, 1)}</b> of launches (${d.n.toLocaleString()})<br/>hold <b>${pct(d.liquidity_share, 1)}</b> of all liquidity`; } },
    grid: { left: 50, right: 16, top: 10, bottom: 28 },
    xAxis: { type: "category", data: data.lorenz.map((d: Any) => `Top ${pct(d.top_share, d.top_share < 0.01 ? 1 : 0)}`), ...axis() },
    yAxis: { type: "value", max: 100, ...axis({ axisLabel: { ...axis().axisLabel, formatter: "{value}%" } }) },
    series: [{ type: "bar", data: data.lorenz.map((d: Any) => +(d.liquidity_share * 100).toFixed(2)), itemStyle: { color: SERIES[3], borderRadius: [3, 3, 0, 0] },
      barMaxWidth: 36, emphasis: { label: { show: true, position: "top", color: EC.ink, fontSize: 11, formatter: "{c}%" } } }],
  }, [data]);

  const chOpt = useMemo(() => data?.change_hist?.length && {
    tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" } },
    grid: { left: 44, right: 10, top: 10, bottom: 40 },
    xAxis: { type: "category", data: data.change_hist.map((b: Any) => `${b.lo * 100 >= 0 ? "+" : ""}${Math.round(b.lo * 100)}%${b.hi == null ? "+" : ""}`), ...axis({ axisLabel: { ...axis().axisLabel, rotate: 35 } }) },
    yAxis: { type: "value", ...axis() },
    series: [{ type: "bar", name: "Snapshot pairs", data: data.change_hist.map((b: Any) => ({ value: b.n, itemStyle: { color: b.lo < -0.02 ? DOWN : b.lo >= 0.02 ? UP : "#4a5360", borderRadius: [3, 3, 0, 0] } })) }],
  }, [data]);

  const pp = data?.panel_pools ?? [];
  return (
    <div>
      <div className="page-head"><div className="eyebrow">Research · Liquidity analytics</div>
        <h1>Liquidity analytics</h1>
        <p>Liquidity history exists only where SOLSCOPE observed it: pools in the live panel, snapshotted on a fixed schedule. CoinGecko does not
          publish historical liquidity. Cross-sectional charts use each launch's latest stored CoinGecko snapshot.</p>
      </div>
      <div className="filterbar">
        <label><span>Time range</span><Segmented size="sm" value={within as "" | "6" | "24" | "72"} onChange={setWithin} options={RANGE.map(([v, l]) => ({ value: v, label: l }))} /></label>
        <label><span>Pool</span><select value={pool} onChange={(e) => setPool(e.target.value)} style={{ maxWidth: 280 }}>
          {pp.map((x: Any) => <option key={x.address} value={x.address}>{x.name} · {x.n_obs} snapshots</option>)}</select></label>
        <label><span>Deterioration threshold</span><select value={thr} onChange={(e) => setThr(e.target.value)}>
          {[["0.25", "≥ 25% drop"], ["0.5", "≥ 50% drop"], ["0.75", "≥ 75% drop"], ["0.9", "≥ 90% drop"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label><span>Min liquidity before drop</span><select value={minBase} onChange={(e) => setMinBase(e.target.value)}>
          {[["100", "$100"], ["1000", "$1K"], ["10000", "$10K"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label><span>Cross-section min liquidity</span><select value={liqMin} onChange={(e) => setLiqMin(e.target.value)}>
          {[["", "Any"], ["1000", "≥ $1K"], ["10000", "≥ $10K"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
      </div>
      {error && <Empty title="Could not load liquidity data">{error}</Empty>}

      <div className="grid ov-grid">
        <Card title={<>Historical liquidity <Tag k="obs" /></>} sub={ps.data ? <>{ps.data.name} · <Link to={`/token/${ps.data.address}`}>open token →</Link> · click a point for its data</> : "Select a live-panel pool"}>
          {ps.loading && !ps.data ? <Skeleton h={300} /> : histOpt ? <EChart option={histOpt} height={300} onClick={(p) => { const d = series.find((x) => x.t * 1000 === p.data?.[0]); if (d) setPicked(d); }} />
            : <Empty title="Not enough snapshots in this range" />}
          {chgOpt && <><div className="small muted" style={{ marginTop: 6 }}>Change between consecutive snapshots</div><EChart option={chgOpt} height={130} onClick={(p) => { const d = series.find((x) => x.t * 1000 === p.data?.[0]); if (d) setPicked(d); }} /></>}
        </Card>
        <div className="grid" style={{ alignContent: "start" }}>
          <Card title="Selected observation">
            {!picked ? <div className="muted small">Click a point on the liquidity chart to see the underlying snapshot.</div> : (
              <div className="kv">
                <div>Timestamp</div><div className="num">{picked.ts.slice(0, 19)} UTC</div>
                <div>Liquidity</div><div className="num">{usd(picked.reserve_usd, 2)}</div>
                <div>vs previous</div><div className="num" style={{ color: (picked.change ?? 0) >= 0 ? UP : DOWN }}>{picked.change == null ? "—" : pctSigned(picked.change * 100)}</div>
                <div>Price</div><div className="num">{picked.price == null ? "—" : `$${Number(picked.price).toPrecision(4)}`}</div>
                <div>1h volume</div><div className="num">{usd(picked.volume_h1)}</div>
                <div>24h volume</div><div className="num">{usd(picked.volume_h24)}</div>
                <div>1h buys / sells</div><div className="num">{picked.buys_h1 ?? "—"} / {picked.sells_h1 ?? "—"}</div>
                <div>Source</div><div>CoinGecko pools snapshot <Tag k="obs" /></div>
              </div>)}
          </Card>
          <Card title={<>Liquidity deterioration events <Tag k="derived" /></>} sub={`Drops of ${pct(Number(thr))} or more between consecutive snapshots, from at least ${usd(Number(minBase))}. Click to locate on the chart.`}>
            {!data ? <Skeleton h={200} /> : !data.events.length ? <Empty title="No events at this threshold" /> : (
              <div className="table-wrap" style={{ maxHeight: 300 }}><table><thead><tr><th>Pool, time (UTC)</th><th className="r">Before → after</th></tr></thead>
                <tbody>{data.events.map((e: Any, i: number) => (
                  <tr key={i} className={`clickable ${hl === e.ts && pool === e.pool_address ? "sel" : ""}`} onClick={() => { setPool(e.pool_address); setHl(e.ts); }}>
                    <td className="small">{e.name}<div className="num muted">{e.ts.slice(5, 16)}</div></td>
                    <td className="r num small">{usd(e.before_usd)} → {usd(e.after_usd)}<div style={{ color: DOWN }}>{pctSigned(e.change * 100, 0)}</div></td></tr>))}</tbody></table></div>)}
            <div className="note">When a bonding-curve pool graduates, its liquidity moves to a new pool. That is a migration, not a withdrawal, so it is not listed{data?.graduations_excluded ? ` (${data.graduations_excluded} left out at this threshold)` : ""}.</div>
          </Card>
        </div>
      </div>

      <LiquiditySustainability />

      <div className={`grid g2 section ${loading ? "busy" : ""}`}>
        <Card title={<>Liquidity vs 24h volume <Tag k="cg">CoinGecko snapshot</Tag></>} sub={`${data?.scatter.length.toLocaleString() ?? "…"} launches, log-log. Scroll to zoom, click a dot to open the token.`}>
          {scatterOpt ? <EChart option={scatterOpt} height={320} onClick={(p) => p.data?.s?.token_address && nav(`/token/${p.data.s.token_address}?tab=liquidity`)} /> : <Skeleton h={320} />}
        </Card>
        <Card title={<>Distribution of snapshot-to-snapshot changes <Tag k="derived" /></>} sub="All consecutive snapshot pairs for live-panel pools in the selected range.">
          {chOpt ? <EChart option={chOpt} height={320} /> : <Empty title="No snapshot pairs in this range" />}
        </Card>
      </div>
      <div className="grid g3 section">
        <Card title={<>Liquidity concentration <Tag k="derived" /></>} sub="Share of all launches' liquidity held by the largest pools.">
          {conOpt ? <EChart option={conOpt} height={240} /> : <Skeleton h={240} />}
        </Card>
        <Card title={<>Liquidity per launch <Tag k="cg">CoinGecko snapshot</Tag></>} sub={`${data?.n_snapshot.toLocaleString() ?? "…"} launches, log-scale bins.`}>
          {resOpt ? <EChart option={resOpt} height={240} /> : <Skeleton h={240} />}
        </Card>
        <Card title="Median liquidity by DEX" sub="Latest snapshot; hover for totals and counts.">
          {dexOpt ? <EChart option={dexOpt} height={240} /> : <Skeleton h={240} />}
        </Card>
      </div>
      <div className="note">{data?.note} Live panel: {pp.length} pools with ≥ 3 snapshots; latest {when(pp[0]?.last_at)}.</div>
    </div>
  );
}
