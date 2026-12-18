import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { AlertCircle, Leaf, MapPin, Menu, X } from 'lucide-react';
import { HomePage } from './pages/HomePage';
import { PlannerPage } from './pages/PlannerPage';
import { apiMode, getRecommendations } from './services/api';
import { createGroundDirectory, distanceBetweenKm } from './services/osm';
import { MAX_VENUES, presetPlan, type Preset } from './services/planning';
import { getRecording } from './services/replay';
import type { ActivityRequest, GroundDirectoryResponse, RecommendationResponse, RecordedExplanation, UserLocation } from './types/api';

const ResultsPage = lazy(() => import('./pages/ResultsPage').then(module => ({ default: module.ResultsPage })));
const PlacesPage = lazy(() => import('./pages/PlacesPage').then(module => ({ default: module.PlacesPage })));
const InsightsPage = lazy(() => import('./pages/InsightsPage').then(module => ({ default: module.InsightsPage })));
const LocationPage = lazy(() => import('./pages/LocationPage').then(module => ({ default: module.LocationPage })));
type Page = 'home' | 'location' | 'planner' | 'results' | 'places' | 'insights';
type Run = { request: ActivityRequest; result: RecommendationResponse; generation: number; capturedAt?: string; explanation?: RecordedExplanation };
interface Saved { location: UserLocation; directory: GroundDirectoryResponse; ids: string[] }
const STORE = 'caw-venues-v3';
const recorded = apiMode === 'recorded';
const PAGES: { id: Page; label: string }[] = [
  { id: 'home', label: 'Home' }, { id: 'planner', label: 'Plan activity' }, { id: 'results', label: 'Recommendations' },
  { id: 'places', label: 'Monitoring' }, { id: 'insights', label: 'Model insights' },
];
function savedPlaces(): Saved | null {
  try {
    const found = JSON.parse(sessionStorage.getItem(STORE) ?? 'null') as Saved | null;
    return found?.location && Array.isArray(found.directory?.grounds) && Array.isArray(found.ids) ? found : null;
  } catch { return null; }
}

