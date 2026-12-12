import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { motion } from "framer-motion";
import EChart, { EC, axis, fade, reducedMotion } from "../components/EChart";
import { AnimatedNumber, Avatar, Change, Drawer, Empty, Reveal, Segmented, Skeleton, Sparkline, Tabs } from "../components/ui";
import { type Any, Card, SERIES, Tag, age, apiFresh, hours, num, pct, price, usd, useApi, usePoll, useWatchlist, when } from "../lib";

const PERIODS = [["", "All launches"], ["24", "Last 24h"], ["72", "Last 3 days"], ["168", "Last 7 days"]];
const LIQ = [["", "Any"], ["100", "≥ $100"], ["1000", "≥ $1K"], ["10000", "≥ $10K"], ["100000", "≥ $100K"]];
const VOL = [["", "Any"], ["100", "≥ $100"], ["1000", "≥ $1K"], ["10000", "≥ $10K"]];

type Unit = "count" | "usd" | "share";
const fmtUnit = (u: Unit, v: number | null | undefined) =>
  v === null || v === undefined ? "—" : u === "usd" ? usd(v, 0) : u === "share" ? pct(v, 1) : num(v, 0);
const fmtInt = (v: number) => Math.round(v).toLocaleString();
const fmtUsd = (v: number) => usd(v);

/* ---------------------------------------------------------------- key statistic */
function KTile({ label, value, format, foot, to, onClick, trend, spark, tag }: {
  label: string; value: number | null | undefined; format: (v: number) => string; foot?: ReactNode; to?: string;
  onClick?: () => void; trend?: { v: number | null; label: string } | null; spark?: (number | null)[]; tag?: ReactNode;
}) {
  const nav = useNavigate();
  const go = onClick ?? (to ? () => nav(to) : undefined);
  const t = trend?.v;
  return (
    <button className="ktile" onClick={go} disabled={!go}>
      <div className="label">{label}{tag}</div>
      <div className="value"><AnimatedNumber value={value} format={format} /></div>
      <div className="foot">
        {trend && t !== null && t !== undefined && Number.isFinite(t) &&
          <span className={`trend ${t > 0.0005 ? "up" : t < -0.0005 ? "down" : "flat"}`}>{t > 0 ? "▲" : t < 0 ? "▼" : "•"} {pct(Math.abs(t), 0)}</span>}
        {trend && <span>{trend.label}</span>}
        {!trend && foot}
      </div>
      {trend && foot && <div className="foot">{foot}</div>}
      {spark && spark.filter((x) => x !== null).length > 1 &&
        <div className="spark-wrap"><Sparkline values={spark} width={200} height={34} color={SERIES[0]} /></div>}
      {go && <span className="go">→</span>}
    </button>
  );
}

/* ---------------------------------------------------------------- market pulse: the main analytical chart */
const PULSE_TFS = [{ value: "6h", label: "6H" }, { value: "24h", label: "24H" }, { value: "3d", label: "3D" }, { value: "7d", label: "7D" }, { value: "all", label: "All" }];
const PULSE_COLORS: Record<string, string> = {
  new_pools: SERIES[0], discovery_liquidity: SERIES[5], panel_trading_share: SERIES[1], panel_liquidity: SERIES[3],
};

