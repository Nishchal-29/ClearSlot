import { useState } from 'react';
import { ArrowLeft, ArrowUpRight, Gauge, MapPin } from 'lucide-react';
import { CartesianGrid, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from 'recharts';
import { ForecastChart } from '../components/ForecastChart';
import { DecisionExplanation } from '../components/DecisionExplanation';
import { fmt, formatClock, formatDateTime, label, SourceBadge, sourceName } from '../components/Status';
import { strategies } from '../services/planning';
import type { ActivityRequest, Candidate, Ranking, RecommendationResponse, RecordedExplanation } from '../types/api';

const units = ' µg/m³';
const costParts = [
  ['mean_pm25_component','Predicted mean','#2d654e'], ['peak_penalty','Peak penalty','#548973'],
  ['uncertainty_penalty','Uncertainty penalty','#83af9e'], ['evidence_penalty','Evidence penalty','#b48342'],
] as const;
const choiceLabels: Record<string,string> = {
  lowest_pollution: 'Lowest mean', lowest_uncertainty_upper_bound: 'Lowest upper bound',
  strongest_monitoring_evidence: 'Strongest evidence', balanced_recommendation: 'Balanced choice',
};
const stateTitles: Record<RecommendationResponse['status'], string> = {
  success:'Your recommended window', partial_success:'Recommendation with partial coverage',
  no_feasible_window:'No feasible activity window', insufficient_forecast_data:'Insufficient forecast coverage',
  comparison_limited:'Forecast groups need separate comparisons',
};

function Value({ title, value }: { title: string; value: React.ReactNode }) {
  return <div className="measure"><dt>{title}</dt><dd>{value}</dd></div>;
}
export function CostBreakdown({ candidate }: { candidate: Candidate }) {
  if (candidate.forecast_source === 'regional_api_fallback') return <div>
    <div className="cost-total"><strong>{fmt(candidate.ranking_score ?? candidate.mean_pm25, units)}</strong><span>PM2.5 score</span></div>
    <p className="chart-note">The score is the predicted mean PM2.5 for the activity window. A lower score ranks higher.</p>
  </div>;
  const breakdown = candidate.score_breakdown, weights = candidate.ranking_weights;
  if (!breakdown || !weights || candidate.balanced_cost == null) return <p className="data-empty">A balanced cost requires local evidence and uncertainty bounds.</p>;
  return <div>
    <div className="cost-total"><strong>{fmt(candidate.balanced_cost)}</strong><span>Balanced cost</span></div>
    <div className="cost-strip" role="img" aria-label="Stacked balanced cost components">
      {costParts.filter(([key]) => breakdown[key] > 0).map(([key, title, color]) =>
        <span key={key} title={`${title} ${fmt(breakdown[key])}`} style={{ flexGrow: breakdown[key], background: color }}/>)}
    </div>
    <ul className="cost-legend">{costParts.map(([key, title, color]) => <li key={key}><i style={{ background: color }}/><span>{title}</span><strong>{fmt(breakdown[key])}</strong></li>)}</ul>
    <p className="chart-note">Peak weight {fmt(weights.peak_penalty_weight)} · uncertainty weight {fmt(weights.uncertainty_penalty_weight)} · evidence scale {fmt(weights.evidence_penalty_scale)}. Lower cost is preferred. The cost expresses a ranking preference, with separate units from PM2.5 or health risk.</p>
  </div>;
}

function CandidateDetails({ row }: { row: Candidate }) {
  const local = row.forecast_source === 'local_ml_estimate';
  return <dl className="measure-grid">
    <Value title="Mean PM2.5" value={fmt(row.mean_pm25,units)}/><Value title="Peak PM2.5" value={fmt(row.peak_pm25,units)}/>
    <Value title="Minimum PM2.5" value={fmt(row.minimum_pm25,units)}/>
    <Value title="Concentration–time proxy" value={fmt(row.cumulative_exposure, ' µg·h/m³')}/>
    {local && <>
    <Value title="Lower estimate" value={fmt(row.lower_bound,units)}/><Value title="Upper estimate" value={fmt(row.upper_bound,units)}/>
    <Value title="Uncertainty width" value={fmt(row.uncertainty_width,units)}/><Value title="Reliability" value={label(row.reliability)}/>
    <Value title="Minimum evidence" value={fmt(row.min_evidence_score)}/><Value title="Mean evidence" value={fmt(row.mean_evidence_score)}/>
    <Value title="Oldest observation age" value={fmt(row.max_observation_age_hours,' h')}/><Value title="Weighted observation age" value={fmt(row.weighted_mean_observation_age_hours,' h')}/>
    <Value title="Nearest station" value={fmt(row.nearest_station_distance_km,' km')}/><Value title="Weighted station distance" value={fmt(row.weighted_mean_station_distance_km,' km')}/>
    <Value title="Unique contributing stations" value={fmt(row.unique_contributing_station_count)}/><Value title="Minimum effective stations" value={fmt(row.min_effective_station_count)}/>
    <Value title="Mean effective stations" value={fmt(row.mean_effective_station_count)}/><Value title="Mean station disagreement" value={fmt(row.mean_station_disagreement,units)}/>
    <Value title="Maximum station disagreement" value={fmt(row.max_station_disagreement,units)}/><Value title="Oldest forecast age" value={fmt(row.forecast_age_hours,' h')}/>
    </>}
  </dl>;
}

const candidateKey = (row: Candidate) => row.candidate_id || `${row.location_id}:${row.start_time}`;
const venueName = (row: Candidate) => row.location_name || row.location_id;
function Pareto({ rows, onSelect }: { rows: Candidate[]; onSelect: (row: Candidate) => void }) {
  const eligible = rows.filter(row => row.uncertainty_width != null);
  if (eligible.length < 2) return <p className="data-empty">An uncertainty trade-off plot needs at least two comparable local windows with bounds.</p>;
  const front = eligible.filter(row => row.is_pareto_optimal);
  return <div>
    <div className="chart-frame" aria-label="Pareto trade-off chart">
      <ResponsiveContainer width="100%" height={235}><ScatterChart margin={{ top: 12, left: 0, right: 14, bottom: 5 }}>
        <CartesianGrid stroke="#e4ebe4"/>
        <XAxis type="number" dataKey="mean_pm25" name="Predicted mean" unit={units} domain={['auto','auto']} tick={{ fontSize: 11 }}/>
        <YAxis type="number" dataKey="uncertainty_width" name="Uncertainty width" unit={units} domain={['auto','auto']} width={68} tick={{ fontSize: 11 }}/>
        <Tooltip content={({ payload }) => {
          const row = payload?.[0]?.payload as Candidate | undefined;
          if (!row) return null;
          return <div className="chart-tooltip"><b>{venueName(row)}</b><p>Mean {fmt(row.mean_pm25,units)} · width {fmt(row.uncertainty_width,units)}</p>
            <small>Evidence {fmt(row.min_evidence_score)} · ranking score {fmt(row.ranking_score)}</small></div>;
        }}/>
        <Scatter name="Evaluated windows" data={eligible.filter(row => !row.is_pareto_optimal)} fill="#8591a6" isAnimationActive={false}
          onClick={point => onSelect(point.payload as Candidate)}/>
        <Scatter name="Pareto-optimal windows" data={front} fill="#2d654e" isAnimationActive={false}
          onClick={point => onSelect(point.payload as Candidate)}/>
      </ScatterChart></ResponsiveContainer>
    </div>
    <p className="chart-note">Horizontal · predicted mean. Vertical · uncertainty width. Green marks windows on the backend’s Pareto front.</p>
  </div>;
}

export function GroupTable({ ranking, active, choose }: { ranking: Ranking; active?: Candidate; choose: (row: Candidate) => void }) {
  const rawRows = ranking.comparison_matrix && ranking.comparison_matrix.length > 0
    ? ranking.comparison_matrix
    : [ranking.recommendation, ...ranking.alternatives];
  const rows = [...rawRows].sort((a, b) => {
    if (a.candidate_id === ranking.recommendation.candidate_id) return -1;
    if (b.candidate_id === ranking.recommendation.candidate_id) return 1;
    return (a.ranking_score ?? a.mean_pm25) - (b.ranking_score ?? b.mean_pm25);
  });
  const local = ranking.forecast_source === 'local_ml_estimate';
  const tradeoffs = Object.entries(ranking.tradeoff_choices ?? {});
  return <div className="ranking-group">
    <div className="section-heading"><div><h3>{sourceName(ranking.forecast_source)}</h3><p>{strategies[ranking.effective_ranking_strategy ?? ranking.ranking_strategy_used]} · {rows.length} comparable windows</p></div><SourceBadge source={ranking.forecast_source}/></div>
    {tradeoffs.length > 0 && <div className="chip-row">{tradeoffs.map(([key,id]) => {
      const row = rows.find(item => item.candidate_id === id);
      return row && <button className="choice-chip" type="button" key={key} onClick={() => choose(row)}>{choiceLabels[key] ?? label(key)}</button>;
    })}</div>}
    <div className="table-scroll"><table className="comparison-table">
      <thead><tr><th scope="col">Venue and window (IST)</th><th scope="col">Mean</th><th scope="col">Peak</th>{local && <><th scope="col">Bounds</th><th scope="col">Evidence</th></>}<th scope="col">{local ? 'Rank score' : 'PM2.5 score (µg/m³)'}</th>{local && <th scope="col">Pareto</th>}</tr></thead>
      <tbody>{rows.map(row => <tr key={candidateKey(row)} className={candidateKey(row) === (active && candidateKey(active)) ? 'is-current' : ''}>
        <th scope="row"><button type="button" onClick={() => choose(row)} className="candidate-link"><b>{venueName(row)}</b>
          <small>{formatClock(row.start_time)}–{formatClock(row.end_time)}{row.equivalent_location_ids?.length ? ' · shared grid' : ''}</small></button></th>
        <td>{fmt(row.mean_pm25)}</td><td>{fmt(row.peak_pm25)}</td>
        {local && <><td>{row.lower_bound != null && row.upper_bound != null ? `${fmt(row.lower_bound)}–${fmt(row.upper_bound)}` : 'Not available'}</td>
        <td>{fmt(row.min_evidence_score)}</td></>}<td>{fmt(row.ranking_score ?? row.mean_pm25)}</td>{local && <td>{row.is_pareto_optimal == null ? '—' : row.is_pareto_optimal ? 'On front' : 'Dominated'}</td>}
      </tr>)}</tbody>
    </table></div>
    {local && <details className="phase6-disclosure"><summary>Plot trade-offs in this group</summary><Pareto rows={rows} onSelect={choose}/></details>}
  </div>;
}

interface Props {
  result: RecommendationResponse | null;
  request?: ActivityRequest;
  capturedAt?: string;
  recording?: RecordedExplanation;
  recorded?: boolean;
  onBack: () => void;
  onMonitoring: () => void;
}
export function ResultsPage({ result, request, capturedAt, recording, recorded, onBack, onMonitoring }: Props) {
  const [picked, setPicked] = useState<Candidate>();
  const winner = result?.recommendation;
  const selected = picked ?? winner ?? undefined;
  const selectedSeries = result?.forecast_series?.find(row => row.location_id === selected?.location_id);
  const regional = selectedSeries?.regional;
  const comparisons = result?.rankings ?? [];
  const fallback = selected?.forecast_source === 'regional_api_fallback';
  const regionalReasons = [...new Set(selectedSeries?.forecasts.filter(point => point.source === 'regional_api_fallback' &&
    selected && Date.parse(point.valid_at) >= Date.parse(selected.start_time) && Date.parse(point.valid_at) < Date.parse(selected.end_time))
    .flatMap(point => point.fallback_reason ? [point.fallback_reason] : []))];
  const fallbackMessage = regionalReasons.includes('unsupported_model_region')
    ? 'This venue is outside our trained North India model region. ClearSlot uses the Open-Meteo regional air-quality forecast here.'
    : 'Our trained model could not produce a local estimate for this window. ClearSlot uses the Open-Meteo regional air-quality forecast here.';
  if (!result) return <section className="dashboard-section"><h1>Recommendations</h1>
    <p>{recorded ? 'Choose a recorded scenario to see its recommendations.' : 'Submit an activity plan to see comparable windows.'}</p>
    <button className="button button-primary" onClick={onBack}>{recorded ? 'Browse scenarios' : 'Plan activity'}</button></section>;
  const names = new Map(request?.locations.map(item => [item.location_id, item.location_name || item.location_id]));
  return <div className="page-stack decision-page">
    <div className="page-actions"><button className="back-link" onClick={onBack}><ArrowLeft size={16}/> {recorded ? 'Demo scenarios' : 'Activity plan'}</button></div>
    {capturedAt && <p className="inline-note recorded-note">Recorded on {formatDateTime(capturedAt)}. Forecasts and observations are historical.</p>}
    <div className="decision-hero">
      <div className="decision-copy"><div className="eyebrow">ACTIVITY RECOMMENDATION</div><h1>{winner ? venueName(winner) : stateTitles[result.status]}</h1>
        {winner && <p className="hero-time">{formatDateTime(winner.start_time)} – {formatDateTime(winner.end_time)}</p>}
        {winner && <p className="coordinates"><MapPin size={14}/> {fmt(result.forecast_series?.find(item => item.location_id === winner.location_id)?.latitude)}°, {fmt(result.forecast_series?.find(item => item.location_id === winner.location_id)?.longitude)}°</p>}
        <p>{result.explanation}</p>
        {winner?.forecast_source === 'regional_api_fallback' && !picked && <p>{fallbackMessage}</p>}
        {winner?.equivalent_location_ids?.length ? <p className="inline-note">Same regional grid · {winner.equivalent_location_ids.map(id => names.get(id) ?? id).join(', ')}</p> : null}
      </div>
      {winner && <div className="hero-value"><SourceBadge source={winner.forecast_source}/><div className="big-number">{fmt(winner.mean_pm25)}</div>
        <b>Predicted mean PM2.5 · µg/m³</b><div className="hero-value-meta">{winner.forecast_source === 'local_ml_estimate'
          ? `${winner.model_version ?? 'North India model'} · nearby station forecasts` : 'Open-Meteo / CAMS Global'}</div>
      </div>}
    </div>
    <div className="decision-context">
      <span>Requested · <b>{strategies[result.requested_ranking_strategy ?? result.ranking_strategy]}</b></span>
      <span>Effective · <b>{result.effective_ranking_strategy ? strategies[result.effective_ranking_strategy] : 'See comparison groups'}</b></span>
      <span>Issued · <b>{formatDateTime(result.forecast_issue_at)}</b></span>
      <span>Generated · <b>{formatDateTime(result.generated_at)}</b></span>
    </div>
    {result.status !== 'success' && <p className="inline-note">{stateTitles[result.status]} · {result.eligible_window_count} of {result.evaluated_window_count} windows eligible.{result.unavailable_reason ? ` ${label(result.unavailable_reason)}.` : ''}</p>}
    {result.uncertainty_overlap && <p className="inline-note">Forecast ranges overlap. The estimates cannot clearly distinguish some candidate windows.</p>}
    <section className="dashboard-section"><div className="section-heading"><div><h2>Hourly forecast</h2><p>Compare the returned series on the same time axis.</p></div>
      <button className="text-link" onClick={onMonitoring}>Monitoring evidence <ArrowUpRight size={14}/></button>
    </div><ForecastChart series={result.forecast_series ?? []} active={selected} request={request}/></section>
    {selected && <div className="dashboard-two">
      <section className="dashboard-section"><div className="section-heading"><div><h2>Inspect {venueName(selected)}</h2><p>{formatClock(selected.start_time)}–{formatClock(selected.end_time)} IST</p></div><SourceBadge source={selected.forecast_source}/></div>
        <CandidateDetails row={selected}/>
        {fallback && <div className="inline-note">
          {picked && <p>{fallbackMessage}</p>}
          {regional && <>Open-Meteo &middot; {regional.model} &middot; approximately {regional.resolution_km} km grid &middot; retrieved {formatDateTime(regional.retrieved_at)}. </>}
          Nearby venues can share a regional grid.
        </div>}
        <p className="chart-note">Concentration time is a comparison proxy.{selected.forecast_source === 'local_ml_estimate' && ' Local bounds summarize hourly estimates.'}</p>
      </section>
      <section className="dashboard-section"><h2><Gauge size={20}/> Score breakdown</h2><CostBreakdown candidate={selected}/>
        {selected.forecast_source === 'local_ml_estimate' && <p className="muted">The composite evidence signal reflects monitoring freshness, distance, agreement and model applicability.</p>}
        <p className="muted">Comparison strength · {label(comparisons.find(group => group.comparison_matrix?.some(row => candidateKey(row) === candidateKey(selected)))?.comparison_strength ?? result.comparison_strength)}</p>
      </section>
    </div>}
    {comparisons.length > 0 && <section className="dashboard-section"><h2>Compare alternatives</h2>
      <p className="muted">Select an eligible window to inspect its forecast and score.</p>
      {comparisons.map((ranking,index) => <GroupTable ranking={ranking} active={selected} choose={setPicked} key={`${ranking.forecast_source}-${index}`}/>)}
    </section>}
    {((result.rejected_windows?.length ?? 0) > 0 || (result.comparison_limitations?.length ?? 0) > 0) &&
      <section className="dashboard-section compact"><details open={result.status !== 'success'} className="phase6-disclosure"><summary>Coverage and comparison limitations</summary>
        <ul>{result.comparison_limitations?.map(value => <li key={value}>{label(value)}</li>)}
          {result.rejected_windows?.map((row,index) => <li key={index}>{names.get(row.location_id) ?? row.location_id} · {formatClock(row.start_time)}–{formatClock(row.end_time)} · {label(row.reason)}
            {row.details?.length ? ` (${row.details.map(label).join(', ')})` : ''}</li>)}</ul>
      </details></section>}
    <DecisionExplanation result={result} recording={recording}/>
    <p className="chart-note">Official advisory · Not available.</p>
  </div>;
}
