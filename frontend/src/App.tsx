import { Suspense, lazy, useEffect, useRef, useState, type ReactNode } from "react";
import { BrowserRouter, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import { useSearch } from "./components/TokenPicker";
import { Avatar } from "./components/ui";
import { type Any, api, short, usd, useApi, usePoll, useStore, useWatchlist, when } from "./lib";

const Overview = lazy(() => import("./pages/Overview"));
const Explorer = lazy(() => import("./pages/Explorer"));
const TokenProfile = lazy(() => import("./pages/TokenProfile"));
const Fingerprints = lazy(() => import("./pages/Fingerprints"));
const Survival = lazy(() => import("./pages/Survival"));
const Anomalies = lazy(() => import("./pages/Anomalies"));
const Compare = lazy(() => import("./pages/Compare"));
const Methodology = lazy(() => import("./pages/Methodology"));
const Liquidity = lazy(() => import("./pages/Liquidity"));
const Watchlist = lazy(() => import("./pages/Watchlist"));

/* ------------------------------------------------------------------ icons */
const I = (d: ReactNode) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden>{d}</svg>
);
const ICONS: Record<string, ReactNode> = {
  overview: I(<><rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="5" rx="1.5" /><rect x="14" y="12" width="7" height="9" rx="1.5" /><rect x="3" y="16" width="7" height="5" rx="1.5" /></>),
  explorer: I(<><path d="M3 6h18M3 12h18M3 18h12" /></>),
  watchlist: I(<><path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z" /></>),
  fingerprints: I(<><circle cx="7" cy="8" r="2" /><circle cx="16" cy="6" r="2" /><circle cx="17" cy="16" r="2" /><circle cx="8" cy="17" r="2" /><circle cx="12" cy="12" r="1.2" /></>),
  liquidity: I(<><path d="M12 3s6 6.5 6 11a6 6 0 0 1-12 0c0-4.5 6-11 6-11z" /></>),
  survival: I(<><path d="M3 4v16h18" /><path d="M6 7h3v4h4v3h3v2h4" /></>),
  anomalies: I(<><path d="M3 17l5-5 3 3 3-8 3 10 4-4" /></>),
  compare: I(<><path d="M8 3v18M16 3v18" /><path d="M4 8h8M12 16h8" /></>),
  methodology: I(<><path d="M5 4h11l3 3v13H5z" /><path d="M9 10h6M9 14h6M9 18h3" /></>),
  search: I(<><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></>),
  menu: I(<><path d="M4 7h16M4 12h16M4 17h16" /></>),
  bell: I(<><path d="M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8" /><path d="M10 21a2 2 0 0 0 4 0" /></>),
  collapse: I(<><path d="M15 6l-6 6 6 6" /></>),
};

function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden>
      <defs><linearGradient id="bm" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#4f8ff0" /><stop offset="1" stopColor="#1fb889" /></linearGradient></defs>
      <circle cx="16" cy="16" r="12" fill="none" stroke="url(#bm)" strokeWidth="2.2" />
      <path d="M16 1.5v6M16 24.5v6M1.5 16h6M24.5 16h6" stroke="#e8edf2" strokeWidth="1.6" strokeLinecap="round" opacity=".55" />
      <path d="M9 19.5l3.5-3.5 3 2.2L22 11" fill="none" stroke="#e8edf2" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="22" cy="11" r="1.8" fill="#1fb889" />
    </svg>
  );
}

