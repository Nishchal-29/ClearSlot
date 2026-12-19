import { validateRecommendationResponse, validateExplanation, validateLocationForecast, validateStationView, validateHealth } from '../types/validators.js';
import { planningTopics } from '../types/api';
import type { ActivityRequest, Explanation, ExplanationRequest, ForecastSeries, PlanningAnswer, PlanningTopic, RecommendationResponse, Station, Venue } from '../types/api';
import type { components } from '../types/generated';

const loopback = ['127.0.0.1', 'localhost'].includes(window.location.hostname);
const publicBase = (import.meta.env.VITE_PUBLIC_API_URL ?? '').replace(/\/$/, '');
const configuredMode = import.meta.env.VITE_DATA_MODE;
const SESSION_KEY = 'clearslot-public-session-v1';
export const hostedLive = Boolean(publicBase) && configuredMode !== 'local' && configuredMode !== 'recorded';
export const apiMode = configuredMode === 'recorded' || (!loopback && !hostedLive)
  ? 'recorded'
  : configuredMode === 'local' || (loopback && !hostedLive && configuredMode !== 'aws') ? 'local' : 'aws';
let browserSession: string | undefined;

export function getPublicSessionToken(): string {
  try {
    const existing = sessionStorage.getItem(SESSION_KEY);
    if (existing) return existing;
    const bytes = crypto.getRandomValues(new Uint8Array(32));
    const token = Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('');
    sessionStorage.setItem(SESSION_KEY, token);
    return token;
  } catch {
    browserSession ??= Array.from(crypto.getRandomValues(new Uint8Array(32)), value => value.toString(16).padStart(2, '0')).join('');
    return browserSession;
  }
}
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  constructor(message: string, status: number, code: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

function message(status: number, code: string, path: string) {
  if (path.startsWith('/places/')) {
    if (status === 429) return 'Venue search is busy. Try again shortly.';
    return 'The place service could not complete this search. Try again or add a pin.';
  }
  if (status === 401 || status === 403) {
    if (hostedLive) return 'The public forecast service is unavailable. Try again shortly.';
    return 'The AWS session or API access is unavailable. Refresh the clear-air-window CLI sign-in and restart the local bridge.';
  }
  if (status === 404 && (path.endsWith('/explain') || path.endsWith('/ask'))) return 'This recommendation snapshot expired or belongs to another session. Run the plan again.';
  if (status === 404) return 'The configured service does not provide this data.';
  if (status === 422) return 'The API rejected the plan. Check the venues, future IST hours and duration.';
  if (status === 429) return 'The API is busy. Wait briefly before trying again.';
  if (status === 504 || code === 'upstream_timeout') return 'The forecast provider took too long. Try fewer venues or a shorter range.';
  return 'The forecast service could not complete this request. Try again in a moment.';
}

function validated<T>(data: unknown, validate: (data: unknown) => boolean): T {
  if (!validate(data)) throw new ApiError('The service returned an incompatible response. Check the backend version.', 502, 'invalid_response');
  return data as T;
}

export async function requestJson(path: string, payload?: unknown, signal?: AbortSignal): Promise<unknown> {
  if (apiMode === 'recorded') throw new ApiError('This public demo uses recorded results.', 503, 'recorded_only');
  const body = payload === undefined ? undefined : JSON.stringify(payload);
  const method = body === undefined ? 'GET' : 'POST';
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 35_000);
  const abort = () => controller.abort();
  signal?.addEventListener('abort', abort, { once: true });
  if (signal?.aborted) abort();
  try {
    const headers: Record<string, string> = { Accept: 'application/json' };
    let url = `/bridge${path}`;
    if (hostedLive) {
      let parsed: URL;
      try {
        parsed = new URL(publicBase);
      } catch {
        throw new Error('The public forecast endpoint is configured incorrectly.');
      }
      if (parsed.protocol !== 'https:' && !['127.0.0.1', 'localhost'].includes(parsed.hostname)) {
        throw new Error('The public forecast endpoint is configured incorrectly.');
      }
      if (!loopback && !import.meta.env.DEV) url = `${publicBase}${path}`;
      if (body && path.startsWith('/api/')) {
        headers['X-ClearSlot-Session'] = getPublicSessionToken();
      }
    } else {
      headers['X-CAW-Frontend'] = '1';
    }
    if (body) headers['Content-Type'] = 'application/json';
    const reply = await fetch(url, { method, body, headers, signal: controller.signal, redirect: 'error' });
    const data: unknown = await reply.json().catch(() => null);
    if (!reply.ok) {
      const error = data as { error?: { code?: string } } | null;
      const code = error?.error?.code ?? `http_${reply.status}`;
      throw new ApiError(message(reply.status, code, path), reply.status, code);
    }
    if (data === null) throw new ApiError('The API did not return JSON. Check that the local bridge or backend is running.', 502, 'invalid_json');
    return data;
  } catch (error) {
    if (signal?.aborted) throw error;
    if (controller.signal.aborted) throw new ApiError(message(504, '', path), 504, 'timeout');
    if (error instanceof TypeError) throw new ApiError(hostedLive ? 'The forecast service could not be reached. Check your connection.'
      : 'The API could not be reached. Check the local server or your connection.', 503, 'connection');
    throw error;
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}

export async function getRecommendations(request: ActivityRequest, signal?: AbortSignal) {
  return validated<RecommendationResponse>(await requestJson('/api/v1/recommendations', request, signal), validateRecommendationResponse);
}
export async function getExplanation(request: ExplanationRequest, signal?: AbortSignal) {
  return validated<Explanation>(await requestJson('/api/v1/recommendations/explain', request, signal), validateExplanation);
}
export async function askPlanningAssistant(id: string, question: string, previousTopic?: PlanningTopic, signal?: AbortSignal) {
  const data = await requestJson('/api/v1/recommendations/ask', {
    recommendation_id: id, question, previous_topic: previousTopic,
  }, signal) as Partial<PlanningAnswer>;
  return validated<PlanningAnswer>(data, () => data.recommendation_id === id
    && typeof data.answer === 'string' && data.answer.length > 0 && typeof data.recalculated === 'boolean'
    && data.topic !== undefined && planningTopics.includes(data.topic));
}
export async function getVenueForecasts(locations: Venue[], signal?: AbortSignal): Promise<ForecastSeries[]> {
  if (locations.length === 1) {
    return [validated<ForecastSeries>(await requestJson('/api/v1/locations/forecast', locations[0], signal), validateLocationForecast)];
  }
  const data = await requestJson('/api/v1/locations/forecast/batch', { locations }, signal);
  if (!Array.isArray(data)) throw new ApiError('Forecast series are unavailable.', 502, 'invalid_response');
  return data.map(item => validated<ForecastSeries>(item, validateLocationForecast));
}
export async function getStation(id: string, signal?: AbortSignal) {
  if (!/^[a-z][a-z0-9_-]{1,20}:[a-zA-Z0-9_-]{1,60}$/.test(id)) throw new Error('Invalid monitoring station ID.');
  return validated<Station>(await requestJson(`/api/v1/stations/${id}`, undefined, signal), validateStationView);
}
export async function checkReady(signal?: AbortSignal) {
  return validated<components['schemas']['Health']>(await requestJson('/ready', undefined, signal), validateHealth);
}
export async function getAnalytics(kind: 'summary' | 'spatial' | 'recommendations', signal?: AbortSignal) {
  const value = await requestJson(`/api/v1/analytics/${kind}`, undefined, signal);
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('The service did not return an analytics object.');
  return value as Record<string, unknown>;
}
