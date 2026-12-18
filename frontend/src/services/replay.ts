import type { ActivityRequest, RecommendationResponse, RecordedExplanation } from '../types/api';
import type { Preset } from './planning';

export interface Recording {
  name: string;
  request: ActivityRequest;
  result: RecommendationResponse;
  explanation: RecordedExplanation;
}
let fixture: Promise<{ captured_at: string; source: string; scenarios: Recording[] }> | undefined;
export async function getRecording(key: Preset) {
  fixture ??= fetch('/recorded-demo.json').then(reply => {
    if (!reply.ok) throw new Error('The recorded demo could not be loaded.');
    return reply.json();
  }).catch(error => { fixture = undefined; throw error; });
  const bundle = await fixture;
  if (bundle.source !== 'verified_deployed_replay') throw new Error('The replay provenance could not be verified.');
  const recorded = bundle.scenarios.find(row => row.name === key);
  if (!recorded) throw new Error('This recorded scenario is unavailable.');
  return { ...recorded, capturedAt: bundle.captured_at };
}
