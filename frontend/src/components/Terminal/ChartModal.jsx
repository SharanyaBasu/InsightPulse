import { Link } from "react-router-dom";
import { useState } from "react";
import { AreaChart, Area, XAxis, YAxis, ResponsiveContainer, Tooltip, CartesianGrid } from "recharts";
import Dialog from "./Dialog";
import DataState from "./DataState";
import ChartControls from "./ChartControls";
import ChartTooltip from "./ChartTooltip";
import { windowRows, assetUnit, shortDate, numberLabel } from "../../context/chartData";

export default function ChartModal({ asset, data = [], loading, error, onRetry, onClose, initialPeriod = 63, sector = false }) {
  const [period, setPeriod] = useState(initialPeriod);
  const rows = windowRows(data, sector && period ? period+1 : period);
  const complete = !sector || !period || rows.length === period + 1;
  const first = rows[0], last = rows.at(-1);
  const benchmark = complete && first?.benchmark > 0 && last?.benchmark > 0
    ? (last.benchmark / first.benchmark - 1) * 100 : null;
  const change = complete && rows.length > 1 && rows[0].price !== 0 ? (rows.at(-1).price / rows[0].price - 1) * 100 : null;
  const unit = assetUnit(asset.symbol);
  return <Dialog title={`${asset.name || asset.symbol} · History`} onClose={onClose}>
    {error && rows.length > 0 && <DataState error title="History refresh failed" message="Showing previously loaded observations." onRetry={onRetry} loading={loading} />}
    {loading && !rows.length ? <DataState title="Loading price history…" /> : error && !rows.length ? <DataState error title="History unavailable" message="The history request failed. Try again." onRetry={onRetry} loading={loading} /> : !rows.length ? <DataState title="No history for this asset" message="This asset has no observations in the history feed yet." onRetry={onRetry} loading={loading} /> : <>
      <div className="chart-value"><strong>{numberLabel(rows.at(-1).price)}</strong><span>{unit}</span>{change != null && <span style={{ color: change > 0 ? "var(--green)" : change < 0 ? "var(--red)" : "var(--text-soft)" }}>{change > 0 ? "+" : ""}{change.toFixed(2)}% over displayed period</span>}</div>
      <div className="action-row">
        <span className="muted">{asset.symbol.toUpperCase()} · {last.date}</span>
        {asset.symbol !== "slope_2s10s" && <Link className="ui-button" to={"/cross-asset?asset="+encodeURIComponent(asset.symbol)+"&period="+period+(sector ? "&start=previous" : "")}>Compare with {asset.symbol === "sp500" ? "gold" : "S&P 500"} ↗</Link>}
      </div>
      {sector && <p>{!complete ? "Insufficient history for this period" : benchmark == null ? "S&P 500 comparison unavailable" : "S&P 500 over the same dates · "+benchmark.toFixed(2)+"%"}</p>}
      <ChartControls value={period} onChange={setPeriod} rows={rows} />
      <p className="muted">Closing observations · {unit}. {sector ? "Each return includes the starting close." : "Period buttons use 21, 63 or 252 observations."}</p>
      <div className="chart-frame"><ResponsiveContainer width="100%" height="100%"><AreaChart data={rows} margin={{ right: 12, top: 12 }} accessibilityLayer>
        <CartesianGrid vertical={false} stroke="var(--panel-border)" />
        <XAxis dataKey="date" tickFormatter={shortDate} minTickGap={45} tick={{ fill: "var(--text-mute)", fontSize: 11 }} />
        <YAxis domain={["auto", "auto"]} width={70} tickFormatter={numberLabel} tick={{ fill: "var(--text-mute)", fontSize: 11 }} />
        <Tooltip content={<ChartTooltip unit={unit} />} />
        <Area dataKey="price" name={asset.name || asset.symbol} stroke="var(--green)" fill="var(--accent-wash)" strokeWidth={2} isAnimationActive={false} />
      </AreaChart></ResponsiveContainer></div>
    </>}
  </Dialog>;
}
