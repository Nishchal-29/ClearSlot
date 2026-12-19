import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, MapPin, RadioTower } from 'lucide-react';
import { LocationMap } from '../components/LocationMap';
import { fmt, formatClock, formatDateTime, label, pct, SourceBadge } from '../components/Status';
import { getStation, getVenueForecasts } from '../services/api';
import { toVenue } from '../services/planning';
import type { DataMode, ForecastSeries, GroundDirectoryResponse, RecommendationResponse, Station } from '../types/api';

interface Props {
  mode: DataMode;
  directory: GroundDirectoryResponse | null;
  result: RecommendationResponse | null;
  selectedIds: string[];
  recordedAt?: string;
  onPlan: () => void;
  onBackToResults?: () => void;
}
export function PlacesPage({ mode, directory, result, selectedIds, recordedAt, onPlan, onBackToResults }: Props) {
  const [extra, setExtra] = useState<ForecastSeries[]>();
  const [venueId, setVenueId] = useState('');
  const [hour, setHour] = useState('');
  const [registry, setRegistry] = useState<Record<string, Station>>({});
  const [clock, setClock] = useState(Date.now());
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => {
    const timer = mode === 'recorded' ? undefined : window.setInterval(() => setClock(Date.now()), 60_000);
    return () => { controller.current?.abort(); if (timer) window.clearInterval(timer); };
  }, [mode]);
  const series = extra ?? result?.forecast_series ?? [];
  const current = series.find(row => row.location_id === venueId) ?? series[0];
  const point = current?.forecasts.find(row => row.valid_at === hour) ?? current?.forecasts[0];
  const contributors = point?.contributing_stations ?? [];
  const missing = [...new Set(contributors.map(row => row.station_id))].filter(id => !registry[id]);
  const selected = (directory?.grounds ?? []).filter(ground => selectedIds.includes(ground.ground_id));
  const evidence = point?.evidence_features ?? {};
  const effective = evidence.effective_station_count;

  async function run(action: (signal: AbortSignal) => Promise<void>) {
    if (controller.current) return;
    const active = new AbortController(); controller.current = active; setBusy(true); setError('');
    try { await action(active.signal); }
    catch (cause) { if (!active.signal.aborted) setError(cause instanceof Error ? cause.message : 'Evidence loading failed.'); }
    finally { if (controller.current === active) { controller.current = null; if (!active.signal.aborted) setBusy(false); } }
  }
  async function plotStations(signal: AbortSignal) {
    const known: Record<string, Station> = {};
    let failed = 0;
    // The shared API Lambda has two reserved slots. Fetch each registry record once.
    for (const id of missing) {
      try { known[id] = await getStation(id, signal); }
      catch { if (signal.aborted) return; failed++; }
    }
    if (!signal.aborted) {
      setRegistry(previous => ({ ...previous, ...known }));
      if (failed) setError('Some station coordinates were unavailable. Those stations remain in the evidence table.');
    }
  }
  return <div className="page-stack monitoring-page">
    {result && onBackToResults && <button type="button" className="back-link" onClick={onBackToResults}><ArrowLeft size={16}/> Back to recommendations</button>}
    <div className="page-title-block"><h1>Monitoring intelligence</h1><p>Explore the observations and stations behind each hourly venue estimate.</p></div>
    {recordedAt && <p className="inline-note recorded-note">Recorded at {formatDateTime(recordedAt)}. Station and forecast times are historical.</p>}
    {error && <p className="form-error" role="alert">{error}</p>}
    {!current ? <section className="dashboard-section">
      <h2><MapPin size={19}/> Venue directory</h2>
      {selected.length ? <ul>{selected.map(row => <li key={row.ground_id}>{row.ground_name} · {row.latitude.toFixed(4)}, {row.longitude.toFixed(4)}</li>)}</ul> :
        <p>Choose venues or open a demonstration to inspect monitoring evidence.</p>}
      <p>Venue discovery time · {formatDateTime(directory?.places_fetched_at)}</p>
      <div className="inline-controls"><button className="button button-primary" onClick={onPlan}>{mode === 'recorded' ? 'Browse scenarios' : 'Plan an activity'}</button>
        {mode !== 'recorded' && selected.length > 0 && <button className="button button-outline" disabled={busy}
          onClick={() => void run(async signal => { const data = await getVenueForecasts(selected.map(toVenue),signal); if (!signal.aborted) setExtra(data); })}>
          {busy ? 'Fetching forecasts…' : 'Fetch venue forecasts'}
        </button>}</div>
    </section> : <>
      <section className="dashboard-section">
        <div className="section-heading"><div><h2>Venue and hour</h2><p>Forecast issue · {formatDateTime(current.forecast_issue_at)}</p></div><SourceBadge source={point?.source}/></div>
        <div className="phase6-form-grid">
          <label className="field"><span>Venue</span><select value={current.location_id} onChange={event => { setVenueId(event.target.value); setHour(''); }}>
            {series.map(row => <option key={row.location_id} value={row.location_id}>{row.location_name || row.location_id}</option>)}
          </select></label>
          <label className="field"><span>Forecast hour (IST)</span><select value={point?.valid_at ?? ''} onChange={event => setHour(event.target.value)}>
            {current.forecasts.map(row => <option key={row.valid_at} value={row.valid_at}>{formatDateTime(row.valid_at)} · {label(row.source)}</option>)}
          </select></label>
          <div><small>Predicted PM2.5</small><h3>{fmt(point?.pm25,' µg/m³')}</h3></div>
        </div>
        {point?.source === 'insufficient_evidence' && <p className="inline-note">{label(point.reason ?? point.fallback_reason)}</p>}
        {point?.source === 'regional_api_fallback' && <p className="inline-note">
          {current.regional?.provider ?? 'Regional provider'} · {current.regional?.model ?? 'Model unavailable'} · {fmt(current.regional?.resolution_km,' km')} grid.
          Retrieved {formatDateTime(current.regional?.retrieved_at)}. Fallback reason · {label(point.fallback_reason)}.
        </p>}
      </section>
      <div className="dashboard-two">
        <section className="dashboard-section">
          <div className="section-heading"><div><h2>Venue and station map</h2><p>Markers appear at verified coordinates.</p></div></div>
          <LocationMap key={current.location_id} offline={mode === 'recorded'}
            location={{ latitude:current.latitude,longitude:current.longitude,label:current.location_name ?? current.location_id,source:'map_pin' }}
            grounds={series.map(item => ({ ground_id:item.location_id,ground_name:item.location_name ?? item.location_id,
              area:'Forecast venue',latitude:item.latitude,longitude:item.longitude,distance_km:0,source:'campus_directory' }))}
            selectedIds={[current.location_id]}
            stations={contributors.flatMap(row => registry[row.station_id] ?
              [{ id: row.station_id, name: row.station_name, latitude: registry[row.station_id].latitude, longitude: registry[row.station_id].longitude }] : [])}
          />
          {mode !== 'recorded' && missing.length > 0 && <button className="button button-outline button-small" disabled={busy}
            onClick={() => void run(plotStations)}>Load verified station coordinates</button>}
          {mode === 'recorded' && contributors.length > 0 && <p className="chart-note">The recording contains donor distances and weights. Station coordinates were absent from the recorded response.</p>}
        </section>
        <section className="dashboard-section"><h2><RadioTower size={20}/> Contribution weights</h2>
          {point?.source === 'local_ml_estimate' && <dl className="measure-grid">
            <div className="measure"><dt>Evidence score</dt><dd>{fmt(point.evidence_score)}</dd></div>
            <div className="measure"><dt>Reliability</dt><dd>{label(point.reliability)}</dd></div>
            <div className="measure"><dt>Effective station count</dt><dd>{fmt(typeof effective === 'number' ? effective : null)}</dd></div>
            <div className="measure"><dt>Station disagreement</dt><dd>{fmt(point.disagreement,' µg/m³')}</dd></div>
          </dl>}
          {contributors.length ? <ul className="weight-list">{contributors.map(station => <li key={station.station_id}>
            <div><strong>{station.station_name}</strong><span>{pct(station.normalized_weight)}</span></div>
            <meter min={0} max={1} value={station.normalized_weight} aria-label={`Contribution of ${station.station_name}`}/>
          </li>)}</ul> : <p className="data-empty">Local monitoring evidence is not available for this hour.</p>}
          {contributors.length === 1 && <p className="chart-note">One station contributed to this hour. Grounds that use this same station forecast can have identical PM2.5 estimates and different evidence scores.</p>}
          {contributors.length > 1 && <p className="chart-note">{contributors.length} stations contributed to this venue and hour.</p>}
        </section>
      </div>
      <section className="dashboard-section"><h2>Station provenance {point && <small>· {formatClock(point.valid_at)} IST</small>}</h2>
        {contributors.length > 0 ? <div className="table-scroll"><table>
          <thead><tr><th>Station</th><th>Distance</th><th>Observation time</th><th>Donor issue</th><th>Age at issue</th>
            {mode !== 'recorded' && <th>Current age</th>}<th>Weight</th><th>Applicability</th><th>Seen in training</th></tr></thead>
          <tbody>{contributors.map(row => <tr key={row.station_id}><th scope="row">{row.station_name}<small>{row.station_id}</small></th>
            <td>{fmt(row.distance_km,' km')}</td><td>{formatDateTime(row.observed_at)}</td><td>{formatDateTime(row.forecast_issue_at)}</td>
            <td>{fmt((Date.parse(row.forecast_issue_at)-Date.parse(row.observed_at))/3_600_000,' h')}</td>
            {mode !== 'recorded' && <td>{fmt((clock-Date.parse(row.observed_at))/3_600_000,' h')}</td>}
            <td>{pct(row.normalized_weight)}</td><td>{label(row.geographical_applicability)}</td><td>{row.seen_during_training ? 'Yes' : 'No'}</td>
          </tr>)}</tbody>
        </table></div> : <p>No contributing stations were reported for this hour.</p>}
        {current.rejected_stations.length > 0 && <details className="phase6-disclosure"><summary>Rejected station candidates ({current.rejected_stations.length})</summary>
          <ul>{current.rejected_stations.map((row,index) => <li key={`${row.station_id}-${index}`}>{row.station_id} · {fmt(row.distance_km,' km')} · {label(row.reason)}</li>)}</ul>
        </details>}
      </section>
    </>}
  </div>;
}
