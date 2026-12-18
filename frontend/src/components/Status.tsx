const clock = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
const dateTime = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short', hourCycle: 'h23',
});
const number = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
export function formatDateTime(value?: string | null) {
  return value && Number.isFinite(Date.parse(value)) ? `${dateTime.format(new Date(value))} IST` : 'Not available';
}
export function formatClock(value: string | number) {
  const time = typeof value === 'number' ? value : Date.parse(value);
  return Number.isFinite(time) ? clock.format(time) : '—';
}
export function fmt(value?: number | null, suffix = '') {
  return typeof value === 'number' && Number.isFinite(value) ? `${number.format(value)}${suffix}` : 'Not available';
}
export function pct(value?: number | null) { return value == null ? 'Not available' : fmt(value * 100, '%'); }
export function label(value?: string | null) { return value ? value.replace(/_/g, ' ') : 'Not available'; }
export function sourceName(source?: string) {
  if (source === 'local_ml_estimate') return 'Local ML';
  if (source === 'regional_api_fallback') return 'Regional · CAMS Global';
  if (source === 'mixed') return 'Mixed forecast';
  return 'Forecast unavailable';
}
export function SourceBadge({ source }: { source?: string }) {
  return <span className={`source-pill ${source === 'local_ml_estimate' ? 'pill-local' : source === 'regional_api_fallback' ? 'pill-regional' : 'pill-neutral'}`}>
    {sourceName(source)}
  </span>;
}
