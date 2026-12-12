/* Search-as-you-type token selector backed by /api/search (names, symbols, mints, pool addresses). */
import { useEffect, useRef, useState } from "react";
import { Avatar } from "./ui";
import { type Any, type TokenRef, SERIES, api, readStore, short, usd } from "../lib";

export function useSearch(q: string) {
  const [res, setRes] = useState<Any | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const v = q.trim();
    if (v.length < 2) { setRes(null); return; }
    let live = true;
    setBusy(true);
    const t = setTimeout(() => {
      api(`/api/search?q=${encodeURIComponent(v)}`).then((d) => live && setRes(d)).catch(() => live && setRes({ results: [] }))
        .finally(() => live && setBusy(false));
    }, 180);
    return () => { live = false; clearTimeout(t); };
  }, [q]);
  return { res, busy };
}

export default function TokenPicker({ value, onChange, max = 4 }: { value: TokenRef[]; onChange: (v: TokenRef[]) => void; max?: number }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const { res, busy } = useSearch(q);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const add = (t: TokenRef) => {
    if (value.some((x) => x.address === t.address) || value.length >= max) return;
    onChange([...value, t]); setQ(""); setOpen(false);
  };
  const quick = [...readStore<TokenRef[]>("watchlist", []), ...readStore<TokenRef[]>("recent", [])]
    .filter((t, i, a) => a.findIndex((x) => x.address === t.address) === i && !value.some((v) => v.address === t.address)).slice(0, 6);
  return (
    <div className="picker" ref={box}>
      <div className="picker-chips">
        {value.map((t, i) => (
          <span key={t.address} className="pchip"><i className="dot" style={{ background: SERIES[i] }} />
            {t.symbol ?? short(t.address)}<button className="x" aria-label={`Remove ${t.symbol}`} onClick={() => onChange(value.filter((x) => x.address !== t.address))}>✕</button></span>))}
        {value.length < max && <input value={q} onFocus={() => setOpen(true)} onChange={(e) => { setQ(e.target.value); setOpen(true); }}
          placeholder={value.length ? "Add another…" : "Search symbol, name or paste a mint"} aria-label="Add a token" />}
      </div>
      {open && value.length < max && (
        <div className="dropdown">
          {q.trim().length < 2 ? (quick.length ? <>
            <div className="dd-head">Watchlist & recently viewed</div>
            {quick.map((t) => <button key={t.address} className="dd-row" onClick={() => add(t)}><Avatar src={t.image_url} label={t.symbol} size={18} /><b>{t.symbol}</b><span className="muted small">{t.name}</span></button>)}
          </> : <div className="dd-empty">Type at least 2 characters</div>)
            : busy && !res ? <div className="dd-empty">Searching…</div>
            : res?.results?.length ? res.results.map((r: Any) => (
              <button key={r.token_address + (r.pool_address ?? "")} className="dd-row" onClick={() => add({ address: r.token_address, symbol: r.symbol, name: r.name, image_url: r.image_url })}>
                <Avatar src={r.image_url} label={r.symbol} size={18} /><b>{r.symbol ?? "?"}</b><span className="muted small">{r.name}</span>
                <span className="spacer" /><span className="muted small num">{r.reserve_usd != null ? usd(r.reserve_usd) : ""}</span></button>))
            : <div className="dd-empty">No matches{res?.offer_live ? " in SOLSCOPE's data. Press Analyse in the top bar to look this address up live." : "."}</div>}
        </div>)}
    </div>
  );
}
