import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Avatar, Change, Empty, Pager, Segmented, Skeleton, SortTh, Sparkline } from "../components/ui";
import { type Any, Card, Tag, age, hours, price, usd, useApi, useWatchlist } from "../lib";

const AGE = [["", "Any age"], ["0-24", "< 24h"], ["24-72", "1–3 days"], ["72-168", "3–7 days"], ["168-", "> 7 days"]];
const LIQ = [["", "Any liquidity"], ["0-1000", "< $1K"], ["1000-10000", "$1K–10K"], ["10000-100000", "$10K–100K"], ["100000-", "> $100K"]];

export default function Explorer({ tokens, title, intro }: { tokens?: string; title?: string; intro?: string } = {}) {
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const wl = useWatchlist();
  const get = (k: string, d = "") => params.get(k) ?? d;
  const [search, setSearch] = useState(get("search"));
  useEffect(() => setSearch(get("search")), [params]); // eslint-disable-line react-hooks/exhaustive-deps
  const set = (patch: Record<string, string | null>) => {
    const n = new URLSearchParams(params);
    Object.entries(patch).forEach(([k, v]) => (v ? n.set(k, v) : n.delete(k)));
    if (!("page" in patch)) n.delete("page");
    setParams(n, { replace: true });
  };
  const sort = get("sort", "reserve_usd"), desc = get("desc", "true") === "true";
  const page = Number(get("page", "1")), size = Number(get("size", "25"));
  const q = new URLSearchParams({ sort, desc: String(desc), page: String(page), size: String(size) });
  ["search", "cluster", "cohort", "dex", "anomaly"].forEach((k) => get(k) && q.set(k, get(k)));
  const [amin, amax] = get("age").split("-"); if (amin) q.set("age_min_h", amin); if (amax) q.set("age_max_h", amax);
  const [lmin, lmax] = get("liq").split("-"); if (lmin) q.set("liq_min", lmin); if (lmax) q.set("liq_max", lmax);
  if (tokens !== undefined) q.set("tokens", tokens || "__none__");
  const { data, error, loading } = useApi<Any>(`/api/market?${q}`);
  const onSort = (k: string, d: boolean) => set({ sort: k, desc: String(d) });
  const active = ["search", "cluster", "cohort", "dex", "anomaly", "age", "liq"].filter((k) => get(k)).length;
  const th = { sort, desc, onSort };

  return (
    <div>
      <div className="page-head"><div className="eyebrow">Intelligence · Launch universe</div>
        <h1>{title ?? "Token explorer"}</h1>
        <p>{intro ?? "Every analysed Solana launch, plus the launches SOLSCOPE is tracking live, each with its latest CoinGecko market snapshot. Sort any column, filter, and click a row for the full intelligence profile."}</p>
      </div>
      <Card>
        <div className="filters">
          <form onSubmit={(e) => { e.preventDefault(); set({ search: search.trim() || null }); }} className="fsearch">
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search name, symbol, mint or pool address" aria-label="Search the table" />
            <button type="submit">Search</button>
          </form>
          <select value={get("cluster")} onChange={(e) => set({ cluster: e.target.value || null })} aria-label="Behaviour group">
            <option value="">All behaviour groups</option>{(data?.facets.clusters ?? []).map((c: string) => <option key={c}>{c}</option>)}
          </select>
          <select value={get("dex")} onChange={(e) => set({ dex: e.target.value || null })} aria-label="DEX">
            <option value="">All DEXes</option>{(data?.facets.dex ?? []).map((c: string) => <option key={c}>{c}</option>)}
          </select>
          <select value={get("age")} onChange={(e) => set({ age: e.target.value || null })} aria-label="Token age">
            {AGE.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <select value={get("liq")} onChange={(e) => set({ liq: e.target.value || null })} aria-label="Liquidity range">
            {LIQ.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <Segmented size="sm" value={get("anomaly") as "" | "flagged" | "none"} onChange={(v) => set({ anomaly: v || null })}
                     options={[{ value: "", label: "All" }, { value: "flagged", label: "Flagged" }, { value: "none", label: "No anomalies" }]} />
          {tokens === undefined && <Segmented size="sm" value={get("cohort") as "" | "historical" | "live_panel"} onChange={(v) => set({ cohort: v || null })}
                     options={[{ value: "", label: "All cohorts" }, { value: "historical", label: "Historical" }, { value: "live_panel", label: "Live panel" }]} />}
          {active > 0 && <button className="ghost" onClick={() => setParams(new URLSearchParams(tokens === undefined ? {} : {}), { replace: true })}>Clear {active} filter{active > 1 ? "s" : ""}</button>}
        </div>

        {error ? <Empty title="Could not load launches">{error}</Empty> : !data ? <Skeleton h={500} /> : data.rows.length === 0 ? (
          <Empty title={tokens !== undefined && !tokens ? "Your watchlist is empty" : "No launches match these filters"}>
            {tokens !== undefined && !tokens ? "Open any token and press ☆ Add to watchlist. The list is stored in this browser." : "Try clearing a filter."}</Empty>
        ) : (<>
          <div className={`table-wrap ${loading ? "busy" : ""}`}><table className="mtable explorer">
            <thead><tr>
              <th style={{ width: 28 }} />
              <SortTh k="symbol" label="Token" {...th} />
              <SortTh k="price" label="Price" right {...th} />
              <SortTh k="price_change_h24" label="24h %" right {...th} />
              <SortTh k="reserve_usd" label="Liquidity" right {...th} />
              <SortTh k="volume_h24" label="24h volume" right {...th} />
              <SortTh k="fdv_usd" label="FDV" right {...th} />
              <SortTh k="age_h" label="Age" right {...th} />
              <th>Behaviour group</th>
              <SortTh k="duration_hours" label="Active life" right {...th} title="Time to the last 15-min candle with ≥ $50 volume" />
              <SortTh k="n_anomalies" label="Flags" right {...th} />
              <th className="r">Price history</th>
            </tr></thead>
            <tbody>{data.rows.map((r: Any) => {
              const on = wl.has(r.token_address);
              return (
                <tr key={r.pool_id} className="clickable" onClick={() => nav(`/token/${r.token_address}`)}>
                  <td onClick={(e) => { e.stopPropagation(); wl.toggle({ address: r.token_address, symbol: r.symbol, name: r.token_name, image_url: r.image_url }); }}>
                    <button className={`star ${on ? "on" : ""}`} aria-label={on ? "Remove from watchlist" : "Add to watchlist"}>{on ? "★" : "☆"}</button></td>
                  <td><div className="tok"><Avatar src={r.image_url} label={r.symbol} />
                    <div><b>{r.symbol ?? "?"}</b> <span className="muted small">{(r.token_name ?? "").slice(0, 22)}</span>
                      <div className="muted small">{r.dex_id}{r.active_pool === "migration" ? " → migrated" : ""}</div></div></div></td>
                  <td className="r num">{price(r.price)}</td>
                  <td className="r"><Change v={r.price_change_h24} /></td>
                  <td className="r num">{usd(r.reserve_usd)}</td>
                  <td className="r num">{usd(r.volume_h24)}</td>
                  <td className="r num">{usd(r.fdv_usd)}</td>
                  <td className="r num">{age(r.age_h)}</td>
                  <td className="small">{r.cluster_label ?? <span className="muted">—</span>}</td>
                  <td className="r num">{hours(r.duration_hours)}</td>
                  <td className="r num">{r.n_anomalies ? <span className="flag">{r.n_anomalies}</span> : <span className="muted">0</span>}</td>
                  <td className="r"><Sparkline values={r.spark} /></td>
                </tr>);
            })}</tbody></table></div>
          <Pager page={page} size={size} total={data.total} onPage={(p) => set({ page: String(p) })} onSize={(s) => set({ size: String(s), page: null })} />
          <div className="note"><Tag k="cg">CoinGecko snapshot</Tag> {data.snapshot_note}</div>
        </>)}
      </Card>
    </div>
  );
}
