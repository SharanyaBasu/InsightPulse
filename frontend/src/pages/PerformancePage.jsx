import { useState } from "react";
import { Link } from "react-router-dom";
import report from "../context/validation-v1.json";
import PageHeader from "../components/Terminal/PageHeader";
import TerminalPanel from "../components/Terminal/TerminalPanel";

const better = row => parseFloat(row.change) > 0;
const wins = report.targets.filter(better).length;

export default function PerformancePage() {
  const [target, select] = useState(report.targets[0]);
  const [date, actual, prediction, error] = target.worst;
  const max = Math.max(...target.vix.map(Number));
  return <div className="page-stack">
    <PageHeader eyebrow={report.version} title="Model performance"
      description="How well did the model predict 21-session market moves on dates held out from each training window?">
      <Link className="ui-button" to="/scenario">Open Playground ↗</Link>
    </PageHeader>
    <div className="research-grid">
      <TerminalPanel title="Walk-forward validation">
        <p className="eyebrow">{report.start} – {report.end}</p>
        <h2>{wins} of {report.targets.length} targets beat the best simple benchmark on average absolute error</h2>
        <p className="muted">{report.count} observations per target across {report.folds} consecutive validation periods. The model trained only on earlier observations with completed outcomes. The final test period remains sealed.</p>
        <p>These results measure historical prediction error. They cannot establish the causal effect of a hypothetical shock.</p>
      </TerminalPanel>
      <TerminalPanel title="Error by volatility" headerRight={<select className="ui-button" aria-label="Performance target" value={target.name} onChange={e => select(report.targets.find(t => t.name === e.target.value))}>{report.targets.map(t => <option key={t.name}>{t.name}</option>)}</select>}>
        {target.vix.map((value, i) => <div className="error-bar" key={i}>
          <span>{["Low VIX", "Mid VIX", "High VIX"][i]}</span>
          <span style={{width: Number(value) / max * 100 + "%"}} />
          <strong>{value} {target.unit}</strong>
        </div>)}
        <p className="muted">Average absolute error by VIX level at the start of each observation. Group sizes vary.</p>
        <p>Largest miss · {date}</p>
        <p>Predicted <strong>{prediction}</strong> · Actual <strong>{actual}</strong> · Error <strong>{error}</strong></p>
      </TerminalPanel>
    </div>
    <TerminalPanel title="All targets · lower error is better">
      <div className="data-scroll" tabIndex={0}><table className="research-table">
        <thead><tr>{["Target","Unit","MAE","Best simple MAE","Improvement","RMSE","Direction correct","R²","Folds won"].map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{report.targets.map(t => <tr key={t.name} className={target === t ? "selected-row" : ""}>
          <th scope="row"><button className="ui-button" onClick={() => select(t)} aria-pressed={t === target}>{t.name}</button></th>
          <td>{t.unit}</td><td>{t.mae}</td><td>{t.benchmark}</td><td style={{color:better(t)?"var(--green)":"var(--red)"}}>{t.change}</td>
          <td>{t.rmse}</td><td>{t.direction}</td><td>{t.r2}</td><td>{t.wins}/{report.folds}</td>
        </tr>)}</tbody>
      </table></div>
      <p className="muted">Select a target to inspect its largest miss and volatility breakdown. Negative improvement means higher error than the best simple forecast.</p>
      <details><summary>How to read the evidence</summary>
        <p>MAE averages absolute errors. RMSE gives larger misses more weight. Return errors use percentage points (pp) and yield errors use basis points (bps). Negative R² indicates weak performance against a constant mean.</p>
        <p>Benchmarks use zero change, the training mean or a recent trailing return. The table shows the best by pooled MAE. Direction accuracy measures how often the predicted sign matched the outcome.</p>
        <a href="https://github.com/SharanyaBasu/InsightPulse/blob/5f855eb/markdown_files/scenario_modeling/13_ALL_TARGETS_REPORT.md">Read the evaluation report ↗</a>
      </details>
    </TerminalPanel>
  </div>;
}
