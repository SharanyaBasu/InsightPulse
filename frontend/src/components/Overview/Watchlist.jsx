import { intradayFeeds } from "./intraday";
import { useState } from "react";
import { numberLabel, assetUnit } from "../../context/chartData";
import TerminalPanel from "../Terminal/TerminalPanel";

const key = "insightpulse.watchlist.v1";
function load() {
  try {
    const data = JSON.parse(localStorage.getItem(key));
    return Array.isArray(data) ? [...new Set(data.filter(symbol => typeof symbol === "string"))] : [];
  } catch { return []; }
}

export default function Watchlist({overview, onInspect, showQuotes}) {
  const [stars, setStars] = useState(load);
  const [warning, setWarning] = useState(false);
  const assets = new Map([...(overview.cross_asset || []), ...(overview.market_cards || [])]
    .filter(item => item.symbol).map(item => [item.symbol,item]));
  function toggle(symbol) {
    const next = stars.includes(symbol) ? stars.filter(s => s !== symbol) : [...stars,symbol];
    setStars(next);
    try {localStorage.setItem(key,JSON.stringify(next)); setWarning(false);}
    catch {setWarning(true);}
  }
  return <TerminalPanel title="Watchlist" headerRight={<span className="muted">This browser · {stars.length} starred</span>}>
    {stars.map(symbol => {
      const item = assets.get(symbol);
      return <div className="watch-row" key={symbol}>
        <button className="ui-button" aria-label={"Remove " + (item?.name || symbol)} onClick={() => toggle(symbol)}>★</button>
        {item ? <button className="mover-row" onClick={() => onInspect(item)}>
          <span>{item.name} · Close · {item.observed_on || "Date unavailable"}</span>
          <span>{Number.isFinite(item.price) ? numberLabel(item.price) : "—"} {assetUnit(symbol)} · {Number.isFinite(item.change_1d) ? numberLabel(item.change_1d) + (symbol === "slope_2s10s" ? " bps" : "%") : "—"} 1D ↗</span>
        </button> : <span>{symbol} · Quote unavailable</span>}
        {showQuotes && item && intradayFeeds.has(symbol) &&
          <a className="ui-button" href={`#quote-${symbol}`} aria-label={`Jump to ${item.name} intraday quote`}>Quote ↑</a>}
      </div>;
    })}
    <details><summary>{stars.length ? "Edit watchlist" : "Star assets to follow them here"}</summary>
      <div className="action-row">{[...assets.values()].map(item => <button key={item.symbol} className="ui-button" aria-pressed={stars.includes(item.symbol)} onClick={() => toggle(item.symbol)}>{stars.includes(item.symbol) ? "★" : "☆"} {item.name}</button>)}</div>
    </details>
    {warning && <p role="alert">Storage is unavailable. Changes last only until this page closes.</p>}
  </TerminalPanel>;
}
