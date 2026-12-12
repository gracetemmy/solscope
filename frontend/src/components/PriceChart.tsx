/* Financial chart built on TradingView Lightweight Charts: price / FDV / volume / liquidity, line / area / candles,
   crosshair tooltip, wheel zoom, drag pan, reset, log scale, volume pane. */
import { useEffect, useMemo, useRef, useState } from "react";
import {
  AreaSeries, CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LastPriceAnimationMode, LineSeries, LineType,
  PriceScaleMode, createChart, createSeriesMarkers, type AutoscaleInfo,
  type IChartApi, type ISeriesApi, type MouseEventParams, type SeriesType, type Time, type UTCTimestamp,
} from "lightweight-charts";
import { UP, DOWN, price as fmtPrice, usd, pctSigned } from "../lib";
import { hexA, reducedMotion } from "./EChart";

export type Candle = { t: number; o: number | null; h: number | null; l: number | null; c: number | null; v: number | null };
export type Metric = "price" | "fdv" | "volume" | "liquidity";
export type Kind = "line" | "area" | "candle";

const GRID = "rgba(255,255,255,0.045)", AXIS = "rgba(255,255,255,0.10)", TEXT = "#9ba6b3";
const TEAL = "#2aa7b0", BLUE = "#4f8ff0";
const REVEAL_MS = 750;
// stable defaults: a fresh [] per render would rebuild the chart on every hover and reset zoom
const NO_LIQ: { t: number; v: number }[] = [];
const NO_MARKERS: number[] = [];

function fmtTime(t: number, resMin: number) {
  const d = new Date(t * 1000);
  const iso = d.toISOString();
  return resMin >= 1440 ? iso.slice(0, 10) + " UTC" : iso.slice(0, 10) + " " + iso.slice(11, 16) + " UTC";
}

