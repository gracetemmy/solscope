import { useMemo } from "react";
import EChart, { EC, axis, hexA } from "./components/EChart";
import { type Any, NEUTRAL, SERIES, hours, pct } from "./lib";

const TICKS = [0, 0.25, 1, 3, 6, 12, 24, 48, 72, 120, 168];
const tickLabel = (h: number) => (h < 1 ? `${Math.round(h * 60)}m` : `${h}h`);

/** Kaplan–Meier curves on a square-root time axis (x = √h): most launches stop within minutes, so a
 *  linear axis would hide the drop. Colour follows the group's position in `order` (stable, never rank). */
export function KMChart({ km, maxH = 72, order, height = 260, showCI = true }:
  { km: Any; maxH?: number; order?: string[]; height?: number; showCI?: boolean }) {
  const option = useMemo(() => {
    if (!km?.groups?.length) return null;
    const grid: number[] = km.grid_h;
    const keep = grid.map((h, i) => [h, i] as const).filter(([h]) => h <= maxH);
    const groups = km.groups as Any[];
    const names = order ?? groups.map((g) => g.name);
    const color = (name: string) => {
      const i = names.indexOf(name);
      return name === "No meaningful early trading" || i < 0 ? NEUTRAL : SERIES[i % SERIES.length];
    };
    const single = groups.length === 1;
    const series: Any[] = [];
    if (showCI && single) {
      const g = groups[0];
      // confidence band drawn as a stacked pair: invisible lower bound + (upper − lower) filled
      series.push({ type: "line", step: "end", stack: "ci", symbol: "none", silent: true, lineStyle: { opacity: 0 },
        data: keep.map(([h, i]) => [Math.sqrt(h), g.ci_low[i]]), tooltip: { show: false } });
      series.push({ type: "line", step: "end", stack: "ci", symbol: "none", silent: true, lineStyle: { opacity: 0 },
        areaStyle: { color: hexA(color(g.name), 0.14) }, data: keep.map(([h, i]) => [Math.sqrt(h), g.ci_high[i] - g.ci_low[i]]),
        tooltip: { show: false } });
    }
    groups.forEach((g) => series.push({
      type: "line", name: g.name, step: "end", symbol: "none", showSymbol: false,
      lineStyle: { width: 2, color: color(g.name) }, itemStyle: { color: color(g.name) },
      emphasis: { focus: "series", lineStyle: { width: 3 } },
      areaStyle: single ? { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1,
        colorStops: [{ offset: 0, color: hexA(color(g.name), 0.16) }, { offset: 1, color: hexA(color(g.name), 0) }] } } : undefined,
      data: keep.map(([h, i]) => [Math.sqrt(h), g.survival[i], g.ci_low[i], g.ci_high[i], h]),
    }));
    return {
      grid: { left: 48, right: 18, top: 12, bottom: 30 },
      tooltip: { ...EC.tooltip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: "rgba(255,255,255,0.25)" } },
        formatter: (ps: Any[]) => {
          const rows = ps.filter((p) => p.seriesName && Array.isArray(p.data) && p.data.length >= 5);
          if (!rows.length) return "";
          const h = rows[0].data[4];
          return `<div style="color:${EC.text};font-size:11px;margin-bottom:4px">${hours(h)} after ${km.landmark ? "landmark" : "launch"}</div>` +
            rows.map((p) => `${p.marker} ${p.seriesName}: <b>${pct(p.data[1], 1)}</b>` +
              (single ? ` <span style="color:${EC.text}">(95% CI ${pct(p.data[2])}–${pct(p.data[3])})</span>` : "")).join("<br/>");
        } },
      xAxis: { type: "value", min: 0, max: Math.sqrt(maxH), ...axis({ splitLine: { show: false } }),
        axisLabel: { color: EC.text, fontSize: 11, fontFamily: EC.mono, customValues: TICKS.filter((t) => t <= maxH).map(Math.sqrt),
          formatter: (x: number) => tickLabel(Math.round(x * x * 100) / 100) } },
      yAxis: { type: "value", min: 0, max: 1, ...axis({ axisLine: { show: false } }),
        axisLabel: { color: EC.text, fontSize: 11, fontFamily: EC.mono, formatter: (v: number) => `${Math.round(v * 100)}%` } },
      series,
    };
  }, [km, maxH, order, showCI]);

  if (!option) return <div className="muted">Not enough launches in any group yet (each curve needs ≥ 10).</div>;
  const groups = km.groups as Any[];
  const names = order ?? groups.map((g: Any) => g.name);
  const color = (name: string) => {
    const i = names.indexOf(name);
    return name === "No meaningful early trading" || i < 0 ? NEUTRAL : SERIES[i % SERIES.length];
  };
  return (
    <>
      <EChart option={option} height={height} />
      {(groups.length > 1 || groups[0].name !== "All launches") && (
        <div className="legend">
          {groups.map((g: Any) => <span key={g.name}><i style={{ background: color(g.name) }} />{g.name} <span className="num">(n={g.n})</span></span>)}
          {km.dropped ? <span>groups with &lt; 10 launches not drawn</span> : null}
        </div>
      )}
    </>
  );
}

/** Horizontal percentile bar (0–100). */
export function PctBar({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) return <span className="muted small">no data</span>;
  return <div className="pbar" title={`${value.toFixed(0)}th percentile`}><div style={{ width: `${Math.max(2, value)}%` }} /></div>;
}

/** Diverging cell colour for z-scores: blue (below) ↔ neutral slate ↔ red (above). */
export function zColor(z: number) {
  const t = Math.max(-1, Math.min(1, z / 2));
  const mid = [44, 51, 61], blue = [79, 143, 240], red = [224, 93, 93];
  const to = t < 0 ? blue : red;
  const a = Math.abs(t);
  const c = mid.map((m, i) => Math.round(m + (to[i] - m) * a));
  return `rgb(${c.join(",")})`;
}