/* ------------------------------------------------------------------ global search with dropdown */
function Search() {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const nav = useNavigate();
  const ref = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLFormElement>(null);
  const { res, busy } = useSearch(q);
  const results: Any[] = res?.results ?? [];
  const isAddr = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(q.trim());
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName)) { e.preventDefault(); ref.current?.focus(); }
    };
    const onDown = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("keydown", onKey); document.addEventListener("mousedown", onDown);
    return () => { window.removeEventListener("keydown", onKey); document.removeEventListener("mousedown", onDown); };
  }, []);
  useEffect(() => setHi(0), [res]);
  const go = (path: string) => { nav(path); setOpen(false); setQ(""); ref.current?.blur(); };
  const submit = () => {
    const v = q.trim();
    if (!v) return;
    if (open && results[hi]) return go(`/token/${results[hi].token_address}`);
    if (isAddr) return go(`/token/${v}`);
    go(`/explorer?search=${encodeURIComponent(v)}`);
  };
  return (
    <form ref={box} className="search" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <span className="icon">{ICONS.search}</span>
      <input ref={ref} value={q} onChange={(e) => { setQ(e.target.value); setOpen(true); }} onFocus={() => setOpen(true)} aria-label="Search tokens"
             onKeyDown={(e) => {
               if (e.key === "ArrowDown") { e.preventDefault(); setHi((h) => Math.min(results.length - 1, h + 1)); }
               if (e.key === "ArrowUp") { e.preventDefault(); setHi((h) => Math.max(0, h - 1)); }
               if (e.key === "Escape") setOpen(false);
             }}
             placeholder="Search token name, symbol, mint or pool address" />
      {!q && <span className="kbd">/</span>}
      <button className="primary" type="submit">Analyse</button>
      {open && q.trim().length >= 2 && (
        <div className="dropdown search-dd">
          {busy && !res && <div className="dd-empty">Searching…</div>}
          {results.map((r, i) => (
            <button type="button" key={r.token_address + (r.pool_address ?? "")} className={`dd-row ${i === hi ? "hi" : ""}`}
                    onMouseEnter={() => setHi(i)} onClick={() => go(`/token/${r.token_address}`)}>
              <Avatar src={r.image_url} label={r.symbol} size={22} />
              <div className="dd-main"><div><b>{r.symbol ?? "?"}</b> <span className="muted small">{r.name}</span></div>
                <div className="muted small mono">{short(r.token_address, 6)}{r.dex_id ? ` · ${r.dex_id}` : ""}{r.cluster_label ? ` · ${r.cluster_label}` : ""}</div></div>
              <span className="muted small num">{r.reserve_usd != null ? usd(r.reserve_usd) : r.matched === "census" ? "census" : ""}</span>
            </button>))}
          {res && !results.length && !isAddr && <div className="dd-empty">No tokens match “{q}”.</div>}
          {isAddr && (
            <button type="button" className="dd-row live" onClick={() => go(`/token/${q.trim()}`)}>
              <span className="pulse" /> <div className="dd-main"><b>Analyse this address live</b><div className="muted small">Fetches pools, OHLCV and token info from CoinGecko now</div></div>
            </button>)}
          {!isAddr && results.length > 0 && <button type="button" className="dd-row foot" onClick={() => go(`/explorer?search=${encodeURIComponent(q.trim())}`)}>See all matches in the explorer →</button>}
        </div>)}
    </form>
  );
}

/* ------------------------------------------------------------------ notifications */
function Notifications() {
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useStore<string>("notif_seen", "");
  const [data, setData] = useState<Any>(null);
  const nav = useNavigate();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    const load = () => api("/api/notifications?limit=30").then((d) => live && setData(d)).catch(() => {});
    load();
    const t = setInterval(load, 60_000);
    return () => { live = false; clearInterval(t); };
  }, []);
  useEffect(() => {
    const onDown = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);
  const items: Any[] = data?.items ?? [];
  const unread = items.filter((x) => !seen || x.ts > seen).length;
  return (
    <div className="notif" ref={box}>
      <button className="iconbtn" aria-label={`Notifications${unread ? `, ${unread} new` : ""}`} onClick={() => setOpen(!open)}>
        <span className="ico">{ICONS.bell}</span>{unread > 0 && <span className="nbadge">{unread > 9 ? "9+" : unread}</span>}
      </button>
      {open && (
        <div className="dropdown notif-dd">
          <div className="dd-head" style={{ display: "flex", justifyContent: "space-between" }}>
            <span>Alerts & new observations</span>
            <button className="link small" onClick={() => setSeen(items[0]?.ts ?? new Date().toISOString())}>Mark all read</button></div>
          {!items.length && <div className="dd-empty">Nothing yet.</div>}
          {items.map((x, i) => (
            <button key={i} className={`dd-row notif-row ${!seen || x.ts > seen ? "unread" : ""}`}
                    onClick={() => { setOpen(false); nav(x.kind === "anomaly" ? `/anomalies?id=${x.anomaly_id}` : `/token/${x.token_address}`); }}>
              <span className={`nk ${x.kind}`}>{x.kind === "anomaly" ? "!" : "+"}</span>
              <div className="dd-main"><div className="small"><b>{x.title}</b></div><div className="muted small clamp2">{x.body}</div>
                <div className="muted small num">{when(x.ts)}</div></div>
            </button>))}
          <div className="dd-foot muted small">Collector last observation {when(data?.last_observation_at)}</div>
        </div>)}
    </div>
  );
}

