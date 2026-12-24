import { MACRO_INPUT_FIELDS } from "./macroInputs.js";

export const RUNS_KEY = "insightpulse.runs.v1";
const BUNDLE = "scenario-playground-ridge-v1.0.0";

export function validInputs(inputs) {
  return inputs && typeof inputs === "object" && !Array.isArray(inputs)
    && Object.keys(inputs).length === MACRO_INPUT_FIELDS.length
    && MACRO_INPUT_FIELDS.every(({key,min,max}) => Number.isFinite(inputs[key]) && inputs[key] >= min && inputs[key] <= max);
}

export function sharedInputs(search) {
  const params = new URLSearchParams(search);
  if (!params.has("scenario")) return null;
  try {
    const inputs = JSON.parse(params.get("scenario"));
    if (params.getAll("scenario").length === 1 && params.getAll("bundle").length === 1 &&
        params.get("bundle") === BUNDLE && validInputs(inputs)) {
      return {inputs, notice:"Shared assumptions loaded. Review before running. The latest available baseline will be used."};
    }
  } catch { /* Keep local assumptions intact on malformed links. */ }
  return {notice:"Invalid assumptions or unsupported model version. Shared inputs were ignored."};
}

export function shareLink(run, origin) {
  if (!validInputs(run.inputs) || run.bundle !== BUNDLE) throw new Error("Incompatible run");
  const url = new URL("/scenario", origin);
  url.searchParams.set("bundle", run.bundle);
  url.searchParams.set("scenario", JSON.stringify(run.inputs));
  return url.href;
}

export function compatible(a,b) {
  return Boolean(a && b && a.id !== b.id && a.model && a.model === b.model &&
    a.bundle && a.bundle === b.bundle && a.baseline && a.baseline === b.baseline &&
    a.horizon === b.horizon && a.snapshot != null && a.snapshot === b.snapshot &&
    a.cutoff === b.cutoff && a.refreshed === b.refreshed);
}

export function validRun(run) {
  return run && typeof run.id === "string" && typeof run.name === "string"
    && validInputs(run.inputs) && Number.isFinite(Date.parse(run.time))
    && ["model","bundle","baseline","summary"].every(key => typeof run[key] === "string")
    && Number.isInteger(run.horizon) && Array.isArray(run.outputs) && run.outputs.length === 12
    && run.outputs.every(row => row && typeof row.label === "string" && typeof row.key === "string"
      && ["basis_points","percent"].includes(row.unit) && Number.isFinite(row.difference)
      && Number.isFinite(row.baseline_prediction) && Number.isFinite(row.scenario_prediction));
}

export function captureRun(result, inputs, time) {
  const details = result?.calculation_details;
  if (!details || !time) return null;
  const run = {
    id:time.toISOString(), time:time.toISOString(), name:time.toLocaleString(), inputs,
    summary:result.summary, model:details.model_version, bundle:details.bundle_version,
    baseline:details.baseline_date, horizon:details.horizon_trading_days,
    snapshot:result.state?.snapshot_id, cutoff:result.state?.information_cutoff_at,
    refreshed:result.state?.refreshed_at, warnings:[...(result.warnings || []), ...(result.state?.warnings || [])],
    explanation:result.explanation, confidence:result.asset_confidence, contributions:result.asset_contributions,
    limitations:"Historical predictive associations only. Incremental impacts are scenario minus baseline, with no causal or accuracy guarantee.",
    outputs:Object.entries(details.targets).map(([key, target]) => ({key,...target})),
  };
  return validRun(run) ? run : null;
}