export default function App() {
  const [page, setPage] = useState<Page>('home');
  const [selection, setSelection] = useState<Saved | null>(savedPlaces);
  const [run, setRun] = useState<Run | null>(null);
  const [lastRequest, setLastRequest] = useState<ActivityRequest | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [mobile, setMobile] = useState(false);
  const sequence = useRef(0);
  const current = useRef<AbortController | null>(null);
  useEffect(() => () => current.current?.abort(), []);

  function cancel(clear = true) {
    sequence.current++;
    current.current?.abort();
    current.current = null;
    setPending(false);
    if (clear) setRun(null);
  }
  function navigate(next: Page) {
    if (current.current) cancel(false);
    setPage(next); setMobile(false); setError('');
    window.scrollTo({ top: 0 });
  }
  function apply(location: UserLocation, directory: GroundDirectoryResponse, ids: string[]) {
    const value = { location, directory, ids: ids.slice(0, MAX_VENUES) };
    setSelection(value); setLastRequest(null); cancel();
    try {
      if (apiMode === 'aws') sessionStorage.removeItem(STORE);
      else sessionStorage.setItem(STORE, JSON.stringify(value));
    } catch { /* Optional storage. */ }
    navigate('planner');
  }
  async function submit(request: ActivityRequest, preset?: Preset) {
    if (current.current) return;
    const generation = ++sequence.current;
    const controller = new AbortController();
    current.current = controller;
    setPending(true); setError(''); setRun(null); setLastRequest(request);
    if (preset) {
      const first = request.locations[0];
      const origin = { label: first.location_name || first.location_id, latitude: first.latitude, longitude: first.longitude, source: 'map_pin' as const };
      setSelection({ location: origin, ids: request.locations.map(item => item.location_id),
        directory: createGroundDirectory(origin, request.locations.map(venue => ({
          ground_id: venue.location_id, ground_name: venue.location_name || venue.location_id,
          area: 'Demo venue', latitude: venue.latitude, longitude: venue.longitude, source: 'campus_directory',
          distance_km: distanceBetweenKm(origin.latitude,origin.longitude,venue.latitude,venue.longitude),
        })), null) });
    }
    try {
      const snapshot: Run = recorded && preset ? { ...await getRecording(preset), generation }
        : { request, result: await getRecommendations(request, controller.signal), generation };
      if (sequence.current !== generation) return;
      setRun(snapshot); setPage('results'); window.scrollTo({ top: 0 });
    } catch (cause) {
      if (sequence.current === generation) setError(cause instanceof Error ? cause.message : 'The activity could not be evaluated.');
    } finally {
      if (sequence.current === generation) { setPending(false); current.current = null; }
    }
  }

  return <div className="app-shell">
    <header className="site-header phase6-header">
      <button className="brand" onClick={() => navigate('home')} aria-label="ClearSlot home">
        <span className="brand-icon"><Leaf size={19}/></span><span>Clear<b>Slot</b></span>
      </button>
      <button className="mobile-menu-button" onClick={() => setMobile(!mobile)} aria-expanded={mobile}
        aria-label={mobile ? 'Close navigation' : 'Open navigation'}>{mobile ? <X size={20}/> : <Menu size={20}/>}</button>
      <nav className={`main-navigation ${mobile ? 'navigation-open' : ''}`} aria-label="Main navigation">
        {PAGES.filter(item => !recorded || item.id !== 'planner').map(item => <button key={item.id} aria-current={page === item.id ? 'page' : undefined}
          className={`nav-item ${page === item.id ? 'nav-item-active' : ''}`} onClick={() => navigate(item.id)}>{item.label}</button>)}
      </nav>
      {!recorded && <div className="header-actions">
        <button className="header-location-button" onClick={() => navigate('location')}>
          <MapPin size={15}/><span>{selection?.directory.campus_name || 'Set location'}</span></button>
      </div>}
    </header>
    <main className="main-content">
      {error && <div className="global-error" role="alert"><AlertCircle size={18}/><span>{error}</span>
        <button onClick={() => setError('')} aria-label="Dismiss error"><X size={16}/></button></div>}
      <Suspense fallback={<p role="status" className="loading-card">Loading dashboard…</p>}>
        {page === 'home' &&
          <HomePage directory={selection?.directory ?? null} loading={pending} recorded={recorded}
            onNavigate={navigate} onPreset={key => void submit(presetPlan(key), key)}/>}
        {page === 'location' && <LocationPage initialLocation={selection?.location ?? null}
          initialDirectory={selection?.directory ?? null} initialSelectedGroundIds={selection?.ids ?? []} onApply={apply} onBack={() => navigate('home')}/>}
        {page === 'planner' && <PlannerPage directory={selection?.directory ?? null}
          initialGroundIds={lastRequest?.locations.map(venue => venue.location_id) ?? selection?.ids ?? []} initialRequest={lastRequest}
          loading={pending} onChangeLocation={() => navigate('location')} onEdit={() => cancel()} onSubmit={request => void submit(request)}/>}
        {page === 'results' && <ResultsPage key={run?.generation ?? 'empty'} result={run?.result ?? null}
          request={run?.request} capturedAt={run?.capturedAt} recording={run?.explanation} recorded={recorded}
          onBack={() => navigate(recorded ? 'home' : 'planner')} onMonitoring={() => navigate('places')}/>}
        {page === 'places' && <PlacesPage key={run?.generation ?? 'empty'} mode={apiMode} directory={selection?.directory ?? null}
          selectedIds={selection?.ids ?? []} result={run?.result ?? null} recordedAt={run?.capturedAt}
          onPlan={() => navigate(recorded ? 'home' : 'planner')}/>}
        {page === 'insights' && <InsightsPage mode={apiMode}/>}
      </Suspense>
    </main>
    <footer className="site-footer"><div className="footer-brand"><span className="footer-brand-icon"><Leaf size={15}/></span><b>ClearSlot</b></div>
      <span>PM2.5 activity planning</span><span className="footer-disclaimer">Official advisory unavailable</span></footer>
  </div>;
}