/** connection + data status, shared by the top-bar pills and the sidebar data card */
function useStatus() {
  const health = useApi<Any>("/api/health");
  const ov = useApi<Any>("/api/overview");
  return { ok: !!health.data?.ok, offline: !!health.error, tier: health.data?.tier as string | undefined,
    cov: ov.data?.summary?.coverage, live: ov.data?.live, model: ov.data?.summary?.model_version as string | undefined };
}

/** SOL price, from CoinGecko via /api/sol/market (60 s). Never shows a number CoinGecko did not report. */
function SolTicker() {
  const { data: m, error } = usePoll<Any>("/api/sol/market", 60_000);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onDown = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);
  const chg = m?.change_24h_pct as number | null | undefined;
  const stale = !!(m?.stale || (error && m));
  const px = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `$${Number(v).toFixed(2)}`);
  return (
    <div className="sol-wrap" ref={box}>
      <button className={`pill keep sol-ticker ${stale ? "stale" : ""}`} onClick={() => setOpen(!open)} aria-expanded={open}
              title={m ? `SOL on Solana mainnet · CoinGecko price as of ${when(m.last_updated)}${stale ? " (stale: last successful fetch)" : ""}` : error ?? "Loading SOL price"}>
        <span className="sol-dot" /><b>SOL</b>
        <span className="num tk-price">{m ? `$${Number(m.price).toFixed(2)}` : error ? "unavailable" : "…"}</span>
        {chg !== undefined && chg !== null && <span className={`num tk-chg ${chg >= 0 ? "up" : "down"}`}>{chg >= 0 ? "▲" : "▼"}{Math.abs(chg).toFixed(2)}%</span>}
        {stale && <span className="tk-stale">stale</span>}
      </button>
      {open && (
        <div className="dropdown sol-dd" role="dialog" aria-label="SOL market context">
          <div className="dd-head">SOL market context · not part of the token analysis</div>
          {!m ? <div className="dd-empty">SOL market data is unavailable{error ? ` (${error})` : ""}. No price is shown rather than an estimate.</div> : (
            <div className="kv sol-kv">
              <div>Price</div><div className="num">{px(m.price)}</div>
              <div>24h change</div><div className={`num ${(chg ?? 0) >= 0 ? "up" : "down"}`}>{chg === null || chg === undefined ? "—" : `${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%`}</div>
              <div>24h volume</div><div className="num">{usd(m.volume_24h)}</div>
              <div>Market cap</div><div className="num">{usd(m.market_cap)}</div>
              <div>24h high</div><div className="num">{px(m.high_24h)}</div>
              <div>24h low</div><div className="num">{px(m.low_24h)}</div>
            </div>)}
          {m && <div className="dd-foot muted small"><Attribution /> /coins/markets · price as of {when(m.last_updated)} · fetched {when(m.fetched_at)}
            {stale && <><br /><span style={{ color: "var(--warning)" }}>Stale: CoinGecko could not be reached; showing the last successful response.</span></>}</div>}
        </div>)}
    </div>
  );
}

