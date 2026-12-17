import { useState } from 'react';
import { ArrowLeft, ArrowRight, AlertTriangle, CheckCircle2, Clock3, Info, ShieldAlert, Wind, RefreshCw } from 'lucide-react';
import type { RecommendationOption, RecommendationResponse } from '../types/api';
import { EvidenceBadge, formatDateTime, formatObservedAge, formatAge, FreshnessBadge, SourceBadge } from '../components/Status';

interface Props { result: RecommendationResponse | null; onBack: () => void; onPlanAgain: () => void; onRefresh: () => void; }

function timeLabel(value: string) {
  const [hours, minutes] = value.split(':').map(Number);
  const suffix = hours >= 12 ? 'PM' : 'AM';
  const hour = hours % 12 || 12;
  return `${hour}:${minutes.toString().padStart(2, '0')} ${suffix}`;
}

function ForecastChart({ option }: { option: RecommendationOption }) {
  const values = option.hourly_forecast;
  if (!values.length) return <div className="empty-inline">No hourly forecast is available for this option.</div>;
  const min = Math.max(0, Math.floor(Math.min(...values.map((item) => item.pm25_q10)) / 10) * 10 - 10);
  const max = Math.ceil(Math.max(...values.map((item) => item.pm25_q90)) / 10) * 10 + 10;
  const x = (index: number) => 20 + (index * 500) / Math.max(1, values.length - 1);
  const y = (value: number) => 145 - ((value - min) / Math.max(1, max - min)) * 112;
  const upper = values.map((item, index) => `${x(index)},${y(item.pm25_q90)}`).join(' ');
  const lower = [...values].reverse().map((item, reverseIndex) => {
    const index = values.length - 1 - reverseIndex;
    return `${x(index)},${y(item.pm25_q10)}`;
  }).join(' ');
  const line = values.map((item, index) => `${x(index)},${y(item.pm25_q50)}`).join(' ');
  return (
    <div className="chart-wrap">
      <svg className="forecast-chart" viewBox="0 0 540 190" role="img" aria-label="Estimated hourly PM2.5 range. The shaded band shows the lower and upper estimate; the line shows the median estimate.">
        {[0, 1, 2, 3].map((tick) => {
          const value = min + ((max - min) * tick) / 3;
          const yy = y(value);
          return <g key={tick}><line x1="20" x2="520" y1={yy} y2={yy} className="chart-grid" /><text x="14" y={yy + 4} textAnchor="end" className="chart-axis-label">{Math.round(value)}</text></g>;
        })}
        <polygon points={`${upper} ${lower}`} className="chart-band" />
        <polyline points={line} className="chart-median" />
        {values.map((item, index) => <circle key={item.timestamp} cx={x(index)} cy={y(item.pm25_q50)} r="4" className="chart-point" />)}
        {values.map((item, index) => {
          const date = new Date(item.timestamp);
          const label = Number.isNaN(date.getTime()) ? item.timestamp.slice(11, 16) : date.toLocaleTimeString('en-IN', { hour: 'numeric', hour12: true, timeZone: 'Asia/Kolkata' });
          return <text key={item.timestamp} x={x(index)} y="174" textAnchor="middle" className="chart-axis-label">{label}</text>;
        })}
      </svg>
      <div className="chart-legend"><span><i className="legend-median" /> Median estimate</span><span><i className="legend-range" /> Estimate range (Q10–Q90)</span></div>
    </div>
  );
}

function OptionSummary({ option, index, ranked, selected, onSelect }: { option: RecommendationOption; index: number; ranked: boolean; selected: boolean; onSelect: () => void }) {
  return (
    <button className={`option-row ${selected ? 'option-row-selected' : ''}`} onClick={onSelect} aria-pressed={selected}>
      <span className="option-rank">{ranked ? String(index + 1).padStart(2, '0') : '—'}</span>
      <span className="option-row-main"><b>{option.ground_name}</b><small>{timeLabel(option.start_time)} – {timeLabel(option.end_time)}</small><EvidenceBadge status={option.evidence_status} /></span>
      <span className="option-row-value"><b>{option.average_pm25.q50}</b><small>µg/m³ median</small></span>
      <ArrowRight size={16} className="option-row-arrow" />
    </button>
  );
}

