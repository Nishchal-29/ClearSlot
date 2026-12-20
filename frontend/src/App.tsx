import { lazy, Suspense, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import {
  ArrowLeft, ArrowRight, ArrowUpRight, Bookmark, BookmarkCheck, Check, ChevronDown, Clock3,
  Compass, Info, Leaf, LocateFixed, MapPin, Menu, Search, ShieldCheck,
  Wind, X,
} from 'lucide-react';
import { DecisionExplanation } from './components/DecisionExplanation';
import { ConversationPlanner } from './components/ConversationPlanner';
import { planningAssistantName } from './components/PlanningQuestions';
import { AwsArchitecture } from './components/AwsArchitecture';
import { apiMode, getRecommendations, hostedLive, requestJson } from './services/api';
import { conversationAvailable } from './services/conversation';
import type { ActivityRequest, Candidate, GroundDirectoryResponse, Ranking, RecommendationResponse } from './types/api';

const ForecastChart = lazy(() => import('./components/ForecastChart').then(module => ({ default: module.ForecastChart })));
const GroupTable = lazy(() => import('./pages/ResultsPage').then(module => ({ default: module.GroupTable })));
const PlacesPage = lazy(() => import('./pages/PlacesPage').then(module => ({ default: module.PlacesPage })));
const InsightsPage = lazy(() => import('./pages/InsightsPage').then(module => ({ default: module.InsightsPage })));

type Page = 'home' | 'location' | 'planner' | 'conversation' | 'results' | 'monitoring' | 'saved' | 'about';
type LocationSource = 'device' | 'search' | 'map_pin';
type GroundSource = 'amazon_location' | 'openstreetmap' | 'custom_pin';
type PlaceLocation = { latitude: number; longitude: number; label: string; source: LocationSource; accuracy_m?: number };
type Ground = {
  ground_id: string; ground_name: string; area: string; latitude: number; longitude: number;
  distance_km: number; source: GroundSource;
};
type SavedGround = Ground & { saved_at: string; area_label: string };
type PlaceResult = { Title?: string; Position?: [number, number]; Address?: { Label?: string; Locality?: string; District?: string } };

const PHOTON_BASE = (import.meta.env.VITE_PHOTON_URL || 'https://photon.komoot.io').replace(/\/$/, '');
const OVERPASS_URL = import.meta.env.VITE_OVERPASS_URL || 'https://overpass.private.coffee/api/interpreter';
const TILE_URL = import.meta.env.VITE_MAP_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
const TILE_ATTRIBUTION = import.meta.env.VITE_MAP_ATTRIBUTION || '© OpenStreetMap contributors';
const SELECTED_KEY = 'caw-simple-selected-v1';
const SAVED_KEY = 'caw-simple-saved-v1';
const GROUND_CACHE_KEY = 'caw-simple-grounds-v1';
const MAX_GROUNDS = 10;

function safeRead<T>(key: string, fallback: T): T {
  try { const value = localStorage.getItem(key); return value ? JSON.parse(value) as T : fallback; } catch { return fallback; }
}
function haversine(aLat: number, aLon: number, bLat: number, bLon: number) {
  const rad = (n: number) => n * Math.PI / 180;
  const dLat = rad(bLat - aLat), dLon = rad(bLon - aLon);
  const x = Math.sin(dLat / 2) ** 2 + Math.cos(rad(aLat)) * Math.cos(rad(bLat)) * Math.sin(dLon / 2) ** 2;
  return 6371 * 2 * Math.asin(Math.sqrt(x));
}
type OverpassElement = { type: string; id: number; lat?: number; lon?: number; center?: { lat: number; lon: number }; tags?: Record<string, string> };
type PhotonFeature = { geometry: { coordinates: [number, number] }; properties: Record<string, string | number | undefined> };

async function searchPlaces(query: string, centre: PlaceLocation | null): Promise<PlaceLocation[]> {
  if (hostedLive) {
    const rows = await requestJson('/places/search-text', {
      query, position: [centre?.longitude ?? 79.5, centre?.latitude ?? 22.7],
    }, AbortSignal.timeout(12_000)) as { ResultItems?: PlaceResult[] };
    return (rows.ResultItems ?? []).flatMap(row => row.Position && row.Title ? [{
      latitude: row.Position[1], longitude: row.Position[0], label: row.Address?.Label ?? row.Title, source: 'search' as const,
    }] : []);
  }
  const url = new URL(`${PHOTON_BASE}/api/`);
  url.search = new URLSearchParams({ q: query, limit: '5', lang: 'en' }).toString();
  const response = await fetch(url, { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(10_000) });
  if (!response.ok || !response.headers.get('content-type')?.includes('json')) {
    throw new Error('Place search is unavailable. Try again or add the ground by pin.');
  }
  const data = await response.json() as { features?: PhotonFeature[] };
  return (data.features ?? []).map(row => {
    const p = row.properties; const label = [p.name,p.street,p.district,p.locality,p.city,p.state,p.country].filter(Boolean).filter((x,i,a)=>a.indexOf(x)===i).join(', ');
    return { latitude: row.geometry.coordinates[1], longitude: row.geometry.coordinates[0], label: label || 'Selected place', source: 'search' as const };
  }).filter(row => Number.isFinite(row.latitude) && Number.isFinite(row.longitude));
}
async function reversePlace(latitude: number, longitude: number): Promise<string> {
  if (hostedLive) {
    const rows = await requestJson('/places/reverse-geocode', { position: [longitude, latitude] }, AbortSignal.timeout(10_000)) as { ResultItems?: PlaceResult[] };
    const first = rows.ResultItems?.[0];
    return first?.Address?.Label ?? first?.Title ?? `${latitude.toFixed(4)}, ${longitude.toFixed(4)}`;
  }
  const url = new URL(`${PHOTON_BASE}/reverse/`);
  url.search = new URLSearchParams({ lat: String(latitude), lon: String(longitude), limit: '1' }).toString();
  const response = await fetch(url, { signal: AbortSignal.timeout(8_000) });
  if (!response.ok || !response.headers.get('content-type')?.includes('json')) return `${latitude.toFixed(4)}, ${longitude.toFixed(4)}`;
  const data = await response.json() as { features?: PhotonFeature[] };
  const p = data.features?.[0]?.properties;
  return p ? [p.name,p.street,p.locality,p.city,p.state,p.country].filter(Boolean).join(', ') : `${latitude.toFixed(4)}, ${longitude.toFixed(4)}`;
}
async function overpassGrounds(location: PlaceLocation, radiusKm: number, bounds: { south: number; north: number; west: number; east: number }): Promise<Ground[]> {
  const query = `[out:json][timeout:12];(nwr["leisure"~"^(pitch|stadium|sports_centre)$"](${bounds.south.toFixed(6)},${bounds.west.toFixed(6)},${bounds.north.toFixed(6)},${bounds.east.toFixed(6)}););out center 300;`;
  const url = new URL(OVERPASS_URL);
  url.searchParams.set('data', query);
  const response = await fetch(url, { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(12_000) });
  if (!response.ok || !response.headers.get('content-type')?.toLowerCase().includes('json')) {
    throw new Error('Overpass returned a non-JSON response.');
  }
  const payload = await response.json() as { elements?: OverpassElement[]; remark?: string };
  if (!payload.elements || payload.remark) throw new Error('Overpass could not complete this search.');
  const seenCoordinates = new Set<string>();
  return payload.elements.flatMap((row): Ground[] => {
    const latitude = row.lat ?? row.center?.lat, longitude = row.lon ?? row.center?.lon;
    if (latitude === undefined || longitude === undefined || !Number.isFinite(latitude) || !Number.isFinite(longitude)) return [];
    const coordinateKey = `${latitude.toFixed(5)}:${longitude.toFixed(5)}`;
    if (seenCoordinates.has(coordinateKey)) return [];
    seenCoordinates.add(coordinateKey);
    const distance = haversine(location.latitude, location.longitude, latitude, longitude);
    if (distance > radiusKm) return [];
    const tags = row.tags ?? {};
    return [{
      ground_id: `osm:${row.type}:${row.id}`,
      ground_name: tags['name:en'] ?? tags.name ?? tags.sport ?? 'Sports ground',
      area: tags['addr:suburb'] ?? tags['addr:city'] ?? 'Nearby area',
      latitude, longitude, distance_km: distance, source: 'openstreetmap',
    }];
  });
}
async function photonFallbackGrounds(location: PlaceLocation, radiusKm: number, bounds: { south: number; north: number; west: number; east: number }): Promise<Ground[]> {
  const bbox = `${bounds.west.toFixed(5)},${bounds.south.toFixed(5)},${bounds.east.toFixed(5)},${bounds.north.toFixed(5)}`;
  const terms = ['stadium', 'ground', 'sports', 'park'];
  const replies = await Promise.allSettled(terms.map(async term => {
    const params = new URLSearchParams({ q: term, lat: String(location.latitude), lon: String(location.longitude), bbox, limit: '20', lang: 'en' });
    for (const tag of ['leisure:stadium', 'leisure:pitch', 'leisure:sports_centre']) params.append('osm_tag', tag);
    const response = await fetch(`${PHOTON_BASE}/api/?${params.toString()}`, { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(10_000) });
    if (!response.ok || !response.headers.get('content-type')?.toLowerCase().includes('json')) return [];
    const data = await response.json() as { features?: PhotonFeature[] };
    return data.features ?? [];
  }));
  const seen = new Set<string>();
  const results: Ground[] = [];
  for (const reply of replies) {
    if (reply.status !== 'fulfilled') continue;
    for (const feature of reply.value) {
      const [longitude, latitude] = feature.geometry.coordinates;
      if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) continue;
      const coordinateKey = `${latitude.toFixed(5)}:${longitude.toFixed(5)}`;
      if (seen.has(coordinateKey)) continue;
      const distance = haversine(location.latitude, location.longitude, latitude, longitude);
      if (distance > radiusKm) continue;
      seen.add(coordinateKey);
      const p = feature.properties;
      const name = String(p.name || p.street || p.osm_value || 'Sports ground');
      const area = String(p.district || p.locality || p.city || p.state || 'Nearby area');
      const osmType = typeof p.osm_type === 'string' ? p.osm_type.toLowerCase() : 'node';
      const osmId = p.osm_id != null ? String(p.osm_id) : coordinateKey.replace(':', '_');
      results.push({ ground_id: `osm:${osmType}:${osmId}`, ground_name: name, area, latitude, longitude, distance_km: distance, source: 'openstreetmap' });
    }
  }
  return results;
}
async function nearbyGrounds(location: PlaceLocation, radiusKm: number): Promise<{ grounds: Ground[]; fetchedAt: string }> {
  let grounds: Ground[] = [];
  if (hostedLive) {
    const rows = await requestJson('/places/search-nearby', {
      position: [location.longitude, location.latitude], radius: Math.round(radiusKm * 1000),
    }, AbortSignal.timeout(12_000)) as { ResultItems?: PlaceResult[] };
    const seen=new Set<string>();
    grounds = (rows.ResultItems ?? []).flatMap(row => {
      if (!row.Position || !row.Title) return [];
      const latitude = row.Position[1], longitude = row.Position[0];
      const coordinateKey=`${latitude.toFixed(5)}:${longitude.toFixed(5)}`;
      if(seen.has(coordinateKey))return [];
      seen.add(coordinateKey);
      return [{ ground_id: `amazon:${coordinateKey}`, ground_name: row.Title,
        area: row.Address?.District ?? row.Address?.Locality ?? '', latitude, longitude,
        distance_km: haversine(location.latitude, location.longitude, latitude, longitude), source: 'amazon_location' as const }];
    }).filter(row => row.distance_km <= radiusKm).sort((a,b)=>a.distance_km-b.distance_km);
    return { grounds, fetchedAt: new Date().toISOString() };
  }
  const cacheKey = `${location.latitude.toFixed(3)}:${location.longitude.toFixed(3)}:${radiusKm}`;
  try {
    const cached = JSON.parse(sessionStorage.getItem(GROUND_CACHE_KEY) ?? '{}') as Record<string, { grounds: Ground[]; fetchedAt: string }>;
    const hit = cached[cacheKey];
    if (hit && Date.now() - Date.parse(hit.fetchedAt) < 30 * 60_000) return hit;
  } catch { /* session cache is optional */ }
  const latDelta = radiusKm / 110.574;
  const lonDelta = radiusKm / (111.32 * Math.max(0.00001, Math.cos(location.latitude * Math.PI / 180)));
  const bounds = {
    south: Math.max(-90, location.latitude - latDelta),
    north: Math.min(90, location.latitude + latDelta),
    west: location.longitude - lonDelta,
    east: location.longitude + lonDelta,
  };
  try {
    grounds = await overpassGrounds(location, radiusKm, bounds);
  } catch {
    grounds = await photonFallbackGrounds(location, radiusKm, bounds);
  }
  if (!grounds.length) {
    try { grounds = await photonFallbackGrounds(location, radiusKm, bounds); } catch { /* keep empty list */ }
  }
  const result = {
    grounds: grounds.sort((a, b) => a.distance_km - b.distance_km),
    fetchedAt: new Date().toISOString(),
  };
  try {
    const cached = JSON.parse(sessionStorage.getItem(GROUND_CACHE_KEY) ?? '{}') as Record<string, { grounds: Ground[]; fetchedAt: string }>;
    cached[cacheKey] = result;
    sessionStorage.setItem(GROUND_CACHE_KEY, JSON.stringify(cached));
  } catch { /* session cache is optional */ }
  return result;
}
function getPosition(): Promise<GeolocationPosition> {
  return new Promise((resolve,reject) => {
    if (!navigator.geolocation) return reject(new Error('Location access is not available in this browser. Search for your campus instead.'));
    navigator.geolocation.getCurrentPosition(resolve,reject,{enableHighAccuracy:true,timeout:12_000,maximumAge:60_000});
  });
}
function istInputDateTime(date: Date) {
  return new Date(date.getTime() + 330 * 60_000).toISOString().slice(0,16);
}
function nextWindow() {
  const now = Date.now(); const next = Math.ceil((now + 330*60_000) / 3_600_000) * 3_600_000 - 330*60_000;
  return { start: istInputDateTime(new Date(next)), end: istInputDateTime(new Date(next + 4*3_600_000)) };
}
function asIST(value: string) { return `${value}:00+05:30`; }
function formatDateTime(value?: string | null) {
  if (!value) return 'Not available';
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return 'Not available';
  return new Intl.DateTimeFormat('en-IN',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Kolkata'}).format(date) + ' IST';
}
function formatClock(value: string) {
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? new Intl.DateTimeFormat('en-IN',{hour:'numeric',minute:'2-digit',timeZone:'Asia/Kolkata'}).format(date) : value;
}
function compactAge(hours: number | null | undefined) {
  if (hours == null || !Number.isFinite(hours)) return 'Not available';
  if (hours < 1) return `${Math.max(1,Math.round(hours*60))} min ago`;
  if (hours < 24) return `${hours.toFixed(1)} hours ago`;
  return `${(hours/24).toFixed(1)} days ago`;
}
function sourceLabel(source: Candidate['forecast_source']) {
  if (source === 'regional_api_fallback') return 'Regional forecast';
  if (source === 'local_ml_estimate') return 'Nearby station-based estimate';
  return 'Combined forecast sources';
}
function evidenceLabel(reliability: Candidate['reliability']) {
  if (reliability === 'high') return 'Good local coverage';
  if (reliability === 'moderate') return 'Moderate local coverage';
  if (reliability === 'low') return 'Limited local evidence';
  return 'Evidence not available';
}
function sourceRetrievedAt(result: RecommendationResponse, candidate: Candidate) {
  return (result.forecast_series ?? []).find(row => row.location_id === candidate.location_id)?.regional?.retrieved_at ?? null;
}
function lastObservation(result: RecommendationResponse, candidate: Candidate) {
  const series = (result.forecast_series ?? []).find(row => row.location_id === candidate.location_id);
  const start = Date.parse(candidate.start_time_ist), end = Date.parse(candidate.end_time_ist);
  const times = (series?.forecasts ?? []).filter(point => {
    const value = Date.parse(point.valid_at); return value >= start && value <= end;
  }).flatMap(point => point.contributing_stations ?? []).map(row => row.observed_at).filter(Boolean);
  return times.sort((a,b)=>Date.parse(b)-Date.parse(a))[0] ?? null;
}

function MapPicker({ location, grounds, selected, pinMode, draft, onPin, onToggle }: {
  location: PlaceLocation; grounds: Ground[]; selected: string[]; pinMode: boolean; draft: {latitude:number;longitude:number}|null;
  onPin: (lat:number,lon:number)=>void; onToggle: (id:string)=>void;
}) {
  const [error,setError]=useState(false);
  const mapRef=useRef<L.Map|null>(null);
  const handlers=useRef({pinMode,onPin,onToggle});
  handlers.current={pinMode,onPin,onToggle};
  useEffect(() => {
    const element=document.getElementById('clearslot-map'); if(!element) return;
    const map=L.map(element,{scrollWheelZoom:true}).setView([location.latitude,location.longitude],14);
    L.tileLayer(TILE_URL,{maxZoom:19,attribution:TILE_ATTRIBUTION}).on('tileerror',()=>setError(true)).addTo(map);
    map.on('click',event=>{if(handlers.current.pinMode) handlers.current.onPin(event.latlng.lat,event.latlng.lng);});
    mapRef.current=map;
    const resize=new ResizeObserver(()=>map.invalidateSize()); resize.observe(element);
    return ()=>{resize.disconnect();map.remove();mapRef.current=null;};
  },[location.latitude,location.longitude]);
  useEffect(()=>{
    const map=mapRef.current; if(!map)return;
    const layers=L.layerGroup().addTo(map);
    L.circleMarker([location.latitude,location.longitude],{radius:8,color:'#28583e',fillColor:'#dcebd8',fillOpacity:1,weight:2}).bindTooltip('Search area').addTo(layers);
    grounds.forEach(ground=>{
      const active=selected.includes(ground.ground_id);
      L.circleMarker([ground.latitude,ground.longitude],{radius:active?9:7,color:active?'#28583e':'#748779',fillColor:active?'#28583e':'#fff',fillOpacity:1,weight:2})
        .bindTooltip(ground.ground_name).on('click',event=>{L.DomEvent.stopPropagation(event.originalEvent);handlers.current.onToggle(ground.ground_id);}).addTo(layers);
    });
    if(draft) L.circleMarker([draft.latitude,draft.longitude],{radius:9,color:'#bc754b',fillColor:'#f1c8a8',fillOpacity:1}).bindTooltip('New ground').addTo(layers);
    const points: L.LatLngExpression[]=[[location.latitude,location.longitude],...grounds.map(g=>[g.latitude,g.longitude] as [number,number])];
    if(grounds.length) map.fitBounds(L.latLngBounds(points).pad(.15),{maxZoom:14});
    return ()=>{layers.remove();};
  },[location.latitude,location.longitude,grounds,selected,draft]);
  return <div className="map-shell">
    <div id="clearslot-map" className="map-canvas" aria-label="Map of nearby grounds" />
    {error && <p className="map-help">Map tiles are unavailable. The ground list and manual pin option remain usable.</p>}
    <p className="map-help">{pinMode ? 'Click the map to place a new ground.' : 'Select a marker or use the ground list below.'} Map data © OpenStreetMap contributors.</p>
  </div>;
}

function Header({ page, onNavigate, area }: { page: Page; onNavigate: (page:Page)=>void; area:string }) {
  const [menu,setMenu]=useState(false);
  const items: {id:Page;label:string}[]=[{id:'home',label:'Home'},{id:'planner',label:'Plan activity'},{id:'results',label:'Recommendations'},{id:'monitoring',label:'Monitoring'},{id:'saved',label:'My grounds'},{id:'about',label:'About'}];
  return <header className="site-header">
    <button className="brand" onClick={()=>onNavigate('home')} aria-label="ClearSlot home"><span className="brand-mark"><Leaf size={20}/></span><span>Clear<b>Slot</b></span></button>
    <button className="mobile-menu" aria-label="Toggle navigation" aria-expanded={menu} onClick={()=>setMenu(v=>!v)}>{menu?<X size={20}/>:<Menu size={20}/>}</button>
    <nav className={menu?'nav nav-open':'nav'}>
      {items.map(item=><button key={item.id} className={page===item.id?'nav-link active':'nav-link'} onClick={()=>{onNavigate(item.id);setMenu(false);}}>{item.label}</button>)}
    </nav>
    <button className="location-pill" onClick={()=>onNavigate('location')} title="Change location"><MapPin size={15}/><span>{area || 'Choose location'}</span><span className="change-word">Change</span></button>
  </header>;
}

function HomePage({ area, hasGrounds, lastResultAt, onPlan, onConversation }: {
  area:string; hasGrounds:boolean; lastResultAt:string|null; onPlan:()=>void; onConversation?:()=>void;
}) {
  return <div className="home-page">
    <section className="hero">
      <div className="hero-copy">
        <span className="eyebrow">OUTDOOR ACTIVITY PLANNING</span>
        <h1>Find a better time <em>to play.</em></h1>
        <p>Choose your ground, set your availability and compare the air-quality outlook before you plan.</p>
        <div className="hero-actions"><button className="button primary" onClick={onPlan}>Plan an activity <ArrowRight size={17}/></button>
          {onConversation && <button className="button secondary" onClick={onConversation}>Plan by voice or text</button>}
        </div>
        <div className="hero-area"><MapPin size={15}/><span>{area || 'No location selected yet'}</span></div>
      </div>
      <div className="hero-visual" aria-hidden="true">
        <div className="hero-preview-card">
          <div className="hero-preview-top">
            <span className="hero-preview-eyebrow">SAMPLE COMPARISON</span>
            <span className="hero-preview-badge">Good coverage</span>
          </div>

          <div className="hero-preview-main">
            <div>
              <strong>Main Ground</strong>
              <div className="hero-preview-time">4:00 – 6:00 PM</div>
            </div>
            <div className="hero-preview-metric">
              <b>62</b>
              <span>est. µg/m³</span>
            </div>
          </div>

          <div className="hero-preview-bars">
            <span style={{ height: '78%' }} />
            <span style={{ height: '64%' }} />
            <span style={{ height: '48%' }} />
            <span style={{ height: '30%' }} className="is-best" />
            <span style={{ height: '34%' }} className="is-best" />
            <span style={{ height: '58%' }} />
          </div>

          <div className="hero-preview-axis">
            <span>1 PM</span>
            <span>2 PM</span>
            <span>3 PM</span>
            <span className="is-best-label">4 PM</span>
            <span className="is-best-label">5 PM</span>
            <span>6 PM</span>
          </div>

          <div className="hero-preview-meta">
            <span>Nearest station: 0.8 km</span>
            <span>Reported 12 min ago</span>
          </div>

          <div className="hero-preview-alt">
            <span>Practice Field</span>
            <span className="hero-preview-muted-pill">Limited evidence</span>
          </div>
        </div>
      </div>
    </section>
    <section className="quick-row">
      <button className="quick-card" onClick={onPlan}><span className="quick-icon"><Compass size={21}/></span><span><b>{hasGrounds?'Continue planning':'Choose your grounds'}</b><small>{hasGrounds?'Your selected grounds are ready':'Pick the places you want to compare'}</small></span><ArrowRight size={17}/></button>
      <div className="quick-card static-card"><span className="quick-icon"><Clock3 size={21}/></span><span><b>{lastResultAt?'Last comparison prepared':'Information is checked when you compare'}</b><small>{lastResultAt?formatDateTime(lastResultAt):'We show when the forecast and station readings were last updated'}</small></span></div>
    </section>
    <section className="how-row">
      <div><span className="step-number">01</span><div><b>Choose a ground</b><small>Use your location or search for a campus.</small></div></div>
      <div><span className="step-number">02</span><div><b>Set your time</b><small>Tell us how long you want to practise.</small></div></div>
      <div><span className="step-number">03</span><div><b>Compare options</b><small>Review the estimate and its supporting information.</small></div></div>
    </section>
    {apiMode === 'recorded' && <p className="setup-note"><Info size={15}/> Location preview is available. Connect the existing public API endpoint or run the local backend to request live comparisons.</p>}
  </div>;
}

function LocationPage({ initialLocation, initialGrounds, selectedInitial, saved, onSaveGround, onConfirm, onBack,
  initialQuery = '', requestedNames = [] }: {
  initialLocation:PlaceLocation|null; initialGrounds:Ground[]; selectedInitial:string[]; saved:SavedGround[];
  initialQuery?: string; requestedNames?: string[];
  onSaveGround:(ground:Ground,area:string)=>void; onConfirm:(location:PlaceLocation,grounds:Ground[],ids:string[],fetchedAt:string|null)=>void; onBack:()=>void;
}) {
  const [location,setLocation]=useState<PlaceLocation|null>(initialLocation);
  const [query,setQuery]=useState(initialQuery); const [searchResults,setSearchResults]=useState<PlaceLocation[]>([]);
  const [grounds,setGrounds]=useState<Ground[]>(initialGrounds); const [selected,setSelected]=useState<string[]>(selectedInitial);
  const [searching,setSearching]=useState(false); const [loading,setLoading]=useState(false); const [error,setError]=useState('');
  const [radius,setRadius]=useState(5); const [pinMode,setPinMode]=useState(false); const [draft,setDraft]=useState<{latitude:number;longitude:number}|null>(null);
  const [pinName,setPinName]=useState(''); const [fetchedAt,setFetchedAt]=useState<string|null>(null);
  const savedIds=new Set(saved.map(row=>row.ground_id));
  async function chooseLocation(next:PlaceLocation, nextRadius=radius) {
    setLocation(next);setSearchResults([]);setSelected([]);setGrounds([]);setError('');setLoading(true);setFetchedAt(null);
    try {
      const data=await nearbyGrounds(next,nextRadius);setGrounds(data.grounds);setFetchedAt(data.fetchedAt);
      if(!data.grounds.length)setError('No mapped sports grounds were found nearby. You can add your ground with a pin.');
    } catch(cause) {setError(cause instanceof Error?cause.message:'Nearby grounds could not be loaded.');}
    finally {setLoading(false);}
  }
  useEffect(()=>{
    if(initialLocation && initialGrounds.length===0) void chooseLocation(initialLocation);
    // Initial discovery is intentionally run once when reopening a previously chosen area.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  },[]);
  async function useDevice() {
    setSearching(true);setError('');
    try {const position=await getPosition();const {latitude,longitude,accuracy}=position.coords;let label=`${latitude.toFixed(4)}, ${longitude.toFixed(4)}`;
      try {label=await reversePlace(latitude,longitude);}catch{/* coordinates are enough to search */}
      await chooseLocation({latitude,longitude,label,source:'device',accuracy_m:Math.round(accuracy)});
    } catch(cause) {setError((typeof GeolocationPositionError!=='undefined' && cause instanceof GeolocationPositionError)? 'Location permission was not granted. Search for your campus instead.' : cause instanceof Error?cause.message:'Location could not be accessed.');}
    finally {setSearching(false);}
  }
  async function search(event:FormEvent) {event.preventDefault();if(query.trim().length<3)return;setSearching(true);setError('');
    try {const rows=await searchPlaces(query,location);setSearchResults(rows);if(!rows.length)setError('No matching places found. Try a campus, neighbourhood or city name.');}
    catch(cause){setError(cause instanceof Error?cause.message:'Place search failed.');}finally{setSearching(false);}}
  function toggle(id:string) {setSelected(current=>current.includes(id)?current.filter(x=>x!==id):current.length<MAX_GROUNDS?[...current,id]:current);}
  function pinGround() {
    if(!draft||pinName.trim().length<2)return;
    const existing=grounds.find(row=>haversine(row.latitude,row.longitude,draft.latitude,draft.longitude)<=0.04);
    if(existing){setSelected(current=>current.includes(existing.ground_id)?current:[...current,existing.ground_id].slice(0,MAX_GROUNDS));setDraft(null);setPinName('');setPinMode(false);return;}
    const area=location?.label??'Added by you';
    const ground:Ground={ground_id:`custom:${draft.latitude.toFixed(5)}:${draft.longitude.toFixed(5)}`,ground_name:pinName.trim(),area,
      latitude:draft.latitude,longitude:draft.longitude,distance_km:location?haversine(location.latitude,location.longitude,draft.latitude,draft.longitude):0,source:'custom_pin'};
    setGrounds(current=>[...current.filter(x=>x.ground_id!==ground.ground_id),ground].sort((a,b)=>a.distance_km-b.distance_km));setSelected(current=>current.includes(ground.ground_id)?current:[...current,ground.ground_id].slice(0,MAX_GROUNDS));
    setDraft(null);setPinName('');setPinMode(false);
  }
  return <div className="content-page">
    <button className="back-link" onClick={onBack}><ArrowLeft size={16}/> Back</button>
    <div className="page-heading"><span className="eyebrow">STEP 1 OF 2</span><h1>Choose your grounds</h1><p>Use your current location or search for the campus you want to practise at.</p></div>
    {requestedNames.length > 0 && <p className="inline-note">Confirm the matching grounds for {requestedNames.join(', ')}.</p>}
    <section className="panel location-panel">
      <button className="button primary" onClick={()=>void useDevice()} disabled={searching}><LocateFixed size={17}/>{searching?'Finding your location…':'Use my current location'}</button>
      <div className="or-line"><span>OR SEARCH MANUALLY</span></div>
      <form className="search-form" onSubmit={search}><label className="field"><span>Campus, area or city</span><input value={query} onChange={e=>setQuery(e.target.value)} placeholder="e.g. IIT (ISM), Dhanbad" minLength={3}/></label><button className="button secondary" disabled={searching||query.trim().length<3}><Search size={16}/>{searching?'Searching…':'Search'}</button></form>
      {searchResults.length>0&&<div className="search-results"><span className="field-hint">Choose the correct place</span>{searchResults.map((row,i)=><button key={`${row.latitude}-${row.longitude}-${i}`} onClick={()=>void chooseLocation(row)}><MapPin size={16}/>{row.label}<ArrowRight size={15}/></button>)}</div>}
      {error&&<p className="inline-error" role="alert">{error}</p>}
    </section>
    {location&&<>
      <div className="section-heading"><div><h2>Nearby grounds</h2><p>Near {location.label}</p></div><label className="radius-field">Search radius<select value={radius} onChange={e=>{const next=Number(e.target.value);setRadius(next);if(location)void chooseLocation(location,next);}}><option value={3}>3 km</option><option value={5}>5 km</option><option value={10}>10 km</option></select></label></div>
      <section className="panel map-panel">
        <div className="map-toolbar"><span>{loading?'Finding nearby grounds…':`${grounds.length} possible grounds found`}</span><button className={pinMode?'button secondary active':'button text-button'} onClick={()=>{setPinMode(v=>!v);setDraft(null);}}><MapPin size={15}/>{pinMode?'Cancel pin':'Add a ground by pin'}</button></div>
        <MapPicker location={location} grounds={grounds} selected={selected} pinMode={pinMode} draft={draft} onPin={(latitude,longitude)=>{setDraft({latitude,longitude});setPinName(`Ground ${grounds.length+1}`);}} onToggle={toggle}/>
        {draft&&<form className="pin-form" onSubmit={e=>{e.preventDefault();pinGround();}}><label className="field"><span>Ground name</span><input value={pinName} onChange={e=>setPinName(e.target.value)} minLength={2} maxLength={120} required/></label><button className="button primary" type="submit">Add ground</button></form>}
        <p className="fetch-line">Ground list fetched: <b>{formatDateTime(fetchedAt)}</b>{fetchedAt?' · fetched from place search':' · not fetched yet'}</p>
      </section>
      <section className="ground-list">
        <div className="section-heading"><div><h2>Select grounds to compare</h2><p>{selected.length} of {grounds.length} selected{grounds.length > MAX_GROUNDS ? ` (up to ${MAX_GROUNDS} per comparison)` : ''}</p></div></div>
        {grounds.map(ground=>{const active=selected.includes(ground.ground_id);const isSaved=savedIds.has(ground.ground_id);return <div className={active?'ground-row chosen':'ground-row'} key={ground.ground_id}>
          <button className="ground-select" onClick={()=>toggle(ground.ground_id)} aria-pressed={active}><span className={active?'check selected-check':'check'}>{active&&<Check size={14}/>}</span><span><b>{ground.ground_name}</b><small>{ground.area||'Nearby sports venue'} · {ground.distance_km.toFixed(1)} km away</small></span></button>
          <button className="save-ground" aria-label={isSaved?'Saved ground':'Save ground'} title={isSaved?'Already saved':'Save to My Grounds'} onClick={()=>onSaveGround(ground,location.label)}>{isSaved?<BookmarkCheck size={18}/>:<Bookmark size={18}/>}</button>
        </div>;})}
        {!loading&&!grounds.length&&<p className="empty-state">No grounds yet. Search another area or add a ground by placing a pin.</p>}
        <button className="button primary full-width" disabled={!selected.length||loading} onClick={()=>onConfirm(location,grounds,selected,fetchedAt)}>Continue with {selected.length} {selected.length===1?'ground':'grounds'} <ArrowRight size={17}/></button>
      </section>
    </>}
  </div>;
}

function PlannerPage({ grounds, onSubmit, onChangeGrounds, loading, initial }: {grounds:Ground[];onSubmit:(request:ActivityRequest)=>void;onChangeGrounds:()=>void;loading:boolean;initial?:ActivityRequest|null}) {
  const dates=useMemo(nextWindow,[]);const [activity,setActivity]=useState<ActivityRequest['activity_type']>(initial?.activity_type??'cricket');
  const [duration,setDuration]=useState(initial?.duration_minutes??120);const [start,setStart]=useState(initial?istInputDateTime(new Date(initial.earliest_start)):dates.start);
  const [end,setEnd]=useState(initial?istInputDateTime(new Date(initial.latest_end)):dates.end);const [error,setError]=useState('');
  function submit(event:FormEvent) {event.preventDefault();try {
    if(!grounds.length)throw new Error('Choose at least one ground.');
    const earliest=Date.parse(asIST(start)),latest=Date.parse(asIST(end));
    if(!Number.isFinite(earliest)||!Number.isFinite(latest)||earliest<=Date.now()||latest<=earliest)throw new Error('Choose a future time range.');
    if((latest-earliest)/3_600_000>11)throw new Error('Choose a shorter availability range (up to 12 hourly timestamps).');
    if(latest-earliest<duration*60_000)throw new Error('Your practice duration must fit inside your available time.');
    onSubmit({activity_type:activity,duration_minutes:duration,earliest_start:asIST(start),latest_end:asIST(end),
      locations:grounds.map(row=>({location_id:row.ground_id,location_name:row.ground_name,latitude:row.latitude,longitude:row.longitude})),
      forecast_mode:'auto',ranking_strategy:'balanced',top_k:10});
  }catch(cause){setError(cause instanceof Error?cause.message:'Please check your activity details.');}}
  return <div className="content-page">
    <button className="back-link" onClick={onChangeGrounds}><ArrowLeft size={16}/> Change grounds</button>
    <div className="page-heading"><span className="eyebrow">STEP 2 OF 2</span><h1>When would you like to play?</h1><p>Set your availability. We will compare the selected grounds across this period.</p></div>
    <form className="planner-form" onSubmit={submit}>
      <section className="panel form-panel"><div className="section-heading"><div><h2>Your activity</h2><p>What are you planning?</p></div></div>
        <div className="field-grid"><label className="field"><span>Activity</span><select value={activity} onChange={e=>setActivity(e.target.value as ActivityRequest['activity_type'])}><option value="cricket">Cricket practice</option><option value="football">Football</option><option value="running">Running</option><option value="walking">Walking</option><option value="cycling">Cycling</option><option value="outdoor_exercise">Outdoor exercise</option><option value="outdoor_event">Outdoor event</option><option value="other">Other</option></select></label>
          <label className="field"><span>Duration</span><select value={duration} onChange={e=>setDuration(Number(e.target.value))}>{[60,120,180,240,300].map(v=><option value={v} key={v}>{v/60} {v===60?'hour':'hours'}</option>)}</select></label>
        </div>
      </section>
      <section className="panel form-panel"><div className="section-heading"><div><h2>Your availability</h2><p>Times are interpreted in India Standard Time.</p></div></div>
        <div className="field-grid"><label className="field"><span>Earliest start</span><input type="datetime-local" step="3600" value={start} onChange={e=>setStart(e.target.value)} required/></label>
          <label className="field"><span>Latest finish</span><input type="datetime-local" step="3600" value={end} onChange={e=>setEnd(e.target.value)} required/></label></div>
      </section>
      <section className="panel form-panel"><div className="section-heading"><div><h2>Grounds to compare</h2><p>{grounds.length} selected</p></div><button type="button" className="button text-button" onClick={onChangeGrounds}>Edit</button></div>
        <div className="selected-ground-list">{grounds.map(row=><div key={row.ground_id}><MapPin size={16}/><span>{row.ground_name}</span></div>)}</div>
      </section>
      {error&&<p className="inline-error" role="alert">{error}</p>}
      <button className="button primary full-width compare-button" disabled={loading||!grounds.length}>{loading?'Comparing available options…':'Compare available options'} <ArrowRight size={17}/></button>
    </form>
  </div>;
}

function expandEquivalentRows(rows: Candidate[], names: Map<string, string>): Candidate[] {
  const seen = new Set<string>();
  const expanded: Candidate[] = [];
  for (const row of rows) {
    const ids = row.equivalent_location_ids?.length ? row.equivalent_location_ids : [row.location_id];
    const orderedIds = [row.location_id, ...ids.filter(id => id !== row.location_id)];
    for (const id of orderedIds) {
      const key = `${id}:${row.start_time_ist}:${row.end_time_ist}`;
      if (seen.has(key)) continue;
      seen.add(key);
      expanded.push(id === row.location_id ? row : {
        ...row,
        location_id: id,
        location_name: names.get(id) ?? id,
        candidate_id: `${row.candidate_id}::${id}`,
      });
    }
  }
  return expanded;
}

function CandidateCard({ candidate, recommended, recommendationLabel, result, names, expanded, onExpand }: {candidate:Candidate;recommended:boolean;recommendationLabel?:string;result:RecommendationResponse;names?:Map<string,string>;expanded:boolean;onExpand:()=>void}) {
  const source=sourceLabel(candidate.forecast_source);const age=compactAge(candidate.max_observation_age_hours);
  const observed=lastObservation(result,candidate);
  const range=candidate.lower_bound!=null&&candidate.upper_bound!=null;
  const status=candidate.reliability==='high'?'good':candidate.reliability==='moderate'?'moderate':'limited';
  return <article className={recommended?'candidate-card recommended-card':'candidate-card'}>
    <div className="candidate-top"><div><div className="candidate-flags">{recommended&&<span className="recommend-label">{recommendationLabel??'Best-supported option'}</span>}<span className={`evidence-label ${status}`}>{candidate.forecast_source==='regional_api_fallback'?'Regional estimate':evidenceLabel(candidate.reliability)}</span></div>
      <h3>{candidate.location_name??candidate.location_id}</h3><p>{formatClock(candidate.start_time_ist)} – {formatClock(candidate.end_time_ist)}</p></div>
      <div className="pm-value"><b>{candidate.mean_pm25.toFixed(0)}</b><span>µg/m³ avg.</span></div></div>
    <div className="candidate-metrics"><div><small>Peak estimate</small><b>{candidate.peak_pm25.toFixed(0)} µg/m³</b></div><div><small>{range?'Estimated range':'Forecast source'}</small><b>{range?`${candidate.lower_bound!.toFixed(0)}–${candidate.upper_bound!.toFixed(0)} µg/m³`:source}</b></div></div>
    <p className="candidate-reason">{candidate.explanation||'This option is shown with the available forecast and monitoring evidence.'}</p>
    <button className="details-toggle" onClick={onExpand} aria-expanded={expanded}><span>{expanded?'Hide data details':'Why this option?'} </span><ChevronDown size={16}/></button>
    {expanded&&<div className="candidate-details"><p><b>Forecast source:</b> {source}</p>
      {candidate.forecast_source==='local_ml_estimate'?<><p><b>Monitoring coverage:</b> {candidate.unique_contributing_station_count??'Not reported'} contributing stations.</p><p><b>Nearest station:</b> {candidate.nearest_station_distance_km==null?'Not reported':`${candidate.nearest_station_distance_km.toFixed(1)} km`}</p><p><b>Oldest relevant reading:</b> {age}</p>{observed&&<><p><b>Latest contributing station report:</b> {formatDateTime(observed)}</p><p className="note-small">This is the observation time reported by the station, not the time the service ingested it.</p></>}</>:<><p>This option uses a regional forecast. It does not represent a direct measurement at the ground, and local station-based uncertainty is not available for this source.</p>{sourceRetrievedAt(result,candidate)&&<p><b>Regional forecast retrieved:</b> {formatDateTime(sourceRetrievedAt(result,candidate))}</p>}</>}
      {candidate.equivalent_location_ids && candidate.equivalent_location_ids.length > 1 && <p className="note-small">Same regional grid · {candidate.equivalent_location_ids.map(id => names?.get(id) ?? id).join(', ')}</p>}
      <p><b>Forecast issued:</b> {formatDateTime(result.forecast_issue_at)}</p><p><b>Comparison prepared:</b> {formatDateTime(result.generated_at)}</p>
      {range&&<p className="note-small">The displayed range is a summary of the available hourly bounds; it is not a health-safety interval.</p>}
    </div>}
  </article>;
}

function ResultsPage({result,request,onBack,onPlan,onMonitoring}: {result:RecommendationResponse|null;request:ActivityRequest|null;onBack:()=>void;onPlan:()=>void;onMonitoring:()=>void}) {
  const [expanded,setExpanded]=useState<string|null>(null);
  const [picked,setPicked]=useState<Candidate|null>(null);
  if (!result || !request) {
    return <div className="content-page results-page">
      <div className="page-heading"><span className="eyebrow">YOUR COMPARISON</span><h1>Recommendations</h1><p>Compare air-quality windows across your selected grounds and availability.</p></div>
      <div className="empty-result"><Wind size={30}/><h2>No comparison yet</h2><p>Choose your grounds and set your activity time to view recommendations, hourly forecasts, and decision insights.</p>
        <button className="button primary" onClick={onPlan}>Plan an activity <ArrowRight size={17}/></button>
      </div>
    </div>;
  }
  const statusMessage:Record<RecommendationResponse['status'],string>={success:'Your comparison is ready.',partial_success:'Some time windows could not be compared. Review the available coverage.',no_feasible_window:'Your requested duration does not fit the available forecast window.',insufficient_forecast_data:'There is not enough forecast information to compare these options.',comparison_limited:'These options use different forecast sources and should be reviewed separately.'};
  const showWinner=Boolean(result.recommendation&&result.comparison_scope!=='separate_rankings');
  const primary=result.recommendation??null;
  const alternatives=result.alternatives??[];
  const rankings=result.rankings??[];
  const forecastSeries=result.forecast_series??[];
  const names=new Map<string,string>();
  for (const loc of request.locations) names.set(loc.location_id, loc.location_name || loc.location_id);
  for (const s of forecastSeries) if (s.location_name) names.set(s.location_id, s.location_name);
  const activeWindow=picked ?? primary;
  const expandedRankings=rankings.map(ranking => {
    const base = ranking.comparison_matrix && ranking.comparison_matrix.length > 0
      ? ranking.comparison_matrix
      : [ranking.recommendation, ...ranking.alternatives];
    return { ...ranking, comparison_matrix: expandEquivalentRows(base, names) };
  });
  const comparableBase=(result.comparison_matrix && result.comparison_matrix.length > 0)
    ? result.comparison_matrix
    : primary ? [primary, ...alternatives] : alternatives;
  const otherOptions=expandEquivalentRows(comparableBase, names)
    .filter(row => row.candidate_id !== primary?.candidate_id)
    .sort((a, b) => (a.ranking_score ?? a.mean_pm25) - (b.ranking_score ?? b.mean_pm25));
  const groupCards=(ranking:Ranking)=>expandEquivalentRows(
    ranking.comparison_matrix && ranking.comparison_matrix.length > 0
      ? ranking.comparison_matrix
      : [ranking.recommendation, ...ranking.alternatives],
    names,
  );
  return <div className="content-page results-page">
    <button className="back-link" onClick={onBack}><ArrowLeft size={16}/> Edit your plan</button>
    <div className="page-heading"><span className="eyebrow">YOUR COMPARISON</span><h1>Available options</h1><p>{request.activity_type.replace(/_/g,' ')} · {request.duration_minutes/60} hour{request.duration_minutes===60?'':'s'}</p></div>
    <div className="result-status"><Info size={17}/><span>{statusMessage[result.status]}</span></div>
    {showWinner&&primary&&<><CandidateCard candidate={primary} recommended result={result} names={names} expanded={expanded===primary.candidate_id} onExpand={()=>setExpanded(expanded===primary.candidate_id?null:primary.candidate_id)}/>
      {(otherOptions.length>0)&&<section className="other-options"><div className="section-heading"><div><h2>Other available options</h2><p>Compare alternatives within the same forecast source.</p></div></div>{otherOptions.map(row=><CandidateCard key={row.candidate_id} candidate={row} recommended={false} result={result} names={names} expanded={expanded===row.candidate_id} onExpand={()=>setExpanded(expanded===row.candidate_id?null:row.candidate_id)}/>)}</section>}
    </>}
    {!showWinner&&expandedRankings.length>0&&<section className="other-options"><div className="section-heading"><div><h2>Separate comparisons</h2><p>There is no single overall winner because these groups are not directly comparable.</p></div></div>{expandedRankings.map((ranking,index)=><div className="ranking-group" key={`${ranking.forecast_source}-${index}`}><div className="ranking-title"><b>{sourceLabel(ranking.forecast_source)}</b></div>{groupCards(ranking).map((row,i)=><CandidateCard key={row.candidate_id} candidate={row} recommended={i===0} recommendationLabel="Top option in this group" result={result} names={names} expanded={expanded===row.candidate_id} onExpand={()=>setExpanded(expanded===row.candidate_id?null:row.candidate_id)}/>)}</div>)}</section>}
    {!primary&&rankings.length===0&&<div className="empty-result"><Wind size={30}/><h2>No recommendation available</h2><p>{result.explanation||statusMessage[result.status]}</p><p>Check the selected date, try a different time range, or review the latest official air-quality advisory before arranging strenuous outdoor activity.</p></div>}
    {expandedRankings.length>0&&<section className="dashboard-section">
      <h2>Compare alternatives</h2>
      <p className="muted">Select an eligible window to inspect its forecast and score.</p>
      <Suspense fallback={<p className="data-empty" role="status">Loading comparison table…</p>}>
        {expandedRankings.map((ranking,index)=><GroupTable ranking={ranking}
          active={showWinner ? (activeWindow ?? undefined) : (picked ?? ranking.recommendation)}
          choose={setPicked} key={`${ranking.forecast_source}-${index}`}/>)}
      </Suspense>
    </section>}
    <section className="dashboard-section">
      <div className="section-heading"><div><h2>Hourly forecast</h2><p>Compare the returned series on the same time axis.</p></div>
        <button type="button" className="text-link" onClick={onMonitoring}>Monitoring evidence <ArrowUpRight size={14}/></button>
      </div>
      <Suspense fallback={<p className="data-empty" role="status">Loading hourly forecast…</p>}>
        <ForecastChart series={forecastSeries} active={activeWindow} request={request}/>
      </Suspense>
    </section>
    <DecisionExplanation key={result.recommendation_id ?? result.generated_at} result={result}/>
    <div className="result-footnote"><ShieldCheck size={17}/><p>These are estimates for comparing available options, not a declaration that any ground is medically safe. Follow current official health and air-quality advisories.</p></div>
    <button className="button secondary full-width" onClick={onBack}>Change date, time or grounds</button>
  </div>;
}

function SavedPage({saved,onRemove,onUse}: {saved:SavedGround[];onRemove:(id:string)=>void;onUse:(row:SavedGround)=>void}) {
  return <div className="content-page"><div className="page-heading"><span className="eyebrow">YOUR PLACES</span><h1>My grounds</h1><p>Keep the grounds you use often, ready for your next plan.</p></div>
    {saved.length?<><div className="saved-list">{saved.map(row=><article className="saved-row" key={row.ground_id}><div className="saved-icon"><MapPin size={18}/></div><div className="saved-copy"><b>{row.ground_name}</b><small>{row.area_label} · {row.distance_km.toFixed(1)} km from saved area</small></div><button className="button secondary small" onClick={()=>onUse(row)}>Use</button><button className="icon-button" aria-label={`Remove ${row.ground_name}`} onClick={()=>onRemove(row.ground_id)}><X size={17}/></button></article>)}</div><p className="local-save-note">Saved on this browser. Sign-in and cross-device saving are not connected yet.</p></>:<div className="empty-result"><Bookmark size={28}/><h2>No saved grounds yet</h2><p>When choosing a location, use the bookmark icon beside a ground to save it here.</p></div>}
  </div>;
}

const awsServices = [
  ['AWS Amplify Hosting', 'Builds and hosts the web app from GitHub.'],
  ['Amazon API Gateway', 'Receives requests from the web app and routes them to the API.'],
  ['AWS Lambda', 'Runs the API, collects monitoring data, and generates forecasts.'],
  ['Amazon EventBridge Scheduler', 'Triggers scheduled monitoring data collection and forecast runs.'],
  ['Amazon DynamoDB', 'Stores station records, observations, forecasts, and recommendation snapshots.'],
  ['Amazon Bedrock', `Runs Amazon Nova Lite for conversational planning and ${planningAssistantName}.`],
  ['Amazon Location Service', 'Finds nearby grounds and resolves place names.'],
  ['Amazon Elastic Container Registry (ECR)', 'Stores the container images used by the Lambda functions.'],
  ['Amazon CloudWatch', 'Tracks logs and alarms for the API and scheduled workers.'],
  ['AWS Secrets Manager', 'Stores the OpenAQ credential used to collect monitoring data.'],
  ['AWS Identity and Access Management (IAM)', 'Grants each AWS service the permissions it needs.'],
  ['AWS CloudFormation', 'Manages the deployed backend infrastructure.'],
];

function AboutPage() {
  return <div className="content-page about-page">
    <div className="about-intro">
      <div className="page-heading"><span className="eyebrow">ABOUT</span><h1>Plan with a clearer picture.</h1><p>ClearSlot helps people compare outdoor activity locations and time windows using available air-quality information.</p></div>
      <section className="about-block"><h2>Why it exists</h2><p>Air pollution can change throughout the day and vary across an area. Choosing when and where to practise should take those differences into account.</p></section>
      <section className="about-block"><h2>Where information comes from</h2><p>Comparisons use environmental monitoring observations, forecast information and geographic context from external data providers. We show when the forecast was issued and, where available, when contributing stations last reported.</p></section>
      <section className="about-block"><h2>How comparisons work</h2><p>We estimate future PM2.5 for selected locations, consider the relevance and age of nearby monitoring data, and compare windows that fit your schedule. Local and regional forecasts are ranked separately. Hourly uncertainty ranges are available with local model forecasts.</p></section>
      <section className="about-block"><h2>Our commitment</h2><p>We show the available evidence and its limitations. When information is too limited, we do not present an unsupported winner.</p></section>
      <AwsArchitecture/>
      <section className="about-block" aria-labelledby="aws-services-heading">
        <h2 id="aws-services-heading">AWS services</h2>
        <dl className="about-services">
          {awsServices.map(([name, purpose]) => <div key={name}>
            <dt>{name}</dt>
            <dd>{purpose}</dd>
          </div>)}
        </dl>
      </section>
    </div>
    <Suspense fallback={<p className="data-empty" role="status">Loading model insights…</p>}>
      <InsightsPage/>
    </Suspense>
  </div>;
}

export default function App() {
  const [page,setPage]=useState<Page>('home');
  const [location,setLocation]=useState<PlaceLocation|null>(()=>safeRead<PlaceLocation|null>(SELECTED_KEY,null));
  const [grounds,setGrounds]=useState<Ground[]>([]);const [selectedIds,setSelectedIds]=useState<string[]>([]);
  const [fetchedAt,setFetchedAt]=useState<string|null>(null);
  const [saved,setSaved]=useState<SavedGround[]>(()=>safeRead<SavedGround[]>(SAVED_KEY,[]));
  const [result,setResult]=useState<RecommendationResponse|null>(null);const [request,setRequest]=useState<ActivityRequest|null>(null);
  const [loading,setLoading]=useState(false);const [error,setError]=useState('');
  const [conversationStarted,setConversationStarted]=useState(false);
  const [conversationGrounds,setConversationGrounds]=useState<ActivityRequest['locations']>([]);
  const [groundSearch,setGroundSearch]=useState<{ city: string; names: string[] }>();
  const [resultFromConversation,setResultFromConversation]=useState(false);
  useEffect(()=>{try{localStorage.setItem(SAVED_KEY,JSON.stringify(saved));}catch{/* local persistence is optional */}},[saved]);
  const selectedGrounds=useMemo(()=>grounds.filter(row=>selectedIds.includes(row.ground_id)),[grounds,selectedIds]);
  const directory=useMemo<GroundDirectoryResponse|null>(()=>location?{
    campus_name:location.label,
    places_fetched_at:fetchedAt,
    search_origin:location,
    grounds:grounds.map(row=>({
      ground_id:row.ground_id,
      ground_name:row.ground_name,
      area:row.area,
      latitude:row.latitude,
      longitude:row.longitude,
      location_source:row.source,
    })),
  }:null,[location,grounds,fetchedAt]);
  const savedArea=location?.label??'';
  function navigate(next:Page){setError('');setPage(next);window.scrollTo({top:0,behavior:'smooth'});}
  function startConversation(){
    setConversationStarted(true);navigate('conversation');
  }
  function manual(){setGroundSearch(undefined);navigate(location&&selectedGrounds.length?'planner':'location');}
  function saveGround(ground:Ground,area:string){setSaved(current=>current.some(row=>row.ground_id===ground.ground_id)?current:[...current,{...ground,saved_at:new Date().toISOString(),area_label:area}]);}
  function useSaved(row:SavedGround){const loc:PlaceLocation={latitude:row.latitude,longitude:row.longitude,label:row.area_label,source:'search'};setLocation(loc);setGrounds([row]);setSelectedIds([row.ground_id]);setPage('planner');}
  async function submitActivity(payload:ActivityRequest){setResultFromConversation(page==='conversation');setLoading(true);setError('');setRequest(payload);setResult(null);
    try{const data=await getRecommendations(payload);setResult(data);setPage('results');}
    catch(cause){setError(cause instanceof Error?cause.message:'Could not compare the available options.');}
    finally{setLoading(false);}}
  return <div className="app-shell">
    <Header page={page} onNavigate={(next)=>{if(next==='planner'&&(!location||selectedGrounds.length===0))navigate('location');else navigate(next);}} area={location?.label??''}/>
    <main className="main-content">
      {error&&<div className="global-error" role="alert"><Info size={16}/><span>{error}</span><button onClick={()=>setError('')} aria-label="Dismiss"><X size={16}/></button></div>}
      {page==='home'&&<HomePage area={savedArea} hasGrounds={grounds.length>0&&selectedIds.length>0} lastResultAt={result?.generated_at??null}
        onPlan={manual} onConversation={conversationAvailable?startConversation:undefined}/>}
      {conversationAvailable&&page==='planner'&&<button type="button" className="button secondary" onClick={startConversation}>Plan by voice or text</button>}
      {conversationStarted&&<div hidden={page!=='conversation'}>
        <ConversationPlanner venues={conversationGrounds} onManual={manual} loading={loading}
          onCityChanged={()=>setConversationGrounds([])} onConfirm={submitActivity}
          onChooseGrounds={(city,names)=>{setGroundSearch({city,names});navigate('location');}}/>
      </div>}
      {page==='location'&&<LocationPage initialLocation={groundSearch?null:location} initialGrounds={groundSearch?[]:grounds}
        selectedInitial={groundSearch?[]:selectedIds} saved={saved}
        initialQuery={groundSearch ? [groundSearch.names[0], groundSearch.city].filter(Boolean).join(' ') : undefined}
        requestedNames={groundSearch?.names}
        onSaveGround={saveGround} onBack={()=>{navigate(groundSearch?'conversation':'home');setGroundSearch(undefined);}}
        onConfirm={(next,all,ids,fetched)=>{
          if(groundSearch){
            setConversationGrounds(all.filter(row=>ids.includes(row.ground_id)).map(row=>({
              location_id:row.ground_id,location_name:row.ground_name,latitude:row.latitude,longitude:row.longitude,
            })));
            setGroundSearch(undefined);navigate('conversation');return;
          }
          setLocation(next);setGrounds(all);setSelectedIds(ids);setFetchedAt(fetched);
          try{localStorage.setItem(SELECTED_KEY,JSON.stringify(next));}catch{/* local persistence is optional */}
          navigate('planner');
        }}/>}
      {page==='planner'&&<PlannerPage grounds={selectedGrounds} loading={loading} onChangeGrounds={()=>navigate('location')} onSubmit={submitActivity} initial={request}/>}
      {page==='results'&&<ResultsPage key={result?.recommendation_id ?? result?.generated_at ?? 'empty'} result={result} request={request}
        onBack={()=>navigate(resultFromConversation?'conversation':'planner')} onPlan={manual} onMonitoring={()=>navigate('monitoring')}/>}
      {page==='monitoring'&&<Suspense fallback={<p className="data-empty" role="status">Loading monitoring evidence…</p>}>
        <PlacesPage key={result?.recommendation_id ?? result?.generated_at ?? 'empty'} mode={apiMode} directory={directory}
          selectedIds={selectedIds} result={result} onPlan={()=>navigate(location&&selectedGrounds.length?'planner':'location')}
          onBackToResults={result?()=>navigate('results'):undefined}/>
      </Suspense>}
      {page==='saved'&&<SavedPage saved={saved} onRemove={id=>setSaved(current=>current.filter(row=>row.ground_id!==id))} onUse={useSaved}/>}
      {page==='about'&&<AboutPage/>}
      {loading&&<div className="loading-overlay" role="status"><div className="spinner"/><b>Comparing available time windows…</b><small>This may take a few moments.</small></div>}
    </main>
    <footer className="site-footer"><span className="footer-brand"><Leaf size={15}/> ClearSlot</span><span>Outdoor activity planning</span><span>Information is indicative, not medical advice.</span></footer>
  </div>;
}
