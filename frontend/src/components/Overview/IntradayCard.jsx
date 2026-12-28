import { intradayFeeds } from "./intraday";

export default function IntradayCard({ asset, onInspect }) {
  const { ticker, source, delayed, decimals = 2 } = intradayFeeds.get(asset.symbol);
  const options = { symbol: ticker, width: "100%", colorTheme: "dark", isTransparent: false };
  const url = "https://www.tradingview-widget.com/embed-widget/single-quote/?locale=en#" +
    encodeURIComponent(JSON.stringify(options));
  const close = Number.isFinite(asset.price)
    ? asset.price.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
    : "—";

  return <article className="intraday-card" id={`quote-${asset.symbol}`} tabIndex={-1} aria-label={`${asset.name} intraday`}>
    <header>
      <h3>{asset.name}</h3>
      <span className={delayed ? "delayed-quote" : "streaming-quote"}>
        {delayed ? "Delayed" : "Streaming"}
      </span>
    </header>
    <iframe title={`${asset.name} quote from ${source} via TradingView`}
      src={url} loading="lazy" referrerPolicy="origin"
      sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox" />
    <button type="button" aria-label={`Explore ${asset.name} daily closes`} onClick={() => onInspect(asset)}>
      <span>Daily close · {asset.observed_on || "Date unknown"}</span>
      <b>{close} ↗</b>
    </button>
  </article>;
}
