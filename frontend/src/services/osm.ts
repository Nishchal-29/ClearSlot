import { apiMode, hostedLive, requestJson } from './api';
import type { GeocodedLocation, NearbyGround, NearbyGroundSearchCache, NearbyGroundSearchResult, UserLocation } from '../types/api';

const PHOTON = (import.meta.env.VITE_PHOTON_URL || 'https://photon.komoot.io').replace(/\/$/, '');
const OVERPASS = import.meta.env.VITE_OVERPASS_URL || 'https://overpass.private.coffee/api/interpreter';
const SEARCH_CACHE_KEY = 'caw-geocode-cache-v3';
const GROUND_CACHE_KEY = 'caw-ground-cache-v3';
const GROUND_CACHE_TTL_MS = 30 * 60 * 1000;
let lastGeocodeRequest = 0;

interface PhotonFeature {
  geometry: { coordinates: [number, number] };
  properties: { name?: string; street?: string; district?: string; locality?: string; city?: string; state?: string };
}
function featureLabel(feature: PhotonFeature) {
  const { name, street, district, locality, city, state } = feature.properties;
  return [...new Set([name, street, district, locality, city, state].filter(Boolean))].join(', ');
}
interface OverpassElement { type: string; id: number; lat?: number; lon?: number; center?: { lat: number; lon: number }; tags?: Record<string, string>; }

interface AmazonPlace {
  Title?: string;
  Position?: [number, number];
  Address?: { Label?: string; Locality?: string; District?: string };
}

type PlaceRequest = { QueryText: string; BiasPosition: number[]; MaxResults: number }
  | { QueryPosition: number[]; QueryRadius?: number; MaxResults: number; Filter?: { IncludeCategories: string[] } };

async function amazonPlaces(endpoint: 'search-text' | 'search-nearby' | 'reverse-geocode', payload: PlaceRequest) {
  if (hostedLive) {
    const input = 'QueryText' in payload ? { query: payload.QueryText, position: payload.BiasPosition }
      : { position: payload.QueryPosition, ...(payload.QueryRadius !== undefined ? { radius: payload.QueryRadius } : {}) };
    const data = await requestJson(`/places/${endpoint}`, input, AbortSignal.timeout(12_000)) as { ResultItems?: AmazonPlace[] };
    return data.ResultItems ?? [];
  }
  const url = `/bridge/places/${endpoint}`;
  const body = JSON.stringify({ ...payload, Language: 'en', IntendedUse: 'SingleUse' });
  const headers = { 'Content-Type': 'application/json', 'X-CAW-Frontend': '1' };
  const response = await fetch(url, { method: 'POST', body, headers, signal: AbortSignal.timeout(12_000) });
  if (!response.ok) {
    throw new Error(response.status === 429 ? 'Venue search is busy. Try again shortly.' : 'The place service could not complete this search. Try again or use a pin.');
  }
  const data = await response.json() as { ResultItems?: AmazonPlace[] };
  return data.ResultItems ?? [];
}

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

async function geocode(path: string, params: URLSearchParams) {
  const work = async () => {
    let last = lastGeocodeRequest;
    try { last = Math.max(last, Number(localStorage.getItem('caw-geocode-last') || 0)); } catch { /* Storage may be restricted. */ }
    const wait = Math.max(0, 1100 - (Date.now() - last));
    if (wait) await new Promise(resolve => setTimeout(resolve, wait));
    lastGeocodeRequest = Date.now();
    try { localStorage.setItem('caw-geocode-last', String(lastGeocodeRequest)); } catch { /* Optional cross-tab clock. */ }
    return fetch(`${PHOTON}${path}?${params}`, { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(10_000) });
  };
  return navigator.locks ? navigator.locks.request('caw-geocode', work) : work();
}

