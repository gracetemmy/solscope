/* Small interactive building blocks shared by every page. */
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { AnimatePresence, animate, motion, useReducedMotion } from "framer-motion";
import { DOWN, UP, pctSigned } from "../lib";

const SPRING = { type: "spring", stiffness: 420, damping: 36, mass: 0.7 } as const;

export function Segmented<T extends string>({ value, options, onChange, size = "md", disabled }: {
  value: T; options: { value: T; label: ReactNode; title?: string }[]; onChange: (v: T) => void; size?: "sm" | "md";
  disabled?: (v: T) => string | false;
}) {
  const id = useId();
  return (
    <div className={`seg ${size}`} role="radiogroup">
      {options.map((o) => {
        const why = disabled?.(o.value);
        const on = value === o.value;
        return (
          <button key={o.value} role="radio" aria-checked={on} className={on ? "on" : ""}
                  disabled={!!why} title={why || o.title} onClick={() => onChange(o.value)}>
            {on && <motion.i className="seg-ind" layoutId={`seg-${id}`} transition={SPRING} />}
            <span>{o.label}</span>
          </button>
        );
      })}
    </div>
  );
}

export function Tabs<T extends string>({ value, tabs, onChange }: {
  value: T; tabs: { value: T; label: ReactNode; badge?: ReactNode }[]; onChange: (v: T) => void;
}) {
  const id = useId();
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.value} role="tab" aria-selected={value === t.value} className={value === t.value ? "on" : ""}
                onClick={() => onChange(t.value)}>
          {t.label}{t.badge !== undefined && <span className="badge">{t.badge}</span>}
          {value === t.value && <motion.i className="tab-ind" layoutId={`tab-${id}`} transition={SPRING} />}
        </button>
      ))}
    </div>
  );
}

/** Sparkline with a soft gradient fill; the stroke draws itself on first render (skipped under reduced motion). */
export function Sparkline({ values, width = 96, height = 28, color, fill = true }:
  { values: (number | null)[]; width?: number; height?: number; color?: string; fill?: boolean }) {
  const gid = useId().replace(/:/g, "");
  const still = useReducedMotion();
  const vals = (values ?? []).filter((v): v is number => v !== null && Number.isFinite(v));
  if (vals.length < 2) return <span className="muted small">—</span>;
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const span = hi - lo || 1;
  const xs = (i: number) => (i / (vals.length - 1)) * (width - 2) + 1;
  const ys = (v: number) => height - 2 - ((v - lo) / span) * (height - 4);
  const d = vals.map((v, i) => `${i ? "L" : "M"}${xs(i).toFixed(1)},${ys(v).toFixed(1)}`).join("");
  const up = vals[vals.length - 1] >= vals[0];
  const c = color ?? (up ? UP : DOWN);
  return (
    <svg width={width} height={height} className="spark" aria-label={up ? "rising" : "falling"}>
      {fill && <defs><linearGradient id={gid} x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stopColor={c} stopOpacity={0.25} /><stop offset="1" stopColor={c} stopOpacity={0} /></linearGradient></defs>}
      {fill && <motion.path d={`${d}L${xs(vals.length - 1)},${height}L${xs(0)},${height}Z`} fill={`url(#${gid})`}
        initial={still ? false : { opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.6, delay: 0.3 }} />}
      <motion.path d={d} fill="none" stroke={c} strokeWidth={1.6} strokeLinejoin="round" strokeLinecap="round"
        initial={still ? false : { pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 0.9, ease: [0.22, 1, 0.36, 1] }} />
    </svg>
  );
}

/** Counts from the previous value to the new one; the final text is always the exact formatted value. */
export function AnimatedNumber({ value, format }: { value: number | null | undefined; format: (v: number) => string }) {
  const still = useReducedMotion();
  const ref = useRef<HTMLSpanElement>(null);
  const prev = useRef<number | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || value === null || value === undefined || !Number.isFinite(value)) return;
    const from = prev.current ?? (Math.abs(value) >= 1 ? 0 : value);
    prev.current = value;
    if (still || from === value) { el.textContent = format(value); return; }
    const ctl = animate(from, value, { duration: 0.9, ease: [0.22, 1, 0.36, 1],
      onUpdate: (v) => { el.textContent = format(v); }, onComplete: () => { el.textContent = format(value); } });
    return () => ctl.stop();
  }, [value, format, still]);
  if (value === null || value === undefined || !Number.isFinite(value)) return <span>—</span>;
  return <span ref={ref}>{format(value)}</span>;
}