/** Is the live collector actually collecting? Judged from its own logged CoinGecko calls. */
function CollectorPill() {
  const { data: c, error } = usePoll<Any>("/api/collector/status", 20_000);
  const health = useApi<Any>("/api/health");
  const snapshot = health.data?.dataset?.mode === "snapshot";
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 5000); return () => clearInterval(t); }, []);
  const last = c?.last_call_at ? Date.parse(c.last_call_at) : null;
  const age = last ? Math.max(0, (now - last) / 1000) : null;
  const state = error ? "api" : age === null ? (c ? "unknown" : "loading") : age <= 180 ? "live" : age <= 900 ? "delayed" : "offline";
  const ago = age === null ? "" : age < 90 ? `${Math.round(age)}s ago` : age < 5400 ? `${Math.round(age / 60)}m ago` : `${(age / 3600).toFixed(1)}h ago`;
  const label = ({ api: "SOLSCOPE API offline", loading: "Checking collector…", unknown: "Collector: no data yet",
    live: "Collector live", delayed: "Collector delayed", offline: "Collector offline" } as Record<string, string>)[state];
  if (snapshot) return (
    <span className="pill keep coll-pill snapshot" role="status" title="This copy runs from a frozen database export; nothing is collected live.">
      <span className="pulse off" /><b>Snapshot data</b>{last && <span className="muted num coll-age">to {when(c.last_call_at).slice(5, 16)}</span>}
    </span>);
  return (
    <span className={`pill keep coll-pill ${state}`} role="status"
          title={last ? `Last CoinGecko call by the collector: ${when(c.last_call_at)} · ${c.calls_last_10m} calls in the last 10 min` : undefined}>
      <span className={`pulse ${state === "live" ? "" : "off"}`} /><b>{label}</b>
      {ago && <span className="muted num coll-age">{state === "offline" ? `since ${when(c.last_call_at).slice(11, 16)} UTC` : ago}</span>}
    </span>
  );
}

function TopPills() {
  return (<><SolTicker /><CollectorPill /></>);
}

/** Required by CoinGecko's API terms wherever its data is shown. */
function Attribution() {
  return <a className="cg-link" href="https://www.coingecko.com/en/api/" target="_blank" rel="noreferrer">Powered by CoinGecko API</a>;
}

function SnapshotBanner() {
  const health = useApi<Any>("/api/health");
  const st = useApi<Any>("/api/collector/status");
  if (health.data?.dataset?.mode !== "snapshot") return null;
  return (
    <div className="snapshot-banner" role="note">
      <b>Snapshot data.</b> This hosted copy runs from a frozen export of SOLSCOPE's database, last updated {when(st.data?.last_call_at)}.
      "Last hour" and "last 24h" figures count back from that time. The SOL price, token search, token charts and on-chain verification are live.
    </div>
  );
}

function DataCard() {
  const st = useStatus();
  return (
    <div className="datacard">
      <div className="dc-title"><span className={`pulse ${st.ok ? "" : "off"}`} />Data status</div>
      <div className="dc-row"><span>Source</span><b>CoinGecko{st.tier ? ` · ${st.tier}` : ""}</b></div>
      {st.cov && <div className="dc-row"><span>Launches analysed</span><b>{st.cov.launches_featured_6h.toLocaleString()}</b></div>}
      {st.live && <div className="dc-row"><span>Live panel</span><b>{(st.live.panel_status?.monitored ?? 0).toLocaleString()} pools</b></div>}
      {st.live?.last_observation_at && <div className="dc-row"><span>Last observation</span><b>{when(st.live.last_observation_at).slice(5)}</b></div>}
      {st.model && <div className="dc-row"><span>Model</span><b>{st.model}</b></div>}
    </div>
  );
}

const NAV: [string, string, string, string][] = [
  ["Intelligence", "/", "Market overview", "overview"],
  ["Intelligence", "/explorer", "Token explorer", "explorer"],
  ["Intelligence", "/watchlist", "Watchlist", "watchlist"],
  ["Intelligence", "/compare", "Compare tokens", "compare"],
  ["Research", "/fingerprints", "Behavioural intelligence", "fingerprints"],
  ["Research", "/liquidity", "Liquidity analytics", "liquidity"],
  ["Research", "/anomalies", "Anomaly centre", "anomalies"],
  ["Research", "/survival", "Survival lab", "survival"],
  ["Reference", "/methodology", "Methodology", "methodology"],
];