export default function PriceChart({ candles, metric, kind, multiplier = 1, liquidity = NO_LIQ, resolutionMin = 15,
  height = 420, markers = NO_MARKERS, onReady, live = false }: {
  candles: Candle[]; metric: Metric; kind: Kind; multiplier?: number; liquidity?: { t: number; v: number }[];
  resolutionMin?: number; height?: number; markers?: number[]; onReady?: (api: { reset: () => void }) => void;
  /** true only when the candles were just fetched live: then the latest point pulses (no values are ever simulated) */
  live?: boolean;
}) {
  const el = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const [log, setLog] = useState(false);
  const [tip, setTip] = useState<null | { x: number; y: number; rows: [string, string, string?][]; title: string }>(null);

  // series data for the chosen metric
  const data = useMemo(() => {
    if (metric === "liquidity") return liquidity.map((p) => ({ time: p.t as UTCTimestamp, value: p.v }));
    const k = metric === "fdv" ? multiplier : 1;
    return candles.filter((c) => c.c !== null).map((c) => ({
      time: c.t as UTCTimestamp, open: (c.o ?? c.c!) * k, high: (c.h ?? c.c!) * k, low: (c.l ?? c.c!) * k,
      close: c.c! * k, value: metric === "volume" ? (c.v ?? 0) : c.c! * k, vol: c.v ?? 0,
    }));
  }, [candles, metric, multiplier, liquidity]);

  const first = data.length ? (data[0] as { value: number }).value : null;
  const last = data.length ? (data[data.length - 1] as { value: number }).value : null;
  const up = first !== null && last !== null ? last >= first : true;

  useEffect(() => {
    if (!el.current) return;
    const money = metric !== "price";
    const fmt = (v: number) => (money ? usd(v, 2) : fmtPrice(v));
    const chart = createChart(el.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: TEXT, fontSize: 11,
        fontFamily: "'JetBrains Mono Variable', ui-monospace, Consolas, monospace", attributionLogo: false,
        panes: { separatorColor: AXIS, separatorHoverColor: AXIS, enableResize: false } },
      grid: { vertLines: { color: GRID }, horzLines: { color: GRID } },
      crosshair: { mode: CrosshairMode.Normal, vertLine: { color: "rgba(255,255,255,0.28)", style: 3, labelBackgroundColor: "#252c36" },
        horzLine: { color: "rgba(255,255,255,0.28)", style: 3, labelBackgroundColor: "#252c36" } },
      rightPriceScale: { borderColor: AXIS, mode: log ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal,
        scaleMargins: { top: 0.12, bottom: 0.08 } },
      timeScale: { borderColor: AXIS, timeVisible: resolutionMin < 1440, secondsVisible: false, rightOffset: 4 },
      localization: { timeFormatter: (t: Time) => fmtTime(t as number, resolutionMin) },  // prices use each series' own format
      handleScroll: { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: true },
    });
    chartRef.current = chart;
    const pf = { type: "custom" as const, formatter: fmt, minMove: 1e-12 };
    // price follows period direction (emerald up, muted red down); FDV is teal; liquidity is blue
    const line = metric === "fdv" ? TEAL : metric === "liquidity" ? BLUE : up ? UP : DOWN;
    const still = reducedMotion();
    // no continuous pulse: the chart is rebuilt per dataset, so there is never a genuinely new point to announce here
    const pulse = still || !live ? LastPriceAnimationMode.Disabled : LastPriceAnimationMode.OnDataUpdate;
    // progressive reveal: while points are drawn in, the y-range is pinned to the full period so the axis doesn't jump
    let revealing = !still && data.length > 3;
    const vals = (kind === "candle" ? data.map((d: any) => [d.low ?? d.value, d.high ?? d.value]).flat() : data.map((d: any) => d.value))
      .filter((v: number) => Number.isFinite(v));
    const full: AutoscaleInfo = { priceRange: { minValue: Math.min(...vals), maxValue: Math.max(...vals) } };
    const pin = (orig: () => AutoscaleInfo | null) => (revealing && kind !== "line" && metric !== "volume" ? full : orig());
    const pinV = (orig: () => AutoscaleInfo | null) => {
      const r = orig(); if (!revealing || !r) return r;
      const mx = Math.max(...data.map((d: any) => d.vol ?? 0)); return { priceRange: { minValue: 0, maxValue: mx } };
    };
    let main: ISeriesApi<SeriesType>;
    let rows: any[];
    if (metric === "volume") {
      main = chart.addSeries(HistogramSeries, { priceFormat: pf, color: BLUE, autoscaleInfoProvider: pinV });
      rows = data.map((d: any) => ({ time: d.time, value: d.vol ?? d.value,
        color: d.close >= d.open ? hexA(UP, 0.7) : hexA(DOWN, 0.65) }));
    } else if (kind === "candle" && metric !== "liquidity") {
      main = chart.addSeries(CandlestickSeries, { priceFormat: pf, upColor: UP, downColor: DOWN, borderVisible: false,
        wickUpColor: hexA(UP, 0.8), wickDownColor: hexA(DOWN, 0.8), autoscaleInfoProvider: pin });
      rows = data.map((d: any) => ({ time: d.time, open: d.open, high: d.high, low: d.low, close: d.close }));
    } else if (kind === "area") {
      main = chart.addSeries(AreaSeries, { priceFormat: pf, lineColor: line, lineWidth: 2, lineType: LineType.Simple,
        topColor: hexA(line, 0.32), bottomColor: hexA(line, 0.0), lastPriceAnimation: pulse, autoscaleInfoProvider: pin,
        crosshairMarkerRadius: 5, crosshairMarkerBorderColor: "#161b22", crosshairMarkerBorderWidth: 2 });
      rows = data.map((d: any) => ({ time: d.time, value: d.value }));
    } else {
      main = chart.addSeries(LineSeries, { priceFormat: pf, color: line, lineWidth: 2, lastPriceAnimation: pulse,
        crosshairMarkerRadius: 5, crosshairMarkerBorderColor: "#161b22", crosshairMarkerBorderWidth: 2,
        autoscaleInfoProvider: (orig: () => AutoscaleInfo | null) => (revealing ? full : orig()) });
      rows = data.map((d: any) => ({ time: d.time, value: d.value }));
    }
    // volume pane beneath price / FDV (separate pane: never a second axis on the same plot)
    let volSeries: ISeriesApi<SeriesType> | null = null;
    let volRows: any[] = [];
    if (metric === "price" || metric === "fdv") {
      volSeries = chart.addSeries(HistogramSeries, { priceFormat: { type: "custom", formatter: (v: number) => usd(v), minMove: 0.01 },
        priceLineVisible: false, lastValueVisible: false, autoscaleInfoProvider: pinV }, 1);
      volRows = data.map((d: any) => ({ time: d.time, value: d.vol,
        color: d.close >= d.open ? hexA(UP, 0.45) : hexA(DOWN, 0.42) }));
      try { chart.panes()[1].setHeight(Math.round(height * 0.2)); } catch { /* older API */ }
    }
    main.setData(rows);
    volSeries?.setData(volRows);
    // explicit full range: fitContent() measures the container, which may not have its final width yet
    const range = { from: -0.5, to: rows.length - 0.5 + Math.max(0.5, rows.length * 0.03) };
    const fit = () => chart.timeScale().setVisibleLogicalRange(range);
    fit();
    const addMarkers = () => {
      if (markers.length) {
        createSeriesMarkers(main, markers.map((t) => ({ time: t as UTCTimestamp, position: "aboveBar" as const,
          color: "#f0b429", shape: "arrowDown" as const, text: "flagged" })));
      }
    };
    let raf = 0;
    if (revealing) {
      // draw the series in from left to right with the full time range already laid out
      const t0 = performance.now();
      const step = (now: number) => {
        const k = Math.min(1, (now - t0) / REVEAL_MS);
        const e = 1 - Math.pow(1 - k, 3);
        const n = Math.max(2, Math.ceil(rows.length * e));
        main.setData(rows.slice(0, n));
        volSeries?.setData(volRows.slice(0, n));
        fit();
        if (k < 1) raf = requestAnimationFrame(step);
        else {
          revealing = false; main.setData(rows); volSeries?.setData(volRows);
          chart.priceScale("right").applyOptions({ autoScale: true });
          fit(); addMarkers();
        }
      };
      main.setData(rows.slice(0, 2)); volSeries?.setData(volRows.slice(0, 2));
      fit();
      raf = requestAnimationFrame(step);
    } else { addMarkers(); raf = requestAnimationFrame(fit); }
    const idx = new Map<number, number>(data.map((d: any, i) => [d.time as number, i]));
    const onMove = (p: MouseEventParams) => {
      if (!p.time || !p.point || p.point.x < 0 || p.point.y < 0) { setTip(null); return; }
      const i = idx.get(p.time as number);
      if (i === undefined) { setTip(null); return; }
      const d: any = data[i];
      const prev: any = i > 0 ? data[i - 1] : null;
      const rows: [string, string, string?][] = [];
      if (metric === "liquidity") {
        rows.push(["Liquidity", usd(d.value, 0)]);
        if (prev) rows.push(["vs previous snapshot", pctSigned((d.value / prev.value - 1) * 100), d.value >= prev.value ? "up" : "down"]);
      } else if (metric === "volume") {
        rows.push(["Volume", usd(d.vol, 0)], ["Close price", fmtPrice(d.close)]);
      } else {
        const label = metric === "fdv" ? "FDV" : "Price";
        if (kind === "candle") rows.push(["Open", fmt(d.open)], ["High", fmt(d.high)], ["Low", fmt(d.low)], ["Close", fmt(d.close)]);
        else rows.push([label, fmt(d.close)]);
        rows.push(["Volume", usd(d.vol, 0)]);
        if (prev) rows.push(["vs previous candle", pctSigned((d.close / prev.close - 1) * 100), d.close >= prev.close ? "up" : "down"]);
        if (first) rows.push(["vs period start", pctSigned((d.close / first - 1) * 100), d.close >= first ? "up" : "down"]);
      }
      const w = el.current?.clientWidth ?? 600;
      setTip({ x: p.point.x > w - 220 ? p.point.x - 210 : p.point.x + 16, y: 10, rows, title: fmtTime(p.time as number, resolutionMin) });
    };
    chart.subscribeCrosshairMove(onMove);
    onReady?.({ reset: () => { fit(); chart.priceScale("right").applyOptions({ autoScale: true }); } });
    return () => { cancelAnimationFrame(raf); chart.unsubscribeCrosshairMove(onMove); chart.remove(); chartRef.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, metric, kind, log, resolutionMin, height, markers.join(","), live]);

  return (
    <div className="pchart pchart-fade" style={{ height }}>
      <div ref={el} style={{ position: "absolute", inset: 0 }} />
      {tip && (
        <div className="pchart-tip" style={{ left: tip.x, top: tip.y }}>
          <div className="t">{tip.title}</div>
          {tip.rows.map(([k, v, dir]) => (
            <div key={k} className="row"><span>{k}</span><b className={dir ?? ""}>{v}</b></div>
          ))}
        </div>
      )}
      {metric !== "volume" && (
        <button className={`chip log ${log ? "on" : ""}`} onClick={() => setLog(!log)} title="Logarithmic price scale">LOG</button>
      )}
    </div>
  );
}
