import { useEffect, useRef, useState } from 'react';
import { Sparkles } from 'lucide-react';
import { getExplanation } from '../services/api';
import type { RecommendationResponse, RecordedExplanation } from '../types/api';
import { fmt, formatClock, label } from './Status';

const fallbackDescriptions: Record<string, string> = {
  invalid_grounded_response: 'the model response did not pass the factual checks',
  provider_timeout: 'the model did not respond in time',
  bedrock_disabled: 'Bedrock is disabled for this backend',
  access_denied: 'the backend could not access Bedrock',
  provider_unavailable: 'the model service was unavailable',
  generation_in_progress: 'another explanation request is in progress',
};

export function DecisionExplanation({ result, recording }: { result: RecommendationResponse; recording?: RecordedExplanation }) {
  const [answer, setAnswer] = useState<RecordedExplanation | undefined>();
  const [level, setLevel] = useState<'brief' | 'detailed'>('detailed');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const insight = recording ?? answer;
  const id = result.recommendation_id;

  async function generate() {
    if (!id || pending.current) return;
    setBusy(true); setError(''); setAnswer(undefined);
    const request = new AbortController();
    pending.current = request;
    try {
      const data = await getExplanation({ recommendation_id: id, detail_level: level, language: 'en' }, request.signal);
      if (request.signal.aborted) return;
      if (data.recommendation_id !== id || (data.candidate_id ?? null) !== (result.recommendation?.candidate_id ?? null)) {
        throw new Error('The explanation did not match this plan. Generate a new recommendation.');
      }
      setAnswer(data);
    } catch (cause) {
      if (!request.signal.aborted) setError(cause instanceof Error ? cause.message : 'The explanation was unavailable.');
    } finally {
      if (pending.current === request) { pending.current = null; if (!request.signal.aborted) setBusy(false); }
    }
  }

  return <section className="dashboard-section" aria-label="AI decision insights">
    <div className="section-heading"><div><h2><Sparkles size={20}/> Decision insights</h2><p>Understand the trade-offs behind the numerical result.</p></div>
      {insight && <span className="source-pill pill-neutral">{insight.explanation_source === 'amazon_bedrock' ? 'Amazon Bedrock' : 'Deterministic explanation'}</span>}
    </div>
    {!recording && result.explanation_available && id && <div className="inline-controls">
      <label className="field"><span>Detail level</span><select value={level} disabled={busy} onChange={event => setLevel(event.target.value as typeof level)}>
        <option value="detailed">Detailed</option><option value="brief">Brief</option>
      </select></label>
      <button type="button" className="button button-outline" disabled={busy} onClick={() => void generate()}>
        {busy ? 'Generating insights…' : error ? 'Retry explanation' : 'Generate AI insights'}
      </button>
    </div>}
    {error && <p role="alert" className="form-error">{error}</p>}
    {!insight && !result.explanation_available && <p>{result.explanation} The explanation snapshot is unavailable.</p>}
    {insight && <div className="insight-copy">
      <p className="insight-summary">{insight.summary}</p>
      {insight.explanation_source === 'deterministic_template' && <p className="inline-note">Verified backend facts were used{insight.fallback_reason ? ` because ${fallbackDescriptions[insight.fallback_reason] ?? 'the model response was unavailable'}` : ''}.</p>}
      <ul>{insight.main_decision_factors.map(factor => <li key={factor.factor}><strong>{label(factor.factor)}. </strong>{factor.explanation}</li>)}</ul>
      {insight.alternative_comparisons.length > 0 && <details className="phase6-disclosure"><summary>Alternative comparisons</summary>
        <ul>{insight.alternative_comparisons.map(alternative => {
          const item = result.comparison_matrix?.find(candidate => candidate.candidate_id === alternative.candidate_id);
          return <li key={alternative.candidate_id}><b>{item ? `${item.location_name || item.location_id} · ${formatClock(item.start_time)}–${formatClock(item.end_time)} IST` : 'Alternative window'}. </b>{alternative.comparison}</li>;
        })}</ul>
      </details>}
      {insight.original_plan_insight && <p>{insight.original_plan_insight}</p>}
      {insight.limitations.length > 0 && <ul className="limitations-list">{insight.limitations.map(text => <li key={text}>{text}</li>)}</ul>}
      <details className="phase6-disclosure"><summary>Explanation provenance</summary>
        <p>{label(insight.generation_status)} · {insight.model_id || 'No model invoked'} · {insight.cache_hit ? 'Cache hit' : 'Fresh response'}</p>
        <p>Model path {fmt(insight.latency_ms, ' ms')} · {fmt(insight.input_tokens)} input tokens · {fmt(insight.output_tokens)} output tokens</p>
      </details>
    </div>}
  </section>;
}
