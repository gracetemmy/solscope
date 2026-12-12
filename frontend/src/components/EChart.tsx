/* Thin React wrapper around Apache ECharts (modular build, canvas renderer, SOLSCOPE dark theme). */
import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, EffectScatterChart, HeatmapChart, LineChart, PieChart, RadarChart, ScatterChart } from "echarts/charts";
import {
  DataZoomComponent, GridComponent, LegendComponent, MarkAreaComponent, MarkLineComponent, MarkPointComponent,
  TooltipComponent, VisualMapComponent, ToolboxComponent, BrushComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";

echarts.use([BarChart, EffectScatterChart, HeatmapChart, LineChart, PieChart, RadarChart, ScatterChart, DataZoomComponent, GridComponent,
  LegendComponent, MarkAreaComponent, MarkLineComponent, MarkPointComponent, TooltipComponent, VisualMapComponent,
  ToolboxComponent, BrushComponent, CanvasRenderer]);

const SANS = "'Inter Variable', Inter, system-ui, sans-serif";
const MONO = "'JetBrains Mono Variable', ui-monospace, Consolas, monospace";

export const EC = {
  text: "#9ba6b3", ink: "#e8edf2", dim: "#6c7784", grid: "rgba(255,255,255,0.055)", axis: "rgba(255,255,255,0.12)",
  surface: "#161b22", sans: SANS, mono: MONO,
  tooltip: {
    backgroundColor: "rgba(22,27,34,0.96)", borderColor: "rgba(255,255,255,0.12)", borderWidth: 1, padding: [10, 12],
    textStyle: { color: "#e8edf2", fontSize: 12.5, fontFamily: SANS },
    extraCssText: "box-shadow: 0 12px 32px rgba(0,0,0,.45); border-radius: 10px;",
  },
  /** slider styled to the surface; pass extra keys to override */
  slider: (extra: object = {}) => ({
    type: "slider", height: 16, bottom: 8, borderColor: "transparent", backgroundColor: "rgba(255,255,255,0.03)",
    fillerColor: "rgba(31,184,137,0.12)", handleStyle: { color: "#252c36", borderColor: "rgba(255,255,255,0.25)" },
    moveHandleStyle: { color: "#252c36" }, textStyle: { color: "#6c7784", fontSize: 10 },
    dataBackground: { lineStyle: { color: "rgba(255,255,255,0.18)" }, areaStyle: { color: "rgba(255,255,255,0.05)" } },
    selectedDataBackground: { lineStyle: { color: "#1fb889" }, areaStyle: { color: "rgba(31,184,137,0.15)" } }, ...extra,
  }),
};

export const axis = (extra: object = {}) => ({
  axisLine: { lineStyle: { color: EC.axis } }, axisTick: { show: false },
  axisLabel: { color: EC.text, fontSize: 11, fontFamily: MONO },
  splitLine: { lineStyle: { color: EC.grid } }, nameTextStyle: { color: EC.dim, fontSize: 11 }, ...extra,
});

/** vertical gradient for area fills: colour at the top fading to transparent at the baseline */
export const fade = (hex: string, top = 0.28, bottom = 0) => ({
  type: "linear", x: 0, y: 0, x2: 0, y2: 1,
  colorStops: [{ offset: 0, color: hexA(hex, top) }, { offset: 1, color: hexA(hex, bottom) }],
});
export function hexA(hex: string, a: number) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

export const reducedMotion = () =>
  typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Handler = (p: any) => void;

export default function EChart({ option, height = 300, onClick, events, className, merge = false }: {
  option: object; height?: number; onClick?: Handler; events?: Record<string, Handler>; className?: string;
  /** merge into the existing chart so series with stable ids morph to the new data instead of being redrawn */
  merge?: boolean;
}) {
  const el = useRef<HTMLDivElement>(null);
  const inst = useRef<echarts.ECharts | null>(null);
  const handlers = useRef({ onClick, events });
  handlers.current = { onClick, events };

  useEffect(() => {
    if (!el.current) return;
    const c = echarts.init(el.current, undefined, { renderer: "canvas" });
    inst.current = c;
    c.on("click", (p) => handlers.current.onClick?.(p));
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el.current);
    return () => { ro.disconnect(); c.dispose(); inst.current = null; };
  }, []);

  useEffect(() => {
    const c = inst.current;
    if (!c) return;
    const still = reducedMotion();
    c.setOption({
      useUTC: true, // every time on the site is labelled UTC, so time axes must be too
      backgroundColor: "transparent", textStyle: { fontFamily: SANS },
      // progressive first draw (lines sweep in, bars grow with a stagger); updates ease between states
      animation: !still, animationDuration: 900, animationEasing: "cubicOut",
      animationDelay: (i: number) => Math.min(i * 6, 400),
      animationDurationUpdate: 450, animationEasingUpdate: "cubicInOut",
      ...option,
    }, merge ? { replaceMerge: ["series", "xAxis", "yAxis", "dataZoom"] } : { notMerge: true });
    const evs = handlers.current.events ?? {};
    Object.keys(evs).forEach((k) => { c.off(k); c.on(k, (p) => handlers.current.events?.[k]?.(p)); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [option]);

  return <div ref={el} className={`ec ${className ?? ""}`} style={{ width: "100%", height }} />;
}
