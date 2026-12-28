import IntradayCard from "../components/Overview/IntradayCard";
import { quoteCards } from "../components/Overview/intraday";
import Watchlist from "../components/Overview/Watchlist";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useMarketData } from "../context/useMarketData";
import useAssetHistory from "../hooks/useAssetHistory";
import useDailySummary from "../hooks/useDailySummary";
import TerminalLoader from "../components/Terminal/TerminalLoader";
import TerminalPanel from "../components/Terminal/TerminalPanel";
import PageHeader from "../components/Terminal/PageHeader";
import DataState from "../components/Terminal/DataState";
import ChartModal from "../components/Terminal/ChartModal";
import MarketSummary from "../components/Overview/MarketSummary";
import MarketCard from "../components/Overview/MarketCard";
import YieldPanel from "../components/Overview/YieldPanel";
import MacroChips from "../components/Overview/MacroChips";

export default function DashboardPage() {
  const { overview, loading, error, refresh, refreshing } = useMarketData();
  const { summary, loading: summaryLoading, pending: summaryPending, error: summaryError, refresh: refreshSummary } = useDailySummary();
  const [showQuotes, setShowQuotes] = useState(false);
  const [selectedAsset, setSelectedAsset] = useState(null);
  const chart = useAssetHistory(selectedAsset?.symbol);
  if (loading) return <TerminalLoader />;
  if (!overview) return <DataState error title="Market snapshot unavailable" message="We couldn't load the dashboard. Check your connection and try again." onRetry={refresh} loading={refreshing} />;
  const quotes = quoteCards(overview);
  const intraday = showQuotes && quotes.length > 0;
  const movers = [...(overview.cross_asset || [])].filter(asset => asset.change_1d != null).sort((a, b) => Math.abs(b.change_1d) - Math.abs(a.change_1d)).slice(0, 6);
  return <div className="page-stack">
    <PageHeader title="What moved markets?" description="Stocks, rates and gold at a glance.">
      <Link className="ui-button" to="/scenario">Test a scenario ↗</Link>
    </PageHeader>
    {error && <DataState error title="Refresh failed" message="Showing the previous market snapshot." onRetry={refresh} loading={refreshing} />}
    <MarketSummary summary={summary} loading={summaryLoading} pending={summaryPending}
      error={summaryError} onRetry={refreshSummary} sentiment={overview.sentiment} regime={overview.regime} cards={overview.market_cards} />

    <section aria-labelledby="prices-title" className="prices">
      <div className="section-heading">
        <h2 id="prices-title">Market prices</h2>
        {quotes.length > 0 && <div className="quote-controls" role="group" aria-label="Price view">
          <button className="ui-button" aria-pressed={!intraday} onClick={() => setShowQuotes(false)}>Daily closes</button>
          <button className="ui-button" aria-pressed={intraday} onClick={() => setShowQuotes(true)}>Intraday quotes</button>
        </div>}
      </div>
      {intraday ? <>
        <p className="muted">TradingView updates these prices during trading. Some feeds are delayed. Charts and scenarios still use daily closes.</p>
        <div className="intraday-grid">
          {quotes.map(asset => <IntradayCard key={asset.symbol} asset={asset} onInspect={setSelectedAsset} />)}
        </div>
      </> : <>
        <p className="muted">Last recorded close for each market. Select a card for its price history.</p>
        {overview.market_cards?.length ? <div className="market-grid">
          {overview.market_cards.map(card => <MarketCard key={card.symbol} card={card} onClick={() => setSelectedAsset(card)} />)}
        </div> : <DataState title="No market quotes" message="Quotes will appear when the market feed has observations." />}
      </>}
    </section>
    <Watchlist overview={overview} onInspect={setSelectedAsset} showQuotes={intraday} />
    <div className="dashboard-grid">
      <TerminalPanel title="Largest daily moves">{movers.length ? movers.map(asset => <button className="mover-row" key={asset.symbol || asset.name} onClick={() => setSelectedAsset(asset)}><span>{asset.name}</span><strong style={{ color: asset.change_1d > 0 ? "var(--green)" : asset.change_1d < 0 ? "var(--red)" : "var(--text-soft)" }}>{asset.change_1d > 0 ? "+" : ""}{asset.change_1d.toFixed(2)}{asset.symbol === "slope_2s10s" ? " bps" : "%"} <span aria-hidden="true">↗</span></strong></button>) : <DataState title="No daily movers available" />}</TerminalPanel>
      <TerminalPanel title="Rates & curve">{overview.yield ? <YieldPanel yieldData={overview.yield} /> : <DataState title="Rates unavailable" />}</TerminalPanel>
      <TerminalPanel title="Macro indicators">{overview.macro ? <MacroChips macro={overview.macro} /> : <DataState title="Macro indicators unavailable" />}</TerminalPanel>
    </div>
    {selectedAsset && <ChartModal key={selectedAsset.symbol} asset={selectedAsset} {...chart} onRetry={chart.refresh} onClose={() => setSelectedAsset(null)} />}
  </div>;
}
