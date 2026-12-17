import type { ActivityRequest, GroundDirectoryResponse, NearbyGround, RecommendationResponse, UserLocation } from '../types/api';
import { createGroundDirectory } from './osm';

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 25_000);
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, { ...init, signal: controller.signal });
    if (!response.ok) {
      let message = `The service returned ${response.status}. Please try again.`;
      try {
        const body = await response.json() as { detail?: string; message?: string };
        message = body.detail ?? body.message ?? message;
      } catch { /* Keep the readable fallback. */ }
      throw new Error(message);
    }
    return await response.json() as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('The request took too long. Check your connection and try again.');
    throw error;
  } finally { window.clearTimeout(timeout); }
}

export async function getGrounds(location: UserLocation, places: NearbyGround[], placesFetchedAt: string | null, radiusKm = 5, placesCacheHit = false, placesCacheStale = false, placesSource: 'backend' | 'openstreetmap' = 'openstreetmap'): Promise<GroundDirectoryResponse> {
  if (!API_BASE_URL) return createGroundDirectory(location, places, placesFetchedAt, radiusKm, placesCacheHit, placesCacheStale, placesSource);
  const params = new URLSearchParams({ latitude: String(location.latitude), longitude: String(location.longitude), radius_km: String(radiusKm) });
  const result = await requestJson<GroundDirectoryResponse>(`/api/grounds?${params.toString()}`);
  if (result.source === 'live' && !result.fetched_at) throw new Error('The environmental service returned live data without its original fetch timestamp.');
  const returnedIds = new Set(result.grounds.map((ground) => ground.ground_id));
  const selectedPlaceFallbacks = places.filter((place) => !returnedIds.has(place.ground_id)).map((place) => ({
    ground_id: place.ground_id, ground_name: place.ground_name, area: place.area, latitude: place.latitude, longitude: place.longitude,
    location_verified: true, location_source: place.source, evidence_status: 'insufficient_data' as const, stations: [],
  }));
  return {
    ...result,
    grounds: [...result.grounds, ...selectedPlaceFallbacks],
    search_origin: result.search_origin ?? location,
    search_radius_km: result.search_radius_km ?? radiusKm,
    fetched_at: result.fetched_at ?? null,
    places_fetched_at: result.places_fetched_at ?? placesFetchedAt,
    places_fetch_source: result.places_fetch_source ?? placesSource,
    places_cache_hit: result.places_cache_hit ?? placesCacheHit,
    places_cache_stale: result.places_cache_stale ?? placesCacheStale,
  };
}

export async function getRecommendations(request: ActivityRequest): Promise<RecommendationResponse> {
  if (!API_BASE_URL) {
    const { getMockRecommendations } = await import('./mockApi');
    return getMockRecommendations(request);
  }
  const result = await requestJson<RecommendationResponse>('/api/recommendations', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request),
  });
  if (result.source === 'live' && !result.fetched_at) throw new Error('The environmental service returned live data without its original fetch timestamp.');
  return result;
}
