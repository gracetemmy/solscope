import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import MarketChart from "../components/MarketChart";
import PriceChart, { type Candle } from "../components/PriceChart";
import EChart, { EC, axis } from "../components/EChart";
import { AnimatedNumber, Avatar, Change, Drawer, Empty, Segmented, Skeleton, Source, Tabs } from "../components/ui";
import { PctBar, zColor } from "../charts";
import {
  type Any, Card, DIM_NAMES, DOWN, FEATURE_NAMES, SERIES, Status, Tag, UP, age, api, hours, num, pct, price,
  pushRecent, short, usd, useApi, useWatchlist, when,
} from "../lib";

type TabKey = "overview" | "chart" | "liquidity" | "trading" | "behaviour" | "onchain";

function Copy({ text, label = "Copy" }: { text: string; label?: string }) {
  const [ok, setOk] = useState(false);
  return <button className="chip" onClick={() => { navigator.clipboard.writeText(text); setOk(true); setTimeout(() => setOk(false), 1200); }}>{ok ? "Copied ✓" : label}</button>;
}

const toCandles = (s: Any[] | undefined): Candle[] =>
  (s ?? []).map((x) => ({ t: Math.floor(Date.parse(x.ts.endsWith("Z") ? x.ts : x.ts + "Z") / 1000), o: x.o, h: x.hi, l: x.lo, c: x.c, v: x.v }));

/** Why there is no first-6h analysis, as reported by the API. */
const whyNot = (p: Any): string => p.analysis?.reason ?? "No first-6h analysis is available for this token.";

/** Snapshots of the pool that held the liquidity at the time: the launch pool is dropped once the token graduates. */
const activeLiquidity = (m: Any | null): Any[] => ((m?.liquidity_series ?? []) as Any[]).filter((x) => !x.superseded);

/** Change between consecutive snapshots of the SAME pool, oldest first. */
function poolChanges(series: Any[]): Any[] {
  const prev: Record<string, number> = {};
  return series.flatMap((x) => {
    const before = prev[x.pool];
    prev[x.pool] = x.reserve_usd;
    return before === undefined ? [] : [{ ...x, prev: before, chg: before ? x.reserve_usd / before - 1 : null }];
  });
}

function report(p: Any, m: Any): string {
  const a = p.assessment, f6 = p.features?.["6h"], fp = p.fingerprint;
  const o = p.survival?.activity_so_far ?? p.survival;
  const liq = activeLiquidity(m);
  const day = (t: number) => new Date(t * 1000).toISOString().slice(0, 16).replace("T", " ");
  const falls = poolChanges(liq).filter((x) => x.chg != null && x.chg <= -0.5);
  return [
    `# SOLSCOPE token research profile: ${p.token.symbol ?? ""} (${p.token.name ?? ""})`, "",
    `Generated ${new Date().toISOString()} · profile source: ${p.source === "live" ? "live CoinGecko lookup" : "SOLSCOPE research database"}`, "",
    `- Mint: \`${p.token.address}\``, `- Launch pool: \`${p.launch.pool_address}\` (${p.launch.dex_id})`,
    `- Launched: ${p.launch.created_at} UTC · age ${hours(p.launch.age_h)}`,
    m ? `- Market (${m.source}, ${m.as_of}): price ${price(m.price_usd)}, FDV ${usd(m.fdv_usd)}, liquidity ${usd(m.reserve_usd)}, 24h volume ${usd(m.volume?.h24)}` : "", "",
    "## Early-behaviour assessment (first 6h)",
    a ? `Score ${a.score?.toFixed(0)} / 100 (${a.band}).` : `Not available. ${whyNot(p)}`,
    p.analysis?.source === "live" ? "Computed on request from live CoinGecko candles with the same method as the stored cohort." : "",
    ...(a ? Object.entries(a.dimensions).map(([k, d]: Any) => `- ${DIM_NAMES[k] ?? k}: ${d.percentile == null ? "no data" : d.percentile.toFixed(0) + "th percentile"}`) : []),
    ...(a?.flags ?? []).map((x: string) => `- Flag: ${x}`), "",
    "## Behaviour fingerprint", fp?.cluster_label ? `Group: ${fp.cluster_label}.` : `Not available. ${fp?.reason ?? whyNot(p)}`,
    fp?.neighbour_outcomes ? `Of the ${fp.neighbour_outcomes.n} most similar historical launches, ${(fp.neighbour_outcomes.dormant_share * 100).toFixed(0)}% stopped trading; median active life ${hours(fp.neighbour_outcomes.median_active_hours)}. Similarity is not a prediction.` : "", "",
    "## First-6h features", ...(f6 ? Object.entries(f6).filter(([k]) => FEATURE_NAMES[k]).map(([k, v]: Any) => `- ${FEATURE_NAMES[k]}: ${num(v, 4)}`) : ["n/a"]), "",
    "## Activity outcome", o ? `Active life ${hours(o.duration_h ?? o.active_hours)}; ${o.dormant ? "stopped trading (no 15-minute candle of $50 or more for at least 24 hours)" : "still trading, or not yet quiet for 24 hours"}.` : "Not available.", "",
    "## Liquidity observations",
    ...(liq.length ? [`${liq.length} SOLSCOPE snapshots, ${day(liq[0].t)} to ${day(liq[liq.length - 1].t)} UTC: first ${usd(liq[0].reserve_usd)}, latest ${usd(liq[liq.length - 1].reserve_usd)}.`,
      m?.migration_pool ? "The token graduated, so readings switch from the launch pool to the migration pool; that switch is not counted as a fall." : "",
      falls.length ? `Falls of 50% or more between consecutive snapshots of one pool: ${falls.map((x) => `${day(x.t)} (${usd(x.prev)} to ${usd(x.reserve_usd)})`).join("; ")}.` : "No fall of 50% or more between consecutive snapshots of one pool."]
      : ["SOLSCOPE has no liquidity history for this token. CoinGecko does not publish past liquidity."]), "",
    "## Anomalies", ...(p.anomalies.length ? p.anomalies.map((x: Any) => `- ${x.ts}: ${x.reason}`) : ["None flagged."]), "",
    "---", "Research output, not investment advice. Anomalies are not accusations. Data: CoinGecko on-chain API, Solana RPC.",
  ].join("\n");
}

