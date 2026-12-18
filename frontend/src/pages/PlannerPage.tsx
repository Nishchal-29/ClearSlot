import { useState, type FormEvent } from 'react';
import { ArrowRight, CalendarClock, Check, MapPin } from 'lucide-react';
import type { ActivityRequest, GroundDirectoryResponse } from '../types/api';
import { activities, istInput, MAX_VENUES, toIst, toggleVenue, toVenue, upcoming, validatePlan } from '../services/planning';

interface Props {
  directory: GroundDirectoryResponse | null;
  initialGroundIds: string[];
  initialRequest: ActivityRequest | null;
  loading: boolean;
  onChangeLocation: () => void;
  onEdit: () => void;
  onSubmit: (request: ActivityRequest) => void;
}

export function PlannerPage({ directory, initialGroundIds, initialRequest, loading, onChangeLocation, onEdit, onSubmit }: Props) {
  const [dates] = useState(upcoming);
  const [activity, setActivity] = useState(initialRequest?.activity_type ?? 'cricket');
  const [duration, setDuration] = useState(initialRequest?.duration_minutes ?? 120);
  const [start, setStart] = useState(initialRequest ? istInput(initialRequest.earliest_start) : dates.start);
  const [end, setEnd] = useState(initialRequest ? istInput(initialRequest.latest_end) : dates.end);
  const [selected, setSelected] = useState(initialGroundIds.slice(0, MAX_VENUES));
  const [error, setError] = useState('');
  const grounds = directory?.grounds ?? [];
  const choices = grounds.filter(ground => selected.includes(ground.ground_id));

  function update() { setError(''); onEdit(); }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const request: ActivityRequest = { activity_type: activity, duration_minutes: duration,
        earliest_start: toIst(start), latest_end: toIst(end), locations: choices.map(toVenue),
        ranking_strategy: 'balanced', forecast_mode: 'auto', top_k: 3,
      };
      validatePlan(request);
      onSubmit(request);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Check your plan.'); }
  }
  return <div className="page-stack">
    <div className="page-title-block"><h1>Plan an outdoor activity</h1><p>Set your availability and compare up to five venues using predicted PM2.5.</p></div>
    <form className="planner-grid phase6-planner" onSubmit={submit}>
      <section className="dashboard-section">
        <h2><CalendarClock size={21}/> Activity and availability</h2>
        <div className="phase6-form-grid">
          <label className="field"><span>Activity</span><select value={activity} onChange={event => { update(); setActivity(event.target.value as ActivityRequest['activity_type']); }}>
            {Object.entries(activities).map(([key, name]) => <option value={key} key={key}>{name}</option>)}
          </select></label>
          <label className="field"><span>Duration</span><select value={duration} onChange={event => { update(); setDuration(Number(event.target.value)); }}>
            {Array.from({ length: 11 }, (_, i) => <option value={(i + 1)*60} key={i}>{i+1} {i ? 'hours' : 'hour'}</option>)}
          </select></label>
          <label className="field"><span>Earliest start (IST)</span><input type="datetime-local" step="3600" value={start} required onChange={event => { update(); setStart(event.target.value); }}/></label>
          <label className="field"><span>Latest finish (IST)</span><input type="datetime-local" step="3600" value={end} required onChange={event => { update(); setEnd(event.target.value); }}/></label>
        </div>
        <small className="muted">Local ML forecasts cover up to six hours from the issue time. Regional forecasts can extend farther. Each request can include 12 hourly timestamps, including the finish.</small>
      </section>
      <section className="dashboard-section">
        <div className="section-heading"><div><h2><MapPin size={21}/> Candidate venues</h2><p>{choices.length} of {MAX_VENUES} selected</p></div>
          <button className="button button-outline button-small" type="button" onClick={onChangeLocation}>{grounds.length ? 'Edit venues' : 'Add venues'}</button>
        </div>
        {grounds.length === 0 && <p>Choose mapped venues or enter their coordinates.</p>}
        <div className="venue-checklist">{grounds.map(ground => {
          const checked = selected.includes(ground.ground_id);
          return <button className={`ground-choice ${checked ? 'ground-choice-selected' : ''}`} type="button"
            key={ground.ground_id} aria-pressed={checked} disabled={!checked && choices.length >= MAX_VENUES}
            onClick={() => { update(); setSelected(toggleVenue(selected, ground.ground_id)); }}>
            <span className="choice-check">{checked && <Check size={15}/>}</span>
            <span className="choice-content"><b>{ground.ground_name}</b><small>{ground.area}</small></span>
          </button>;
        })}</div>
        {error && <p className="form-error" role="alert">{error}</p>}
        <button className="button button-primary plan-submit" type="submit" disabled={loading || !choices.length}>
          {loading ? 'Comparing live forecasts…' : 'Compare activity windows'} <ArrowRight size={16}/>
        </button>
      </section>
    </form>
  </div>;
}
