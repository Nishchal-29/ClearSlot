import type { ActivityRequest } from '../types/api';
import { hostedPlanner, signedPlanningRequest } from './plannerAuth';

export type Activity = ActivityRequest['activity_type'];
export interface IntentContext {
  activity_type: Activity | null;
  city: string | null;
  date: string | null;
  duration_minutes: number | null;
  earliest_start: string | null;
  time_bound: string | null;
  bound_kind: 'start' | 'finish' | null;
  ground_names: string[];
}
export interface Intent {
  all_fields_present: boolean;
  context: IntentContext;
  data: {
    earliest_start: string | null;
    latest_start: string | null;
    latest_end: string | null;
    timezone: 'Asia/Kolkata';
    missing_fields: string[];
    follow_up_questions: string[];
  };
}

export const localConversation = ['localhost', '127.0.0.1'].includes(window.location.hostname);
export const conversationAvailable = localConversation || hostedPlanner;

async function send(path: 'intent/parse' | 'voice/transcribe', body: string | Blob, contentType: string, signal: AbortSignal) {
  const deadline = AbortSignal.any([signal, AbortSignal.timeout(45_000)]);
  const reply = localConversation ? await fetch(`/planner-api/api/v1/${path}`, {
    method: 'POST', body, headers: { 'Content-Type': contentType }, signal: deadline,
  }) : await signedPlanningRequest(path, body, contentType, deadline);
  if (!reply.ok) {
    const data = await reply.json().catch(() => null);
    const code = data?.error?.code;
    if (code === 'audio_too_long') throw new Error('Record up to 30 seconds.');
    if (reply.status === 422) throw new Error('Check the recording or the edited plan and try again.');
    throw new Error(path.startsWith('voice') ? 'Transcription is unavailable. You can type instead.'
      : 'The planning service is unavailable. Try again or use the manual planner.');
  }
  return reply.json();
}

export function parseMessage(body: { text?: string; previous_context?: IntentContext; edited_context?: IntentContext },
                             signal: AbortSignal): Promise<Intent> {
  return send('intent/parse', JSON.stringify(body), 'application/json', signal);
}

export function transcribe(blob: Blob, signal: AbortSignal): Promise<{ transcript: string }> {
  return send('voice/transcribe', blob, 'application/octet-stream', signal);
}
