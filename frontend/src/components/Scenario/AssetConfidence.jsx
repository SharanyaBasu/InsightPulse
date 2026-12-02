const STATUS = {
  LOW_RESEARCH_CONFIDENCE: {
    label: "Low research confidence",
    reason: "The historical evaluation supports experimental use only.",
  },
  LOW_RESEARCH_CONFIDENCE_WITH_CONTEXT_WARNINGS: {
    label: "Low research confidence",
    reason: "The model is experimental and this run has warnings about the baseline or the combination of inputs.",
  },
  VERY_LOW_RESEARCH_CONFIDENCE: {
    label: "Very low research confidence",
    reason: "Historical evaluation found weak evidence for this asset’s model.",
  },
  OUTSIDE_HISTORICAL_SUPPORT: {
    label: "Outside historical support",
    reason: "At least one shock falls outside the training range, or the combination is far from past observations.",
  },
};

const SHOCK_LABELS = {
  fed_funds_rate_change_bps: "Fed Funds Rate Change",
  cpi_surprise_pct: "CPI Surprise",
  oil_price_change_pct: "Oil Price Change",
  gdp_growth_surprise_pct: "GDP Growth Surprise",
  unemployment_change_pct: "Unemployment Change",
  pmi_change_points: "PMI Change",
  dxy_change_pct: "DXY Change",
  vix_change_points: "VIX Change",
};

const FRESHNESS_LABELS = {
  FRESH: "Fresh",
  AGING: "Aging",
  STALE: "Stale",
  STATE_DATE_UNAVAILABLE: "Date unavailable",
  STATE_DATE_AFTER_DIAGNOSTIC_DATE: "Date is later than the evaluation date",
};

const WARNING_COPY = {
  WEAK_EVIDENCE_EXPERIMENTAL_RIDGE: "Historical evaluation found weak evidence for this asset.",
  LOW_CONFIDENCE_EXPERIMENTAL_RIDGE: "Historical evaluation supports experimental use only.",
  NONPOSITIVE_WALK_FORWARD_R_SQUARED: "The model had a zero or negative R² on historical forecasts.",
  RIDGE_NOT_BETTER_THAN_BEST_NAIVE_ON_BOTH_ERRORS: "The model failed to beat the best simple benchmark on both historical error measures.",
  NEGLIGIBLE_RIDGE_SCENARIO_RESPONSES: "Some shocks barely moved the forecast across the volatility conditions tested.",
  UNSTABLE_WALK_FORWARD_RESPONSE_DIRECTIONS: "Some shocks produced opposite directions of impact across historical test periods.",
  CONSERVATIVE_DIRECTION_REFERENCE_MISMATCH: "Some modeled directions differ from the research team’s plausibility checks.",
  CURRENT_VIX_REGIME_ERROR_ELEVATED: "Historical forecast error was higher under similar volatility conditions.",
  CURRENT_STATE_OUTSIDE_TRAINING_RANGE: "Some baseline market conditions fall outside the model’s training ranges.",
  OUTSIDE_OBSERVED_NEIGHBORHOOD: "This combination of shocks and market conditions falls outside the model’s observed range of combinations.",
  EXTREME_UNFAMILIAR_COMBINATION: "This combination of shocks and market conditions is far from those the model encountered in training.",
  UNUSUAL_COMBINATION: "This combination of shocks and market conditions is unusual compared with the model’s training data.",
};

function WarningList({ warnings }) {
  return warnings.length > 0 && (
    <ul>
      {warnings.map(({ code, message }) => <li key={code}>{WARNING_COPY[code] ?? message}</li>)}
    </ul>
  );
}

export function AssetConfidenceToggle({ asset, diagnostics, expanded, onClick }) {
  const status = STATUS[diagnostics?.overall_research_confidence];
  const label = status?.label ?? "Research confidence unavailable";
  return (
    <button
      type="button"
      className="asset-confidence-toggle"
      aria-label={`${asset.label}: ${label}`}
      aria-expanded={expanded}
      aria-controls={expanded ? "asset-confidence-panel" : undefined}
      onClick={onClick}
    >
      {label}
    </button>
  );
}

export function AssetConfidencePanel({ asset, diagnostics }) {
  const status = STATUS[diagnostics?.overall_research_confidence];
  const freshness = diagnostics?.state_freshness;
  const freshnessLabel = FRESHNESS_LABELS[freshness?.freshness_status];
  const freshnessAge = freshness?.calendar_age_days;
  const outside = diagnostics?.input_range?.outside_scenario_inputs;
  const warnings = diagnostics?.warnings;
  const modelWarnings = Object.entries(warnings ?? {})
    .filter(([category]) => !["input_range", "state_extrapolation", "state_freshness"].includes(category))
    .flatMap(([, entries]) => entries);
  const mae = diagnostics?.walk_forward_mae;
  const count = diagnostics?.walk_forward_rows;

  return (
    <section id="asset-confidence-panel" className="asset-confidence-panel" aria-labelledby="asset-confidence-heading">
      <h3 id="asset-confidence-heading">{asset.label} research confidence</h3>
      {status && <p>{status.reason}</p>}
      <p>
        Research confidence summarizes the model’s historical evidence and the limitations of this run.
        The model has no calibrated probability of correctness or validated uncertainty estimate for the hypothetical impact.
      </p>
      <dl>
        <div>
          <dt>Historical performance</dt>
          <dd>{Number.isFinite(mae) && Number.isInteger(count)
            ? `Average absolute forecast error was ${mae.toLocaleString(undefined, { maximumFractionDigits: 2 })} ${asset.unit === "bps" ? "bps" : "percentage points"} across ${count} historical out-of-sample forecasts.`
            : "Historical forecast performance is unavailable for this run."}</dd>
        </div>
        <div>
          <dt>Input support</dt>
          <dd>
            {outside?.length > 0
              ? `Shocks outside the training range: ${outside.map((field) => SHOCK_LABELS[field] ?? field.replaceAll("_", " ")).join(", ")}.`
              : outside ? "All submitted shocks are within their individual training ranges."
                : "Historical input support is unavailable for this run."}
            <WarningList warnings={warnings?.state_extrapolation ?? []} />
          </dd>
        </div>
        <div>
          <dt>Baseline freshness</dt>
          <dd>
            {freshnessLabel ?? "Baseline freshness is unavailable for this run."}
            {freshness?.state_sample_date && ` · ${freshness.state_sample_date}`}
            {Number.isInteger(freshnessAge) && freshnessAge >= 0 && ` · ${freshnessAge} ${freshnessAge === 1 ? "day" : "days"} old at the time of the run`}
          </dd>
        </div>
        <div>
          <dt>Model warnings</dt>
          <dd>{modelWarnings.length > 0
            ? <WarningList warnings={modelWarnings} />
            : warnings ? "No additional warnings were reported."
              : "Model warnings are unavailable for this run."}</dd>
        </div>
      </dl>
    </section>
  );
}