/* ----------------------------------------------------------------------------- header & stats */
function Header({ p, m }: { p: Any; m: Any | null }) {
  const wl = useWatchlist();
  const nav = useNavigate();
  const t = p.token;
  const on = wl.has(t.address);
  const img = m?.image_url && !String(m.image_url).includes("missing") ? m.image_url : t.image_url;
  const download = () => {
    const blob = new Blob([report(p, m)], { type: "text/markdown" });
    const u = URL.createObjectURL(blob);
    Object.assign(document.createElement("a"), { href: u, download: `solscope_${t.symbol ?? "token"}_${t.address.slice(0, 6)}.md` }).click();
    URL.revokeObjectURL(u);
  };
  return (
    <div className="thead">
      <div>
        <div className="thead-id">
          <Avatar src={img} label={t.symbol} size={52} />
          <div>
            <div className="thead-name"><h1>{t.name ?? t.symbol ?? "Unknown token"}</h1><span className="sym">{t.symbol}</span>
              <span className="tag">{p.launch.dex_id}</span>
              <span className="tag">{p.source === "live" ? "Live lookup" : p.launch.cohort === "historical" ? "Historical cohort" : "Live panel"}</span></div>
            <div className="thead-addr">
              <span className="muted small">Mint</span><span className="mono">{short(t.address, 8)}</span>
              <Copy text={t.address} />
              <a className="chip" href={`https://solscan.io/token/${t.address}`} target="_blank" rel="noreferrer">Solscan ↗</a>
              <a className="chip" href={`https://explorer.solana.com/address/${t.address}`} target="_blank" rel="noreferrer">Solana Explorer ↗</a>
            </div>
          </div>
        </div>
        <div className="thead-price">
          <div className="big">{m ? <AnimatedNumber value={m.price_usd} format={price} /> : <span className="muted">—</span>}</div>
          {m?.price_change?.h24 !== undefined && m?.price_change?.h24 !== null &&
            <span className={`chg-pill ${m.price_change.h24 >= 0 ? "up" : "down"}`}>{m.price_change.h24 >= 0 ? "▲" : "▼"} {Math.abs(m.price_change.h24).toFixed(2)}%</span>}
          <span className="muted small">24h</span>
          {m && <Source s={m.source} asOf={m.as_of} />}
        </div>
      </div>
      <div className="thead-actions">
        <button className={on ? "watch on" : "watch"} onClick={() => wl.toggle({ address: t.address, symbol: t.symbol, name: t.name, image_url: img })}
                aria-pressed={on}>{on ? "★ On watchlist" : "☆ Add to watchlist"}</button>
        <button onClick={() => nav(`/compare?ids=${t.address}`)}>Compare</button>
        <Copy text={window.location.href} label="Copy link" />
        <button className="primary" onClick={download}>Download report</button>
      </div>
    </div>
  );
}

function AsideStats({ m, p }: { m: Any | null; p: Any }) {
  const tx = m?.txns?.h24;
  const buys = tx?.buys ?? 0, sells = tx?.sells ?? 0;
  const items: [string, ReactNode, string?][] = [
    ["Market cap", m?.market_cap_usd ? usd(m.market_cap_usd) : "—", m?.market_cap_usd ? undefined : "CoinGecko reports no verified circulating supply"],
    ["Fully diluted valuation", usd(m?.fdv_usd)],
    ["Liquidity", usd(m?.reserve_usd), m?.pools?.length ? `Sum of the ${m.pools.length} pool${m.pools.length > 1 ? "s" : ""} CoinGecko lists for this token` : "Latest stored pool snapshot"],
    ["24h volume", usd(m?.volume?.h24)],
    ["24h traders", tx ? `${tx.buyers ?? "—"} / ${tx.sellers ?? "—"}` : "—", "unique buyers / sellers"],
    ["Pools", m?.pools?.length ? m.pools.length : p.pools.length],
    ["Age", age(m?.age_h ?? p.launch.age_h)],
  ];
  return (
    <div className="card">
      <div className="card-head"><h2>Market stats <Tag k="cg" /></h2></div>
      <div className="statlist">
        {items.map(([k, v, title]) => <div key={k} title={title}><span>{k}</span><b>{v}</b></div>)}
        <div style={{ display: "block" }} title="24h buys vs sells">
          <div style={{ display: "flex", justifyContent: "space-between" }}><span>24h trades</span>
            <b>{tx ? <><span style={{ color: UP }}>{buys.toLocaleString()} buys</span> · <span style={{ color: DOWN }}>{sells.toLocaleString()} sells</span></> : "—"}</b></div>
          {tx && buys + sells > 0 && <div className="ratio"><i style={{ width: `${(100 * buys) / (buys + sells)}%`, background: UP }} /><i style={{ flex: 1, background: DOWN, opacity: 0.8 }} /></div>}
        </div>
      </div>
    </div>
  );
}