function Shell() {
  const [open, setOpen] = useState(false);
  const [collapsed, setCollapsed] = useStore<boolean>("sidebar_collapsed", false);
  const wl = useWatchlist();
  const loc = useLocation();
  useEffect(() => { setOpen(false); window.scrollTo(0, 0); }, [loc.pathname]);
  let group = "";
  return (
    <div className={`app ${collapsed ? "collapsed" : ""}`}>
      {open && <div className="scrim" onClick={() => setOpen(false)} />}
      <aside className={`sidebar ${open ? "open" : ""}`}>
        <div className="brand"><BrandMark />
          <span className="brand-text"><span className="brand-name">SOLSCOPE</span><span className="brand-tag">Token intelligence</span></span>
          <button className="iconbtn collapse-btn" onClick={() => setCollapsed(!collapsed)} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
                  title={collapsed ? "Expand sidebar" : "Collapse sidebar"}><span className="ico">{ICONS.collapse}</span></button></div>
        <div className="brand-sub">Understand the behaviour behind every token.</div>
        <nav className="nav" aria-label="Main">
          {NAV.map(([g, to, label, icon]) => {
            const head = g !== group ? <div className="nav-group">{g}</div> : null;
            group = g;
            return (
              <div key={to}>{head}
                <NavLink to={to} end={to === "/"} title={collapsed ? label : undefined}>{ICONS[icon]}<span className="nav-label">{label}</span>
                  {icon === "watchlist" && wl.list.length > 0 && <span className="nav-count">{wl.list.length}</span>}</NavLink>
              </div>
            );
          })}
        </nav>
        <div className="sidebar-foot">
          <DataCard />
          <div className="disclaimer-mini"><Attribution /><br />Research tool. Describes observed behaviour; not investment advice.</div>
        </div>
      </aside>
      <div className="main-col">
        <header className="topbar">
          <button className="menu-btn iconbtn" aria-label="Open menu" onClick={() => setOpen(true)}><span className="ico">{ICONS.menu}</span></button>
          <NavLink to="/" className="brand-mini" aria-label="SOLSCOPE home"><BrandMark /></NavLink>
          <Search />
          <TopPills />
          <NavLink to="/watchlist" className="iconbtn" aria-label="Watchlist" title="Watchlist"><span className="ico">{ICONS.watchlist}</span>
            {wl.list.length > 0 && <span className="nbadge soft">{wl.list.length}</span>}</NavLink>
          <Notifications />
        </header>
        <SnapshotBanner />
        <motion.main className="main" key={loc.pathname} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
                     transition={{ duration: 0.35, ease: [0.22, 1, 0.36, 1] }}>
          <Suspense fallback={<div className="loading">Loading</div>}>
            <Routes>
              <Route path="/" element={<Overview />} />
              <Route path="/explorer" element={<Explorer />} />
              <Route path="/watchlist" element={<Watchlist />} />
              <Route path="/token/:address" element={<TokenProfile />} />
              <Route path="/fingerprints" element={<Fingerprints />} />
              <Route path="/liquidity" element={<Liquidity />} />
              <Route path="/survival" element={<Survival />} />
              <Route path="/anomalies" element={<Anomalies />} />
              <Route path="/compare" element={<Compare />} />
              <Route path="/methodology" element={<Methodology />} />
              <Route path="*" element={<div className="empty"><div className="empty-title">Page not found</div><NavLink to="/">Back to the market overview</NavLink></div>} />
            </Routes>
          </Suspense>
          <div className="disclaimer">
            SOLSCOPE describes observed market behaviour. Scores and model outputs are analytical summaries, not predictions of returns,
            not investment advice and not allegations of wrongdoing. On-chain verification from Solana mainnet RPC.
            <div className="attribution"><Attribution /> · Token, pool, trade and SOL price data provided by <a href="https://www.coingecko.com" target="_blank" rel="noreferrer">CoinGecko</a></div>
          </div>
        </motion.main>
      </div>
    </div>
  );
}

export default function App() {
  return <BrowserRouter><Shell /></BrowserRouter>;
}
