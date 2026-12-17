import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { ArrowLeft, ArrowRight, CalendarDays, Check, Clock3, MapPin } from 'lucide-react';
import type { ActivityRequest, Ground, GroundDirectoryResponse, UserLocation } from '../types/api';
import { EvidenceBadge } from '../components/Status';

interface Props {
  directory: GroundDirectoryResponse | null;
  directoryLoading: boolean;
  onSubmit: (request: ActivityRequest) => Promise<void>;
  loading: boolean;
  onBack: () => void;
  initialRequest?: ActivityRequest | null;
  location: UserLocation | null;
  initialGroundIds: string[];
  onChangeLocation: () => void;
}

function localDateValue() {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date());
  const part = (type: string) => parts.find((item) => item.type === type)?.value ?? '';
  return `${part('year')}-${part('month')}-${part('day')}`;
}

function timeToMinutes(value: string) {
  const [hours, minutes] = value.split(':').map(Number);
  return hours * 60 + minutes;
}

function GroundChoice({ ground, selected, onToggle }: { ground: Ground; selected: boolean; onToggle: () => void }) {
  return (
    <button type="button" className={`ground-choice ${selected ? 'ground-choice-selected' : ''}`} onClick={onToggle} aria-pressed={selected}>
      <span className="choice-check">{selected && <Check size={15} />}</span>
      <span className="choice-content"><b>{ground.ground_name}</b><small>{ground.area}</small><EvidenceBadge status={ground.evidence_status} /></span>
      <MapPin size={17} className="choice-pin" />
    </button>
  );
}