/* ----------------------------------------------------------------------------- tabs */
function LiquidityTab({ address, m }: { address: string; m: Any | null }) {
  const pools = (m?.pools ?? []) as Any[];
  const total = pools.reduce((s, x) => s + (x.reserve_usd ?? 0), 0);
  const series = activeLiquidity(m);
  const changes = poolChanges(series);
  return (
    <div className="grid g2">
      <Card className="span2" title={<>Liquidity over time <Tag k="obs" /></>} sub="SOLSCOPE snapshots of pool liquidity. If the token graduates, the line follows its liquidity from the launch pool to the new pool.">
        <MarketChart address={address} market={m} height={300} defaultTf="all" defaultMetric="liquidity" compact />
      </Card>
      <Card className="span2" title={<>Liquidity by pool <Tag k="cg" /></>} sub="Share of this token's liquidity in each pool (live CoinGecko token pools). One dominant pool means liquidity is concentrated.">
        {!pools.length ? <Empty title="No pool data">Live pool data is unavailable.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Pool</th><th>DEX</th><th className="r">Liquidity</th><th style={{ width: "24%" }}>Share</th><th className="r">24h vol</th></tr></thead>
            <tbody>{pools.slice(0, 12).map((x) => (
              <tr key={x.address}><td><a className="mono" href={`https://solscan.io/account/${x.address}`} target="_blank" rel="noreferrer">{x.name ?? short(x.address)}</a></td>
                <td>{x.dex_id}</td><td className="r num">{usd(x.reserve_usd)}</td>
                <td><PctBar value={total ? (100 * (x.reserve_usd ?? 0)) / total : null} /></td><td className="r num">{usd(x.volume_h24)}</td></tr>))}</tbody></table></div>)}
      </Card>
      <Card className="span2" title={<>Snapshot-to-snapshot changes <Tag k="derived" /></>} sub="Percentage change between consecutive SOLSCOPE snapshots of the same pool.">
        {changes.length === 0 ? <Empty title="No consecutive snapshots">{series.length ? "Only one snapshot exists so far." : "This token is not in SOLSCOPE's live panel, so there is no liquidity history."}</Empty> : (
          <div className="table-wrap" style={{ maxHeight: 320 }}><table><thead><tr><th>Time (UTC)</th><th>Pool</th><th className="r">Before</th><th className="r">After</th><th className="r">Change</th></tr></thead>
            <tbody>{changes.slice().reverse().map((x, i) => (
              <tr key={i}><td className="num">{new Date(x.t * 1000).toISOString().slice(5, 16).replace("T", " ")}</td><td>{x.pool}</td>
                <td className="r num">{usd(x.prev)}</td><td className="r num">{usd(x.reserve_usd)}</td>
                <td className="r"><Change v={x.chg == null ? null : x.chg * 100} /></td></tr>))}</tbody></table></div>)}
      </Card>
    </div>
  );
}

