import type { ActivityRequest, Ground, Strategy, Venue } from '../types/api';

export const MAX_VENUES = 5;
const HOUR = 3_600_000;
const OFFSET = 330 * 60_000;
export const strategies: Record<Strategy, string> = {
  balanced: 'Balanced multi-criteria',
  lowest_predicted_pollution: 'Lowest predicted pollution',
  conservative: 'Conservative upper bound',
};
export const activities: Record<ActivityRequest['activity_type'], string> = {
  cricket: 'Cricket', football: 'Football', running: 'Running', walking: 'Walking',
  cycling: 'Cycling', outdoor_exercise: 'Outdoor exercise', outdoor_event: 'Outdoor event', other: 'Other',
};
export function istInput(timestamp: number | string) {
  const ms = typeof timestamp === 'number' ? timestamp : Date.parse(timestamp);
  return new Date(ms + OFFSET).toISOString().slice(0, 16);
}
export function upcoming(now = Date.now()) {
  const first = (Math.floor((now + OFFSET) / HOUR) + 1) * HOUR - OFFSET;
  return { start: istInput(first), end: istInput(first + 4 * HOUR) };
}
export function toIst(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):00$/.test(value)) throw new Error('Choose a date and a whole IST hour.');
  const full = `${value}:00+05:30`;
  if (!Number.isFinite(Date.parse(full)) || istInput(full) !== value) throw new Error('Choose a valid calendar date.');
  return full;
}
export function coordinatesAreValid(latitude: number, longitude: number) {
  return Number.isFinite(latitude) && Number.isFinite(longitude) && Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180;
}
export function toggleVenue(ids: string[], id: string) {
  if (ids.includes(id)) return ids.filter(item => item !== id);
  return ids.length < MAX_VENUES ? [...ids, id] : ids;
}
export function toVenue(ground: Ground): Venue {
  return { location_id: ground.ground_id, location_name: ground.ground_name, latitude: ground.latitude, longitude: ground.longitude };
}
export function validatePlan(input: ActivityRequest, now = Date.now()) {
  const starts = Date.parse(input.earliest_start), ends = Date.parse(input.latest_end);
  if (![input.earliest_start, input.latest_end].every(value => /T\d{2}:00:00\+05:30$/.test(value)
    && Number.isFinite(Date.parse(value)) && toIst(istInput(value)) === value)) throw new Error('Times must align to whole IST hours.');
  if (starts <= now || ends <= starts) throw new Error('Choose a future start and a later finish.');
  const targetCount = (ends - starts) / HOUR + 1;
  if (targetCount > 12) throw new Error('Choose at most 12 hourly timestamps, including both boundaries.');
  if (!Number.isInteger(input.duration_minutes / 60) || input.duration_minutes < 60 || input.duration_minutes > 660
    || ends - starts < input.duration_minutes * 60_000) throw new Error('The whole-hour activity duration must fit within the range.');
  if (input.locations.length < 1 || input.locations.length > MAX_VENUES) throw new Error('Choose one to five venues.');
  if (!input.locations.every(v => coordinatesAreValid(v.latitude,v.longitude))
    || new Set(input.locations.map(v => v.location_id)).size !== input.locations.length
    || new Set(input.locations.map(v => `${v.latitude},${v.longitude}`)).size !== input.locations.length) {
    throw new Error('Each venue must have valid and distinct coordinates.');
  }
  const original = input.original_plan;
  if (original) {
    const time = Date.parse(original.start_time);
    if (!Number.isFinite(time) || toIst(istInput(time)) !== original.start_time || time < starts ||
      time + input.duration_minutes * 60_000 > ends || !input.locations.some(v => v.location_id === original.location_id)) {
      throw new Error('The original plan must use a selected venue and fit inside your availability.');
    }
  }
}

const DELHI: Venue[] = [
  { location_id: 'anand-vihar', location_name: 'Anand Vihar', latitude: 28.647, longitude: 77.315 },
  { location_id: 'rk-puram', location_name: 'R K Puram', latitude: 28.566, longitude: 77.176 },
];
const DHANBAD: Venue = { location_id: 'dhanbad', location_name: 'Dhanbad', latitude: 23.814, longitude: 86.441 };
const BENGALURU: Venue = { location_id: 'bengaluru', location_name: 'Bengaluru', latitude: 12.976, longitude: 77.599 };
export const presets = {
  delhi_local: { title: 'Delhi cricket', description: 'Anand Vihar and R K Puram', venues: DELHI },
  dhanbad_fallback: { title: 'Dhanbad', description: 'Regional forecast example', venues: [DHANBAD] },
  bengaluru_fallback: { title: 'Bengaluru', description: 'Regional forecast example', venues: [BENGALURU] },
  mixed_venues: { title: 'Delhi + Dhanbad', description: 'Compare distinct forecast sources', venues: [...DELHI, DHANBAD] },
};
export type Preset = keyof typeof presets;
export function presetPlan(key: Preset, now = Date.now()): ActivityRequest {
  const dates = upcoming(now);
  return { activity_type: key === 'dhanbad_fallback' ? 'walking' : key === 'bengaluru_fallback' ? 'cycling' : 'cricket',
    duration_minutes: 120, earliest_start: toIst(dates.start), latest_end: toIst(dates.end),
    locations: presets[key].venues, ranking_strategy: 'balanced', forecast_mode: 'auto', top_k: 3,

  };
}
