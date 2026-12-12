import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import EChart, { EC, axis } from "../components/EChart";
import { KMChart } from "../charts";
import { Avatar, Empty, Skeleton, Tabs } from "../components/ui";
import { Radar, wrapAxis } from "./TokenProfile";
import TokenPicker from "../components/TokenPicker";
import { type Any, Card, FEATURE_NAMES, SERIES, Tag, hours, num, pct, usd, useApi, type TokenRef } from "../lib";

export default function Fingerprints() {
  const nav = useNavigate();
  const proj = useApi<Any>("/api/projection");
  const fpr = useApi<Any>("/api/fingerprints");
  const sv = useApi<Any>("/api/survival");
  const [sel, setSel] = useState<number>(0);
  const [hidden, setHidden] = useState<Record<string, boolean>>({});
  const [find, setFind] = useState("");
  const [picked, setPicked] = useState<TokenRef[]>([]);
  const cd = useApi<Any>(`/api/clusters/${sel}`);
  const radarAll = useApi<Any>("/api/radar");

  const labels: Record<number, string> = proj.data?.clusters ?? {};
  const ids = Object.keys(labels).map(Number).sort();
  const order = useMemo(() => ids.map((i) => labels[i]), [proj.data]); // eslint-disable-line react-hooks/exhaustive-deps -- same colour per group in every chart
  const matches = useMemo(() => {
    const q = find.trim().toLowerCase();
    if (!q || !proj.data) return [];
    return proj.data.points.filter((p: Any) => (p.symbol ?? "").toLowerCase() === q || (p.token_address ?? "").toLowerCase() === q
      || (q.length >= 3 && (p.symbol ?? "").toLowerCase().startsWith(q))).slice(0, 25);
  }, [find, proj.data]);

  const option = useMemo(() => {
    if (!proj.data) return null;
    const ev = proj.data.explained_variance;
    const series: Any[] = ids.map((c) => ({
      name: labels[c], type: "scatter", symbolSize: 6, large: false, cursor: "pointer",
      itemStyle: { color: SERIES[c], opacity: 0.75, borderColor: "#161b22", borderWidth: 0.5 },
      emphasis: { focus: "series", itemStyle: { opacity: 1, borderColor: "#fff", borderWidth: 1.5 }, scale: 2 },
      data: proj.data.points.filter((p: Any) => p.c === c).map((p: Any) => ({ value: [p.x, p.y], p })),
    }));
    series.push({ name: "Isolation Forest outlier", type: "scatter", symbol: "diamond", symbolSize: 9,
      itemStyle: { color: "transparent", borderColor: "#f0b429", borderWidth: 1.5 },
      data: proj.data.points.filter((p: Any) => p.iso).map((p: Any) => ({ value: [p.x, p.y], p })) });
    if (matches.length) series.push({ name: "Search match", type: "scatter", symbolSize: 16, z: 10,
      itemStyle: { color: "rgba(255,255,255,0.1)", borderColor: "#fff", borderWidth: 2 },
      label: { show: true, formatter: (x: Any) => x.data.p.symbol ?? "", position: "right", color: "#fff", fontSize: 11 },
      data: matches.map((p: Any) => ({ value: [p.x, p.y], p })) });
    return {
      tooltip: { ...EC.tooltip, trigger: "item", formatter: (x: Any) => { const p = x.data.p;
        return `<b>${p.symbol ?? "?"}</b> <span style="color:#9ba6b3">${(p.token_address ?? "").slice(0, 6)}…</span><br/>${p.cluster_label ?? ""}` +
          `<br/>First-6h volume: <b>${usd(p.early_volume_usd)}</b><br/>Active life: <b>${hours(p.duration_hours)}</b><br/>Liquidity (snapshot): <b>${usd(p.reserve_usd)}</b>` +
          `${p.iso ? "<br/><span style='color:#f0b429'>◆ Isolation Forest outlier</span>" : ""}<br/><span style="color:#9ba6b3">Click to open the profile</span>`; } },
      legend: { type: "scroll", top: 0, right: 90, left: 0, textStyle: { color: EC.text, fontSize: 11 }, selected: hidden ? Object.fromEntries(Object.entries(hidden).map(([k, v]) => [k, !v])) : {},
        itemWidth: 10, itemHeight: 10 },
      grid: { left: 50, right: 20, top: 44, bottom: 44 },
      xAxis: { type: "value", name: `PC1 (${(ev[0] * 100).toFixed(0)}% of variance)`, nameLocation: "middle", nameGap: 26, scale: true, ...axis() },
      yAxis: { type: "value", name: `PC2 (${(ev[1] * 100).toFixed(0)}%)`, nameLocation: "middle", nameGap: 34, scale: true, ...axis() },
      dataZoom: [{ type: "inside", xAxisIndex: 0, filterMode: "none" }, { type: "inside", yAxisIndex: 0, filterMode: "none" }],
      toolbox: { right: 0, top: 0, iconStyle: { borderColor: EC.text }, feature: { restore: { title: "Reset zoom" }, dataZoom: { title: { zoom: "Box zoom", back: "Undo zoom" } } } },
      series,
    };
  }, [proj.data, matches, hidden]); // eslint-disable-line react-hooks/exhaustive-deps

  const clusterRadar = useMemo(() => {
    const d = radarAll.data;
    if (!d) return null;
    return {
      tooltip: { ...EC.tooltip, trigger: "item" },
      legend: { bottom: 0, textStyle: { color: EC.text, fontSize: 11 }, icon: "roundRect", itemWidth: 12, itemHeight: 4 },
      radar: { indicator: d.axes.map((a: Any) => ({ name: a.label, max: 100 })), radius: "62%", center: ["50%", "46%"],
        axisName: { color: EC.text, fontSize: 11, formatter: wrapAxis }, splitLine: { lineStyle: { color: EC.grid } }, splitArea: { show: false }, axisLine: { lineStyle: { color: EC.grid } } },
      series: [{ type: "radar", data: ids.filter((c) => d.cluster_median[labels[c]]).map((c) => ({ name: labels[c],
        value: d.axes.map((a: Any) => d.cluster_median[labels[c]][a.key]), lineStyle: { color: SERIES[c], width: 2 }, itemStyle: { color: SERIES[c] },
        areaStyle: { color: SERIES[c], opacity: 0.06 } })) }],
    };
  }, [radarAll.data, labels]); // eslint-disable-line react-hooks/exhaustive-deps

  const f = fpr.data;
  const mapH = window.innerWidth > 1100 ? 960 : 460; // fills the card beside the cluster panel
  const km = f?.evaluation.filter((e: Any) => e.method === "kmeans") ?? [];
  const hd = f?.evaluation.find((e: Any) => e.method === "hdbscan");
  const c = cd.data;

  return (
    <div>
      <div className="page-head"><div className="eyebrow">Research · Behaviour clustering</div>
        <h1>Behavioural intelligence</h1>
        <p>Each launch's first 6 hours is summarised by 9 features and grouped with K-Means. The map below is the actual PCA projection
          the pipeline produced: every dot is a real launch. Launches without meaningful early trading ({f?.inactive_segment.size.toLocaleString() ?? "…"}) are a separate segment and are not plotted.</p>
      </div>

      <div className="grid ov-grid">
        <Card title={<>Behaviour cluster map <Tag k="model">PCA of first-6h features</Tag></>}
              sub="Scroll to zoom, drag to pan, click legend items to hide groups, click a dot to open the token."
              right={<div className="fsearch" style={{ width: 280 }}><input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Highlight symbol or mint" aria-label="Highlight a token" /></div>}>
          {!option ? <Skeleton h={mapH} /> : <EChart option={option} height={mapH}
            onClick={(x) => x.data?.p?.token_address && nav(`/token/${x.data.p.token_address}?tab=behaviour`)}
            events={{ legendselectchanged: (e: Any) => setHidden(Object.fromEntries(Object.entries(e.selected).map(([k, v]) => [k, !v]))) }} />}
          {find && <div className="note">{matches.length ? `${matches.length} match${matches.length > 1 ? "es" : ""} highlighted.` : "No plotted launch matches. Only launches with ≥ $100 first-6h volume are on the map."}</div>}
        </Card>
        <Card title="Explore a cluster" sub="Statistics are computed from the launches in the group; nothing is estimated.">
          <Tabs value={String(sel)} onChange={(v) => setSel(Number(v))} tabs={ids.map((i) => ({ value: String(i), label: <span><i className="dot" style={{ background: SERIES[i] }} />{labels[i]}</span> }))} />
          {!c ? <Skeleton h={380} /> : (<>
            <div className="mini-stats">
              <div><span>Launches</span><b>{c.size.toLocaleString()}</b></div>
              <div><span>Median liquidity</span><b>{usd(c.stats.median_liquidity)}</b></div>
              <div><span>75th-percentile liquidity</span><b>{usd(c.stats.p75_liquidity)}</b></div>
              <div><span>Median first-6h volume</span><b>{usd(c.stats.median_early_volume)}</b></div>
              <div><span>Median volatility</span><b>{num(c.stats.median_volatility, 3)}</b></div>
              <div><span>Median drawdown</span><b>{pct(c.stats.median_drawdown)}</b></div>
              <div><span>Stopped trading</span><b>{pct(c.stats.stopped_share)}</b></div>
              <div><span>Median active life</span><b>{hours(c.stats.median_active_hours)}</b></div>
              <div><span>Graduated</span><b>{pct(c.stats.graduated_share, 1)}</b></div>
            </div>
            <div className="small muted" style={{ margin: "12px 0 6px" }}>Characteristics: centroid, in SD from the typical launch</div>
            {Object.entries(c.centroid_z as Record<string, number>).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1])).slice(0, 6).map(([k, z]) => (
              <div key={k} className="zbar"><span className="small">{FEATURE_NAMES[k] ?? k}</span>
                <div className="zbar-track"><div className="zbar-mid" /><div className="zbar-fill" style={{ [z >= 0 ? "left" : "right"]: "50%", width: `${Math.min(50, Math.abs(z) * 20)}%`, background: z >= 0 ? SERIES[0] : SERIES[1] }} /></div>
                <span className="num small r">{z > 0 ? "+" : ""}{z.toFixed(2)}</span></div>))}
            <div className="small muted" style={{ margin: "12px 0 6px" }}>Representative launches (closest to the cluster centre)</div>
            {c.representatives.map((r: Any) => (
              <Link key={r.token_address} to={`/token/${r.token_address}`} className="rep"><Avatar src={r.image_url} label={r.symbol} size={18} />
                <b>{r.symbol}</b><span className="muted small">vol {usd(r.early_volume_usd)} · life {hours(r.duration_hours)}</span></Link>))}
            <Link className="small" to={`/explorer?cluster=${encodeURIComponent(c.label)}`}>All {c.size.toLocaleString()} launches in this group →</Link>
          </>)}
        </Card>
      </div>

      <div className="grid g2 section" style={{ alignItems: "start" }}>
        <Card title={<>Behaviour fingerprint radar: compare tokens <Tag k="derived" /></>} sub="Pick up to 4 launches. Values are percentile ranks within active historical launches.">
          <TokenPicker value={picked} onChange={setPicked} max={4} />
          {picked.length ? <Radar ids={picked.map((p) => p.address)} showCluster={picked.length === 1} />
            : <Empty title="Pick tokens to compare">Search by symbol or paste a mint. Tokens must have ≥ $100 first-6h volume.</Empty>}
        </Card>
        <Card title={<>Cluster profiles <Tag k="derived" /></>} sub="Median percentile of each group on each axis.">
          {clusterRadar ? <EChart option={clusterRadar} height={360} /> : <Skeleton h={360} />}
          <div className="note">{radarAll.data?.method}</div>
        </Card>
      </div>

      <div className="grid g2 wide section" style={{ alignItems: "start" }}>
        <Card title={<>Activity after 6h, by group <Tag k="derived" /></>} sub="Landmark analysis: only launches still trading at 6h enter, so groups are compared fairly. Groups are defined from the first 6h; outcomes are observed afterwards.">
          {sv.data ? <KMChart km={{ ...sv.data.by_cluster, landmark: true }} order={order} maxH={72} showCI={false} /> : <Skeleton h={280} />}
        </Card>
        <Card title="How many groups? Model selection" sub="k chosen by highest silhouette among stable solutions (bootstrap ARI ≥ 0.8, smallest group ≥ 3%). HDBSCAN shown for comparison.">
          {f && <div className="table-wrap"><table><thead><tr><th>Method</th><th className="r">k</th><th className="r">Silhouette ↑</th><th className="r">Davies–Bouldin ↓</th><th className="r">Stability (ARI)</th><th className="r">Smallest</th></tr></thead>
            <tbody>{km.map((e: Any) => (
              <tr key={e.k} className={e.k === f.selected_k ? "sel" : ""}><td>K-Means{e.k === f.selected_k ? " ✓ selected" : ""}</td><td className="r num">{e.k}</td>
                <td className="r num">{num(e.silhouette, 3)}</td><td className="r num">{num(e.davies_bouldin, 3)}</td><td className="r num">{num(e.stability_ari, 2)}</td>
                <td className="r num">{pct(e.smallest_cluster_share, 1)}</td></tr>))}
              {hd && <tr><td>HDBSCAN</td><td className="r num">{hd.k}</td><td className="r num">{num(hd.silhouette, 3)}</td><td className="r num">{num(hd.davies_bouldin, 3)}</td>
                <td className="r muted" colSpan={2}>{pct(hd.noise_share)} labelled noise</td></tr>}</tbody></table></div>}
          <div className="note">Moderate silhouette values mean early behaviour forms a continuum with denser regions, not sharply separated types.</div>
        </Card>
      </div>
    </div>
  );
}