export async function searchLocations(query: string, centre?: UserLocation | null): Promise<GeocodedLocation[]> {
  const clean = query.trim();
  if (clean.length < 3) throw new Error('Enter at least 3 characters to search for a place.');
  if (apiMode === 'aws' && !import.meta.env.VITE_PHOTON_URL) {
    const results = await amazonPlaces('search-text', {
      QueryText: clean, MaxResults: 5, BiasPosition: centre ? [centre.longitude, centre.latitude] : [79.5, 22.7],
    });
    return results.flatMap((row): GeocodedLocation[] => {
      if (!row.Position || !row.Title) return [];
      const [longitude, latitude] = row.Position;
      return [{ latitude, longitude, label: row.Address?.Label ?? row.Title, source: 'search' }];
    });
  }
  const key = clean.toLowerCase();
  const cache = readCache<GeocodedLocation[]>(SEARCH_CACHE_KEY);

  if (cache[key]) return cache[key];
  const params = new URLSearchParams({ q: clean, lang: 'en', limit: '5' });
  const response = await geocode('/api/', params);
  if (!response.ok) throw new Error(response.status === 429 ? 'Place search is temporarily busy. Please wait a moment and try again.' : 'We could not search for that place. Try another name.');
  const { features } = await response.json() as { features: PhotonFeature[] };
  const mapped = features.map((feature) => {
    const [longitude, latitude] = feature.geometry.coordinates;
    return { latitude, longitude, label: featureLabel(feature), source: 'search' as const };
  }).filter(item => item.label && Number.isFinite(item.latitude) && Number.isFinite(item.longitude));
  cache[key] = mapped;
  writeCache(SEARCH_CACHE_KEY, cache);
  return mapped;
}

