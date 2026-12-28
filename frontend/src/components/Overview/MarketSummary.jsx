import TerminalPanel from "../Terminal/TerminalPanel";

function bulletText(item) {
  return typeof item === "string" ? item : item?.text ?? "";
}

function evidenceIds(item) {
  if (!item || typeof item !== "object" || !Array.isArray(item.evidence_ids)) return [];
  return item.evidence_ids.filter((id) => typeof id === "string" && id);
}

const ASSET_LABELS = {
  sp500: "S&P 500",
  nasdaq: "NASDAQ",
  usd_index: "Dollar index",
  dxy: "Dollar index",
  vix: "VIX",
  tlt: "Treasury bonds",
  gold: "Gold",
  bitcoin: "Bitcoin",
  ethereum: "Ethereum",
};

const MEASURE_LABELS = [
  ["5d_return", "5-day return"],
  ["1d_return", "1-day return"],
  ["20d_volatility", "20-day volatility"],
  ["drawdown_from_peak", "drawdown from peak"],
  ["price_zscore_252d", "price z-score"],
  ["ma_distance_50d", "distance from the 50-day average"],
  ["ma_distance_200d", "distance from the 200-day average"],
];

function indicatorLabel(id) {
  if (id === "yield_curve_slope_10y_2y") return "10-year minus 2-year yield slope";
  if (id === "real_rate_proxy") return "Real rate proxy";
  if (id === "btc_eth_ratio") return "Bitcoin/Ethereum ratio";
  for (const [asset, label] of Object.entries(ASSET_LABELS)) {
    if (id === asset || id.startsWith(`${asset}_`)) {
      const measure = MEASURE_LABELS.find(([key]) => id.slice(asset.length + 1) === key);
      return measure ? `${label}, ${measure[1]}` : label;
    }
  }
  return id.replaceAll("_", " ");
}

function formatMeasurement(row) {
  if (row.display_value == null || row.display_value === "") return "Value not recorded";
  const numeric = typeof row.display_value === "number" ? row.display_value : Number(row.display_value);
  const shown = Number.isFinite(numeric)
    ? numeric.toLocaleString("en-US", { maximumFractionDigits: 3 })
    : String(row.display_value);
  if (row.unit === "pct") return `${shown}%`;
  if (row.unit === "pct_annualized") return `${shown}% annualized`;
  if (row.unit && row.unit !== "level") return `${shown} ${row.unit}`;
  return shown;
}

function formatPeriod(window) {
  if (!window) return "Period not recorded";
  const days = String(window).match(/^(\d+)d$/);
  if (days) return `${days[1]}-day window`;
  if (window === "1y") return "1-year window";
  if (window === "available_history") return "Available history";
  return String(window);
}

function formatObserved(timestamp) {
  if (!timestamp) return "Date not recorded";
  const match = String(timestamp).match(/\d{4}-\d{2}-\d{2}/);
  return match ? match[0] : String(timestamp);
}

function formatSource(row) {
  const dependencies = Array.isArray(row.source_dependencies)
    ? row.source_dependencies.filter((item) => typeof item === "string" && item)
    : [];
  if (dependencies.length) return dependencies.join(", ");
  if (typeof row.source === "string" && row.source) return row.source.replaceAll("_", " ");
  return "calculated metrics";
}

function EvidenceList({ ids, evidence }) {
  const resolved = ids
    .map((id) => [id, evidence?.[id]])
    .filter(([, row]) => row && typeof row === "object");
  if (!resolved.length) {
    return <p className="claim-note">No supporting evidence</p>;
  }
  return (
    <ul className="claim-evidence">
      {resolved.map(([id, row]) => (
        <li key={id}>
          <strong>{indicatorLabel(id)}</strong>
          <span>{formatMeasurement(row)}</span>
          <span>{formatPeriod(row.window)}</span>
          <span>Observed {formatObserved(row.timestamp)}</span>
          <span>Source: {formatSource(row)}</span>
          <span className="claim-id">{id}</span>
        </li>
      ))}
    </ul>
  );
}

function Claim({ item, evidence }) {
  const text = bulletText(item);
  if (!text) return null;
  return (
    <details className="claim">
      <summary>{text}</summary>
      <EvidenceList ids={evidenceIds(item)} evidence={evidence} />
    </details>
  );
}

function BulletSection({ title, items, evidence = {}, sourced = true }) {
  const claims = (Array.isArray(items) ? items : [items]).filter(bulletText);
  if (!claims.length) return null;
  return (
    <div className="brief-section">
      <h3>{title}</h3>
      {claims.map((item, index) => sourced
        ? <Claim key={index} item={item} evidence={evidence} />
        : <p key={index} className="claim-note">{bulletText(item)}</p>
      )}
    </div>
  );
}

function formatRefreshTime(value) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

const checks = {
  verified: ["Verified", "The brief was checked against recorded indicators. It describes past moves and cannot predict future returns."],
  unverified: ["May be inaccurate", "The summary could not be verified against the recorded indicators."],
  fallback: ["Data fallback", "The written summary failed verification. These figures come from recorded indicators."],
};

function signed(value) {
  return (value > 0 ? "+" : "") + value.toFixed(2);
}