function PulseChart() {
  const [metric, setMetric] = useState("new_pools");
  const [tf, setTf] = useState("6h");
  const auto = useRef(true);                                  // until the visitor picks a window, widen it past collector gaps
  const [data, setData] = useState<Any>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [fresh, setFresh] = useState<number | null>(null);   // t of a newly arrived interval, highlighted briefly
  const [sel, setSel] = useState<Any>(null);                  // clicked point
  const [zoomKey, setZoomKey] = useState(0);
  const seen = useRef<string>("");

  // load on metric / window change (old chart stays visible, dimmed), then poll for new observations every 60 s
  useEffect(() => {
    let live = true;
    const path = `/api/pulse?metric=${metric}&tf=${tf}`;
    const load = (first: boolean) => {
      if (first) { setLoading(true); setSel(null); }
      apiFresh<Any>(path).then((d) => {
        if (!live) return;
        const key = `${metric}|${tf}|${d.latest?.t ?? ""}`;
        // a new latest complete interval for the same view = a genuinely new observation
        if (!first && seen.current && seen.current !== key && seen.current.startsWith(`${metric}|${tf}|`) && d.latest) {
          setFresh(d.latest.t); setTimeout(() => live && setFresh(null), 4000);
        }
        seen.current = key;
        if (first && auto.current) {
          const next = ({ "6h": "24h", "24h": "3d", "3d": "7d" } as Record<string, string>)[tf];
          const ok = d.series.filter((p: Any) => !p.partial && p.v !== null).length;
          if (next && ok < 4) { setTf(next); return; }
        }
        setData(d); setError(null);
      }).catch((e) => live && setError(String(e.message ?? e))).finally(() => live && first && setLoading(false));
    };
    load(true);
    const t = setInterval(() => load(false), 60_000);
    return () => { live = false; clearInterval(t); };
  }, [metric, tf]);

  const unit = (data?.unit ?? "count") as Unit;
  const color = PULSE_COLORS[data?.metric ?? metric] ?? SERIES[0];
  const S: Any[] = data?.series ?? [];
  const observed = S.filter((p) => !p.partial && p.v !== null);
  const total = S.filter((p) => !p.partial).length;
  const sparse = observed.length <= 2;

  const option = useMemo(() => {
    if (!data?.series?.length) return null;
    const complete = S.filter((p) => !p.partial);
    const part = S.find((p) => p.partial && p.v !== null);
    const lastC = [...complete].reverse().find((p) => p.v !== null);
    const hhmm = (t: number) => new Date(t * 1000).toISOString().slice(11, 16);
    const series: Any[] = [{
      id: "main", type: "line", name: data.label, data: complete.map((p) => [p.t * 1000, p.v, p.n, p.online]), connectNulls: false,
      smooth: 0.3, symbol: "circle", symbolSize: sparse ? 10 : 7, showSymbol: sparse,
      lineStyle: { width: sparse ? 0 : 2.4, color }, itemStyle: { color, borderColor: EC.surface, borderWidth: 2 },
      areaStyle: sparse ? undefined : { color: fade(color, 0.32) },
      emphasis: { focus: "none", scale: 1.8, itemStyle: { borderWidth: 3 } },
      // genuine gaps: hatched band with what is missing and when, never a line across it
      markArea: data.offline?.length ? {
        silent: true,
        itemStyle: { color: "rgba(255,255,255,0.025)", borderColor: "rgba(255,255,255,0.08)", borderWidth: 1, borderType: "dashed",
          decal: { symbol: "rect", symbolSize: 1, dashArrayX: [1, 0], dashArrayY: [2, 6], rotation: -Math.PI / 4, color: "rgba(255,255,255,0.05)" } },
        label: { show: true, position: "insideTop", color: EC.dim, fontSize: 10.5, lineHeight: 15,
          formatter: (p: Any) => p.name },
        data: data.offline.filter(([a, b]: number[]) => b > a).map(([a, b]: number[]) => [
          { xAxis: a * 1000, name: (b - a) >= 3 * 3600 ? `No observations\ncollector offline ${hhmm(a)}–${hhmm(b)} UTC` : "offline" },
          { xAxis: b * 1000 }]),
      } : undefined,
    }];
    // the still-filling interval joins the last complete one only when they are adjacent (never across a gap)
    const prevC = complete[complete.length - 1];
    const adjacent = part && prevC && prevC.v !== null;
    series.push({
      id: "partial", type: "line", name: "In progress",
      data: part ? (adjacent ? [[prevC.t * 1000, prevC.v], [part.t * 1000, part.v, part.n, true, "partial"]] : [[part.t * 1000, part.v, part.n, true, "partial"]]) : [],
      symbol: "emptyCircle", symbolSize: 7, showSymbol: true, lineStyle: { width: 1.6, color, type: "dashed", opacity: 0.6 }, itemStyle: { color },
    });
    // latest complete interval: a static marker; it ripples only for a few seconds after a new interval arrives
    series.push({
      id: "latest", type: fresh && lastC && fresh === lastC.t && !reducedMotion() ? "effectScatter" : "scatter", name: "Latest",
      data: lastC ? [[lastC.t * 1000, lastC.v]] : [], symbolSize: 9, z: 5, tooltip: { show: false },
      rippleEffect: { scale: 3, brushType: "stroke", period: 1.6 }, itemStyle: { color, borderColor: EC.surface, borderWidth: 2 },
    });
    if (sel) series.push({ id: "sel", type: "scatter", data: [[sel.t * 1000, sel.v]], symbolSize: 14, z: 6, silent: true, tooltip: { show: false },
      itemStyle: { color: "transparent", borderColor: EC.ink, borderWidth: 2 } });
    return {
      grid: { left: 60, right: 22, top: 26, bottom: 54 },
      tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: "rgba(255,255,255,0.25)", type: "dashed" } },
        formatter: (ps: Any[]) => {
          const p = ps.find((x) => Array.isArray(x.data) && x.data.length >= 4) ?? ps[0];
          if (!p) return "";
          const [t, v, n, online, flag] = p.data;
          const d = new Date(t).toISOString().replace("T", " ").slice(0, 16);
          return `<div style="color:${EC.text};font-size:11px;margin-bottom:4px">${d} UTC · ${data.interval} interval</div>` +
            (online === false || v === null ? `<span style="color:${EC.text}">No observation: the collector was offline</span>` :
              `${p.marker} ${data.label}: <b>${fmtUnit(unit, v)}</b>` +
              (unit !== "count" ? `<br/><span style="color:${EC.text}">from ${(n ?? 0).toLocaleString()} observations</span>` : "") +
              (flag === "partial" ? `<br/><span style="color:${EC.dim}">interval still in progress</span>` : `<br/><span style="color:${EC.dim}">click to select</span>`));
        } },
      xAxis: { type: "time", min: S[0].t * 1000, max: S[S.length - 1].t * 1000, ...axis({ splitLine: { show: false } }),
        axisLabel: { color: EC.text, fontSize: 11, fontFamily: EC.mono, hideOverlap: true } },
      yAxis: { type: "value", ...axis({ axisLine: { show: false } }), min: 0, max: unit === "share" ? 1 : undefined,
        axisLabel: { color: EC.text, fontSize: 11, fontFamily: EC.mono, formatter: (v: number) => (unit === "usd" ? usd(v) : unit === "share" ? pct(v) : num(v, 0)) } },
      dataZoom: [{ type: "inside", filterMode: "none", zoomOnMouseWheel: true, moveOnMouseMove: true }, EC.slider({ bottom: 6, height: 14 })],
      series,
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, color, unit, fresh, sel]);

  const L = data?.latest, P = data?.previous;
  const delta = L && P && P.v ? L.v / P.v - 1 : null;
  return (
    <div className="card" style={{ padding: "24px 26px" }}>
      <div className="hero-chart-head">
        <div>
          <h2 style={{ fontSize: 18 }}>{data?.label ?? "New pools discovered"} <Tag k="obs" /></h2>
          <motion.div className="row-gap" style={{ marginTop: 4 }} key={`${metric}-${tf}`} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.4 }}>
            <span className="big"><AnimatedNumber value={L?.v} format={(v) => fmtUnit(unit, v)} /></span>
            {delta !== null && Number.isFinite(delta) &&
              <span className={`trend ${delta >= 0 ? "up" : "down"}`}>{delta >= 0 ? "▲" : "▼"} {pct(Math.abs(delta), 1)}</span>}
            {L && <span className="muted small">latest fully observed {data.interval} interval, starting {new Date(L.t * 1000).toISOString().slice(5, 16).replace("T", " ")} UTC{P ? ", vs the one before" : ""}</span>}
          </motion.div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 8, alignItems: "flex-end" }}>
          <Segmented size="sm" value={metric} onChange={setMetric}
                     options={(data?.metrics ?? [{ key: "new_pools", label: "New pools discovered" }]).map((m: Any) => ({
                       value: m.key, label: { new_pools: "New pools", discovery_liquidity: "Liquidity at discovery",
                         panel_trading_share: "Panel still trading", panel_liquidity: "Panel liquidity" }[m.key as string] ?? m.label, title: m.label }))} />
          <div className="row-gap">
            <Segmented size="sm" value={tf} onChange={(v) => { auto.current = false; setTf(v); }} options={PULSE_TFS} />
            <button className="ghost" onClick={() => setZoomKey((k) => k + 1)} title="Reset zoom">⟲ Reset</button>
          </div>
        </div>
      </div>
      <div className={`pulse-wrap ${loading && data ? "is-loading" : ""}`}>
        {error && !data ? <Empty title="Pulse unavailable">{error}</Empty> : !data ? <Skeleton h={340} /> : !option ? <Empty title="No observations in this window yet" /> :
          <EChart key={zoomKey} option={option} height={340} merge onClick={(p) => {
            if (p.seriesId === "main" && Array.isArray(p.data) && p.data[1] !== null) setSel({ t: p.data[0] / 1000, v: p.data[1], n: p.data[2] });
          }} />}
        {loading && data && <div className="chart-loading"><span className="spinner" />Loading…</div>}
      </div>
      {sparse && data && <div className="callout info small">Only {observed.length} fully observed interval{observed.length === 1 ? "" : "s"} in this window, shown as points rather than a line. Choose a longer window or wait for more observations.</div>}
      <div className="row-gap" style={{ justifyContent: "space-between", marginTop: 10 }}>
        <div className="chart-legend">
          <span><i style={{ background: color }} />{data?.label ?? "—"}</span>
          <span><i style={{ background: color, opacity: 0.5 }} />interval in progress (dashed)</span>
          {data?.offline?.length > 0 && <span><i className="band" style={{ background: "repeating-linear-gradient(135deg, rgba(255,255,255,0.14) 0 2px, transparent 2px 6px)" }} />no observations (collector offline): a gap, never zero</span>}
        </div>
        <div className="row-gap">
          {total > 0 && <span className="coverage" title="Intervals in which the collector polled CoinGecko throughout">{observed.length} of {total} intervals observed</span>}
          <span className="latest"><span className={`pulse ${fresh ? "" : "off-anim"}`} />Last observation <b>{when(data?.last_observation_at)}</b></span>
        </div>
      </div>
      {sel && <div className="note">Selected: <b className="num">{new Date(sel.t * 1000).toISOString().replace("T", " ").slice(0, 16)} UTC</b> · {data?.label}: <b className="num">{fmtUnit(unit, sel.v)}</b>
        {unit !== "count" && <> from {sel.n} observations</>} <button className="link" onClick={() => setSel(null)}>clear</button></div>}
      {data?.description && <div className="note">{data.description} Scroll, pinch or drag the slider to zoom; click a point to select it.</div>}
    </div>
  );
}

