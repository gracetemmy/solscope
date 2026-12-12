/* Shared API client, formatting and small UI components. */
import { useEffect, useState, type ReactNode } from "react";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Any = any;

const API = import.meta.env.VITE_API_URL ?? "";

// Short-lived cache for GETs so the shell status bar and pages share one request.
const cache = new Map<string, { t: number; p: Promise<Any> }>();
const CACHE_MS = 60_000;

export function api<T = Any>(path: string, init?: RequestInit): Promise<T> {
  const cacheable = !init?.method || init.method === "GET";
  if (!cacheable || path.includes("live=true")) return request<T>(path, init);
  const hit = cache.get(path);
  if (hit && Date.now() - hit.t < CACHE_MS) return hit.p;
  const p = request<T>(path, init).catch((e) => { cache.delete(path); throw e; });
  cache.set(path, { t: Date.now(), p });
  return p;
}

/** uncached GET (polling) */
export const apiFresh = <T = Any>(path: string) => request<T>(path);

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API}${path}`, init);
  if (!r.ok) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail ?? msg; } catch { /* ignore */ }
    throw new Error(msg);
  }
  return r.json();
}

export function useApi<T = Any>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!path) return;
    let live = true;
    setLoading(true); setError(null);
    api<T>(path).then(d => { if (live) setData(d); }).catch(e => { if (live) setError(String(e.message ?? e)); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [path]);
  return { data, error, loading };
}

/** Fetch now and then every `ms`, bypassing the GET cache; keeps the last good data while refreshing or on error. */
export function usePoll<T = Any>(path: string | null, ms: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!path) return;
    let live = true;
    setData(null);
    const load = () => {
      setLoading(true);
      request<T>(path).then((d) => { if (live) { setData(d); setError(null); } })
        .catch((e) => { if (live) setError(String(e.message ?? e)); })
        .finally(() => { if (live) setLoading(false); });
    };
    load();
    const t = setInterval(load, ms);
    return () => { live = false; clearInterval(t); };
  }, [path, ms]);
  return { data, error, loading };
}

// ---------------------------------------------------------------- formatting
export const usd = (v: number | null | undefined, digits = 0) => {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const a = Math.abs(v);
  if (a >= 1e9) return `$${(v / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `$${(v / 1e6).toFixed(2)}M`;
  if (a >= 1e4) return `$${(v / 1e3).toFixed(1)}K`;
  if (a > 0 && a < 1) return `$${v.toPrecision(2)}`;
  return `$${v.toLocaleString(undefined, { maximumFractionDigits: digits })}`;
};
export const price = (v: number | null | undefined) =>
  v === null || v === undefined || !Number.isFinite(v) ? "—" : Math.abs(v) < 1e-15 ? "$0" : v >= 1000 ? `$${v.toLocaleString(undefined, { maximumFractionDigits: 2 })}` : v >= 1 ? `$${v.toFixed(4)}` : `$${v.toPrecision(3)}`;
export const pct = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : `${(v * 100).toFixed(digits)}%`;
export const num = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? "—" : v.toLocaleString(undefined, { maximumFractionDigits: digits });
export const hours = (h: number | null | undefined) => {
  if (h === null || h === undefined) return "—";
  if (h < 1) return `${Math.round(h * 60)} min`;
  if (h < 48) return `${h.toFixed(1)} h`;
  return `${(h / 24).toFixed(1)} d`;
};
export const short = (a?: string | null, n = 4) => (a ? `${a.slice(0, n)}…${a.slice(-n)}` : "—");
export const when = (iso?: string | null) => {
  if (!iso) return "—";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");
  return d.toISOString().replace("T", " ").slice(0, 16) + " UTC";
};

// ---------------------------------------------------------------- categorical colours (fixed order, dark mode)
export const SERIES = ["#1fb889", "#4f8ff0", "#d48b22", "#a07cf0", "#e2668f", "#2aa7b0"];
export const NEUTRAL = "#8b96a3";
export const CHART = { grid: "rgba(255,255,255,0.055)", axis: "rgba(255,255,255,0.12)", text: "#9ba6b3", ink: "#e8edf2", surface: "#161b22" };

// ---------------------------------------------------------------- components
export function Card({ title, sub, right, children, className = "" }:
  { title?: ReactNode; sub?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <div className={`card ${className}`}>
      {(title || right) && <div className="card-head"><h2>{title}</h2>{right}</div>}
      {sub && <div className="card-sub">{sub}</div>}
      {children}
    </div>
  );
}

export function Tile({ label, value, foot, tag }: { label: string; value: ReactNode; foot?: ReactNode; tag?: ReactNode }) {
  return (
    <div className="card tile">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {foot && <div className="foot">{foot}</div>}
      {tag && <div style={{ marginTop: 6 }}>{tag}</div>}
    </div>
  );
}

type Prov = "cg" | "obs" | "derived" | "model" | "rpc";
const PROV_LABEL: Record<Prov, string> = {
  cg: "CoinGecko data", obs: "SOLSCOPE observation", derived: "Derived metric", model: "Model output", rpc: "Solana RPC",
};
export const Tag = ({ k, children }: { k: Prov; children?: ReactNode }) =>
  <span className={`tag ${k}`} title={PROV_LABEL[k]}>{children ?? PROV_LABEL[k]}</span>;

export function Status({ kind, children }: { kind: "good" | "warning" | "serious" | "critical" | "neutral"; children: ReactNode }) {
  const color = kind === "neutral" ? NEUTRAL : `var(--${kind})`;
  const icon = { good: "✓", warning: "!", serious: "▲", critical: "✕", neutral: "•" }[kind];
  return <span className="status"><span aria-hidden style={{ color, fontWeight: 700 }}>{icon}</span>{children}</span>;
}

export const Loading = ({ what = "Loading" }: { what?: string }) => <div className="loading">{what}…</div>;
export const ErrorBox = ({ error }: { error: string }) => <div className="card error">Could not load: {error}</div>;

export function ChartTip({ active, payload, label, labelFmt, fmt }: Any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="tt">
      <div className="t">{labelFmt ? labelFmt(label) : label}</div>
      {payload.map((p: Any) => (
        <div key={p.dataKey + p.name} style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <i style={{ width: 10, height: 3, background: p.color, display: "inline-block", borderRadius: 2 }} />
          <span className="muted">{p.name}</span>
          <span className="num" style={{ marginLeft: "auto" }}>{fmt ? fmt(p.value, p) : p.value}</span>
        </div>
      ))}
    </div>
  );
}