function TradingTab({ address, m }: { address: string; m: Any | null }) {
  const { data, error, loading } = useApi<Any>(`/api/token/${address}/trades`);
  const [side, setSide] = useState<"all" | "buy" | "sell">("all");
  const [minUsd, setMinUsd] = useState(0);
  const trades = ((data?.trades ?? []) as Any[]).filter((t) => t.block_timestamp);
  const buckets = useMemo(() => {
    if (!trades.length) return [];
    const ts = trades.map((t) => Date.parse(t.block_timestamp + (t.block_timestamp.endsWith("Z") ? "" : "Z")));
    const span = Math.max(...ts) - Math.min(...ts);
    const size = span > 12 * 3600e3 ? 3600e3 : span > 2 * 3600e3 ? 900e3 : 300e3;
    const map = new Map<number, { buy: number; sell: number; n: number }>();
    trades.forEach((t, i) => {
      const k = Math.floor(ts[i] / size) * size;
      const b = map.get(k) ?? { buy: 0, sell: 0, n: 0 };
      if (t.kind === "buy") b.buy += t.volume_usd ?? 0; else b.sell += t.volume_usd ?? 0;
      b.n += 1; map.set(k, b);
    });
    return [...map.entries()].sort((a, b) => a[0] - b[0]).map(([k, v]) => ({ k, ...v, size }));
  }, [trades]);
  const shown = trades.filter((t) => (side === "all" || t.kind === side) && (t.volume_usd ?? 0) >= minUsd);
  const tx = m?.txns ?? {};
  const fmtK = (k: number) => new Date(k).toISOString().slice(5, 16).replace("T", " ");
  return (
    <div className="grid g2">
      <Card title={<>Buy vs sell volume <Tag k="cg" /></>} sub={`Recent trades bucketed by ${buckets[0]?.size >= 3600e3 ? "hour" : buckets[0]?.size >= 900e3 ? "15 minutes" : "5 minutes"}. Buys above the axis, sells below.`}
            right={<Source s={data?.source} />}>
        {loading ? <Skeleton h={260} /> : error ? <Empty title="Trades unavailable">{error}</Empty> : !buckets.length ? <Empty title="No trades in the last 24 hours">CoinGecko's trades endpoint covers the last 24 hours.</Empty> : (
          <EChart height={260} option={{
            tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" },
              formatter: (ps: Any[]) => `<div style="color:#9ba6b3;font-size:11px">${fmtK(Number(ps[0].axisValue))} UTC</div>` +
                ps.map((x) => `${x.marker} ${x.seriesName}: <b>${usd(Math.abs(x.value), 0)}</b>`).join("<br/>") },
            legend: { data: ["Buys", "Sells"], textStyle: { color: EC.text }, right: 0, top: 0, icon: "roundRect" },
            grid: { left: 60, right: 10, top: 30, bottom: 30 },
            xAxis: { type: "category", data: buckets.map((b) => b.k), ...axis({ axisLabel: { ...axis().axisLabel, formatter: (v: string) => fmtK(Number(v)).slice(6) } }) },
            yAxis: { type: "value", ...axis({ axisLabel: { ...axis().axisLabel, formatter: (v: number) => usd(Math.abs(v)) } }) },
            series: [
              { name: "Buys", type: "bar", stack: "v", data: buckets.map((b) => b.buy), itemStyle: { color: UP, borderRadius: [3, 3, 0, 0] } },
              { name: "Sells", type: "bar", stack: "v", data: buckets.map((b) => -b.sell), itemStyle: { color: DOWN, borderRadius: [0, 0, 3, 3] } },
            ],
          }} />)}
      </Card>
      <Card title={<>Transaction counts <Tag k="cg" /></>} sub="Buys and sells reported by CoinGecko for the token's top pool.">
        {m?.txns ? (
          <EChart height={260} option={{
            tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "shadow" } },
            legend: { data: ["Buys", "Sells", "Buyers", "Sellers"], textStyle: { color: EC.text }, top: 0, right: 0, icon: "roundRect" },
            grid: { left: 50, right: 10, top: 30, bottom: 30 },
            xAxis: { type: "category", data: ["5 min", "1 hour", "24 hours"], ...axis() },
            yAxis: { type: "value", ...axis() },
            series: [
              { name: "Buys", type: "bar", data: ["m5", "h1", "h24"].map((w) => tx[w]?.buys ?? null), itemStyle: { color: UP, borderRadius: [3, 3, 0, 0] } },
              { name: "Sells", type: "bar", data: ["m5", "h1", "h24"].map((w) => tx[w]?.sells ?? null), itemStyle: { color: DOWN, borderRadius: [3, 3, 0, 0] } },
              { name: "Buyers", type: "bar", data: ["m5", "h1", "h24"].map((w) => tx[w]?.buyers ?? null), itemStyle: { color: SERIES[1], borderRadius: [3, 3, 0, 0] } },
              { name: "Sellers", type: "bar", data: ["m5", "h1", "h24"].map((w) => tx[w]?.sellers ?? null), itemStyle: { color: SERIES[2], borderRadius: [3, 3, 0, 0] } },
            ],
          }} />) : <Empty title="No transaction counts" />}
      </Card>
      <Card className="span2" title={<>Recent trades <Tag k="cg" /></>}
            sub={data?.note} right={<div className="row-gap">
              <Segmented size="sm" value={side} onChange={setSide} options={[{ value: "all", label: "All" }, { value: "buy", label: "Buys" }, { value: "sell", label: "Sells" }]} />
              <Segmented size="sm" value={String(minUsd) as "0"} onChange={(v) => setMinUsd(Number(v))}
                         options={[{ value: "0", label: "Any size" }, { value: "100", label: "≥ $100" }, { value: "1000", label: "≥ $1K" }] as Any} />
            </div>}>
        {loading ? <Skeleton h={200} /> : !shown.length ? <Empty title="No trades match these filters" /> : (
          <div className="table-wrap" style={{ maxHeight: 420 }}><table>
            <thead><tr><th>Time (UTC)</th><th>Side</th><th className="r">Value</th><th className="r">Price</th><th>Trader</th><th>Transaction</th></tr></thead>
            <tbody>{shown.slice(0, 200).map((t, i) => (
              <tr key={i}><td className="num">{t.block_timestamp.replace("T", " ").slice(0, 19)}</td>
                <td><span className={`side ${t.kind}`}>{t.kind}</span></td><td className="r num">{usd(t.volume_usd, 2)}</td>
                <td className="r num">{price(t.price_usd)}</td>
                <td className="mono">{t.tx_from_address ? <a href={`https://solscan.io/account/${t.tx_from_address}`} target="_blank" rel="noreferrer">{short(t.tx_from_address, 4)}</a> : "—"}</td>
                <td className="mono"><a href={`https://solscan.io/tx/${t.tx_hash}`} target="_blank" rel="noreferrer">{short(t.tx_hash, 5)} ↗</a></td></tr>))}</tbody></table></div>)}
      </Card>
    </div>
  );
}

