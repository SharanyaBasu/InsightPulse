import { useState } from "react";
import { useMarketData } from "../context/useMarketData";
import useHistory from "../hooks/useHistory";
import TerminalLoader from "../components/Terminal/TerminalLoader";
import TerminalPanel from "../components/Terminal/TerminalPanel";
import PageHeader from "../components/Terminal/PageHeader";
import DataState from "../components/Terminal/DataState";
import HeatmapGrid from "../components/Terminal/HeatmapGrid";
import ChartModal from "../components/Terminal/ChartModal";

const periods = { "1M":21, "3M":63, "1Y":252 };

function ranked(sectors, history, count, order) {
  return sectors.map(item => {
    const series = (history || []).filter(row => Number.isFinite(row[item.symbol]) && row[item.symbol] > 0)
      .map(row => ({date:row.date,price:row[item.symbol],benchmark:row.sp500}));
    const rows = series.slice(-count-1);
    const move = rows.length > count ? (rows.at(-1).price / rows[0].price - 1) * 100 : null;
    return {...item, name:item.sector, move, series, dates:move == null ? "" : rows[0].date + " – " + rows.at(-1).date};
  }).sort((a,b) => (a.move == null) - (b.move == null) || order * (b.move - a.move));
}

export default function SectorsPage() {
  const { overview, loading, error, refresh, refreshing } = useMarketData();
  const feed = useHistory();
  const [period,setPeriod] = useState("1M");
  const [order,setOrder] = useState(1);
  const [list,setList] = useState(false);
  const [selected,setSelected] = useState(null);
  if (loading) return <TerminalLoader />;
  const sectors = ranked(overview?.sectors || [],feed.history,periods[period],order);
  return <div className="page-stack">
    <PageHeader eyebrow="Market breadth" title="Sectors & regions" description="Explore sector ETF returns and compare them with the S&P 500 over the same dates." />
    {error && <DataState error title="Market snapshot unavailable" message={overview ? "Showing the previous snapshot." : "Try again to load market performance."} onRetry={refresh} loading={refreshing} />}
    <TerminalPanel title="Sector rotation">
      <div className="action-row">
        {Object.keys(periods).map(label => <button key={label} className="ui-button" aria-pressed={period===label} onClick={() => setPeriod(label)}>{label}</button>)}
        <select className="ui-button" aria-label="Rank sectors" value={order} onChange={e => setOrder(Number(e.target.value))}><option value="1">Strongest first</option><option value="-1">Weakest first</option></select>
        <button className="ui-button" onClick={() => setList(!list)}>{list ? "Heatmap" : "Ranked list"}</button>
      </div>
      <p className="muted">{periods[period]} trading intervals · Select a sector for history. A dash means insufficient data.</p>
      {feed.error && <DataState error title="History unavailable" onRetry={feed.refresh}/>}
      {feed.loading ? <TerminalLoader/> : !sectors.length ? <DataState title="No sector data available" /> :
        list ? sectors.map(row => <button key={row.symbol || row.sector} className="mover-row" onClick={() => setSelected(row)}>
          <span>{row.sector} · {row.symbol?.toUpperCase()} {row.dates}</span><strong>{row.move == null ? "—" : row.move.toFixed(2)+"%"}</strong>
        </button>) : <HeatmapGrid items={sectors} labelKey="sector" valueKey="move" onSelect={setSelected}/>}
    </TerminalPanel>
    <TerminalPanel title="Regional performance · 1M">{overview?.regions?.length ? <HeatmapGrid items={overview.regions} labelKey="region" valueKey="change_1m" columns={4}/> : <DataState title="No regional data available"/>}</TerminalPanel>
    {selected && <ChartModal asset={selected} data={selected.series} initialPeriod={periods[period]} sector onClose={() => setSelected(null)}/>}
  </div>;
}
