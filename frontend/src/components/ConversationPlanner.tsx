import { useEffect, useRef, useState } from 'react';
import { AudioRecorder } from './AudioRecorder';
import { BrowserSpeech } from './BrowserSpeech';
import { localConversation, parseMessage, transcribe } from '../services/conversation';
import type { Activity, Intent, IntentContext } from '../services/conversation';
import type { ActivityRequest, Venue } from '../types/api';
import { formatDateTime } from './Status';

const activities: Activity[] = ['cricket', 'football', 'running', 'walking', 'cycling',
  'outdoor_exercise', 'outdoor_event', 'other'];

interface Props {
  venues: Venue[];
  onChooseGrounds: (city: string, names: string[]) => void;
  onCityChanged: () => void;
  onManual: () => void;
  onConfirm: (request: ActivityRequest) => void;
  loading: boolean;
}

export function ConversationPlanner({ venues, onChooseGrounds, onCityChanged, onManual, onConfirm, loading }: Props) {
  const [intent, setIntent] = useState<Intent>();
  const [editing, setEditing] = useState<IntentContext>();
  const [text, setText] = useState('');
  const [history, setHistory] = useState<{ user: string; reply: string }[]>([]);
  const [work, setWork] = useState('');
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function run(label: string, operation: (signal: AbortSignal) => Promise<void>) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setWork(label);
    setError('');
    try { await operation(controller.signal); }
    catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : 'The request failed.');
    } finally {
      if (active.current === controller) {
        active.current = null;
        setWork('');
      }
    }
  }

  function reset() {
    active.current?.abort();
    active.current = null;
    setIntent(undefined);
    setEditing(undefined);
    setText('');
    setHistory([]);
    setWork('');
    setError('');
    setRevision(value => value + 1);
    onCityChanged();
  }

  function apply(next: Intent, message?: string) {
    if (next.context.city !== intent?.context.city ||
        JSON.stringify(next.context.ground_names) !== JSON.stringify(intent?.context.ground_names)) onCityChanged();
    setIntent(next);
    if (message) {
      setHistory(previous => [...previous, { user: message,
        reply: next.data.follow_up_questions.join(' ') || 'Check the plan and confirm your grounds.' }]);
      setText('');
    }
    setEditing(undefined);
  }

  function submit() {
    const { context, data } = intent!;
    if (!intent?.all_fields_present || !context.activity_type || !context.duration_minutes ||
        !data.earliest_start || !data.latest_end || !venues.length) return;
    onConfirm({ activity_type: context.activity_type, duration_minutes: context.duration_minutes,
      earliest_start: data.earliest_start, latest_end: data.latest_end, locations: venues,
      forecast_mode: 'auto', ranking_strategy: 'balanced', top_k: 3 });
  }

  const context = intent?.context;
  return <div className="content-page page-stack">
    <div className="page-heading"><h1>Plan by voice or text</h1><p>Describe your activity, then review the plan and choose your grounds.</p></div>
    <div className="inline-controls">
      <button type="button" className="button secondary" onClick={onManual}>Manual planner</button>
      <button type="button" className="button secondary" onClick={reset}>Start over</button>
    </div>
    <section className="dashboard-section page-stack" aria-label="Planning conversation">
      <div role="log" aria-live="polite">{history.slice(-8).map((turn, index) => <div key={index}>
        <p><b>You</b> · {turn.user}</p><p><b>ClearSlot</b> · {turn.reply}</p>
      </div>)}</div>
      <form onSubmit={event => { event.preventDefault(); const message = text.trim();
        if (message) void run('Reading your request…', async signal => {
          const next = await parseMessage({ text: message, previous_context: context }, signal);
          if (!signal.aborted) apply(next, message);
        }); }}>
        <label className="field"><span>Message or transcript</span>
          <textarea rows={3} maxLength={2000} value={text} onChange={event => setText(event.target.value)}
            placeholder="I want to play cricket in Delhi tomorrow for two hours."/>
        </label>
        <button className="button primary" disabled={Boolean(work) || !text.trim()}>Send message</button>
      </form>
      {localConversation ? <AudioRecorder key={revision} disabled={Boolean(work)} onAudio={blob => void run('Transcribing audio…', async signal => {
        if (!blob.size || blob.size > 1_000_000) throw new Error('Upload a recording under 1 MB and 30 seconds.');
        const result = await transcribe(blob, signal);
        if (!result.transcript) throw new Error('No speech was detected. Try again or type your message.');
        if (!signal.aborted) setText(result.transcript.slice(0, 2000));
      })}/> : <BrowserSpeech key={revision} disabled={Boolean(work)} onTranscript={setText}/>}
      {work && <p role="status">{work}</p>}
      {error && <p className="inline-error" role="alert">{error}</p>}
    </section>
    {context && <section className="dashboard-section page-stack">
      <h2>Activity summary</h2>
      {editing ? <form className="page-stack" onSubmit={event => { event.preventDefault();
        void run('Validating your changes…', async signal => {
          const next = await parseMessage({ edited_context: { ...editing,
            ground_names: editing.ground_names.map(name => name.trim()).filter(Boolean) } }, signal);
          if (!signal.aborted) apply(next);
        });
      }}>
        <div className="field-grid">
          <label className="field"><span>Activity</span><select value={editing.activity_type ?? ''} onChange={event => setEditing({
            ...editing, activity_type: event.target.value as Activity || null })}><option value="">Select activity</option>
            {activities.map(value => <option key={value}>{value}</option>)}</select></label>
          <label className="field"><span>City</span><input maxLength={120} value={editing.city ?? ''} onChange={event => setEditing({
            ...editing, city: event.target.value || null, ground_names: [] })}/></label>
          <label className="field"><span>Date</span><input type="date" value={editing.date ?? ''} onChange={event => setEditing({
            ...editing, date: event.target.value || null })}/></label>
          <label className="field"><span>Duration in hours</span><input type="number" min={1} max={11} step={1}
            value={editing.duration_minutes == null ? '' : editing.duration_minutes / 60} onChange={event => setEditing({
              ...editing, duration_minutes: event.target.value ? Number(event.target.value) * 60 : null })}/></label>
          <label className="field"><span>Earliest start (IST)</span><input type="time" step={3600} value={editing.earliest_start ?? ''}
            onChange={event => setEditing({ ...editing, earliest_start: event.target.value || null })}/></label>
          <label className="field"><span>Time limit (IST)</span><input type="time" step={3600} value={editing.time_bound ?? ''}
            onChange={event => setEditing({ ...editing, time_bound: event.target.value || null })}/></label>
          <label className="field"><span>Time limit means</span><select value={editing.bound_kind ?? ''} onChange={event => setEditing({
            ...editing, bound_kind: event.target.value as IntentContext['bound_kind'] || null })}>
            <option value="">Select meaning</option><option value="finish">Latest finish</option><option value="start">Latest start</option>
          </select></label>
          <label className="field"><span>Ground names (one per line)</span><textarea rows={3}
            value={editing.ground_names.join('\n')} onChange={event => setEditing({ ...editing, ground_names: event.target.value.split('\n') })}/></label>
        </div>
        <button className="button primary" disabled={Boolean(work)}>Save edits</button>
        <button className="button secondary" type="button" onClick={() => setEditing(undefined)}>Cancel edits</button>
      </form> : <>
        <p>{context.activity_type?.replace(/_/g, ' ') ?? 'Activity needed'} · {context.city ?? 'City needed'} · {context.date ?? 'Date needed'}</p>
        <p>{context.duration_minutes ? `${context.duration_minutes} minutes` : 'Duration needed'} · Asia/Kolkata</p>
        {intent.data.earliest_start && intent.data.latest_end &&
          <p>{formatDateTime(intent.data.earliest_start)} – {formatDateTime(intent.data.latest_end)}</p>}
        {intent.data.follow_up_questions.length > 0 && <ul>{intent.data.follow_up_questions.map(question => <li key={question}>{question}</li>)}</ul>}
        {context.ground_names.length > 0 && <p>Requested grounds · {context.ground_names.join(', ')}</p>}
        {venues.length > 0 && <p>Selected grounds · {venues.map(venue => venue.location_name).join(', ')}</p>}
        <div className="inline-controls">
          <button className="button secondary" type="button" onClick={() => setEditing(context)}>Edit extracted fields</button>
          <button className="button secondary" type="button" disabled={!context.city || Boolean(work)}
            onClick={() => onChooseGrounds(context.city!, context.ground_names)}>Choose grounds</button>
          <button className="button primary" type="button" disabled={!intent.all_fields_present || !venues.length || loading || Boolean(work)}
            onClick={submit}>Confirm and compare</button>
        </div>
      </>}
    </section>}
  </div>;
}