export const FEATURE_NAMES: Record<string, string> = {
  log_volume: "Early volume (log)", active_share: "Minutes with trades", volume_cv: "Volume burstiness (CV)",
  front_load: "Volume in first 10% of window", log_return: "Price return (log)", max_drawdown: "Max drawdown",
  volatility: "1-min volatility", peak_time: "Time of price peak", fade_share: "Quiet time before window end",
  top10_holder_pct: "Top-10 holder share",
};
export const DIM_NAMES: Record<string, string> = {
  early_volume_depth: "Early volume depth", volume_consistency: "Volume consistency",
  trading_continuity: "Trading continuity", price_resilience: "Price resilience",
  activity_at_window_end: "Still trading at 6h", holder_dispersion: "Holder dispersion",
};

// ---------------------------------------------------------------- price-movement colours & formatting
export const UP = "#1fb889";
export const DOWN = "#e05d5d";
/** value already in percent units (e.g. 12.5 => +12.5%) */
export const pctSigned = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined || !Number.isFinite(v) ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(Math.abs(v) >= 100 ? 0 : digits)}%`;
export const age = (h: number | null | undefined) => {
  if (h === null || h === undefined) return "—";
  if (h < 1) return `${Math.max(1, Math.round(h * 60))}m`;
  if (h < 48) return `${Math.round(h)}h`;
  return `${Math.round(h / 24)}d`;
};

// ---------------------------------------------------------------- persistent local stores (watchlist, history, saved comparisons)
const STORE_EVENT = "solscope-store";
export function readStore<T>(key: string, fallback: T): T {
  try { const v = localStorage.getItem(`solscope:${key}`); return v ? JSON.parse(v) : fallback; } catch { return fallback; }
}
export function writeStore<T>(key: string, value: T) {
  localStorage.setItem(`solscope:${key}`, JSON.stringify(value));
  window.dispatchEvent(new CustomEvent(STORE_EVENT, { detail: key }));
}
export function useStore<T>(key: string, fallback: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => readStore(key, fallback));
  useEffect(() => {
    const on = (e: Event) => { if ((e as CustomEvent).detail === key) setV(readStore(key, fallback)); };
    const onStorage = (e: StorageEvent) => { if (e.key === `solscope:${key}`) setV(readStore(key, fallback)); };
    window.addEventListener(STORE_EVENT, on);
    window.addEventListener("storage", onStorage);
    return () => { window.removeEventListener(STORE_EVENT, on); window.removeEventListener("storage", onStorage); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return [v, (nv: T) => { writeStore(key, nv); setV(nv); }];
}
export type TokenRef = { address: string; symbol?: string | null; name?: string | null; image_url?: string | null; at?: string };
export function useWatchlist() {
  const [list, setList] = useStore<TokenRef[]>("watchlist", []);
  const has = (a: string) => list.some((t) => t.address === a);
  const toggle = (t: TokenRef) => setList(has(t.address) ? list.filter((x) => x.address !== t.address)
    : [{ ...t, at: new Date().toISOString() }, ...list]);
  const remove = (a: string) => setList(list.filter((x) => x.address !== a));
  return { list, has, toggle, remove };
}
export function pushRecent(t: TokenRef) {
  const cur = readStore<TokenRef[]>("recent", []).filter((x) => x.address !== t.address);
  writeStore("recent", [{ ...t, at: new Date().toISOString() }, ...cur].slice(0, 12));
}
