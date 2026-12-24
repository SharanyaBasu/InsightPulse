import { useState } from "react";
import { MACRO_INPUT_FIELDS } from "../../context/macroInputs";
import { useMacroInputs } from "../../context/useMacroInputs";
import { RUNS_KEY, captureRun, compatible, shareLink, validRun } from "../../context/scenarioRuns";
import Dialog from "../Terminal/Dialog";

function readRuns() {
  try {
    const data = JSON.parse(localStorage.getItem(RUNS_KEY) || "[]");
    return Array.isArray(data) ? data.filter(validRun) : [];
  } catch { return []; }
}

function download(run) {
  const href = URL.createObjectURL(new Blob([JSON.stringify(run,null,2)], {type:"application/json"}));
  const link = document.createElement("a");
  link.href = href;
  link.download = "InsightPulse-" + run.time.replaceAll(":","-") + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(href),1000);
}

const fixed = value => Number(value.toFixed(4)).toLocaleString(undefined,{maximumFractionDigits:4});

function RunTable({a,b}) {
  const compare = compatible(a,b);
  const other = Object.fromEntries((compare ? b.outputs : []).map(row => [row.key,row]));
  return <>
    <p className="muted">Historical run · {new Date(a.time).toLocaleString()} · Baseline {a.baseline} · {a.horizon} trading days · {a.bundle}</p>
    <p>{a.summary}</p>
    {b && !compare && <p role="alert">Choose two distinct runs with the same model, horizon and baseline snapshot to compare.</p>}
    <div className="data-scroll"><table className="research-table">
      <thead><tr><th>Assumptions</th><th>Run A</th>{compare && <th>Run B</th>}</tr></thead>
      <tbody>{MACRO_INPUT_FIELDS.map(({key,label,unit}) => <tr key={key} className={compare && a.inputs[key] !== b.inputs[key] ? "selected-row" : ""}>
        <th scope="row">{label} ({unit})</th><td>{a.inputs[key]}</td>{compare && <td>{b.inputs[key]}</td>}
      </tr>)}</tbody>
    </table></div>
    <div className="data-scroll"><table className="research-table">
      <thead><tr><th>Additional impact</th><th>Run A</th>{compare && <><th>Run B</th><th>B − A</th></>}</tr></thead>
      <tbody>{a.outputs.map(row => {
        const unit = row.unit === "basis_points" ? "bps" : "%";
        const right = other[row.key];
        return <tr key={row.key}><th scope="row">{row.label}</th><td>{fixed(row.difference)} {unit}</td>
          {compare && (right?.unit === row.unit ? <><td>{fixed(right.difference)} {unit}</td><td>{fixed(right.difference - row.difference)} {unit === "%" ? "pp" : "bps"}</td></> : <td colSpan={2}>Unavailable</td>)}
        </tr>;
      })}</tbody>
    </table></div>
    <p className="muted">Changed assumptions are highlighted. Differences use percentage points (pp) or basis points (bps). These hypothetical effects have no causal guarantee.</p>
  </>;
}

export default function RunLibrary() {
  const {scenarioResult,submittedInputs,lastRunAt,replaceInputs} = useMacroInputs();
  const current = captureRun(scenarioResult,submittedInputs,lastRunAt);
  const [runs,setRuns] = useState(readRuns);
  const [open,setOpen] = useState(false);
  const [left,setLeft] = useState("");
  const [right,setRight] = useState("");
  const [error,setError] = useState("");
  const [link,setLink] = useState("");
  const a = runs.find(run => run.id === left) || runs[0];
  const b = runs.find(run => run.id === right);
  const saved = runs.some(run => run.id === current?.id);

  function persist(next) {
    try {
      localStorage.setItem(RUNS_KEY,JSON.stringify(next));
      setRuns(next);
      setError("");
      return true;
    } catch {
      setError("Browser storage is full or unavailable. Export the run to keep a copy.");
      return false;
    }
  }

  return <div>
    <div className="action-row">
      <button className="ui-button" onClick={() => setOpen(true)}>Saved runs ({runs.length})</button>
      {current && <>
        <button className="ui-button" disabled={saved} onClick={() => {
          if (persist([current,...runs])) {setLeft(current.id); setRight("");}
        }}>{saved ? "Run saved" : "Save displayed run"}</button>
        <button className="ui-button" onClick={() => download(current)}>Export JSON</button>
        <button className="ui-button" onClick={() => {
          try {setLink(shareLink(current,window.location.origin));}
          catch {setError("This model version cannot be shared.");}
        }}>Share assumptions</button>
      </>}
    </div>
    {link && <label>Assumptions only <input className="ui-button" style={{width:"100%"}} readOnly value={link} onFocus={e => e.target.select()} /></label>}
    {!open && error && <p role="alert">{error}</p>}
    {open && <Dialog title="Saved runs" onClose={() => setOpen(false)}>
      <p className="muted">Saved in this browser. Restoring inputs keeps the displayed result until you run again.</p>
      {error && <p role="alert">{error}</p>}
      {!a ? <p>Run a scenario, then choose Save displayed run.</p> : <>
        <div className="action-row">
          <label>Run A <select aria-label="Run A" className="ui-button" value={a.id} onChange={e => setLeft(e.target.value)}>{runs.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
          <label>Run B <select aria-label="Run B" className="ui-button" value={b?.id || ""} onChange={e => setRight(e.target.value)}><option value="">Select to compare</option>{runs.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
          <button className="ui-button" disabled={!b} onClick={() => {setLeft(b.id);setRight(a.id);}}>Swap</button>
        </div>
        <div className="action-row">
          <form key={a.id} onSubmit={e => {
            e.preventDefault();
            const name = new FormData(e.currentTarget).get("name").trim();
            if (name) persist(runs.map(r => r.id === a.id ? {...a,name} : r));
          }}>
            <input className="ui-button" aria-label="Run A name" name="name" maxLength={70} defaultValue={a.name} required />
            <button className="ui-button">Rename</button>
          </form>
          <button className="ui-button" onClick={() => {replaceInputs(a.inputs);setOpen(false);}}>Restore inputs</button>
          <button className="ui-button" onClick={() => download(a)}>Export A</button>
          <button className="ui-button" onClick={() => {
            if (window.confirm("Delete this saved run?") && persist(runs.filter(r => r !== a))) setRight("");
          }}>Delete A</button>
        </div>
        <RunTable a={a} b={b}/>
      </>}
    </Dialog>}
  </div>;
}
