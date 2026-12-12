import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import EChart, { EC, axis } from "../components/EChart";
import TokenPicker from "../components/TokenPicker";
import { Avatar, Change, Empty, Segmented, Skeleton } from "../components/ui";
import { Radar } from "./TokenProfile";
import { type Any, Card, DIM_NAMES, FEATURE_NAMES, SERIES, Tag, type TokenRef, hours, num, pct, price, usd, useApi, useStore } from "../lib";

type Saved = { name: string; tokens: TokenRef[]; at: string };
const WIN = [["6", "First 6h"], ["24", "First 24h"], ["168", "First 7d"], ["", "All"]] as const;

export default function Compare() {
  const [params, setParams] = useSearchParams();
  const [picked, setPicked] = useState<TokenRef[]>([]);
  const [saved, setSaved] = useStore<Saved[]>("comparisons", []);
  const [win, setWin] = useState<string>("24");
  const [scale, setScale] = useState<"log" | "value">("log");
  const ids = params.get("ids") ?? "";

  // URL is the source of truth; resolve symbols for chips from the market table
  const meta = useApi<Any>(ids ? `/api/market?tokens=${ids}&size=10` : null);
  useEffect(() => {
    const list = ids.split(",").filter(Boolean);
    if (!list.length) { setPicked([]); return; }
    const rows: Any[] = meta.data?.rows ?? [];
    setPicked(list.map((a) => { const r = rows.find((x) => x.token_address === a || x.pool_address === a);
      return { address: a, symbol: r?.symbol, name: r?.token_name, image_url: r?.image_url }; }));
  }, [ids, meta.data]);
  const setIds = (v: TokenRef[]) => setParams(v.length ? { ids: v.map((t) => t.address).join(",") } : {}, { replace: true });
  const { data, loading } = useApi<Any>(ids ? `/api/compare?ids=${ids}` : null);
  const toks = ((data?.tokens ?? []) as Any[]).filter((t) => !t.error);

  const maxH = win ? Number(win) : Infinity;
  const priceOpt = useMemo(() => toks.length && {
    tooltip: { ...EC.tooltip, trigger: "axis", formatter: (ps: Any[]) => `<div style="color:#9ba6b3;font-size:11px">${hours(ps[0].data[0])} after launch</div>` +
      ps.map((p) => `${p.marker} ${p.seriesName}: <b>${p.data[1].toFixed(1)}</b> <span style="color:#9ba6b3">(${p.data[1] >= 100 ? "+" : ""}${(p.data[1] - 100).toFixed(1)}%)</span>`).join("<br/>") },
    legend: { top: 0, textStyle: { color: EC.text }, icon: "roundRect", itemWidth: 12, itemHeight: 4 },
    grid: { left: 56, right: 16, top: 30, bottom: 56 },
    xAxis: { type: "value", name: "Hours since launch", nameLocation: "middle", nameGap: 24, min: 0, max: Number.isFinite(maxH) ? maxH : undefined, ...axis() },
    yAxis: { type: scale, name: "Price index (first candle = 100)", nameLocation: "middle", nameGap: 40, ...axis() },
    dataZoom: [{ type: "inside", filterMode: "none" }, { type: "slider", height: 14, bottom: 6, borderColor: "transparent", backgroundColor: "#161b22", fillerColor: "rgba(31,184,137,.15)" }],
    series: toks.map((t, i) => { const s = (t.series_15m as Any[]).filter((x) => x.c != null && x.h <= maxH); const base = s[0]?.c;
      return { name: t.token.symbol ?? t.address.slice(0, 6), type: "line", showSymbol: false, lineStyle: { width: 2, color: SERIES[i] }, itemStyle: { color: SERIES[i] },
        data: base ? s.map((x) => [x.h, (x.c / base) * 100]) : [] }; }),
  }, [toks, maxH, scale]); // eslint-disable-line react-hooks/exhaustive-deps

  const volOpt = useMemo(() => toks.length && {
    tooltip: { ...EC.tooltip, trigger: "axis", formatter: (ps: Any[]) => `<div style="color:#9ba6b3;font-size:11px">${hours(ps[0].data[0])} after launch</div>` + ps.map((p) => `${p.marker} ${p.seriesName}: <b>${usd(p.data[1])}</b>`).join("<br/>") },
    legend: { top: 0, textStyle: { color: EC.text }, icon: "roundRect", itemWidth: 12, itemHeight: 4 },
    grid: { left: 56, right: 16, top: 30, bottom: 40 },
    xAxis: { type: "value", name: "Hours since launch", nameLocation: "middle", nameGap: 24, min: 0, max: Number.isFinite(maxH) ? maxH : undefined, ...axis() },
    yAxis: { type: "value", ...axis({ axisLabel: { ...axis().axisLabel, formatter: (v: number) => usd(v) } }) },
    dataZoom: [{ type: "inside", filterMode: "none" }],
    series: toks.map((t, i) => ({ name: t.token.symbol ?? t.address.slice(0, 6), type: "line", step: "end", showSymbol: false, lineStyle: { width: 1.5, color: SERIES[i] }, itemStyle: { color: SERIES[i] },
      data: (t.series_15m as Any[]).filter((x) => x.h <= maxH).map((x) => [x.h, x.v ?? 0]) })),
  }, [toks, maxH]);

  const save = () => {
    const name = prompt("Name this comparison", picked.map((p) => p.symbol ?? p.address.slice(0, 4)).join(" vs "));
    if (name) setSaved([{ name, tokens: picked, at: new Date().toISOString() }, ...saved.filter((s) => s.name !== name)].slice(0, 20));
  };
  const rowsBy = (f: (t: Any) => ReactNode) => toks.map((t, i) => <td key={i} className="r num">{f(t)}</td>);
  const mk = (a: string) => (meta.data?.rows ?? []).find((r: Any) => r.token_address === a) ?? {};

  return (
    <div>
      <div className="page-head"><div className="eyebrow">Intelligence · Side-by-side</div>
        <h1>Compare tokens</h1>
        <p>Pick 2–4 launches. Charts share one time axis (hours since each token's launch) and one unit, so very different tokens can be compared fairly.</p>
      </div>
      <div className="grid ov-grid">
        <Card title="Tokens" right={<div className="row-gap">
          <button disabled={picked.length < 2} onClick={save}>Save comparison</button>
          {picked.length > 0 && <button className="ghost" onClick={() => setIds([])}>Clear</button>}</div>}>
          <TokenPicker value={picked} onChange={setIds} max={4} />
        </Card>
        <Card title="Saved comparisons" sub="Stored in this browser.">
          {!saved.length ? <div className="muted small">None yet. Pick tokens and press Save comparison.</div> : saved.map((s) => (
            <div key={s.name} className="saved-row">
              <button className="link" onClick={() => setIds(s.tokens)}>{s.name}</button>
              <span className="muted small">{s.tokens.length} tokens</span>
              <button className="x" aria-label={`Delete ${s.name}`} onClick={() => setSaved(saved.filter((x) => x.name !== s.name))}>✕</button></div>))}
        </Card>
      </div>

      {!ids ? <Empty title="Pick at least two tokens to compare">Use the search box above. Your watchlist and recently viewed tokens appear as suggestions.</Empty>
        : loading && !data ? <Skeleton h={400} /> : (<>
          {(data?.tokens ?? []).filter((t: Any) => t.error).map((t: Any) => <div key={t.address} className="callout">{t.address}: {t.error}</div>)}
          <div className="filterbar section">
            <label><span>Window</span><Segmented size="sm" value={win as "6" | "24" | "168" | ""} onChange={setWin} options={WIN.map(([v, l]) => ({ value: v, label: l }))} /></label>
            <label><span>Price scale</span><Segmented size="sm" value={scale} onChange={setScale} options={[{ value: "log", label: "Log" }, { value: "value", label: "Linear" }]} /></label>
          </div>
          <div className="grid g2" style={{ alignItems: "start" }}>
            <Card title={<>Indexed price since launch <Tag k="cg">CoinGecko OHLCV</Tag></>} sub="15-minute closes divided by each token's first close × 100.">
              {priceOpt ? <EChart option={priceOpt} height={320} /> : <Skeleton h={320} />}
            </Card>
            <Card title={<>15-minute volume since launch <Tag k="cg">CoinGecko OHLCV</Tag></>} sub="USD volume per 15-minute candle.">
              {volOpt ? <EChart option={volOpt} height={320} /> : <Skeleton h={320} />}
            </Card>
            <Card title={<>Behaviour radar <Tag k="derived" /></>} sub="Percentile ranks within active historical launches.">
              <Radar ids={toks.map((t) => t.address)} showCluster={false} />
            </Card>
            <Card title="Side-by-side metrics">
              <div className="table-wrap"><table>
                <thead><tr><th />{toks.map((t, i) => <th key={i} className="r"><Link to={`/token/${t.address}`} className="tok" style={{ justifyContent: "flex-end" }}>
                  <i className="dot" style={{ background: SERIES[i] }} /><Avatar src={mk(t.address).image_url} label={t.token.symbol} size={16} />{t.token.symbol}</Link></th>)}</tr></thead>
                <tbody>
                  <tr><td className="small">Price (snapshot)</td>{rowsBy((t) => price(mk(t.address).price))}</tr>
                  <tr><td className="small">24h change (snapshot)</td>{toks.map((t, i) => <td key={i} className="r"><Change v={mk(t.address).price_change_h24} /></td>)}</tr>
                  <tr><td className="small">Liquidity (snapshot)</td>{rowsBy((t) => usd(mk(t.address).reserve_usd))}</tr>
                  <tr><td className="small">FDV (snapshot)</td>{rowsBy((t) => usd(mk(t.address).fdv_usd))}</tr>
                  <tr><td className="small">Behaviour group</td>{toks.map((t, i) => <td key={i} className="r small">{t.fingerprint?.cluster_label ?? "—"}</td>)}</tr>
                  <tr><td className="small">Assessment score</td>{rowsBy((t) => (t.assessment ? Math.round(t.assessment.score) : "—"))}</tr>
                  {Object.keys(DIM_NAMES).map((k) => <tr key={k}><td className="small muted">· {DIM_NAMES[k]}</td>{rowsBy((t) => { const p = t.assessment?.dimensions?.[k]?.percentile; return p == null ? "—" : Math.round(p); })}</tr>)}
                  <tr><td className="small">Active life</td>{rowsBy((t) => hours((t.survival?.activity_so_far ?? t.survival)?.duration_h ?? t.survival?.activity_so_far?.active_hours))}</tr>
                  <tr><td className="small">Similar launches that stopped</td>{rowsBy((t) => pct(t.fingerprint?.neighbour_outcomes?.dormant_share))}</tr>
                  {["log_volume", "active_share", "max_drawdown", "volatility"].map((k) => <tr key={k}><td className="small">{FEATURE_NAMES[k]}</td>{rowsBy((t) => num(t.features?.["6h"]?.[k], 3))}</tr>)}
                  <tr><td className="small">First-6h volume</td>{rowsBy((t) => usd(t.features?.["6h"]?.total_volume_usd))}</tr>
                  <tr><td className="small">Anomalies</td>{rowsBy((t) => t.n_anomalies)}</tr>
                </tbody></table></div>
            </Card>
          </div>
        </>)}
    </div>
  );
}
