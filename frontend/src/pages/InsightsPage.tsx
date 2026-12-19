import { useEffect, useState } from 'react';
import { Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ReferenceLine, ResponsiveContainer,
  Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts';
import { fmt, formatClock, formatDateTime, pct } from '../components/Status';

type Measurement = Record<string, number | null>;
type MethodTable = Record<string, Measurement>;
interface Benchmarks {
  metrics: {
    dataset_summary: { pm25_valid: number; pm25_completeness: number; first_observed_at: string; last_observed_at: string };
    performance_by_horizon: (Measurement & { pinball?: unknown })[];
    unseen_station_results: { unseen: Measurement[]; same_stations_seen: Measurement[] };
  };
  model: { model_version: string; feature_count: number; horizons: number[]; nominal_coverage: number;
    training_stations: { latitude: number; longitude: number; name: string }[] };
  sample: ({ time: string } & Record<'Observed later' | 'Q50' | 'Persistence', number | null>)[];
}
type Column = { key: string; title: string; format?: (value?: number | null) => string };
const maecolumns = [{ key:'mae',title:'MAE' },{ key:'rmse',title:'RMSE' },{ key:'coverage',title:'Coverage',format:pct },
  { key:'width',title:'Mean width' },{ key:'availability',title:'Availability',format:pct }];

function MetricsTable({ values, columns, keyName }: { values: MethodTable; columns: Column[]; keyName: string }) {
  return <div className="table-scroll"><table><thead><tr><th>{keyName}</th>{columns.map(col => <th key={col.key}>{col.title}</th>)}</tr></thead>
    <tbody>{Object.entries(values).map(([name,row]) => <tr key={name}><th scope="row">{name}</th>
      {columns.map(col => <td key={col.key}>{(col.format ?? fmt)(row[col.key])}</td>)}</tr>)}</tbody></table></div>;
}

export function InsightsPage() {
  const [data, setData] = useState<Benchmarks>();
  const [error, setError] = useState('');
  useEffect(() => {
    const abort = new AbortController();
    void fetch('/model-insights.json', { signal: abort.signal }).then(reply => {
      if (!reply.ok) throw new Error('The packaged analysis could not be loaded.');
      return reply.json() as Promise<Benchmarks>;
    }).then(value => { if (!abort.signal.aborted) setData(value); }).catch(cause => { if (!abort.signal.aborted) setError(cause.message); });
    return () => abort.abort();
  }, []);
  if (!data) return <div className="page-stack"><div className="page-title-block"><h2>Model insights</h2></div><p role={error ? 'alert' : 'status'}>{error || 'Loading historical model metrics…'}</p></div>;
  const { metrics, model, sample } = data;
  const horizon = metrics.performance_by_horizon;
  const seenByLead = new Map(metrics.unseen_station_results.same_stations_seen.map(row => [row.horizon_hours, row.mae]));
  const stationHoldout = metrics.unseen_station_results.unseen.map(row => ({
    lead: row.horizon_hours, unseen: row.mae, seen: seenByLead.get(row.horizon_hours) ?? null,
  }));
  return <div className="page-stack insights-page">
    <div className="page-title-block"><h2>Model insights</h2><p>Training data and historical performance of the North India station PM2.5 model.</p></div>
    <section className="dashboard-section">
      <div className="section-heading"><div><h2>Training dataset</h2><p>{formatDateTime(metrics.dataset_summary.first_observed_at)} to {formatDateTime(metrics.dataset_summary.last_observed_at)}</p></div>
        <span className="source-pill pill-local">{model.model_version}</span></div>
      <dl className="measure-grid"><div className="measure"><dt>Training stations</dt><dd>{model.training_stations.length}</dd></div>
        <div className="measure"><dt>Valid PM2.5 hours</dt><dd>{fmt(metrics.dataset_summary.pm25_valid)}</dd></div>
        <div className="measure"><dt>PM2.5 completeness</dt><dd>{pct(metrics.dataset_summary.pm25_completeness)}</dd></div>
        <div className="measure"><dt>Forecast leads</dt><dd>{model.horizons.join(', ')} h</dd></div></dl>
      <p>Gradient-boosted quantile models use lagged pollution, rolling summaries and calendar features. Q10, Q50 and Q90 represent the lower, median and upper station-model quantiles. Input timestamps follow an hourly grid, and production uses {model.feature_count} features.</p>
      <details className="phase6-disclosure"><summary>Training station distribution</summary>
        <ResponsiveContainer width="100%" height={280}><ScatterChart margin={{ left: 10, right: 18 }}>
          <CartesianGrid stroke="#e4ebe4"/><XAxis dataKey="longitude" name="Longitude" type="number" domain={['auto','auto']} unit="°E"/>
          <YAxis dataKey="latitude" name="Latitude" type="number" domain={['auto','auto']} unit="°N"/>
          <Tooltip content={({ payload }) => <div className="chart-tooltip">{payload?.[0]?.payload?.name}</div>}/>
          <Scatter name="Training sites" data={model.training_stations} fill="#32644f" isAnimationActive={false}/>
        </ScatterChart></ResponsiveContainer>
      </details>
    </section>
    <section className="dashboard-section"><h2>Station forecast performance</h2><p>Mean absolute error (MAE) in µg/m³ by forecast lead. The persistence baseline uses the latest available reading as the forecast. Lower error is better.</p>
      <ResponsiveContainer width="100%" height={275}><BarChart data={horizon}><CartesianGrid vertical={false} stroke="#e4ebe4"/>
        <XAxis dataKey="horizon_hours" unit=" h"/><YAxis/><Tooltip/><Legend/>
        <Bar dataKey="mae" fill="#28644a" name="ML MAE"/><Bar dataKey="persistence_mae" fill="#abbaac" name="Persistence MAE"/>
      </BarChart></ResponsiveContainer>
      <details className="phase6-disclosure"><summary>RMSE, interval coverage and width</summary>
        <MetricsTable keyName="Forecast lead" values={Object.fromEntries(horizon.map(row => [`+${row.horizon_hours} h`,row]))} columns={maecolumns}/>
        <ResponsiveContainer width="100%" height={230}><ComposedChart data={horizon}><XAxis dataKey="horizon_hours" unit=" h"/><YAxis domain={[0,1]} tickFormatter={pct}/>
          <Tooltip formatter={value => pct(Number(value))}/><Legend/>
          <ReferenceLine y={model.nominal_coverage} stroke="#9b6a33" strokeDasharray="4 4" label="Nominal coverage"/>
          <Line connectNulls={false} type="linear" dataKey="coverage" stroke="#28644a" name="Observed coverage"/>
        </ComposedChart></ResponsiveContainer>
        <p className="chart-note">Station-model intervals have a nominal {pct(model.nominal_coverage)} coverage target. Spatial window ranges have a different interpretation.</p>
      </details>
      <details className="phase6-disclosure"><summary>Seen and unseen locations</summary>
        <p>MAE in µg/m³ on the same test stations, with and without their data in training.</p>
        <ResponsiveContainer width="100%" height={250}><BarChart data={stationHoldout}>
          <CartesianGrid vertical={false} stroke="#e4ebe4"/><XAxis dataKey="lead" unit=" h"/><YAxis/><Tooltip/><Legend/>
          <Bar dataKey="seen" fill="#28644a" name="Stations included in training"/>
          <Bar dataKey="unseen" fill="#a1734c" name="Stations held out"/>
        </BarChart></ResponsiveContainer>
      </details>
      <details className="phase6-disclosure"><summary>Observed versus predicted example</summary>
        <ResponsiveContainer width="100%" height={250}><ComposedChart data={sample}><XAxis dataKey="time" tickFormatter={formatClock}/><YAxis/><Tooltip/><Legend/>
          <Line dataKey="Observed later" stroke="#263b50" connectNulls={false}/><Line dataKey="Q50" stroke="#2d654e" connectNulls={false}/>
          <Line dataKey="Persistence" stroke="#a1734c" connectNulls={false}/></ComposedChart></ResponsiveContainer>
        <p className="chart-note">Recorded station forecast · hourly PM2.5 in µg/m³.</p>
      </details>
    </section>
  </div>;
}
