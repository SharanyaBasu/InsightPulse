// Only direct instrument matches. CFDs on indices, spot commodities and
// bond ETF prices can't stand in for an index, a futures close or a yield.
export const intradayFeeds = new Map([
  ["eurusd", { ticker: "FX_IDC:EURUSD", source: "FX IDC", decimals: 5 }],
  ["bitcoin", { ticker: "BITSTAMP:BTCUSD", source: "Bitstamp" }],
  ["ethereum", { ticker: "BITSTAMP:ETHUSD", source: "Bitstamp" }],
  ["vgk", { ticker: "AMEX:VGK", source: "NYSE Arca", delayed: true }],
  ["ewj", { ticker: "AMEX:EWJ", source: "NYSE Arca", delayed: true }],
  ["eem", { ticker: "AMEX:EEM", source: "NYSE Arca", delayed: true }],
]);

export function quoteCards(overview) {
  const assets = new Map([...(overview.cross_asset || []), ...(overview.market_cards || [])]
    .map(asset => [asset.symbol, asset]));
  return Array.from(intradayFeeds.keys(), key => assets.get(key)).filter(Boolean);
}