/** Section that fades/slides in when it first scrolls into view; children can be staggered with `delay`. */
export function Reveal({ children, delay = 0, className, as = "div" }:
  { children: ReactNode; delay?: number; className?: string; as?: "div" | "section" }) {
  const M = as === "section" ? motion.section : motion.div;
  return (
    <M className={className} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }}
       transition={{ duration: 0.5, delay, ease: [0.22, 1, 0.36, 1] }}>{children}</M>
  );
}

export function Change({ v, digits = 2 }: { v: number | null | undefined; digits?: number }) {
  if (v === null || v === undefined || !Number.isFinite(v)) return <span className="muted">—</span>;
  if (Math.abs(v) < 0.5 * 10 ** -digits) return <span className="chg muted">{(0).toFixed(digits)}%</span>;
  return <span className={`chg ${v >= 0 ? "up" : "down"}`}>{v >= 0 ? "▲" : "▼"} {pctSigned(Math.abs(v), digits).replace("+", "")}</span>;
}

export function Avatar({ src, label, size = 22 }: { src?: string | null; label?: string | null; size?: number }) {
  const [bad, setBad] = useState(false);
  useEffect(() => setBad(false), [src]);
  if (src && !bad) return <img className="avatar" src={src} width={size} height={size} alt="" loading="lazy" onError={() => setBad(true)} />;
  return <span className="avatar ph" style={{ width: size, height: size, fontSize: size * 0.42 }}>{(label ?? "?").slice(0, 2).toUpperCase()}</span>;
}

export function Drawer({ open, onClose, title, children, width = 560 }: {
  open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; width?: number;
}) {
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [open, onClose]);
  return (
    <AnimatePresence>
      {open && <motion.div key="scrim" className="drawer-scrim" onClick={onClose}
                           initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.2 }} />}
      {open && (
        <motion.aside key="drawer" className="drawer" style={{ width }} role="dialog" aria-modal="true"
                      initial={{ x: "100%" }} animate={{ x: 0 }} exit={{ x: "100%" }} transition={{ type: "spring", stiffness: 380, damping: 40 }}>
          <div className="drawer-head"><div className="drawer-title">{title}</div>
            <button className="ghost" onClick={onClose} aria-label="Close">✕</button></div>
          <div className="drawer-body">{children}</div>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}
export function Pager({ page, size, total, onPage, onSize, sizes = [10, 25, 50, 100] }: {
  page: number; size: number; total: number; onPage: (p: number) => void; onSize?: (s: number) => void; sizes?: number[];
}) {
  const pages = Math.max(1, Math.ceil(total / size));
  const from = total ? (page - 1) * size + 1 : 0, to = Math.min(total, page * size);
  return (
    <div className="pager">
      <span className="muted small">{from.toLocaleString()}–{to.toLocaleString()} of {total.toLocaleString()}</span>
      {onSize && (
        <label className="small muted">Rows&nbsp;
          <select value={size} onChange={(e) => onSize(Number(e.target.value))}>
            {sizes.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
      )}
      <div className="pager-btns">
        <button disabled={page <= 1} onClick={() => onPage(1)} aria-label="First page">«</button>
        <button disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">‹</button>
        <span className="num small">{page} / {pages}</span>
        <button disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page">›</button>
        <button disabled={page >= pages} onClick={() => onPage(pages)} aria-label="Last page">»</button>
      </div>
    </div>
  );
}

export function SortTh({ k, label, sort, desc, onSort, right, title }: {
  k: string; label: ReactNode; sort: string; desc: boolean; onSort: (k: string, desc: boolean) => void; right?: boolean; title?: string;
}) {
  const on = sort === k;
  return (
    <th className={`sortable ${right ? "r" : ""} ${on ? "on" : ""}`} title={title} aria-sort={on ? (desc ? "descending" : "ascending") : "none"}
        onClick={() => onSort(k, on ? !desc : true)}>
      {label}<span className="arrow">{on ? (desc ? "▼" : "▲") : "↕"}</span>
    </th>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><div className="empty-title">{title}</div>{children && <div className="muted small">{children}</div>}</div>;
}

export function Skeleton({ h = 200 }: { h?: number }) { return <div className="skeleton" style={{ height: h }} />; }

export function Source({ s, asOf }: { s?: string; asOf?: string | null }) {
  if (!s) return null;
  const live = s === "coingecko_live";
  return (
    <span className={`src ${live ? "live" : ""}`} title={live ? "Fetched from the CoinGecko on-chain API for this view (cached up to 60 s)" : "Read from SOLSCOPE's database"}>
      <i />{live ? "CoinGecko · live" : "Stored snapshot"}{asOf ? ` · ${asOf.replace("T", " ").slice(0, 16)} UTC` : ""}
    </span>
  );
}