/* ---------------------------------------------------------------- market activity table */
const ACT_TABS = [
  { value: "liquid", label: "Most liquid", sort: "reserve_usd", desc: true },
  { value: "volume", label: "Top volume", sort: "volume_h24", desc: true },
  { value: "gainers", label: "Gainers 24h", sort: "price_change_h24", desc: true },
  { value: "losers", label: "Losers 24h", sort: "price_change_h24", desc: false },
  { value: "newest", label: "Newest", sort: "created_at", desc: true },
] as const;

function MarketActivity({ filters }: { filters: URLSearchParams }) {
  const [tab, setTab] = useState<(typeof ACT_TABS)[number]["value"]>("liquid");
  const def = ACT_TABS.find((t) => t.value === tab)!;
  const q = new URLSearchParams(filters);
  q.set("sort", def.sort); q.set("desc", String(def.desc)); q.set("size", "8");
  if (tab === "gainers" || tab === "losers") q.set("vol_min", q.get("vol_min") ?? "1000");
  const { data, loading } = useApi<Any>(`/api/market?${q}`);
  const wl = useWatchlist();
  const nav = useNavigate();
  const rows: Any[] = data?.rows ?? [];
  const exq = new URLSearchParams(); exq.set("sort", def.sort); exq.set("desc", String(def.desc));
  return (
    <div className="card">
      <div className="card-head" style={{ marginBottom: 0 }}>
        <h2>Market activity <Tag k="cg">CoinGecko snapshot</Tag></h2>
        <Link to={`/explorer?${exq}`}>Open in explorer →</Link>
      </div>
      <Tabs value={tab} onChange={setTab} tabs={ACT_TABS.map((t) => ({ value: t.value, label: t.label }))} />
      <div className={`table-wrap ${loading && data ? "busy" : ""}`}>
        {!data ? <Skeleton h={360} /> : !rows.length ? <Empty title="No launches match the filters" /> : (
          <table className="mtable activity">
            <thead><tr><th style={{ width: 28 }} /><th>#</th><th>Token</th><th className="r">Price</th><th className="r">24h</th>
              <th className="r">24h volume</th><th className="r">Liquidity</th><th className="r">Age</th><th className="r">Last 9h (stored)</th></tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <motion.tr key={r.pool_address} className="clickable" onClick={() => nav(`/token/${r.token_address}`)}
                           initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: i * 0.035, duration: 0.3 }}>
                  <td onClick={(e) => e.stopPropagation()}>
                    <button className={`star ${wl.has(r.token_address) ? "on" : ""}`} aria-label="Toggle watchlist"
                            onClick={() => wl.toggle({ address: r.token_address, symbol: r.symbol, name: r.token_name, image_url: r.image_url })}>
                      {wl.has(r.token_address) ? "★" : "☆"}</button></td>
                  <td className="muted num">{i + 1}</td>
                  <td><div className="tok"><Avatar src={r.image_url} label={r.symbol} size={28} />
                    <div style={{ minWidth: 0 }}><b>{r.symbol ?? "?"}</b> <span className="muted small">{r.token_name ?? ""}</span>
                      <div className="muted small sub">{r.dex_id}{r.cluster_label ? ` · ${r.cluster_label}` : ""}</div></div></div></td>
                  <td className="r num">{price(r.price)}</td>
                  <td className="r"><Change v={r.price_change_h24} /></td>
                  <td className="r num">{usd(r.volume_h24)}</td>
                  <td className="r num">{usd(r.reserve_usd)}</td>
                  <td className="r num muted">{age(r.age_h)}</td>
                  <td className="r"><Sparkline values={r.spark ?? []} width={110} height={30} /></td>
                </motion.tr>))}
            </tbody>
          </table>)}
      </div>
      <div className="note">{data?.snapshot_note ?? "Prices, volume and liquidity are each launch's latest stored CoinGecko snapshot."}</div>
    </div>
  );
}