function MarketSignals({ overview }) {
  const { sentiment, regime, market_cards, correlations } = overview;
  const spx = market_cards?.find(card => card.symbol === "sp500");
  const { vix, dispersion, correlations: labels } = regime?.signals || {};
  const pairs = [
    ["spx_vs_10y", "SPX / 10Y"],
    ["spx_vs_dxy", "SPX / DXY"],
    ["gold_vs_10y", "Gold / 10Y"],
  ].map(([key, name]) => {
    const pair = correlations?.find(item => item.key === key);
    const label = labels?.[key] || pair?.label;
    const value = Number.isFinite(pair?.correlation) ? signed(pair.correlation) : null;
    return (label || value) && <span key={key}>{name} <b>{[value, label].filter(Boolean).join(" · ")}</b></span>;
  }).filter(Boolean);

  return <>
    <dl className="brief-signals">
      {sentiment?.label && <div>
        <dt>Cross-asset sentiment</dt>
        <dd>{sentiment.label}{Number.isFinite(sentiment.score) && <small>Score {signed(sentiment.score)}</small>}</dd>
        {sentiment.drivers?.length > 0 && <dd className="signal-note">Drivers · {sentiment.drivers.join(" · ")}</dd>}
      </div>}
      {sentiment?.equity_trend && <div>
        <dt>S&amp;P 500 trend</dt>
        <dd>{sentiment.equity_trend}{Number.isFinite(spx?.change_1w) && <small>5D {signed(spx.change_1w)}%</small>}</dd>
        {Number.isFinite(sentiment.sp500_sma_50d) && <dd className="signal-note">
          {Number.isFinite(spx?.price) && <>Close {spx.price.toFixed(2)} · </>}50D SMA {sentiment.sp500_sma_50d.toFixed(2)}
        </dd>}
      </div>}
      {regime?.regime && <div>
        <dt>Macro regime</dt>
        <dd>{regime.regime}{regime.confidence && <small>{regime.confidence} confidence</small>}</dd>
        {regime.description && <dd className="signal-note">{regime.description}</dd>}
      </div>}
    </dl>
    {(Number.isFinite(vix?.value) || Number.isFinite(dispersion?.value) || pairs.length > 0) &&
      <div className="brief-indicators">
        {Number.isFinite(vix?.value) && <span>VIX <b>{vix.value.toFixed(2)} · {vix.level}</b>
          {Number.isFinite(vix.percentile) && <> · percentile {vix.percentile}</>}</span>}
        {Number.isFinite(dispersion?.value) && <span>1M sector dispersion <b>{dispersion.value.toFixed(2)}% · {dispersion.level}</b></span>}
        {pairs.length > 0 && <div className="brief-pairs"><strong>60-observation correlations</strong>{pairs}</div>}
      </div>}
  </>;
}

export default function MarketSummary({ summary, loading, pending, error, onRetry, overview }) {
  const headline = summary?.headline || (typeof summary?.summary === "string" && summary.summary.trim());
  const refresh = summary?.refresh;
  const evidence = summary?.evidence || {};
  const check = checks[summary?.validation?.status];
  const dates = summary?.data_as_of;
  const latest = dates?.latest || refresh?.observations_latest;
  const mood = summary?.mood_5d;
  const canExpand = headline || refresh || check || dates;

  return (
    <TerminalPanel title="Daily brief" className="takeaway-panel" headerRight={
      <div className="brief-meta">
        {latest && <span>Through {latest}</span>}
        {check && <span className={summary.validation.status === "verified" ? "verified" : "caution"}>{check[0]}</span>}
        {headline && <button type="button" onClick={onRetry}>REFRESH</button>}
      </div>
    }>
      {loading && !headline && <p className="muted" role="status">Loading saved snapshot…</p>}
      {refresh?.in_progress && <p className="muted" role="status">Refreshing market data…</p>}
      {refresh?.last_error && <p className="caution" role="status">
        {refresh.last_error}{headline && <> <span>Showing the last saved snapshot.</span></>}
      </p>}
      {headline && (pending || error) && <p role="status" className="caution">
        {pending ? "Checking for an updated summary…" : `${error} Showing the previous summary.`}
      </p>}
      {headline && <p className="brief-headline">{headline}</p>}
      {!headline && !loading && !refresh?.in_progress && <div className="action-row">
          <span className="muted">{error || "No daily summary available yet."}</span>
          <button className="ui-button" type="button" onClick={onRetry}>Retry</button>
        </div>}
      <MarketSignals overview={overview} />
      <BulletSection title={summary?.regime_label
        ? "Regime analysis · " + summary.regime_label.replaceAll("_", " ")
        : "Regime analysis"} items={summary?.regime_summary} evidence={evidence} />
      <div className="briefing-grid">
        <BulletSection title="Key changes" items={summary?.key_changes} evidence={evidence} />
        <BulletSection title="Risks to watch" items={summary?.risks_to_watch} evidence={evidence} />
      </div>
      {mood && <div className="brief-mood">
        <div>5D market mood {mood.label && <strong>{mood.label}</strong>} · Qualitative signal</div>
        {mood.drivers?.map((driver, i) => <Claim key={i} item={driver} evidence={evidence} />)}
      </div>}
      <BulletSection title="Limitations" items={summary?.limitations} sourced={false} />

      {canExpand && <details className="narrative-details">
        <summary>Data provenance and validation</summary>
        {summary?.headline && <p className="claim-note">Expand a statement to see its supporting indicators. The headline has no separate citation.</p>}
        {check && <p className="claim-note">{check[1]}</p>}
        {dates?.oldest && dates?.latest && <p className="claim-note">Observations span {dates.oldest} – {dates.latest}</p>}
        {refresh?.observations_latest && refresh.observations_latest !== latest &&
          <p className="claim-note">Market observations through {refresh.observations_latest}</p>}
        {refresh && <p className="claim-note">{refresh.last_success_at
          ? `Last successful update · ${formatRefreshTime(refresh.last_success_at)}`
          : "No successful refresh has been recorded yet."}</p>}
      </details>}
    </TerminalPanel>
  );
}
