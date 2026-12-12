/* The token page's market chart: timeframe, metric and chart-type controls wired to real data, with period stats. */
import { useMemo, useRef, useState } from "react";
import PriceChart, { type Candle, type Kind, type Metric } from "./PriceChart";
import { Segmented, Source, Empty, Skeleton } from "./ui";
import { type Any, DOWN, UP, price, usd, pctSigned, useApi } from "../lib";

const NO_CANDLES: Candle[] = [];
const TFS = ["1h", "24h", "7d", "14d", "30d", "90d", "1y", "all"] as const;
type TF = typeof TFS[number];
const TF_HOURS: Record<string, number> = { "1h": 1, "24h": 24, "7d": 168, "14d": 336, "30d": 720, "90d": 2160, "1y": 8760 };

export default function MarketChart({ address, market, height = 420, defaultTf = "7d", defaultMetric = "price", compact = false }: {
  address: string; market: Any | null; height?: number; defaultTf?: TF; defaultMetric?: Metric; compact?: boolean;
}) {
  const [tf, setTf] = useState<TF>(defaultTf);
  const [metric, setMetric] = useState<Metric>(defaultMetric);
  const [kind, setKind] = useState<Kind>("area");
  const reset = useRef<() => void>(() => {});
  const { data, error, loading } = useApi<Any>(metric === "liquidity" ? null : `/api/token/${address}/chart?tf=${tf}`);
  const ageH: number = market?.age_h ?? data?.age_h ?? 1e9;

  // a timeframe is redundant once a shorter one already covers the token's whole life
  const firstCovering = TFS.find((t) => t !== "all" && TF_HOURS[t] >= ageH);
  const disabled = (t: TF) => {
    if (t === "all" || !firstCovering) return false;
    return TF_HOURS[t] > TF_HOURS[firstCovering] ? `Token is ${(ageH / 24).toFixed(1)} days old: ${firstCovering.toUpperCase()} already shows its full history` : false;
  };

  const price0 = market?.price_usd;
  const mult = market?.market_cap_usd && price0 ? market.market_cap_usd / price0
    : market?.total_supply ? market.total_supply : market?.fdv_usd && price0 ? market.fdv_usd / price0 : null;
  const capLabel = market?.market_cap_usd ? "Market cap" : "FDV";

  const liq = useMemo(() => {
    const s = (market?.liquidity_series ?? []) as Any[];
    const span = tf === "all" ? Infinity : TF_HOURS[tf] * 3600;
    const now = Date.now() / 1000;
    return s.filter((p) => p.reserve_usd != null && !p.superseded && now - p.t <= span).map((p) => ({ t: p.t, v: p.reserve_usd }));
  }, [market, tf]);

  const candles: Candle[] = data?.candles ?? NO_CANDLES;
  const stats = useMemo(() => {
    if (metric === "liquidity") {
      if (!liq.length) return null;
      const vals = liq.map((p) => p.v);
      return { cur: vals[vals.length - 1], hi: Math.max(...vals), lo: Math.min(...vals),
        chg: (vals[vals.length - 1] / vals[0] - 1) * 100, vol: null as number | null };
    }
    if (!candles.length) return null;
    const k = metric === "fdv" ? (mult ?? 1) : 1;
    const hi = Math.max(...candles.map((c) => c.h ?? c.c ?? 0)) * k;
    const lo = Math.min(...candles.map((c) => c.l ?? c.c ?? Infinity)) * k;
    const firstO = (candles[0].o ?? candles[0].c ?? 0) * k, last = (candles[candles.length - 1].c ?? 0) * k;
    return { cur: last, hi, lo, chg: firstO ? (last / firstO - 1) * 100 : null, vol: candles.reduce((s, c) => s + (c.v ?? 0), 0) };
  }, [candles, metric, mult, liq]);

  const money = metric !== "price";
  const fmt = (v: number | null | undefined) => (v == null ? "—" : money ? usd(v, 2) : price(v));
  const metricOpts = [
    { value: "price" as Metric, label: "Price" },
    { value: "fdv" as Metric, label: capLabel, title: mult ? `${capLabel} = price × ${market?.market_cap_usd ? "circulating" : "total"} supply reported by CoinGecko` : "Supply not available" },
    { value: "volume" as Metric, label: "Volume" },
    { value: "liquidity" as Metric, label: "Liquidity", title: "SOLSCOPE snapshots of pool liquidity (CoinGecko provides no liquidity history)" },
  ];

  return (
    <div className="mchart">
      <div className="mchart-bar">
        <Segmented size="sm" value={metric} onChange={(m) => { setMetric(m); if (m === "liquidity" && kind === "candle") setKind("area"); }}
                   options={metricOpts} disabled={(m) => (m === "fdv" && !mult ? "Supply not available from CoinGecko" : false)} />
        {metric !== "volume" && <Segmented size="sm" value={kind} onChange={setKind} options={[
          { value: "line" as Kind, label: "Line" }, { value: "area" as Kind, label: "Area" }, { value: "candle" as Kind, label: "Candles" }]}
                   disabled={(k) => (k === "candle" && metric === "liquidity" ? "Liquidity snapshots have no OHLC" : false)} />}
        <div className="spacer" />
        <Segmented size="sm" value={tf} onChange={setTf} disabled={disabled}
                   options={TFS.map((t) => ({ value: t, label: t.toUpperCase() }))} />
        <button className="chip" onClick={() => reset.current()} title="Reset zoom and pan">⟲ Reset</button>
      </div>

      {!compact && (
        <div className="mstats">
          <div><span>{metric === "liquidity" ? "Latest liquidity" : metric === "volume" ? "Last close" : `Current ${metric === "fdv" ? capLabel : "price"}`}</span>
            <b>{metric === "volume" ? price(candles[candles.length - 1]?.c) : fmt(stats?.cur)}</b></div>
          <div><span>Period high</span><b>{metric === "volume" ? price(stats?.hi) : fmt(stats?.hi)}</b></div>
          <div><span>Period low</span><b>{metric === "volume" ? price(stats?.lo) : fmt(stats?.lo)}</b></div>
          <div><span>Period change</span><b style={{ color: stats?.chg == null ? undefined : stats.chg >= 0 ? UP : DOWN }}>{pctSigned(stats?.chg ?? null)}</b></div>
          <div><span>Period volume</span><b>{stats?.vol == null ? "—" : usd(stats.vol)}</b></div>
          <div className="src-cell">{metric === "liquidity" ? <Source s="stored" /> : <Source s={data?.source} />}
            {data && metric !== "liquidity" && <span className="muted small">{data.resolution_min >= 1440 ? "1-day" : data.resolution_min >= 60 ? `${data.resolution_min / 60}-hour` : `${data.resolution_min}-min`} candles</span>}</div>
        </div>
      )}

      {metric === "liquidity" ? (
        liq.length < 2 ? <Empty title="No liquidity history for this token in this window">
          CoinGecko does not publish historical liquidity. SOLSCOPE records it only for pools in its live panel,
          by taking snapshots on a schedule. {liq.length === 1 ? "One snapshot exists." : ""}</Empty>
          : <PriceChart candles={NO_CANDLES} liquidity={liq} metric="liquidity" kind={kind} height={height} resolutionMin={60}
                        onReady={(a) => (reset.current = a.reset)} />
      ) : error ? <Empty title="Chart data could not be loaded">{error}</Empty>
        : loading && !data ? <Skeleton h={height} />
        : !candles.length ? <Empty title="No trades in this window">{data?.note}</Empty>
        : <PriceChart live={data?.source === "coingecko_live"} candles={candles} metric={metric} kind={metric === "volume" ? "line" : kind} multiplier={mult ?? 1}
                      height={height} resolutionMin={data.resolution_min} onReady={(a) => (reset.current = a.reset)} />}
      <div className="mchart-foot muted small">
        Scroll to zoom · drag to pan · hover for exact values{data?.error ? ` · CoinGecko unavailable, showing stored candles (${data.error})` : ""}
      </div>
    </div>
  );
}