/* ---------------------------------------------------------------- page */
export default function Overview() {
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const get = (k: string) => params.get(k) ?? "";
  const set = (k: string, v: string) => { const n = new URLSearchParams(params); if (v) n.set(k, v); else n.delete(k); setParams(n, { replace: true }); };
  const q = new URLSearchParams();
  ["cluster", "dex", "liq_min", "vol_min", "anomaly", "launched_within_h"].forEach((k) => get(k) && q.set(k, get(k)));
  const { data, error, loading } = useApi<Any>(`/api/cohort?${q}`);
  const ov = useApi<Any>("/api/overview");
  const head = usePoll<Any>("/api/headline", 60_000);
  const np = useApi<Any>("/api/pulse?metric=new_pools&tf=24h");
  const facets = useApi<Any>("/api/market?size=5");
  const [feedOpen, setFeedOpen] = useState(false);
  const active = q.toString().length > 0;
  const mq = new URLSearchParams();
  ["cluster", "dex", "liq_min", "vol_min", "anomaly"].forEach((k) => get(k) && mq.set(k, get(k)));
  // carry dashboard filters into the explorer
  const ex = (extra: Record<string, string> = {}) => {
    const n = new URLSearchParams();
    if (get("cluster")) n.set("cluster", get("cluster"));
    if (get("dex")) n.set("dex", get("dex"));
    if (get("anomaly")) n.set("anomaly", get("anomaly"));
    if (get("liq_min")) n.set("liq", `${get("liq_min")}-`);
    Object.entries(extra).forEach(([k, v]) => n.set(k, v));
    return `/explorer?${n}`;
  };

  const kmOpt = useMemo(() => {
    if (!data?.km?.length) return null;
    const pts = data.km.map((p: Any) => [Math.sqrt(Math.min(p.t, 168)), p.s * 100, p.t, p.n]);
    return {
      tooltip: { ...EC.tooltip, trigger: "axis", formatter: (ps: Any[]) => { const d = ps[0].data;
        return `<div style="color:${EC.text};font-size:11px">${hours(d[2])} after launch</div>Still trading: <b>${d[1].toFixed(1)}%</b><br/><span style="color:${EC.text}">At risk: ${d[3].toLocaleString()} launches</span>`; } },
      grid: { left: 44, right: 12, top: 12, bottom: 26 },
      xAxis: { type: "value", min: 0, max: Math.sqrt(168), ...axis({ splitLine: { show: false } }),
        axisLabel: { color: EC.text, fontSize: 10.5, fontFamily: EC.mono, customValues: [0, 6, 24, 72, 168].map(Math.sqrt),
          formatter: (v: number) => hours(Math.round(v * v)).replace(".0", "") } },
      yAxis: { type: "value", max: 100, ...axis({ axisLine: { show: false } }), axisLabel: { color: EC.text, fontSize: 10.5, fontFamily: EC.mono, formatter: "{value}%" } },
      series: [{ type: "line", step: "end", data: pts, showSymbol: false, lineStyle: { color: SERIES[0], width: 2 }, areaStyle: { color: fade(SERIES[0], 0.25) },
        markLine: { symbol: "none", silent: true, lineStyle: { color: "rgba(255,255,255,0.18)", type: "dashed" }, label: { show: false },
          data: [{ name: "6h", xAxis: Math.sqrt(6) }, { name: "24h", xAxis: Math.sqrt(24) }] } }],
    };
  }, [data]);

  const histOpt = useMemo(() => data && {
    tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(255,255,255,0.04)" } }, formatter: (ps: Any[]) => { const b = data.volume_hist[ps[0].dataIndex];
      return `${usd(10 ** b.lo)} – ${usd(10 ** b.hi)}<br/><b>${b.n.toLocaleString()}</b> launches (${pct(b.n / Math.max(1, data.n), 1)})`; } },
    grid: { left: 44, right: 10, top: 14, bottom: 28 },
    xAxis: { type: "category", data: data.volume_hist.map((b: Any) => b.lo), ...axis({ axisLabel: { color: EC.text, fontSize: 11, fontFamily: EC.mono,
      formatter: (v: string) => (Number(v) % 1 === 0 ? usd(10 ** Number(v)) : ""), interval: 0 } }) },
    yAxis: { type: "value", ...axis({ axisLine: { show: false } }) },
    series: [{ type: "bar", data: data.volume_hist.map((b: Any) => b.n), barCategoryGap: "12%",
      itemStyle: { color: fade(SERIES[1], 0.95, 0.35), borderRadius: [4, 4, 0, 0] }, emphasis: { itemStyle: { color: SERIES[1] } } }],
  }, [data]);

  const dayOpt = useMemo(() => data && {
    tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(255,255,255,0.04)" } } },
    grid: { left: 44, right: 10, top: 14, bottom: 28 },
    xAxis: { type: "category", data: data.per_day.map((d: Any) => d.day.slice(5)), ...axis() },
    yAxis: { type: "value", ...axis({ axisLine: { show: false } }) },
    series: [{ name: "Launches", type: "bar", data: data.per_day.map((d: Any) => d.n), barMaxWidth: 34,
      itemStyle: { color: fade(SERIES[5], 0.95, 0.35), borderRadius: [4, 4, 0, 0] }, emphasis: { itemStyle: { color: SERIES[5] } } }],
  }, [data]);

  const dexOpt = useMemo(() => data && {
    tooltip: { ...EC.tooltip, trigger: "item", formatter: (p: Any) => `${p.name}<br/><b>${p.value.toLocaleString()}</b> launches (${pct(p.value / Math.max(1, data.n), 1)})<br/><span style="color:${EC.text}">Click to filter</span>` },
    grid: { left: 104, right: 44, top: 4, bottom: 4 },
    xAxis: { type: "value", ...axis({ splitLine: { show: false }, axisLabel: { show: false }, axisLine: { show: false } }) },
    yAxis: { type: "category", inverse: true, data: data.dex_mix.slice(0, 7).map((d: Any) => d.dex), ...axis({ axisLine: { show: false } }) },
    series: [{ type: "bar", data: data.dex_mix.slice(0, 7).map((d: Any) => ({ value: d.n, itemStyle: { opacity: !get("dex") || get("dex") === d.dex ? 1 : 0.35 } })),
      barWidth: 10, showBackground: true, backgroundStyle: { color: "rgba(255,255,255,0.03)", borderRadius: 4 },
      itemStyle: { color: SERIES[3], borderRadius: [0, 4, 4, 0] }, label: { show: true, position: "right", color: EC.text, fontSize: 10.5, fontFamily: EC.mono }, cursor: "pointer" }],
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, params]);

  const t = data?.tiles;
  const h = head.data;
  const npTrend = h && h.new_pools_prev_1h ? { v: h.new_pools_1h / h.new_pools_prev_1h - 1, label: "vs previous hour" } : null;
  const npSpark: (number | null)[] | undefined = np.data?.series?.filter((p: Any) => !p.partial).map((p: Any) => p.v);

  // editorial findings: every figure is computed from the cohort the filters select
  const insights = useMemo(() => {
    if (!data || !t) return [];
    const out: { fig: string; warn?: boolean; title: ReactNode; body: ReactNode; src: ReactNode; to: string }[] = [];
    if (t.s_24h !== null && t.s_24h !== undefined) out.push({
      fig: pct(1 - t.s_24h, 0), warn: true, to: "/survival",
      title: "of launches stop trading within their first 24 hours",
      body: <>Only {pct(t.s_6h, 0)} still see meaningful trading at 6 hours. The median launch is active for {hours(t.median_active_h)} before its last
        15-minute candle with at least $50 of volume.</>,
      src: <><Tag k="derived" /> Kaplan–Meier estimate over {data.n.toLocaleString()} launches</> });
    const cl = [...(data.clusters ?? [])].sort((a: Any, b: Any) => b.n - a.n);
    if (cl.length) {
      const top = cl[0];
      out.push({ fig: pct(top.n / Math.max(1, data.n), 0), to: `/explorer?cluster=${encodeURIComponent(top.cluster_label)}`,
        title: <>of launches share one behaviour profile: “{top.cluster_label}”</>,
        body: <>{pct(top.dormant_share, 0)} of this group stopped trading, with a median active life of {hours(top.median_active_hours)}.
          {cl.length > 1 && <> The next largest group, “{cl[1].cluster_label}”, holds {pct(cl[1].n / Math.max(1, data.n), 0)}.</>}</>,
        src: <><Tag k="model" /> k-means on first-6h behaviour features</> });
    }
    const lo = data.liquidity_outliers;
    if (lo && lo.n_pools && data.n === data.n_total && lo.cohort_launches === data.n) out.push({
      fig: usd(lo.counter_asset_usd), to: ex({ sort: "reserve_usd" }),
      title: <>is all the SOL and USDC behind {usd(lo.reported_usd)} of reported liquidity</>,
      body: <>{lo.n_pools} launches each report at least {usd(lo.min_reserve_usd)}, {pct(lo.share_of_total, 0)} of the cohort total. Almost all of it is the
        launched token itself, valued at its own last price. The typical launch has {usd(t.median_liquidity)}.</>,
      src: <><Tag k="cg">CoinGecko pool composition</Tag> checked {lo.generated_at.slice(0, 10)}</> });
    else if (t.total_liquidity && t.median_liquidity !== null) out.push({
      fig: usd(t.median_liquidity), to: ex({ sort: "reserve_usd" }),
      title: "is the median liquidity of a launch, against a cohort total that is far larger",
      body: <>Total observed liquidity is {usd(t.total_liquidity)}: a handful of pools hold most of it, so averages overstate a typical launch.
        The liquidity page shows the full concentration curve.</>,
      src: <><Tag k="cg">CoinGecko snapshot</Tag> latest reserve per launch</> });
    if (t.flagged_launches !== undefined) out.push({
      fig: pct(t.flagged_launches / Math.max(1, data.n), 1), warn: true, to: "/anomalies",
      title: "of launches carry at least one anomaly flag",
      body: <>Flags mark unusual observations such as volume spikes or price collapses. They are prompts to look closer, not evidence of wrongdoing.</>,
      src: <><Tag k="derived" /> rolling-baseline rules and Isolation Forest</> });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  const hm = (iso?: string | null) => (iso ? new Date(iso.endsWith("Z") ? iso : iso + "Z").toISOString().slice(11, 16) : "—");
  const md = (iso?: string | null) => (iso ? new Date(iso.endsWith("Z") ? iso : iso + "Z").toISOString().slice(5, 16).replace("T", " ") : "—");
  const snapRange = t?.snapshot_range ? `${md(t.snapshot_range[0])} → ${md(t.snapshot_range[1])} UTC` : "";
  const clusters = [...(data?.clusters ?? [])].sort((a: Any, b: Any) => b.n - a.n);

  return (
    <div>
      <motion.div className="intro" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.45 }}>
        <div>
          <h1>Solana Market Intelligence</h1>
          <p>Explore token behaviour, liquidity sustainability and emerging market patterns.</p>
        </div>
      </motion.div>

      {/* A. SOLSCOPE token intelligence */}
      <div className="sec-label first"><span className="sec-k">A · SOLSCOPE token intelligence</span><h2>New-token cohort</h2>
        <p>A random sample of Solana launches from CoinGecko on-chain history, plus a live panel SOLSCOPE monitors. Filters apply to this section and below.</p></div>
      <div className="filterbar slim">
        <label><span>Launch period</span><select value={get("launched_within_h")} onChange={(e) => set("launched_within_h", e.target.value)}>{PERIODS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label><span>DEX</span><select value={get("dex")} onChange={(e) => set("dex", e.target.value)}><option value="">All</option>{(facets.data?.facets.dex ?? []).map((d: string) => <option key={d}>{d}</option>)}</select></label>
        <label><span>Min liquidity</span><select value={get("liq_min")} onChange={(e) => set("liq_min", e.target.value)}>{LIQ.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label><span>Min 6h volume</span><select value={get("vol_min")} onChange={(e) => set("vol_min", e.target.value)}>{VOL.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label><span>Behaviour group</span><select value={get("cluster")} onChange={(e) => set("cluster", e.target.value)}><option value="">All</option>{(facets.data?.facets.clusters ?? []).map((d: string) => <option key={d}>{d}</option>)}</select></label>
        <label><span>Anomalies</span><Segmented size="sm" value={get("anomaly") as "" | "flagged" | "none"} onChange={(v) => set("anomaly", v)}
          options={[{ value: "", label: "All" }, { value: "flagged", label: "Flagged" }, { value: "none", label: "None" }]} /></label>
        {active && <button className="ghost" onClick={() => setParams(new URLSearchParams(), { replace: true })}>Reset</button>}
        <div className="spacer" />
        <span className="muted small">{data ? <><b className="num">{data.n.toLocaleString()}</b> of {data.n_total.toLocaleString()} launches</> : "…"}</span>
      </div>

      {error && <Empty title="Could not load the cohort">{error}</Empty>}
      {!data ? <Skeleton h={150} /> : (
        <motion.div className={loading ? "busy" : ""} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.45, delay: 0.05 }}>
          <div className="statband">
            <KTile label="Tokens analysed" value={data.n} format={fmtInt} to={ex()} foot="historical cohort matching the filters" />
            <KTile label="Median liquidity" value={t.median_liquidity} format={fmtUsd} to={ex({ sort: "reserve_usd" })}
                   foot={<>per launch. The reported total, {usd(t.total_liquidity)}, is mostly tokens valued at their own price</>} />
            <KTile label="24h trading volume" value={t.total_volume_h24} format={fmtUsd} to={ex({ sort: "volume_h24" })} foot={<>sum of stored snapshots</>} />
            <KTile label="New pools · last hour" value={h?.new_pools_1h ?? t.new_pools_1h} format={fmtInt} onClick={() => setFeedOpen(true)}
                   trend={npTrend} spark={npSpark}
                   foot={h ? <>{hm(h.new_pools_window?.[0])}–{hm(h.new_pools_window?.[1])} UTC{h.new_pools_1h_complete ? "" : " · collector offline part of this hour: undercount"}</> : "CoinGecko new_pools census"} />
            <KTile label="Active anomalies" value={t.flagged_launches} format={fmtInt} to="/anomalies"
                   foot={<>{pct(t.flagged_launches / Math.max(1, data.n), 1)} of the filtered cohort</>} />
          </div>
          <div className="substats">
            <KTile label="Still trading at 6h" value={t.s_6h} format={(v) => pct(v, 1)} to="/survival" />
            <KTile label="Still trading at 24h" value={t.s_24h} format={(v) => pct(v, 1)} to="/survival" />
            <KTile label="Median active life" value={t.median_active_h} format={(v) => hours(v)} to={ex({ sort: "duration_hours" })} />
            <KTile label={`Live panel liquidity${h ? ` · ${h.panel_liquidity_pools} pools` : ""}`} value={h?.panel_liquidity} format={fmtUsd} to="/explorer?cohort=live_panel" />
          </div>
          <div className="note">Cohort liquidity and volume: each launch's latest stored CoinGecko snapshot ({snapRange}), not live.
            {h && <> Live panel: sum of each monitored pool's latest snapshot ({hm(h.panel_snapshot_range?.[0])}–{hm(h.panel_snapshot_range?.[1])} UTC). The panel grows every hour, so this sum is not comparable across days.</>}</div>
        </motion.div>
      )}

      {/* C. market pulse */}
      <div className="sec-label"><span className="sec-k">B · Market pulse</span><h2>New-token flow, as SOLSCOPE observed it</h2>
        <p>Collected every 2 minutes from CoinGecko new_pools and the live panel. Periods when the collector was not running are shown as gaps.</p></div>
      <Reveal><PulseChart /></Reveal>

      {/* D. analytical insights */}
      <div className="sec-label"><span className="sec-k">C · Analytical insights</span><h2>How launches behave</h2>
        <p>Survival, venues, behaviour groups and liquidity deterioration for the filtered cohort.</p></div>
      <Reveal className="grid g2">
        <Card title={<>Share still trading <Tag k="derived" /></>} right={<Link to="/survival">Survival lab →</Link>}>
          <div className="card-sub" style={{ marginBottom: 8 }}>Kaplan–Meier estimate. Square-root time axis, so the first hours get room.</div>
          {kmOpt ? <EChart option={kmOpt} height={230} /> : data ? <Empty title="No survival records for this filter" /> : <Skeleton h={230} />}
        </Card>
        <Card title="Launches by DEX" right={get("dex") ? <button className="link" onClick={() => set("dex", "")}>Clear</button> : undefined}>
          <div className="card-sub" style={{ marginBottom: 6 }}>Click a bar to filter the page.</div>
          {dexOpt ? <EChart option={dexOpt} height={230} onClick={(p) => set("dex", get("dex") === p.name ? "" : p.name)} /> : <Skeleton h={230} />}
        </Card>
        <Card title={<>Behavioural patterns <Tag k="model" /></>} right={<Link to="/fingerprints">Cluster map →</Link>}>
          <div className="card-sub">Groups from first-6h behaviour. Click a group to open those launches.</div>
          {!data ? <Skeleton h={200} /> : (
            <table><thead><tr><th>Group</th><th className="r">Share</th><th className="r">Stopped</th><th className="r">Median life</th></tr></thead>
              <tbody>{clusters.map((c: Any, i: number) => (
                <tr key={c.cluster_label} className="clickable" onClick={() => nav(`/explorer?cluster=${encodeURIComponent(c.cluster_label)}`)}>
                  <td><span className="dot" style={{ background: c.cluster_label === "No meaningful early trading" ? "#8b96a3" : SERIES[(c.cluster_id ?? i) % SERIES.length] }} />{c.cluster_label}</td>
                  <td className="r num">{pct(c.n / Math.max(1, data.n), 0)}</td><td className="r num">{pct(c.dormant_share)}</td>
                  <td className="r num">{hours(c.median_active_hours)}</td></tr>))}</tbody></table>)}
        </Card>
        <Card title={<>Liquidity deterioration <Tag k="derived" /></>} right={<Link to="/liquidity">Liquidity analytics →</Link>}>
          <div className="card-sub">Falls of 50% or more between consecutive snapshots of live-panel pools.</div>
          {!data ? <Skeleton h={200} /> : (
            <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
              <div className="row-gap" style={{ alignItems: "baseline" }}>
                <span className="score-ring"><AnimatedNumber value={t.liquidity_deterioration_events} format={fmtInt} /></span>
                <span className="muted">events{h ? ` across ${h.panel_liquidity_pools} monitored pools` : ""}</span></div>
              <div className="callout info small" style={{ margin: 0 }}>When a bonding-curve pool graduates, its liquidity moves to a new pool. That is a migration, not a withdrawal,
                so it is not counted here. Every event is listed on the liquidity page.</div>
            </div>)}
        </Card>
        <Card title={<>First-6h trading volume per launch <Tag k="cg">CoinGecko OHLCV</Tag></>} sub="Log-scale bins. Hover a bar for its range and share.">
          {histOpt ? <EChart option={histOpt} height={220} /> : <Skeleton h={220} />}
        </Card>
        <Card title="Launches per day (UTC)" sub="Launch dates in the filtered cohort.">
          {dayOpt ? <EChart option={dayOpt} height={220} /> : <Skeleton h={220} />}
        </Card>
      </Reveal>

      <Reveal className="section"><MarketActivity filters={mq} /></Reveal>

      <div className="section-title">
        <div><h2>Research insights</h2><p>What the filtered cohort shows. Every figure is computed from the data above.</p></div>
        <Link to="/methodology">How these are measured →</Link>
      </div>
      <Reveal className="insights">
        <div>
          {!insights.length ? <Skeleton h={300} /> : insights.map((x, i) => (
            <div className="insight" key={i}>
              <div className={`fig ${x.warn ? "warn" : ""}`}>{x.fig}</div>
              <div>
                <h3>{x.title}</h3>
                <p>{x.body}</p>
                <div className="src-line">{x.src}<Link to={x.to}>Explore →</Link></div>
              </div>
            </div>))}
        </div>
        <div>
          <div className="card-head"><h2>Latest flagged behaviour</h2><Link to="/anomalies">Anomaly centre →</Link></div>
          <div className="card-sub">Unusual observations, newest first. An anomaly is a prompt to investigate, not an accusation.</div>
          {!ov.data ? <Skeleton h={260} /> : ov.data.recent_anomalies.length === 0 ? <Empty title="None yet" /> : (
            <div className="timeline">
              {ov.data.recent_anomalies.slice(0, 6).map((a: Any, i: number) => (
                <Link key={i} to={`/token/${a.token_address}?tab=behaviour`} className={`tl-item ${String(a.method).startsWith("rolling") && a.observed_value / Math.max(1, a.baseline_value) >= 50 ? "high" : ""}`}>
                  <span className="when">{when(a.observation_ts)} · {a.method.replace(/_/g, " ")}</span>
                  <h4>{a.name}</h4>
                  <p className="clamp2">{a.reason}</p>
                </Link>))}
            </div>)}
        </div>
      </Reveal>

      <Drawer open={feedOpen} onClose={() => setFeedOpen(false)} title="Live discovery feed" width={640}>
        <div className="small muted" style={{ marginBottom: 12 }}>The latest 25 pools discovered from CoinGecko <code>new_pools</code>. A random hourly quota joins the monitored panel.
          Last observation {when(ov.data?.live.last_observation_at)}.</div>
        <table><thead><tr><th>Pool</th><th>DEX</th><th>Created</th><th className="r">Liquidity</th><th>Panel</th></tr></thead>
          <tbody>{(ov.data?.live.recent_discoveries ?? []).map((r: Any) => (
            <tr key={r.address} className="clickable" onClick={() => nav(`/token/${r.address}`)}>
              <td><div className="tok"><Avatar label={r.name} size={20} /><span>{r.name}</span></div></td><td className="small">{r.dex_id}</td>
              <td className="num small">{when(r.pool_created_at)}</td><td className="r num">{usd(r.reserve_usd)}</td>
              <td className="small">{r.monitor_status === "monitored" ? "monitored" : <span className="muted">census</span>}</td></tr>))}</tbody></table>
      </Drawer>
    </div>
  );
}