/** Two-line axis names, so they are not cut off in narrow cards. */
export const wrapAxis = (n?: string) => { const w = (n ?? "").split(" "); return w.length < 2 ? n ?? "" : `${w.slice(0, -1).join(" ")}\n${w[w.length - 1]}`; };

export function Radar({ ids, height = 320, showCluster = true }: { ids: string[]; height?: number; showCluster?: boolean }) {
  const { data, error } = useApi<Any>(ids.length ? `/api/radar?ids=${ids.join(",")}` : null);
  if (error) return <Empty title="Radar unavailable">{error}</Empty>;
  if (!data) return <Skeleton h={height} />;
  const toks = (data.tokens as Any[]).filter((t) => !t.error);
  const series: Any[] = toks.map((t, i) => ({ name: t.symbol ?? short(t.address), value: data.axes.map((a: Any) => t.values[a.key] ?? 0),
    lineStyle: { color: SERIES[i], width: 2 }, itemStyle: { color: SERIES[i] }, areaStyle: { color: SERIES[i], opacity: toks.length > 1 ? 0.08 : 0.18 }, symbolSize: 4 }));
  if (showCluster && toks.length === 1 && data.cluster_median[toks[0].cluster_label])
    series.push({ name: `${toks[0].cluster_label} (median)`, value: data.axes.map((a: Any) => data.cluster_median[toks[0].cluster_label][a.key] ?? 0),
      lineStyle: { color: "#9ba6b3", width: 1.5, type: "dashed" }, itemStyle: { color: "#9ba6b3" }, symbolSize: 3 });
  series.push({ name: "All active launches (median)", value: data.axes.map((a: Any) => data.cohort_median[a.key] ?? 0),
    lineStyle: { color: "#5b6470", width: 1, type: "dotted" }, itemStyle: { color: "#5b6470" }, symbolSize: 2 });
  return (
    <>
      {(data.tokens as Any[]).filter((t) => t.error).map((t) => <div key={t.address} className="callout">{ids.length > 1 ? `${short(t.address)}: ` : ""}{t.error}</div>)}
      <EChart height={height} option={{
        tooltip: { ...EC.tooltip, trigger: "item", formatter: (p: Any) => `<b>${p.name}</b><br/>` + data.axes.map((a: Any, i: number) =>
          `${a.label}: <b>${p.value[i] == null ? "—" : Math.round(p.value[i])}</b>th pct`).join("<br/>") },
        legend: { bottom: 0, textStyle: { color: EC.text, fontSize: 11 }, icon: "roundRect", itemWidth: 12, itemHeight: 4 },
        radar: { indicator: data.axes.map((a: Any) => ({ name: a.label, max: 100 })), radius: "56%", center: ["50%", "46%"],
          axisName: { color: EC.text, fontSize: 11, formatter: wrapAxis }, splitLine: { lineStyle: { color: EC.grid } }, splitArea: { show: false },
          axisLine: { lineStyle: { color: EC.grid } } },
        series: [{ type: "radar", data: series }],
      }} />
      <div className="note">{data.method}</div>
    </>
  );
}

