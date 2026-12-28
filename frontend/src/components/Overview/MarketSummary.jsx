import RegimeLabel from "./RegimeLabel";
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

const sectionTitleStyle = (accent) => ({
  fontSize: "0.65rem",
  fontWeight: 600,
  color: accent,
  textTransform: "uppercase",
  letterSpacing: "0.1em",
  marginBottom: "0.35rem",
});

function BulletSection({ title, items, accent = "var(--cyan)", evidence = {}, sourced = true }) {
  const claims = (Array.isArray(items) ? items : items ? [items] : [])
    .map((item, index) => ({ item, index }))
    .filter(({ item }) => bulletText(item));

  if (!claims.length) return null;

  return (
    <div style={{ marginTop: "0.65rem" }}>
      <div style={sectionTitleStyle(accent)}>{title}</div>
      {claims.map(({ item, index }) => (
        sourced ? (
          <Claim key={`${title}-${index}`} item={item} evidence={evidence} />
        ) : (
          <p key={`${title}-${index}`} className="claim-note" style={{ color: "var(--text-soft)" }}>
            {bulletText(item)}
          </p>
        )
      ))}
    </div>
  );
}

function MoodStrip({ mood, evidence }) {
  if (!mood) return null;

  const label = mood.label || "neutral";
  const color =
    label === "bullish"
      ? "var(--green)"
      : label === "bearish"
        ? "var(--red)"
        : "var(--amber)";
  return (
    <div
      style={{
        marginTop: "0.65rem",
        padding: "0.45rem 0.55rem",
        border: "1px solid var(--panel-border)",
        borderRadius: "var(--radius)",
        display: "flex",
        flexWrap: "wrap",
        gap: "0.5rem 1rem",
        alignItems: "baseline",
        fontSize: "0.75rem",
      }}
    >
      <span style={{ color: "var(--text-mute)", textTransform: "uppercase", letterSpacing: "0.08em" }}>
        5-day mood
      </span>
      <span style={{ color, fontWeight: 700 }}>{label}</span>
      <span className="muted">Qualitative signal</span>
      {mood.drivers?.length > 0 && (
        <div style={{ flex: "1 1 100%" }}>
          {mood.drivers.map((driver, index) => (
            <Claim key={`mood-${index}`} item={driver} evidence={evidence} />
          ))}
        </div>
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

const riskLabels = { "Risk-On": "Taking risk", "Risk-Off": "Seeking safety", Neutral: "Balanced" };
const conditionLabels = {
  "Transitional / Unstable": "Mixed signals",
  "Growth Regime": "Growth",
  "Liquidity Stress": "Tight liquidity",
  "Inflationary Regime": "Inflation pressure",
};
const trendLabels = { Bullish: "Rising", Bearish: "Falling", Neutral: "Mixed" };

// Compare like-dated closes. A yield move has different units and stays in the rates panel.
function closingHeadline(cards = []) {
  const index = cards.find(card => card.symbol === "sp500");
  if (!index?.observed_on || !Number.isFinite(index.change_1d)) return null;
  const names = { gold: "gold", oil: "WTI crude", usd_index: "the US dollar index" };
  const other = cards.filter(card => Object.hasOwn(names, card.symbol) &&
    card.observed_on === index.observed_on && Number.isFinite(card.change_1d))
    .sort((a, b) => Math.abs(b.change_1d) - Math.abs(a.change_1d))[0];
  if (!other) return null;
  function move(value) {
    const amount = Math.abs(value).toFixed(2);
    if (amount === "0.00") return "closed flat";
    return (value > 0 ? "rose " : "fell ") + amount + "%";
  }
  const join = index.change_1d * other.change_1d < 0 ? ", while " : " and ";
  return `The S&P 500 ${move(index.change_1d)}${join}${names[other.symbol]} ${move(other.change_1d)}.`;
}

function MarketSignals({ sentiment, regime }) {
  if (!sentiment?.label && !sentiment?.equity_trend && !regime?.regime) return null;
  return (
    <dl className="brief-signals">
      {sentiment?.label && <div><dt>Risk appetite</dt><dd>{riskLabels[sentiment.label] || sentiment.label}</dd></div>}
      {sentiment?.equity_trend && <div><dt>S&P 500 trend</dt><dd>{trendLabels[sentiment.equity_trend] || sentiment.equity_trend}</dd></div>}
      {regime?.regime && <div><dt>Market conditions</dt><dd>{conditionLabels[regime.regime] || regime.regime}</dd></div>}
    </dl>
  );
}

export default function MarketSummary({ summary, loading, pending, error, onRetry, sentiment, regime, cards }) {
  const close = closingHeadline(cards);
  const headline = summary?.headline || (typeof summary?.summary === "string" && summary.summary.trim());
  const refresh = summary?.refresh;
  const evidence = summary?.evidence || {};
  const check = checks[summary?.validation?.status];
  const dates = summary?.data_as_of;
  const latest = dates?.latest || refresh?.observations_latest;
  const drivers = sentiment?.drivers || [];
  const canExpand = headline || sentiment?.label || drivers.length > 0 || regime?.regime || refresh;

  return (
    <TerminalPanel title="Daily brief" className="takeaway-panel" headerRight={
      <div className="brief-meta">
        {latest && <span>Brief through {latest}</span>}
        {check && <span className={summary.validation.status === "verified" ? "verified" : "caution"}>Brief · {check[0]}</span>}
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
      {(close || headline) && <p className="brief-headline">{close || headline}</p>}
      {!headline && !loading && !refresh?.in_progress && <div className="action-row">
          <span className="muted">{error || "No daily summary available yet."}</span>
          <button className="ui-button" type="button" onClick={onRetry}>Retry</button>
        </div>}
      <MarketSignals sentiment={sentiment} regime={regime} />

      {canExpand && <details className="narrative-details">
        <summary>Explore drivers, risks and sources</summary>
        {close && headline && <p className="brief-drivers">{headline}</p>}
        {summary?.headline && <p className="claim-note">Expand a statement to see its supporting indicators.</p>}
        {check && <p className="claim-note">{check[1]}</p>}
        <BulletSection title="Market backdrop" items={summary?.regime_summary} evidence={evidence} />
        <div className="briefing-grid">
          <BulletSection title="What changed" items={summary?.key_changes} evidence={evidence} />
          <BulletSection title="Risks to watch" items={summary?.risks_to_watch} evidence={evidence} />
        </div>
        <MoodStrip mood={summary?.mood_5d} evidence={evidence} />
        {summary?.regime_label && <p className="claim-note">Brief classification · {summary.regime_label.replaceAll("_", " ")}</p>}
        {sentiment?.label && <p className="brief-drivers">
          Risk appetite · {sentiment.label}{Number.isFinite(sentiment.score) && ` (score ${sentiment.score.toFixed(2)})`}
          {drivers.length > 0 && <span>Strongest signals · {drivers.join(" · ")}</span>}
        </p>}
        {regime?.regime && <RegimeLabel regime={regime} />}
        <BulletSection title="Limitations" items={summary?.limitations} sourced={false} />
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
