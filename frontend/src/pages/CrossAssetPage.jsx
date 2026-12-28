import { useMarketData } from "../context/useMarketData";
import TerminalPanel from "../components/Terminal/TerminalPanel";
import CorrelationMonitor from "../components/Overview/CorrelationMonitor";
import useHistory from "../hooks/useHistory";
import TerminalLoader from "../components/Terminal/TerminalLoader";
import DataState from "../components/Terminal/DataState";
import CrossAssetCorrelation from "../components/CrossAsset/CrossAssetCorrelation";
import "./CrossAssetPage.css";
export default function CrossAssetPage() {
  const { overview } = useMarketData();
  const { history, loading, error, refresh } = useHistory();
  if (loading && !history) return <TerminalLoader message="LOADING CROSS-ASSET HISTORY" />;
  return <div className="page-stack">
    {error && <DataState error title="History feed unavailable" message={history ? "Showing previously loaded history." : "Try again to load the comparison."} onRetry={refresh} loading={loading} />}
    {history && <CrossAssetCorrelation history={history} />}
    {overview?.correlations?.length > 0 && (
      <TerminalPanel title="Key correlations · 60 observations">
        <p className="muted">These pairs use a fixed window of daily returns and yield changes in basis points. The chart controls above only affect your comparison.</p>
        <div className="pair-grid"><CorrelationMonitor pairs={overview.correlations} /></div>
      </TerminalPanel>
    )}
  </div>;
}