function BehaviourTab({ p }: { p: Any }) {
  const a = p.assessment, fp = p.fingerprint, f6 = p.features?.["6h"];
  const outcome = p.survival?.activity_so_far ?? p.survival;
  const c1 = useMemo(() => toCandles(p.series_1m), [p.series_1m]);
  return (<>
    {p.analysis?.source === "live" && <div className="callout info">This launch is outside the stored research cohort, so SOLSCOPE analysed it now from live CoinGecko candles
      ({when(p.analysis.as_of)}), using the same features and fitted models.</div>}
    <div className="grid g2">
      <Card title={<>Early-behaviour assessment <Tag k="derived" /></>} sub="First 6 hours, ranked against historical launches that traded ≥ $100. Not a prediction or recommendation.">
        {a ? (<>
          <div style={{ display: "flex", alignItems: "baseline", gap: 10 }}><span className="score-ring">{Math.round(a.score)}</span><span className="muted">/ 100 · {a.band}</span></div>
          <div style={{ marginTop: 10 }}>{Object.entries(a.dimensions).map(([k, d]: Any) => (
            <div key={k} className="dimrow"><span className="small">{DIM_NAMES[k] ?? k}</span><PctBar value={d.percentile} />
              <span className="small num r muted">{d.percentile == null ? "" : Math.round(d.percentile)}</span></div>))}</div>
          {a.flags?.map((f: string, i: number) => <div key={i} className="callout">{f}</div>)}
          <div className="small" style={{ marginTop: 8 }}>Model: P(activity ends before 24h) = <b>{a.model_p_activity_ends_before_24h == null ? "n/a" : pct(a.model_p_activity_ends_before_24h)}</b> <Tag k="model" />
            {a.model_note ? <div className="muted">{a.model_note}</div> : a.model_p_activity_ends_before_24h == null &&
              <div className="muted">Model not trained for this target yet: too few labelled launches were still trading at 6h (see Methodology).</div>}</div>
        </>) : <Empty title="No assessment">{whyNot(p)}</Empty>}
      </Card>
      <Card title={<>Behaviour fingerprint <Tag k="model" /></>} sub="Nearest historical launches in the 9-feature first-6h behaviour space.">
        {fp?.cluster_label ? (<>
          <div style={{ fontSize: 17, fontWeight: 600 }}>{fp.cluster_label}</div>
          {fp.unusual_features && <div style={{ marginTop: 10 }}><div className="small muted">Most distinctive features (SD from typical)</div>
            {fp.unusual_features.map((u: Any) => (
              <div key={u.feature} style={{ display: "flex", justifyContent: "space-between", margin: "5px 0" }}>
                <span className="small">{FEATURE_NAMES[u.feature]}</span>
                <span className="num small" style={{ background: zColor(u.z), padding: "1px 8px", borderRadius: 4 }}>{u.z > 0 ? "+" : ""}{u.z.toFixed(1)}</span></div>))}</div>}
          {fp.neighbour_outcomes && <div className="callout info">Of the {fp.neighbour_outcomes.n} most similar historical launches, <b>{pct(fp.neighbour_outcomes.dormant_share)}</b> stopped trading,
            with a median active life of <b>{hours(fp.neighbour_outcomes.median_active_hours)}</b>. Similar early behaviour is context, not a forecast.</div>}
          <Link to="/fingerprints" className="small">Explore the cluster map →</Link>
        </>) : <Empty title="Fingerprint unavailable">{fp?.reason ?? whyNot(p)}</Empty>}
      </Card>
      <Card title={<>Activity outcome <Tag k="derived" /></>} sub="Time from launch to the last 15-minute candle with ≥ $50 volume.">
        {outcome ? (<div className="kv">
          <div>Active life</div><div className="num">{hours(outcome.duration_h ?? outcome.active_hours)}</div>
          <div>Status</div><div>{outcome.dormant ? <Status kind="serious">Stopped trading (≥ 24h quiet)</Status> : <Status kind="good">Still trading / censored</Status>}</div>
          {outcome.quiet_hours != null && <><div>Quiet for</div><div className="num">{hours(outcome.quiet_hours)}</div></>}
        </div>) : <Empty title="Not available" />}
        <div className="small muted" style={{ marginTop: 14 }}>Anomalies on this token</div>
        {p.anomalies.length === 0 ? <div className="small">None flagged.</div> : p.anomalies.map((x: Any, i: number) => (
          <div key={i} className="small" style={{ padding: "5px 0", borderBottom: "1px solid var(--grid)" }}>
            <span className="muted num">{when(x.ts)}</span> · {x.reason}</div>))}
      </Card>
      <Card title={<>First-6h feature values <Tag k="derived" /></>} sub={<Link to="/methodology">Definitions →</Link>}>
        {f6 ? <table><tbody>{Object.entries(FEATURE_NAMES).filter(([k]) => k in f6).map(([k, l]) => (
          <tr key={k}><td className="small">{l}</td><td className="r num">{num(f6[k], 4)}</td></tr>))}
          <tr><td className="small">Total volume</td><td className="r num">{usd(f6.total_volume_usd)}</td></tr></tbody></table> : <Empty title="No feature values">{whyNot(p)}</Empty>}
      </Card>
      <Card className="span2" title={<>Behaviour radar <Tag k="derived" /></>} sub="Percentile ranks against active historical launches, compared with this token's cluster and the whole cohort.">
        <Radar ids={[p.token.address]} />
      </Card>
      <Card className="span2" title={<>First 6 hours, 1-minute candles <Tag k="cg">CoinGecko OHLCV</Tag></>} sub="The exact window the fingerprint and assessment are computed from (launch pool and migration pool stitched).">
        {c1.length ? <PriceChart candles={c1} metric="price" kind="candle" height={300} resolutionMin={1} /> : <Empty title="No first-6h candles">{whyNot(p)}</Empty>}
      </Card>
    </div>
  </>);
}

