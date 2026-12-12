import { Link } from "react-router-dom";
import Explorer from "./Explorer";
import { Avatar } from "../components/ui";
import { type TokenRef, Card, useStore, useWatchlist } from "../lib";

export default function Watchlist() {
  const wl = useWatchlist();
  const [recent, setRecent] = useStore<TokenRef[]>("recent", []);
  const [saved] = useStore<{ name: string; tokens: TokenRef[] }[]>("comparisons", []);
  return (
    <div>
      <Explorer tokens={wl.list.map((t) => t.address).join(",")} title="Watchlist"
                intro="Tokens you starred, with their latest CoinGecko snapshot. Stored in this browser only; nothing is sent anywhere." />
      <div className="grid g2 section">
        <Card title="Recently viewed" right={recent.length ? <button className="ghost" onClick={() => setRecent([])}>Clear</button> : null}>
          {!recent.length ? <div className="muted small">Token profiles you open appear here.</div> : recent.map((t) => (
            <div key={t.address} className="saved-row">
              <Link to={`/token/${t.address}`} className="tok"><Avatar src={t.image_url} label={t.symbol} size={18} /><b>{t.symbol ?? t.address.slice(0, 6)}</b>
                <span className="muted small">{t.name}</span></Link>
              <span className="muted small num">{t.at?.slice(5, 16).replace("T", " ")}</span>
              <button className={`star ${wl.has(t.address) ? "on" : ""}`} onClick={() => wl.toggle(t)} aria-label="Toggle watchlist">{wl.has(t.address) ? "★" : "☆"}</button>
            </div>))}
        </Card>
        <Card title="Saved comparisons" right={<Link to="/compare">New comparison →</Link>}>
          {!saved.length ? <div className="muted small">Save a comparison from the Compare page.</div> : saved.map((s) => (
            <div key={s.name} className="saved-row"><Link to={`/compare?ids=${s.tokens.map((t) => t.address).join(",")}`}>{s.name}</Link>
              <span className="muted small">{s.tokens.map((t) => t.symbol).join(", ")}</span></div>))}
        </Card>
      </div>
    </div>
  );
}
