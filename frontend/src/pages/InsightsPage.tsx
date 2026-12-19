import { useEffect, useState } from 'react';
import { Activity, ArrowRight, Cloud, Cpu, Database, RadioTower, Sparkles } from 'lucide-react';
import { Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ReferenceLine, ResponsiveContainer,
  Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts';
import { checkReady, getAnalytics } from '../services/api';
import { fmt, formatClock, formatDateTime, label, pct } from '../components/Status';
import type { DataMode } from '../types/api';

type Measurement = Record<string, number | null>;
type MethodTable = Record<string, Measurement>;
interface Benchmarks {
  metrics: {
    dataset_summary: { station_hours: number; pm25_valid: number; pm25_completeness: number; first_observed_at: string; last_observed_at: string };
    performance_by_horizon: (Measurement & { pinball?: unknown })[];
    unseen_station_results: { unseen: Measurement[]; same_stations_seen: Measurement[] };
    calibration_results: { before: Measurement[]; after: Measurement[] };
  };
  model: { model_version: string; feature_count: number; horizons: number[]; nominal_coverage: number;
    weather_mode: string; training_stations: { latitude: number; longitude: number; name: string }[] };
  sample: ({ time: string } & Record<'Observed later' | 'Q50' | 'Persistence', number | null>)[];
  spatial: { benchmark: string; availability_assumption: string; overall: MethodTable; matched: MethodTable;
    intervals: MethodTable; prior: MethodTable; groups: Record<string, (Measurement & { group?: unknown })[]> };
  recommendations: { protocol: string; results: MethodTable; stress: {
    nearest_donor_removed: Measurement; validation_delay_hours: MethodTable; distance_bands: MethodTable;
    observation_age_bands: MethodTable; duration_hours: MethodTable } };
  ablation: MethodTable;
  generative: Measurement & { model: string };
}
type Column = { key: string; title: string; format?: (value?: number | null) => string };
const strategies: Record<string,string> = { lowest_predicted_pollution: 'Mean-only', balanced_composite: 'Balanced composite',
  balanced_decomposed: 'Balanced decomposed', optimized_spatial_ml: 'Spatial ML', spatial_persistence: 'Spatial persistence' };
const maecolumns = [{ key:'mae',title:'MAE' },{ key:'rmse',title:'RMSE' },{ key:'coverage',title:'Coverage',format:pct },
  { key:'width',title:'Mean width' },{ key:'availability',title:'Availability',format:pct }];
const regretColumns = [{ key:'mean_regret',title:'Mean regret' },{ key:'median_regret',title:'Median regret' },
  { key:'p90_regret',title:'P90 regret' },{ key:'recommendation_availability',title:'Availability',format:pct }];

function MetricsTable({ values, columns, keyName = 'Method' }: { values: MethodTable; columns: Column[]; keyName?: string }) {
  return <div className="table-scroll"><table><thead><tr><th>{keyName}</th>{columns.map(col => <th key={col.key}>{col.title}</th>)}</tr></thead>
    <tbody>{Object.entries(values).map(([name,row]) => <tr key={name}><th scope="row">{strategies[name] ?? label(name)}</th>
      {columns.map(col => <td key={col.key}>{(col.format ?? fmt)(row[col.key])}</td>)}</tr>)}</tbody></table></div>;
}

function Architecture() {
  const steps = [
    [RadioTower,'OpenAQ','Station observations'], [Database,'EventBridge + Lambda','Ingest and forecast to DynamoDB'],
    [Cpu,'Spatial API','North India ML or CAMS Global'], [Activity,'Optimizer','Source-aware activity windows'],
    [Cloud,'Dashboard','Signed requests and ranked results'], [Sparkles,'Bedrock','On-demand grounded explanation'],
  ] as const;
  return <ol className="architecture-flow">{steps.map(([Icon,name,body],index) => <li key={name}>
    <Icon size={20}/><div><b>{name}</b><small>{body}</small></div>{index < steps.length-1 && <ArrowRight className="flow-arrow" size={15}/>}
  </li>)}</ol>;
}

export function InsightsPage({ mode, embedded = false }: { mode: DataMode; embedded?: boolean }) {
  const [data, setData] = useState<Benchmarks>();
  const [error, setError] = useState('');
  const [server, setServer] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const abort = new AbortController();
    void fetch('/model-insights.json', { signal: abort.signal }).then(reply => {
      if (!reply.ok) throw new Error('The packaged analysis could not be loaded.');
      return reply.json() as Promise<Benchmarks>;
    }).then(value => { if (!abort.signal.aborted) setData(value); }).catch(cause => { if (!abort.signal.aborted) setError(cause.message); });
    return () => abort.abort();
  }, []);
  async function verifyServer() {
    if (busy) return;
    setBusy(true); setServer('');
    try {
      const ready = await checkReady();
      const summary = await getAnalytics('summary');
      const spatial = await getAnalytics('spatial');
      const recommendations = await getAnalytics('recommendations');
      if (!summary.dataset_summary || !spatial.results || !recommendations.strategy_comparison) throw new Error('Some backend analytics datasets were missing.');
      setServer(`Backend ready · ${ready.model_version || 'model version unavailable'}. All three analytics endpoints responded.`);
    } catch (cause) { setServer(cause instanceof Error ? cause.message : 'Backend analytics unavailable.'); }
    finally { setBusy(false); }
  }
  if (!data) return <div className="page-stack"><div className="page-title-block">{embedded ? <h2>Model insights</h2> : <h1>Model insights</h1>}</div><p role={error ? 'alert' : 'status'}>{error || 'Loading precomputed evaluation…'}</p></div>;
  const { metrics, model, spatial, recommendations, generative, sample, ablation } = data;
  const horizon = metrics.performance_by_horizon;
  return <div className="page-stack insights-page">
    <div className="page-title-block">{embedded ? <h2>Model insights</h2> : <h1>Model insights</h1>}<p>Historical evidence for the forecast, optimization and explanation layers.</p></div>
    <div className="inline-note">Retrospective evaluation. These figures are separate from current venue forecasts. The October–November benchmark was previously examined.</div>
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
    <section className="dashboard-section"><h2>Temporal forecasting</h2><p>Mean absolute error by lead, evaluated against observed station PM2.5.</p>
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
        <MetricsTable keyName="Holdout lead" values={Object.fromEntries(metrics.unseen_station_results.unseen.flatMap((row,i) => [
          [`Unseen +${row.horizon_hours} h`,row],[`Same sites seen +${row.horizon_hours} h`,metrics.unseen_station_results.same_stations_seen[i]],
        ]))} columns={maecolumns}/>
      </details>
      <details className="phase6-disclosure"><summary>Observed versus predicted example</summary>
        <ResponsiveContainer width="100%" height={250}><ComposedChart data={sample}><XAxis dataKey="time" tickFormatter={formatClock}/><YAxis/><Tooltip/><Legend/>
          <Line dataKey="Observed later" stroke="#263b50" connectNulls={false}/><Line dataKey="Q50" stroke="#2d654e" connectNulls={false}/>
          <Line dataKey="Persistence" stroke="#a1734c" connectNulls={false}/></ComposedChart></ResponsiveContainer>
        <p className="chart-note">Recorded station forecast · hourly PM2.5 in µg/m³.</p>
      </details>
    </section>
    <section className="dashboard-section"><h2>Spatial forecasting</h2><p>{spatial.benchmark}</p>
      <MetricsTable values={spatial.overall} columns={maecolumns}/>
      <details className="phase6-disclosure"><summary>Matched Phase 4 and Phase 4.1</summary>
        <MetricsTable values={spatial.prior} columns={[{ key:'matched',title:'Matched cases' },{ key:'old_mae',title:'Phase 4 MAE' },{ key:'new_mae',title:'Phase 4.1 MAE' }]}/>
        <h3>Matched spatial ML versus persistence</h3><MetricsTable values={spatial.matched} columns={maecolumns}/>
        <h3>Uncertainty sensitivity</h3><MetricsTable values={spatial.intervals} columns={maecolumns}/>
      </details>
      <details className="phase6-disclosure"><summary>Distance, observation age and evidence strata</summary>
        {Object.entries(spatial.groups).map(([name,items]) => <div key={name}><h3>{label(name)}</h3>
          <MetricsTable values={Object.fromEntries(items.map((item,i) => [String(item.group ?? i),item]))} columns={maecolumns}/>
        </div>)}
        <p>{spatial.availability_assumption}</p>
      </details>
    </section>
    <section className="dashboard-section"><h2>Recommendation evaluation</h2><p>{recommendations.protocol}</p>
      <MetricsTable values={recommendations.results} columns={[...regretColumns,
        { key:'cohort_reduction_percent',title:'Cohort reduction vs persistence',format:v => fmt(v,'%') },
        { key:'pairwise_ranking_accuracy',title:'Ordering accuracy',format:pct },
        { key:'constraint_satisfaction_rate',title:'Constraints met',format:pct }]}/>
      <p>Balanced ranking exposes uncertainty and monitoring trade-offs. Mean-only ranking achieved lower regret on the matched replay.</p>
      <details className="phase6-disclosure"><summary>Ranking ablations and robustness</summary>
        <h3>Ranking components</h3><MetricsTable values={ablation} columns={regretColumns}/>
        <h3>Nearest donor removed</h3><MetricsTable values={{ nearest_donor_removed:recommendations.stress.nearest_donor_removed }} columns={regretColumns}/>
        {Object.entries(recommendations.stress).filter(([key]) => key !== 'nearest_donor_removed').map(([key,items]) =>
          <div key={key}><h3>{label(key)}</h3><MetricsTable values={items as MethodTable} columns={regretColumns}/></div>)}
      </details>
    </section>
    <section className="dashboard-section"><h2>Grounded explanation evaluation</h2>
      <dl className="measure-grid"><div className="measure"><dt>Genuine Nova Lite calls</dt><dd>{fmt(generative.bedrock_attempts)}</dd></div>
        <div className="measure"><dt>Validated Nova responses</dt><dd>{fmt(generative.validated_bedrock_responses)}</dd></div>
        <div className="measure"><dt>Deterministic model fallbacks</dt><dd>{fmt(generative.model_fallback_count)}</dd></div>
        <div className="measure"><dt>Verified cache checks</dt><dd>{fmt(generative.cache_verified)}</dd></div>
        <div className="measure"><dt>Median response latency</dt><dd>{fmt(generative.median_latency_ms,' ms')}</dd></div>
        <div className="measure"><dt>Input / output tokens</dt><dd>{fmt(generative.input_tokens)} / {fmt(generative.output_tokens)}</dd></div></dl>
      <p>{fmt(generative.total_cases)} evaluation cases included {fmt((generative.total_cases ?? 0)-(generative.bedrock_attempts ?? 0))} simulated provider failures. Backend validation checks fact IDs, recommendation identity, alternative references and required limitations.</p>
    </section>
    <section className="dashboard-section"><h2>From observation to decision</h2><Architecture/>
      {mode !== 'recorded' && <button className="button button-outline" disabled={busy} onClick={() => void verifyServer()}>
        {busy ? 'Checking backend…' : 'Verify connected model and analytics'}
      </button>}{server && <p role="status">{server}</p>}
    </section>
  </div>;
}
