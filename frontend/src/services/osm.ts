import type { GeocodedLocation, NearbyGround, NearbyGroundSearchCache, NearbyGroundSearchResult, UserLocation } from '../types/api';

const NOMINATIM = import.meta.env.VITE_NOMINATIM_URL || 'https://nominatim.openstreetmap.org';
const OVERPASS = import.meta.env.VITE_OVERPASS_URL || 'https://overpass-api.de/api/interpreter';
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');
const SEARCH_CACHE_KEY = 'caw-geocode-cache-v2';
const GROUND_CACHE_KEY = 'caw-ground-cache-v2';
const GROUND_CACHE_TTL_MS = 30 * 60 * 1000;
let lastGeocodeRequest = 0;

interface NominatimResult { lat: string; lon: string; display_name: string; name?: string; }
interface OverpassElement { type: string; id: number; lat?: number; lon?: number; center?: { lat: number; lon: number }; tags?: Record<string, string>; }
interface PlacesBackendResponse { results?: GeocodedLocation[]; grounds?: NearbyGround[]; fetched_at?: string; cache_hit?: boolean; cache_stale?: boolean; }

function readCache<T>(key: string): Record<string, T> {
  try { return JSON.parse(sessionStorage.getItem(key) ?? '{}') as Record<string, T>; }
  catch { return {}; }
}
function writeCache<T>(key: string, cache: Record<string, T>) {
  try { sessionStorage.setItem(key, JSON.stringify(cache)); } catch { /* Storage may be unavailable. */ }
}
export function distanceBetweenKm(aLat: number, aLon: number, bLat: number, bLon: number) {
  const r = 6371;
  const dLat = (bLat - aLat) * Math.PI / 180;
  const dLon = (bLon - aLon) * Math.PI / 180;
  const value = Math.sin(dLat / 2) ** 2 + Math.cos(aLat * Math.PI / 180) * Math.cos(bLat * Math.PI / 180) * Math.sin(dLon / 2) ** 2;
  return 2 * r * Math.asin(Math.sqrt(value));
}

async function respectGeocodeRateLimit() {
  const wait = Math.max(0, 1100 - (Date.now() - lastGeocodeRequest));
  if (wait) await new Promise((resolve) => window.setTimeout(resolve, wait));
  lastGeocodeRequest = Date.now();
}

async function backendJson<T>(path: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 20_000);
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, { ...init, signal: controller.signal });
    if (!response.ok) throw new Error(response.status === 429 ? 'The place service is busy. Please try again shortly.' : `Place search is unavailable (${response.status}).`);
    return await response.json() as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('The place search took too long. Please try again.');
    throw error;
  } finally { window.clearTimeout(timeout); }
}

