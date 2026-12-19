import { useEffect, useRef, useState } from 'react';
import { askPlanningAssistant } from '../services/api';
import type { PlanningTopic } from '../types/api';

export const planningAssistantName = 'ClearSlot Guide';

const suggestions = [
  'Why was this ground recommended?',
  'What if I start one hour later?',
  'Why is monitoring reliability moderate?',
  'Why is the regional forecast being used?',
  'What is my next-best alternative?',
  'How does changing the duration affect my options?',
];

export function PlanningQuestions({ id }: { id: string }) {
  const [question, setQuestion] = useState('');
  const [turns, setTurns] = useState<{ question: string; answer: string }[]>([]);
  const [previousTopic, setPreviousTopic] = useState<PlanningTopic>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function send() {
    const text = question.trim();
    if (!text || pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setError('');
    setBusy(true);
    try {
      const response = await askPlanningAssistant(id, text, previousTopic, request.signal);
      if (request.signal.aborted) return;
      setTurns(existing => [...existing, { question: text, answer: response.answer }]);
      if (response.topic !== 'clarify') setPreviousTopic(response.topic);
      setQuestion('');
    } catch (cause) {
      if (!request.signal.aborted) {
        setError(cause instanceof Error ? cause.message : 'The planning assistant is unavailable.');
      }
    } finally {
      pending.current = null;
      if (!request.signal.aborted) setBusy(false);
    }
  }

  return <details className="phase6-disclosure planning-questions">
    <summary>Have more questions?</summary>
    <p>Ask {planningAssistantName} about this comparison, or try a different start time or duration.</p>
    <div className="planning-suggestions" aria-label="Suggested questions">
      {suggestions.map(text => <button className="button button-outline" type="button" key={text}
        disabled={busy} onClick={() => setQuestion(text)}>{text}</button>)}
    </div>
    <div className="planning-thread" role="log" aria-live="polite" aria-label="Planning conversation">
      {turns.map((turn, index) => <article key={index}>
        <p className="planning-question"><strong>You</strong> {turn.question}</p>
        <div className="planning-reply"><strong>{planningAssistantName}</strong>
          {turn.answer.split('\n\n').map((paragraph, paragraphIndex) => <p key={paragraphIndex}>{paragraph}</p>)}
        </div>
      </article>)}
    </div>
    <form className="planning-form" onSubmit={event => { event.preventDefault(); void send(); }}>
      <label htmlFor="planning-question">Ask about this plan</label>
      <div className="planning-input">
        <input id="planning-question" value={question} maxLength={600} disabled={busy}
          onChange={event => setQuestion(event.target.value)} />
        <button type="submit" className="button button-primary" disabled={busy || !question.trim()}>
          {busy ? 'Checking…' : 'Send'}
        </button>
      </div>
    </form>
    {busy && <p role="status">Checking the recommendation and forecast data…</p>}
    {error && <p role="alert" className="form-error">{error}</p>}
  </details>;
}
