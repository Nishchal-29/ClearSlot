import type { ActivityRequest, RecommendationOption, RecommendationResponse } from '../types/api';

const now = () => new Date();
function parseTime(value: string): number { const [hours, minutes] = value.split(':').map(Number); return hours * 60 + minutes; }
function formatTime(value: number): string { return `${Math.floor(value / 60).toString().padStart(2, '0')}:${(value % 60).toString().padStart(2, '0')}`; }

function buildHourlyForecast(date: string, start: number, duration: number, middle: number, spread: number) {
  return Array.from({ length: Math.max(2, Math.ceil(duration / 60) + 1) }, (_, index) => {
    const value = Math.max(5, middle + Math.round(Math.sin((index + 1) * 1.1) * 5));
    return { timestamp: `${date}T${formatTime(start + Math.min(index, duration / 60) * 60)}:00+05:30`, pm25_q10: Math.max(5, value - Math.round(spread * 0.55)), pm25_q50: value, pm25_q90: value + spread };
  });
}

export async function getMockRecommendations(request: ActivityRequest): Promise<RecommendationResponse> {
  await new Promise((resolve) => window.setTimeout(resolve, 500));
  const earliest = parseTime(request.earliest_start);
  const latestStart = parseTime(request.latest_end) - request.duration_minutes;
  const middleStart = earliest + Math.round(((latestStart - earliest) / 2) / 60) * 60;
  const candidateStarts = [earliest, middleStart, latestStart].filter((value, index, values) => value >= earliest && value <= latestStart && values.indexOf(value) === index);
  const options: RecommendationOption[] = [];

  request.candidate_grounds.forEach((ground, groundIndex) => candidateStarts.forEach((start, timeIndex) => {
    const illustrativeMedian = 58 + groundIndex * 11 + Math.abs(start / 60 - 13) * 4 + timeIndex * 2;
    const spread = 35 + groundIndex * 5;
    options.push({
      option_id: `${ground.ground_id}_${formatTime(start)}`,
      ground_id: ground.ground_id,
      ground_name: ground.ground_name,
      area: 'Location selected by you',
      start_time: formatTime(start), end_time: formatTime(start + request.duration_minutes),
      average_pm25: { q10: Math.max(5, illustrativeMedian - spread * 0.55), q50: illustrativeMedian, q90: illustrativeMedian + spread },
      peak_pm25_q90: illustrativeMedian + spread + 8,
      evidence_status: 'insufficient_data',
      contributing_stations: [],
      hourly_forecast: buildHourlyForecast(request.date, start, request.duration_minutes, illustrativeMedian, spread),
      rationale: ['This is a layout preview using illustrative values, not observed pollution data.', 'No live air-quality service is connected to this frontend yet.'],
      limitations: ['No current monitoring-station observations are connected.', 'These estimates are synthetic and must not be used to choose a real practice time.'],
    });
  }));

  return {
    generated_at: now().toISOString(), fetched_at: null, source: 'sample',
    status: 'insufficient_data', recommendations: options,
    official_advisory: { status: 'unavailable', source_name: null, updated_at: null, message: 'No official local advisory is connected in this preview.' },
    data_coverage: { stations_used: 0, stations_available: 0, oldest_observation_minutes: null },
    message: 'The frontend is not connected to live air-quality observations. Values are illustrative only; no recommendation can be made yet.',
  };
}