export async function searchLocations(query: string): Promise<GeocodedLocation[]> {
  const clean = query.trim();
  if (clean.length < 3) throw new Error('Enter at least 3 characters to search for a place.');
  const key = clean.toLowerCase();
  const cache = readCache<GeocodedLocation[]>(SEARCH_CACHE_KEY);

  // When the backend is configured, its provider/cache policy is authoritative.
  // Do not reuse browser-cached results created by the public preview provider.
  if (API_BASE_URL) {
    const params = new URLSearchParams({ q: clean, limit: '5' });
    const response = await backendJson<PlacesBackendResponse>(`/api/places/search?${params.toString()}`);
    return response.results ?? [];
  }

  if (cache[key]) return cache[key];
  await respectGeocodeRateLimit();
  const params = new URLSearchParams({ q: clean, format: 'jsonv2', addressdetails: '1', limit: '5' });
  const response = await fetch(`${NOMINATIM}/search?${params.toString()}`, { headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error(response.status === 429 ? 'Place search is temporarily busy. Please wait a moment and try again.' : 'We could not search for that place. Try another name.');
  const results = await response.json() as NominatimResult[];
  const mapped = results.map((item) => ({ latitude: Number(item.lat), longitude: Number(item.lon), label: item.display_name, source: 'search' as const })).filter((item) => Number.isFinite(item.latitude) && Number.isFinite(item.longitude));
  cache[key] = mapped;
  writeCache(SEARCH_CACHE_KEY, cache);
  return mapped;
}

export async function reverseGeocode(latitude: number, longitude: number): Promise<string> {
  const key = `${latitude.toFixed(3)},${longitude.toFixed(3)}`;
  const cache = readCache<string>('caw-reverse-cache-v2');

  let label: string;
  if (API_BASE_URL) {
    const params = new URLSearchParams({ latitude: String(latitude), longitude: String(longitude) });
    const result = await backendJson<{ label?: string }>(`/api/places/reverse?${params.toString()}`);
    label = result.label ?? `${latitude.toFixed(5)}, ${longitude.toFixed(5)}`;
  } else {
    if (cache[key]) return cache[key];
    await respectGeocodeRateLimit();
    const params = new URLSearchParams({ lat: String(latitude), lon: String(longitude), format: 'jsonv2' });
    const response = await fetch(`${NOMINATIM}/reverse?${params.toString()}`, { headers: { Accept: 'application/json' } });
    if (!response.ok) throw new Error('Coordinates found, but the place name could not be looked up.');
    const result = await response.json() as { display_name?: string };
    label = result.display_name ?? `${latitude.toFixed(5)}, ${longitude.toFixed(5)}`;
  }
  if (!API_BASE_URL) {
    cache[key] = label;
    writeCache('caw-reverse-cache-v2', cache);
  }
  return label;
}

export function getCurrentPosition(): Promise<GeolocationPosition> {
  return new Promise((resolve, reject) => {
    if (!window.isSecureContext) {
      reject(new Error('Browser location requires HTTPS or localhost. Search for your campus or area instead.'));
      return;
    }
    if (!navigator.geolocation) {
      reject(new Error('This browser does not support location access. Search for your campus or area instead.'));
      return;
    }
    navigator.geolocation.getCurrentPosition(resolve, (error) => {
      const messages: Record<number, string> = {
        1: 'Location permission was not granted. You can search for your campus instead.',
        2: 'Your location could not be determined. Check your device settings or search manually.',
        3: 'Location lookup timed out. Please try again or search manually.',
      };
      reject(new Error(messages[error.code] ?? 'Location could not be determined.'));
    }, { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 });
  });
}

export async function discoverNearbyGrounds(location: UserLocation, radiusKm = 5): Promise<NearbyGroundSearchResult> {
  const cacheKey = `${location.latitude.toFixed(3)}:${location.longitude.toFixed(3)}:${radiusKm}`;
  const cache = readCache<NearbyGroundSearchCache>(GROUND_CACHE_KEY);
  const cached = cache[cacheKey];

  // Backend provider results always take precedence over preview-provider cache.
  if (API_BASE_URL) {
    const params = new URLSearchParams({ latitude: String(location.latitude), longitude: String(location.longitude), radius_km: String(radiusKm) });
    const response = await backendJson<PlacesBackendResponse>(`/api/places/nearby?${params.toString()}`);
    if (!response.fetched_at) throw new Error('The place service did not return its original fetch time. Please ask the service owner to include fetched_at.');
    const grounds = response.grounds ?? [];
    return { grounds, fetched_at: response.fetched_at, cache_hit: response.cache_hit ?? false, cache_stale: response.cache_stale ?? false, source: 'backend' };
  }

  if (cached && Date.now() - new Date(cached.fetched_at).getTime() < GROUND_CACHE_TTL_MS) {
    return { grounds: cached.grounds, fetched_at: cached.fetched_at, cache_hit: true, source: 'openstreetmap' };
  }

  const radiusMeters = Math.round(radiusKm * 1000);
  const lat = location.latitude.toFixed(6);
  const lon = location.longitude.toFixed(6);
  const query = `[out:json][timeout:25];(nwr["leisure"="pitch"](around:${radiusMeters},${lat},${lon});nwr["leisure"="stadium"](around:${radiusMeters},${lat},${lon});nwr["sport"~"cricket|soccer|football|tennis|basketball"](around:${radiusMeters},${lat},${lon}););out center tags;`;
  const body = new URLSearchParams({ data: query });
  try {
    const response = await fetch(OVERPASS, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8' }, body });
    if (!response.ok) throw new Error(response.status === 429 ? 'The open places service is busy. Please try again later.' : 'Nearby sports grounds could not be loaded right now.');
    const payload = await response.json() as { elements?: OverpassElement[] };
    const seen = new Set<string>();
    const grounds = (payload.elements ?? []).flatMap((item): NearbyGround[] => {
      const latitude = item.lat ?? item.center?.lat;
      const longitude = item.lon ?? item.center?.lon;
      if (latitude === undefined || longitude === undefined) return [];
      const tags = item.tags ?? {};
      const key = `${item.type}:${item.id}`;
      if (seen.has(key)) return [];
      seen.add(key);
      const sport = tags.sport?.replace(/;/g, ', ');
      const name = tags.name || (sport ? `${sport} sports ground` : tags.leisure?.replace(/_/g, ' ') || 'Sports ground');
      return [{ ground_id: `osm:${item.type}:${item.id}`, ground_name: name, area: tags['addr:suburb'] || tags['addr:city'] || 'OpenStreetMap place', latitude, longitude, distance_km: distanceBetweenKm(location.latitude, location.longitude, latitude, longitude), source: 'openstreetmap' }];
    }).sort((a, b) => a.distance_km - b.distance_km).slice(0, 30);
    const fetchedAt = new Date().toISOString();
    cache[cacheKey] = { grounds, fetched_at: fetchedAt };
    writeCache(GROUND_CACHE_KEY, cache);
    return { grounds, fetched_at: fetchedAt, cache_hit: false, source: 'openstreetmap' };
  } catch (error) {
    if (cached) return { grounds: cached.grounds, fetched_at: cached.fetched_at, cache_hit: true, cache_stale: true, source: 'openstreetmap' };
    throw error;
  }
}

export function createGroundDirectory(location: UserLocation, places: NearbyGround[], placesFetchedAt: string | null, radiusKm = 5, cacheHit = false, cacheStale = false, placesSource: 'backend' | 'openstreetmap' = 'openstreetmap') {
  return {
    campus_id: `location_${location.latitude.toFixed(4)}_${location.longitude.toFixed(4)}`,
    campus_name: location.label.split(',').slice(0, 2).join(',').trim(),
    city: location.label,
    source: 'sample' as const,
    fetched_at: null,
    places_fetched_at: placesFetchedAt,
    places_fetch_source: placesSource,
    places_cache_hit: cacheHit,
    places_cache_stale: cacheStale,
    search_origin: location,
    search_radius_km: radiusKm,
    places_source: placesSource,
    grounds: places.map((place) => ({
      ground_id: place.ground_id,
      ground_name: place.ground_name,
      area: place.area,
      latitude: place.latitude,
      longitude: place.longitude,
      location_verified: true,
      location_source: place.source,
      evidence_status: 'insufficient_data' as const,
      stations: [],
    })),
  };
}

export function locationFromCoordinates(latitude: number, longitude: number, label: string, source: UserLocation['source']): UserLocation {
  return { latitude, longitude, label, source };
}