export async function reverseGeocode(latitude: number, longitude: number): Promise<string> {
  if (apiMode === 'aws' && !import.meta.env.VITE_PHOTON_URL) {
    const [match] = await amazonPlaces('reverse-geocode', { QueryPosition: [longitude, latitude], MaxResults: 1 });
    return match?.Title || match?.Address?.Label || coordinateName(latitude, longitude);
  }
  const key = `${latitude.toFixed(5)},${longitude.toFixed(5)}`;
  const cache = readCache<string>('caw-reverse-cache-v3');

  if (cache[key]) return cache[key];
  const params = new URLSearchParams({ lat: String(latitude), lon: String(longitude), lang: 'en', limit: '1' });
  const response = await geocode('/reverse/', params);
  if (!response.ok) throw new Error('Coordinates found, but the place name could not be looked up.');
  const { features } = await response.json() as { features: PhotonFeature[] };
  const label = (features[0] && featureLabel(features[0])) || coordinateName(latitude, longitude);
  cache[key] = label;
  writeCache('caw-reverse-cache-v3', cache);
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
  if (apiMode === 'aws' && !import.meta.env.VITE_OVERPASS_URL) {
    const results = await amazonPlaces('search-nearby', {
      QueryPosition: [location.longitude, location.latitude], QueryRadius: Math.round(radiusKm * 1000), MaxResults: 30,
      Filter: { IncludeCategories: ['sports_field', 'sports_complex-stadium'] },
    });
    const grounds = new Map<string, NearbyGround>();
    for (const row of results) {
      if (!row.Title || !row.Position || /\bgate\b/i.test(row.Title)) continue;
      const [longitude, latitude] = row.Position;
      const distance = distanceBetweenKm(location.latitude, location.longitude, latitude, longitude);
      if (distance > radiusKm) continue;
      const id = `place:${latitude.toFixed(5)}:${longitude.toFixed(5)}`;
      if (grounds.has(id)) continue;
      grounds.set(id, {
        ground_id: id, ground_name: row.Title.slice(0, 140),
        area: row.Address?.District ?? row.Address?.Locality ?? 'Amazon Location place',
        latitude, longitude, distance_km: distance, source: 'amazon_location',
      });
    }
    return { grounds: [...grounds.values()].sort((a, b) => a.distance_km - b.distance_km),
      fetched_at: new Date().toISOString(), cache_hit: false, source: 'amazon_location' };
  }
  const cacheKey = `${location.latitude.toFixed(3)}:${location.longitude.toFixed(3)}:${radiusKm}`;
  const cache = readCache<NearbyGroundSearchCache>(GROUND_CACHE_KEY);
  const cached = cache[cacheKey];

  if (cached && Date.now() - new Date(cached.fetched_at).getTime() < GROUND_CACHE_TTL_MS) {
    return { grounds: cached.grounds, fetched_at: cached.fetched_at, cache_hit: true, source: 'openstreetmap' };
  }

  const { latitude, longitude } = location;
  const latitudeDelta = radiusKm / 110.574;
  const longitudeDelta = Math.min(180, radiusKm / (111.32 * Math.max(0.00001, Math.cos(latitude * Math.PI / 180))));
  const south = Math.max(-90, latitude - latitudeDelta);
  const north = Math.min(90, latitude + latitudeDelta);
  const west = longitude - longitudeDelta;
  const east = longitude + longitudeDelta;
  const boxes = longitudeDelta >= 180 ? [[-180, 180]] : west < -180
    ? [[west + 360, 180], [-180, east]] : east > 180 ? [[west, 180], [-180, east - 360]] : [[west, east]];
  // Indexed bounding boxes avoid the provider's expensive radial geometry scan.
  const selectors = boxes.map(([left, right]) => `nwr["leisure"~"^(pitch|stadium|sports_centre)$"](${[south,left,north,right].map(value => value.toFixed(6)).join(',')});`);
  const query = `[out:json][timeout:15];(${selectors.join('')});out center 300;`;
  const search = new URL(OVERPASS);
  search.searchParams.set('data', query);
  try {
    const response = await fetch(search, { signal: AbortSignal.timeout(18_000) });
    if (!response.ok) throw new Error(response.status === 429 ? 'The open places service is busy. Please try again later.' : 'Nearby sports grounds could not be loaded right now.');
    if (!response.headers.get('content-type')?.includes('json')) throw new Error('The map provider returned an error. Try again shortly or use a pin.');
    const payload = await response.json() as { elements?: OverpassElement[]; remark?: string };
    if (!payload.elements || payload.remark) throw new Error('The map provider could not finish this venue search. Try a smaller radius.');
    const seen = new Set<string>();
    const grounds = (payload.elements ?? []).flatMap((item): NearbyGround[] => {
      const latitude = item.lat ?? item.center?.lat;
      const longitude = item.lon ?? item.center?.lon;
      if (latitude === undefined || longitude === undefined || !Number.isFinite(latitude) || !Number.isFinite(longitude)) return [];
      const tags = item.tags ?? {};
      const key = `${item.type}:${item.id}`;
      if (seen.has(key)) return [];
      seen.add(key);
      const sport = tags.sport?.replace(/;/g, ', ');
      const name = tags['name:en'] || tags.name || (sport ? `${sport} sports ground` : tags.leisure?.replace(/_/g, ' ') || 'Sports ground');
      return [{ ground_id: `osm:${item.type}:${item.id}`, ground_name: name, area: tags['addr:suburb'] || tags['addr:city'] || 'OpenStreetMap place', latitude, longitude, distance_km: distanceBetweenKm(location.latitude, location.longitude, latitude, longitude), source: 'openstreetmap' }];
    }).filter(ground => ground.distance_km <= radiusKm)
      .sort((a, b) => a.distance_km - b.distance_km).slice(0, 30);
    const fetchedAt = new Date().toISOString();
    cache[cacheKey] = { grounds, fetched_at: fetchedAt };
    writeCache(GROUND_CACHE_KEY, cache);
    return { grounds, fetched_at: fetchedAt, cache_hit: false, source: 'openstreetmap' };
  } catch (error) {
    if (cached) return { grounds: cached.grounds, fetched_at: cached.fetched_at, cache_hit: true, cache_stale: true, source: 'openstreetmap' };
    throw error;
  }
}

export function createGroundDirectory(location: UserLocation, places: NearbyGround[], placesFetchedAt: string | null, radiusKm = 5, cacheHit = false, cacheStale = false, placesSource: NearbyGroundSearchResult['source'] = 'openstreetmap') {
  return {
    campus_name: location.label.split(',').slice(0, 2).join(',').trim(),
    places_fetched_at: placesFetchedAt,
    places_fetch_source: placesSource,
    places_cache_hit: cacheHit,
    places_cache_stale: cacheStale,
    search_origin: location,
    search_radius_km: radiusKm,
    grounds: places.map((place) => ({
      ground_id: place.ground_id,
      ground_name: place.ground_name,
      area: place.area,
      latitude: place.latitude,
      longitude: place.longitude,
      location_source: place.source,
    })),
  };
}

export function locationFromCoordinates(latitude: number, longitude: number, label: string, source: UserLocation['source']): UserLocation {
  return { latitude, longitude, label, source };
}

export function coordinateName(latitude: number, longitude: number) {
  return `Ground at ${latitude.toFixed(5)}, ${longitude.toFixed(5)}`;
}