function Verification({ address, stored }: { address: string; stored: Any[] }) {
  const [res, setRes] = useState<Any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async () => {
    setBusy(true); setErr(null);
    try { setRes(await api(`/api/token/${address}/verify`, { method: "POST" })); } catch (e: Any) { setErr(e.message); }
    setBusy(false);
  };
  const kind = (s: string) => (s === "verified" ? "good" : s === "error" ? "critical" : "warning");
  return (
    <Card title={<>Solana on-chain verification <Tag k="rpc" /></>}
          right={<button className="primary" onClick={run} disabled={busy}>{busy ? "Querying Solana…" : "Verify on-chain now"}</button>}
          sub="Checks the mint and the active pool directly against Solana mainnet RPC.">
      {err && <div className="error">{err}</div>}
      {busy && <Skeleton h={120} />}
      {res && (<>
        <div className="small muted" style={{ marginBottom: 8 }}>Checked {when(res.checked_at)} · mint <span className="mono">{short(res.mint, 6)}</span> · pool <span className="mono">{short(res.pool, 6)}</span></div>
        {res.checks.map((c: Any, i: number) => (
          <div className="check" key={i}>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
              <Status kind={kind(c.status)}><b>{c.check.replace(/_/g, " ")}</b> · {c.status}</Status>
              {c.explorer && <a href={c.explorer} target="_blank" rel="noreferrer" className="small">Open in explorer ↗</a>}</div>
            <div className="small" style={{ marginTop: 4 }}>{c.summary}</div>
          </div>))}
        <div className="note">Not verified on-chain: {res.not_verified.join("; ")}.</div>
      </>)}
      {!res && !busy && (stored?.length ? <div className="small">Previously stored checks:
        {stored.slice(0, 4).map((v: Any, i: number) => <div key={i} className="muted">{when(v.checked_at)} · {v.method} · {v.role} · {v.status}</div>)}</div>
        : <div className="muted small">No checks yet for this token.</div>)}
    </Card>
  );
}

function OnchainTab({ p, m }: { p: Any; m: Any | null }) {
  const t = p.token, info = p.token_info;
  return (
    <div className="grid g2">
      <Verification address={p.token.address} stored={p.verifications} />
      <Card title={<>Token facts <Tag k="cg" /></>} sub={info ? `CoinGecko token info as of ${when(info.observed_at)}` : "From CoinGecko token data."}>
        <div className="kv">
          <div>Mint</div><div className="mono">{short(t.address, 10)} <Copy text={t.address} /></div>
          <div>Decimals</div><div className="num">{t.decimals ?? "—"}</div>
          <div>Token program</div><div className="mono">{t.token_program ? short(t.token_program, 6) : "—"}</div>
          <div>Mint authority</div><div>{t.mint_authority ? <span className="mono">{short(t.mint_authority, 6)}</span> : t.token_program ? "revoked" : <span className="muted">not checked yet</span>}</div>
          <div>Freeze authority</div><div>{t.freeze_authority ? <span className="mono">{short(t.freeze_authority, 6)}</span> : t.token_program ? "revoked" : <span className="muted">not checked yet</span>}</div>
          <div>Total supply</div><div className="num">{m?.total_supply ? num(m.total_supply, 0) : "—"}</div>
          <div>Holders</div><div className="num">{info?.holders_count?.toLocaleString() ?? "—"}</div>
          <div>Top-10 holder share</div><div className="num">{info?.top10_holder_pct == null ? "—" : `${num(info.top10_holder_pct, 1)}%`}</div>
          <div>GT score</div><div className="num">{num(info?.gt_score, 1)}</div>
        </div>
      </Card>
      <Card className="span2" title="Pools" sub="Every Solana pool CoinGecko lists for this token. Launch and migration pools are the ones SOLSCOPE stitches together.">
        <div className="table-wrap"><table><thead><tr><th>Pool</th><th>Role</th><th>DEX</th><th>Created (UTC)</th><th className="r">Liquidity</th><th className="r">24h vol</th><th className="r">24h change</th></tr></thead>
          <tbody>{(m?.pools?.length ? m.pools : p.pools).map((x: Any) => (
            <tr key={x.address}><td><a className="mono" href={`https://solscan.io/account/${x.address}`} target="_blank" rel="noreferrer">{x.name ?? short(x.address, 6)} ↗</a></td>
              <td>{x.address === m?.launch_pool || x.role === "launch" ? "launch" : x.address === m?.migration_pool || x.role === "migration" ? "migration" : "other"}</td>
              <td>{x.dex_id}</td><td className="num">{when(x.pool_created_at ?? x.created_at)}</td>
              <td className="r num">{usd(x.reserve_usd)}</td><td className="r num">{usd(x.volume_h24)}</td><td className="r"><Change v={x.price_change_h24} /></td></tr>))}</tbody></table></div>
      </Card>
    </div>
  );
}

