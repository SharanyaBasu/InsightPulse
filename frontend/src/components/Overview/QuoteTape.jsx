// Quotes stay on TradingView's origin and never enter the daily model inputs.
const settings = {
  symbols: [
    { proName: "FOREXCOM:SPXUSD", title: "US 500 CFD" },
    { proName: "FOREXCOM:NSXUSD", title: "US Tech 100 CFD" },
    { proName: "FX_IDC:EURUSD", title: "EUR/USD" },
    { proName: "OANDA:XAUUSD", title: "Spot gold" },
    { proName: "BITSTAMP:BTCUSD", title: "Bitcoin" },
    { proName: "BITSTAMP:ETHUSD", title: "Ethereum" },
  ],
  showSymbolLogo: true, colorTheme: "dark", isTransparent: false,
  displayMode: "compact", width: "100%", height: 76,
};
const url = "https://www.tradingview-widget.com/embed-widget/ticker-tape/?locale=en#" +
  encodeURIComponent(JSON.stringify(settings));

export default function QuoteTape({ open, onToggle, hasCards }) {
  return <section aria-label="Intraday quotes" className="quote-tape">
    <div className="quote-controls">
      <button type="button" className="ui-button" aria-expanded={open}
        aria-controls="intraday" onClick={onToggle}>
        {open ? "Hide live quotes" : "Show live quotes"}
      </button>
      <span>Intraday prices by <a href="https://www.tradingview.com/markets/" target="_blank" rel="noopener noreferrer">TradingView</a> · Some feeds may be delayed</span>
      {open && hasCards && <a href="#quote-cards">Jump to quote cards ↓</a>}
    </div>
    <div id="intraday" hidden={!open}>
      {open && <iframe title="TradingView intraday market quotes" src={url}
        referrerPolicy="origin" sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox" />}
    </div>
  </section>;
}