export function ResultsPage({ result, onBack, onPlanAgain, onRefresh }: Props) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const options = result?.recommendations ?? [];
  const hasReliableOption = result?.status === 'success';
  const rankableOptions = hasReliableOption ? options.filter((option) => option.evidence_status !== 'insufficient_data') : options;
  const diagnosticOptions = hasReliableOption ? options.filter((option) => option.evidence_status === 'insufficient_data') : [];
  const selected = options.find((option) => option.option_id === selectedId) ?? rankableOptions[0] ?? options[0] ?? null;

  if (!result) return <div className="empty-state"><Wind size={28} /><h2>No comparison yet</h2><p>Set your practice date and grounds to see available comparisons.</p><button className="button button-primary" onClick={onPlanAgain}>Plan a practice session <ArrowRight size={16} /></button></div>;

  return (
    <div className="page-stack">
      <button className="back-link" onClick={onBack}><ArrowLeft size={16} /> Edit practice details</button>
      <div className="page-title-row results-title-row"><div className="page-title-block"><span className="eyebrow">YOUR COMPARISON</span><h1>{hasReliableOption ? 'Review your practice options' : result.status === 'no_favourable_options' ? 'No favourable window found' : 'Review the available information'}</h1><p>Compare estimated PM2.5, time windows and the quality of nearby station information.</p></div><SourceBadge source={result.source} /></div>

      {result.source === 'sample' && <div className="sample-banner"><Info size={18} /><div><b>Preview information — not live air-quality data</b><span>Pollution values on this page are illustrative. Connect a live air-quality service before using the comparison for an actual practice decision.</span></div></div>}
      <div className="results-fetch-line"><div><RefreshCw size={15}/><div><span><b>Comparison prepared:</b> {formatDateTime(result.generated_at)}</span><small>{result.fetched_at ? `Air-quality information fetched ${formatDateTime(result.fetched_at)}${result.cache_hit ? ' (cached snapshot)' : ''}.` : result.source === 'live' ? 'The connected environmental service did not provide its original fetch timestamp.' : 'No live air-quality snapshot is connected; this page is using preview information.'} Station last-reported times below are separate and may be older than the fetch time.</small></div></div><button className="button button-outline button-small" onClick={onRefresh}><RefreshCw size={14}/> Refresh comparison</button></div>

      {result.status === 'insufficient_data' && <div className="result-alert alert-warning"><AlertTriangle size={20} /><div><b>There isn't enough reliable local information to recommend a time and ground.</b><p>{result.message ?? 'The available monitoring information is too old, too distant or incomplete. Review the station details below, or try again when fresher data is available.'}</p></div></div>}
      {result.status === 'no_favourable_options' && <div className="result-alert alert-danger"><ShieldAlert size={20} /><div><b>No available time window meets the current conditions.</b><p>{result.message ?? 'Consider postponing the session or choosing an indoor alternative. Check the latest official local advisory.'}</p></div></div>}

      <div className="result-metrics-grid">
        <div className="result-metric"><span>Stations contributing</span><b>{result.data_coverage.stations_used} <small>/ {result.data_coverage.stations_available}</small></b></div>
        <div className="result-metric"><span>Oldest observation used</span><b>{formatAge(result.data_coverage.oldest_observation_minutes)}</b></div>
        <div className="result-metric"><span>Comparison prepared</span><b>{formatDateTime(result.generated_at)}</b></div>
      </div>

      {options.length > 0 && <>
        <section className="results-layout">
          <div className="option-list-panel">
            <div className="panel-heading"><div><h2>{hasReliableOption ? 'Time windows to consider' : 'Available comparisons'}</h2><p>{hasReliableOption ? 'Select an option to inspect the evidence.' : result.status === 'no_favourable_options' ? 'These comparisons are shown for context only; current conditions or official guidance rule out recommending a window.' : 'These are not ranked because the available evidence is insufficient.'}</p></div><span>{options.length} options</span></div>
            <div className="option-list">{rankableOptions.map((option, index) => <OptionSummary key={option.option_id} option={option} index={index} ranked={hasReliableOption} selected={selected?.option_id === option.option_id} onSelect={() => setSelectedId(option.option_id)} />)}{rankableOptions.length === 0 && <div className="empty-inline">No options meet the minimum evidence requirements.</div>}</div>
            {diagnosticOptions.length > 0 && <div className="diagnostic-options"><b>Not enough evidence to compare</b>{diagnosticOptions.map((option) => <div key={option.option_id}><span>{option.ground_name} · {timeLabel(option.start_time)}–{timeLabel(option.end_time)}</span><small>Insufficient local information</small></div>)}</div>}
          </div>

          {selected && <article className="selected-option-panel">
            <div className="selected-option-top"><span className="eyebrow">{hasReliableOption ? 'OPTION DETAILS' : 'COMPARISON DETAILS'}</span><EvidenceBadge status={selected.evidence_status} /></div>
            <h2>{selected.ground_name}</h2><p className="selected-area">{selected.area}</p>
            <div className="selected-time"><CalendarDaysIcon /> <b>{timeLabel(selected.start_time)} – {timeLabel(selected.end_time)}</b></div>
            <div className="pm-value-grid">
              <div><span>Lower estimate</span><b>{selected.average_pm25.q10}</b><small>µg/m³</small></div>
              <div className="pm-value-primary"><span>Median estimate</span><b>{selected.average_pm25.q50}</b><small>µg/m³</small></div>
              <div><span>Upper estimate</span><b>{selected.average_pm25.q90}</b><small>µg/m³</small></div>
            </div>
            <div className="chart-section-heading"><div><h3>Estimated pollution trend</h3><p>PM2.5 concentration over this practice window</p></div><span>µg/m³</span></div>
            <ForecastChart option={selected} />
            <div className="detail-subsection"><h3>Why this comparison looks this way</h3><ul className="rationale-list">{selected.rationale.map((item) => <li key={item}><CheckCircle2 size={15} />{item}</li>)}</ul></div>
            <div className="detail-subsection"><h3>What limits this estimate</h3><ul className="limitation-list">{selected.limitations.map((item) => <li key={item}>{item}</li>)}</ul></div>
            <div className="detail-subsection"><h3>Monitoring stations used</h3><p className="subsection-intro">These stations provide nearby context; none measures the exact air at the ground.</p>
              {selected.contributing_stations.length ? <div className="result-station-list">{selected.contributing_stations.map((station) => <div className="result-station" key={station.station_id}><div><b>{station.station_name}</b><small>{station.distance_km.toFixed(1)} km away · {station.contribution === 'used' ? 'Used in estimate' : 'Nearest reference only'}</small></div><div className="result-station-reading"><b>{station.latest_value === null ? '—' : `${station.latest_value}`}</b><small>Reported {formatDateTime(station.last_reported_at)} · {formatObservedAge(station.last_reported_at, station.age_minutes)}</small><FreshnessBadge status={station.freshness_status} /></div></div>)}</div> : <div className="empty-inline">No contributing station details were returned.</div>}
            </div>
          </article>}
        </section>
      </>}

      {options.length === 0 && <div className="empty-state compact-empty"><Wind size={28} /><h2>No usable comparison is available</h2><p>{result.message ?? 'There are no time windows with enough information to display.'}</p><button className="button button-outline" onClick={onPlanAgain}>Change practice details</button></div>}

      <section className={`official-advisory advisory-${result.official_advisory.status}`}>
        <div className="advisory-icon"><Info size={19} /></div><div><h3>Official local advisory</h3><p>{result.official_advisory.message}</p><small>{result.official_advisory.source_name ? `Source: ${result.official_advisory.source_name}` : 'No official advisory source is connected.'}</small></div>
      </section>
      <div className="results-bottom-actions"><p>These estimates are not medical advice or a safety clearance. Check official advisories before strenuous outdoor activity.</p><button className="button button-primary" onClick={onPlanAgain}>Plan another session <ArrowRight size={16} /></button></div>
    </div>
  );
}

function CalendarDaysIcon() {
  return <Clock3 size={17} />;
}