/* ----------------------------------------------------------------------------- page */
export default function TokenProfile() {
  const { address = "" } = useParams();
  const [sp, setSp] = useSearchParams();
  const tab = (sp.get("tab") as TabKey) || "overview";
  const setTab = (t: TabKey) => setSp((s) => { s.set("tab", t); return s; }, { replace: true });
  const { data: p, error, loading } = useApi<Any>(`/api/token/${address}`);
  const mk = useApi<Any>(`/api/token/${address}/market`);
  const m = mk.data;
  const [anOpen, setAnOpen] = useState(false);

  useEffect(() => {
    if (p?.token) pushRecent({ address: p.token.address, symbol: p.token.symbol, name: p.token.name, image_url: p.token.image_url });
  }, [p]);

  if (error) return <Empty title="Could not load this token">{error}. Check that it is a Solana mint or pool address that CoinGecko lists.</Empty>;
  if (loading || !p) return <div><Skeleton h={90} /><div style={{ height: 14 }} /><Skeleton h={60} /><div style={{ height: 14 }} /><Skeleton h={420} /></div>;

  const tabs = [
    { value: "overview" as TabKey, label: "Overview" }, { value: "chart" as TabKey, label: "Chart" },
    { value: "liquidity" as TabKey, label: "Liquidity" }, { value: "trading" as TabKey, label: "Trading activity" },
    { value: "behaviour" as TabKey, label: "Behavioural analysis", badge: p.anomalies.length || undefined },
    { value: "onchain" as TabKey, label: "On-chain data" },
  ];
  const a = p.assessment, fp = p.fingerprint;

  return (
    <div>
      <div className="crumbs"><Link to="/explorer">Tokens</Link> / {p.token.symbol ?? short(p.token.address)}</div>
      <Header p={p} m={m} />
      {mk.error && <div className="callout">Live market data unavailable: {mk.error}</div>}
      <div className="asset" style={{ marginTop: 8 }}>
        <div style={{ minWidth: 0 }}>
          <Tabs value={tab} onChange={setTab} tabs={tabs} />
          {tab === "overview" && (
            <div className="grid">
              <Card title={<>Market chart <Tag k="cg" /></>}>
                <MarketChart address={address} market={m} height={430} />
              </Card>
              <div className="grid g2">
                <Card title="Price performance" sub={m ? undefined : "Loading live data…"}>
                  <div className="mini-stats four">{[["m5", "5 min"], ["h1", "1 hour"], ["h6", "6 hours"], ["h24", "24 hours"], ["", ""]].filter(([w]) => w).map(([w, l]) => (
                    <div key={w}><span>{l}</span><b><Change v={m?.price_change?.[w]} /></b></div>))}</div>
                </Card>
                <Card title="Launch" right={<button className="link" onClick={() => setTab("onchain")}>On-chain →</button>}>
                  <div className="statlist">
                    <div><span>Launched</span><b>{when(p.launch.created_at)}</b></div>
                    <div><span>Launch pool</span><b className="mono">{short(p.launch.pool_address, 6)}</b></div>
                    <div><span>DEX / launchpad</span><b>{p.launch.dex_id}</b></div>
                  </div>
                </Card>
              </div>
            </div>
          )}
          {tab === "chart" && <Card><MarketChart address={address} market={m} height={600} /></Card>}
          {tab === "liquidity" && <LiquidityTab address={address} m={m} />}
          {tab === "trading" && <TradingTab address={address} m={m} />}
          {tab === "behaviour" && <BehaviourTab p={p} />}
          {tab === "onchain" && <OnchainTab p={p} m={m} />}
        </div>
        <aside className="aside">
          <AsideStats m={m} p={p} />
          <div className="card">
            <div className="card-head"><h2>Early-behaviour score <Tag k="model" /></h2><button className="link" onClick={() => setTab("behaviour")}>Details →</button></div>
            {a ? <div style={{ display: "flex", alignItems: "baseline", gap: 10 }}><span className="score-ring"><AnimatedNumber value={a.score} format={(v) => String(Math.round(v))} /></span><span className="muted">/ 100 · {a.band}</span></div>
              : <div className="muted small">{whyNot(p)}</div>}
            {a && <div className="pbar" style={{ marginTop: 10 }}><div style={{ width: `${Math.max(2, a.score)}%` }} /></div>}
            {a?.flags?.[0] && <div className="callout small">{a.flags[0]}</div>}
            <div className="note">A summary of observed first-6h behaviour, not a prediction of returns.{p.analysis?.source === "live" ? " Computed just now from live CoinGecko candles." : ""}</div>
          </div>
          <div className="card">
            <div className="card-head"><h2>Behaviour fingerprint</h2><button className="link" onClick={() => setTab("behaviour")}>Details →</button></div>
            <div style={{ fontWeight: 600, fontSize: 15 }}>{fp?.cluster_label ?? "Not available"}</div>
            {fp?.neighbour_outcomes && <div className="small muted" style={{ marginTop: 6 }}>{pct(fp.neighbour_outcomes.dormant_share)} of the {fp.neighbour_outcomes.n} most similar launches stopped trading; median active life {hours(fp.neighbour_outcomes.median_active_hours)}.</div>}
          </div>
          <div className="card">
            <div className="card-head"><h2>Anomalies</h2>{p.anomalies.length ? <button className="link" onClick={() => setAnOpen(true)}>View →</button> : null}</div>
            <div className="small">{p.anomalies.length ? <><span className="flag">{p.anomalies.length}</span> flagged observation{p.anomalies.length > 1 ? "s" : ""}. Unusual, not an accusation.</> : <Status kind="good">None flagged</Status>}</div>
          </div>
        </aside>
      </div>

      <Drawer open={anOpen} onClose={() => setAnOpen(false)} title="Anomalies on this token">
        {p.anomalies.map((x: Any, i: number) => (
          <div key={i} className="check"><div className="small muted num">{when(x.ts)} · {x.method}</div><div className="small">{x.reason}</div></div>))}
        <Link to={`/anomalies?search=${p.token.address}`}>Open in the anomaly centre →</Link>
      </Drawer>
      <div className="note">Profile from {p.source === "live" ? "a live CoinGecko lookup" : "SOLSCOPE's research database"} · market data {m ? (m.source === "coingecko_live" ? "fetched live from CoinGecko" : "from the latest stored snapshot") : "loading"}. Research output, not investment advice.</div>
    </div>
  );
}