export function PlannerPage({ directory, directoryLoading, onSubmit, loading, onBack, initialRequest, location, initialGroundIds, onChangeLocation }: Props) {
  const [date, setDate] = useState(initialRequest?.date ?? localDateValue());
  const [duration, setDuration] = useState(String(initialRequest?.duration_minutes ?? 120));
  const [start, setStart] = useState(initialRequest?.earliest_start ?? '08:00');
  const [end, setEnd] = useState(initialRequest?.latest_end ?? '17:00');
  const [selected, setSelected] = useState<string[]>(initialRequest?.ground_ids ?? initialGroundIds);
  const [groundsInitialized, setGroundsInitialized] = useState(false);
  const [formError, setFormError] = useState('');

  useEffect(() => {
    if (!directory || groundsInitialized) return;
    const validInitial = initialGroundIds.filter((id) => directory.grounds.some((ground) => ground.ground_id === id));
    const validSelection = selected.filter((id) => directory.grounds.some((ground) => ground.ground_id === id));
    setSelected(validInitial.length ? validInitial : validSelection.length ? validSelection : directory.grounds.slice(0, 3).map((ground) => ground.ground_id));
    setGroundsInitialized(true);
  }, [directory, groundsInitialized, selected, initialGroundIds]);

  const grounds = directory?.grounds ?? [];
  const selectedCount = selected.filter((id) => grounds.some((ground) => ground.ground_id === id)).length;
  const durationLabel = useMemo(() => `${Number(duration) / 60} ${Number(duration) === 60 ? 'hour' : 'hours'}`, [duration]);

  function toggleGround(id: string) {
    setSelected((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFormError('');
    const availableMinutes = timeToMinutes(end) - timeToMinutes(start);
    if (!date) return setFormError('Choose a date for your practice.');
    if (date < localDateValue()) return setFormError('Choose today or a future date.');
    if (availableMinutes <= 0) return setFormError('The latest finish must be after the earliest start.');
    if (Number(duration) > availableMinutes) return setFormError('The practice duration does not fit inside your chosen time range.');
    if (!selectedCount) return setFormError('Choose at least one ground to compare.');
    if (!directory) return setFormError('Ground information is unavailable. Please choose your location again.');
    if (!location) return setFormError('Choose your location before comparing grounds.');

    await onSubmit({
      activity: 'Cricket practice',
      campus_id: directory.campus_id,
      date,
      duration_minutes: Number(duration),
      earliest_start: start,
      latest_end: end,
      ground_ids: selected.filter((id) => grounds.some((ground) => ground.ground_id === id)),
      candidate_grounds: grounds.filter((ground) => selected.includes(ground.ground_id) && ground.latitude !== null && ground.longitude !== null).map((ground) => ({ ground_id: ground.ground_id, ground_name: ground.ground_name, latitude: ground.latitude as number, longitude: ground.longitude as number, source: ground.location_source ?? 'campus_directory' })),
      search_origin: location,
      search_radius_km: directory.search_radius_km ?? 5,
      timezone: 'Asia/Kolkata',
    });
  }

  return (
    <div className="page-stack narrow-page">
      <button className="back-link" onClick={onBack}><ArrowLeft size={16} /> Back to overview</button>
      <div className="page-title-block"><span className="eyebrow">YOUR PRACTICE PLAN</span><h1>When would you like to play?</h1><p>Choose your available time and the grounds you want to compare. You can change these details whenever you need.</p></div>
      <div className="planner-location-card"><MapPin size={18}/><div><b>{location?.label ?? 'Location not selected'}</b><small>Search area for nearby grounds</small></div><button type="button" className="text-link" onClick={onChangeLocation}>Change location</button></div>

      <form className="planner-card" onSubmit={handleSubmit}>
        <div className="form-section">
          <div className="form-section-heading"><span className="form-step">1</span><div><h2>Choose a date and duration</h2><p>We will look for a continuous practice window.</p></div></div>
          <div className="form-grid">
            <label className="field"><span>Practice date</span><span className="input-wrap"><CalendarDays size={17} /><input type="date" min={localDateValue()} value={date} onChange={(event) => setDate(event.target.value)} required /></span></label>
            <fieldset className="field duration-field"><legend>Practice duration</legend><div className="duration-options">{[['60', '1 hour'], ['120', '2 hours'], ['180', '3 hours']].map(([value, label]) => <button type="button" key={value} className={duration === value ? 'duration-option active' : 'duration-option'} onClick={() => setDuration(value)} aria-pressed={duration === value}>{label}</button>)}</div></fieldset>
          </div>
        </div>

        <div className="form-section">
          <div className="form-section-heading"><span className="form-step">2</span><div><h2>Set your available hours</h2><p>We will only compare windows that fit inside this range.</p></div></div>
          <div className="form-grid two-time-fields">
            <label className="field"><span>Earliest start</span><span className="input-wrap"><Clock3 size={17} /><input type="time" value={start} onChange={(event) => setStart(event.target.value)} required /></span></label>
            <label className="field"><span>Latest finish</span><span className="input-wrap"><Clock3 size={17} /><input type="time" value={end} onChange={(event) => setEnd(event.target.value)} required /></span></label>
          </div>
          <div className="helper-line"><Clock3 size={14} /> Your selected window allows {Math.max(0, (timeToMinutes(end) - timeToMinutes(start)) / 60)} hours; your session is {durationLabel}.</div>
        </div>

        <div className="form-section">
          <div className="form-section-heading"><span className="form-step">3</span><div><h2>Choose grounds to compare</h2><p>Select one or more campus grounds. Nearby station coverage is shown for context.</p></div></div>
          {directoryLoading ? <div className="loading-inline">Loading campus grounds…</div> : grounds.length ? <div className="ground-choice-list">{grounds.map((ground) => <GroundChoice key={ground.ground_id} ground={ground} selected={selected.includes(ground.ground_id)} onToggle={() => toggleGround(ground.ground_id)} />)}</div> : <div className="empty-inline">No grounds are available. Connect a campus directory before planning.</div>}
          {directory?.source === 'sample' && <div className="sample-inline-note">Ground locations are suggested by OpenStreetMap or pins you added. Air-quality observations are not connected in this preview yet.</div>}
        </div>

        {formError && <div className="form-error" role="alert">{formError}</div>}
        <div className="form-actions"><span>{selectedCount} ground{selectedCount === 1 ? '' : 's'} selected</span><button className="button button-primary" type="submit" disabled={loading || directoryLoading || !grounds.length}>{loading ? <><span className="button-spinner" /> Comparing…</> : <>Compare grounds and times <ArrowRight size={17} /></>}</button></div>
      </form>
      {directory && <p className="last-fetched-line"><Clock3 size={14}/> Ground list last fetched {directory.places_fetched_at ? new Date(directory.places_fetched_at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' }) : 'not yet'}. {directory.fetched_at ? `Air-quality data fetched ${new Date(directory.fetched_at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' })}.` : 'Live air-quality data is not connected.'} Station report times are shown separately.</p>}
      <p className="health-note"><Clock3 size={14} /> A comparison is not a safety clearance. Follow official advisories before strenuous outdoor activity.</p>
    </div>
  );
}
