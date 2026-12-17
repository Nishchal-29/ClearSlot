import { useCallback, useEffect, useState } from 'react';
import { AlertCircle, Leaf, MapPin, Menu, RefreshCw, X } from 'lucide-react';
import { HomePage } from './pages/HomePage';
import { PlannerPage } from './pages/PlannerPage';
import { PlacesPage } from './pages/PlacesPage';
import { ResultsPage } from './pages/ResultsPage';
import { LocationPage } from './pages/LocationPage';
import { getGrounds, getRecommendations } from './services/api';
import { discoverNearbyGrounds, distanceBetweenKm } from './services/osm';
import type { ActivityRequest, GroundDirectoryResponse, NearbyGround, RecommendationResponse, UserLocation } from './types/api';
import { formatDateTime } from './components/Status';


export type Page = 'home' | 'location' | 'planner' | 'results' | 'places';
const LOCATION_SESSION_KEY = 'caw-selected-location-v1';

function readSavedLocation(): UserLocation | null {
  try {
    const value = sessionStorage.getItem(LOCATION_SESSION_KEY);
    return value ? JSON.parse(value) as UserLocation : null;
  } catch { return null; }
}

export default function App() {
  const [page, setPage] = useState<Page>('home');
  const [location, setLocation] = useState<UserLocation | null>(readSavedLocation);
  const [directory, setDirectory] = useState<GroundDirectoryResponse | null>(null);
  const [directoryLoading, setDirectoryLoading] = useState(false);
  const [initialLoadAttempted, setInitialLoadAttempted] = useState(false);
  const [selectedGroundIds, setSelectedGroundIds] = useState<string[]>([]);
  const [result, setResult] = useState<RecommendationResponse | null>(null);
  const [lastRequest, setLastRequest] = useState<ActivityRequest | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const refreshGrounds = useCallback(async (origin: UserLocation) => {
    setDirectoryLoading(true);
    setError('');
    try {
      const radius = directory?.search_radius_km ?? 5;
      const discovery = await discoverNearbyGrounds(origin, radius);
      const customPlaces: NearbyGround[] = (directory?.grounds ?? []).flatMap((ground) => ground.location_source === 'custom_pin' && ground.latitude !== null && ground.longitude !== null ? [{
        ground_id: ground.ground_id, ground_name: ground.ground_name, area: ground.area, latitude: ground.latitude, longitude: ground.longitude, distance_km: distanceBetweenKm(origin.latitude, origin.longitude, ground.latitude, ground.longitude), source: 'custom_pin',
      }] : []);
      const mergedPlaces = [...discovery.grounds, ...customPlaces.filter((custom) => !discovery.grounds.some((place) => place.ground_id === custom.ground_id))];
      const response = await getGrounds(origin, mergedPlaces, discovery.fetched_at, radius, discovery.cache_hit, discovery.cache_stale ?? false, discovery.source);
      setDirectory(response);
      setSelectedGroundIds((current) => {
        const valid = current.filter((id) => response.grounds.some((ground) => ground.ground_id === id));
        return valid;
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Nearby ground information could not be loaded.');
    } finally { setDirectoryLoading(false); }
  }, [directory]);

  useEffect(() => {
    if (location && !directory && !initialLoadAttempted) {
      setInitialLoadAttempted(true);
      void refreshGrounds(location);
    }
  }, [location, directory, initialLoadAttempted, refreshGrounds]);

  function navigate(next: Page, locationJustSelected = false) {
    if ((next === 'planner' || next === 'places') && !location && !locationJustSelected) next = 'location';
    setPage(next); setMobileMenuOpen(false); setError('');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function handleLocationApply(nextLocation: UserLocation, nextDirectory: GroundDirectoryResponse, ids: string[]) {
    setLocation(nextLocation);
    try { sessionStorage.setItem(LOCATION_SESSION_KEY, JSON.stringify(nextLocation)); } catch { /* Session storage is optional. */ }
    setDirectoryLoading(true);
    setError('');
    const selectedPlaces: NearbyGround[] = nextDirectory.grounds.flatMap((ground) => ground.latitude === null || ground.longitude === null ? [] : [{
      ground_id: ground.ground_id, ground_name: ground.ground_name, area: ground.area, latitude: ground.latitude, longitude: ground.longitude, distance_km: distanceBetweenKm(nextLocation.latitude, nextLocation.longitude, ground.latitude, ground.longitude), source: ground.location_source ?? 'campus_directory',
    }]);
    try {
      const enriched = await getGrounds(nextLocation, selectedPlaces, nextDirectory.places_fetched_at, nextDirectory.search_radius_km ?? 5, nextDirectory.places_cache_hit ?? false, nextDirectory.places_cache_stale ?? false, nextDirectory.places_fetch_source ?? 'openstreetmap');
      const enrichedGrounds = enriched.grounds.length ? enriched.grounds : nextDirectory.grounds;
      setDirectory({ ...enriched, grounds: enrichedGrounds });
    } catch {
      setDirectory(nextDirectory);
      setError('Your ground selections were kept, but live station information could not be refreshed. No environmental recommendation will be made without sufficient data.');
    }
    finally { setDirectoryLoading(false); }
    setSelectedGroundIds(ids);
    setResult(null);
    navigate('planner', true);
  }

  async function handlePlan(request: ActivityRequest) {
    setLastRequest(request); setSelectedGroundIds(request.ground_ids); setSubmitting(true); setError('');
    try {
      const response = await getRecommendations(request);
      setResult(response); navigate('results');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'We could not compare the selected grounds. Please try again.');
    } finally { setSubmitting(false); }
  }

  const navItems: { id: Page; label: string }[] = [
    { id: 'home', label: 'Home' },
    { id: 'planner', label: 'Plan practice' },
    { id: 'places', label: 'Grounds' },
  ];

  return (
    <div className="app-shell">
      <header className="site-header">
        <button className="brand" onClick={() => navigate('home')} aria-label="Clear Air Window home"><span className="brand-icon"><Leaf size={19} /></span><span>Clear Air <b>Window</b></span></button>
        <button className="mobile-menu-button" onClick={() => setMobileMenuOpen((value) => !value)} aria-label={mobileMenuOpen ? 'Close navigation' : 'Open navigation'}>{mobileMenuOpen ? <X size={20} /> : <Menu size={20} />}</button>
        <nav className={`main-navigation ${mobileMenuOpen ? 'navigation-open' : ''}`} aria-label="Main navigation">
          {navItems.map((item) => <button key={item.id} className={page === item.id || (item.id === 'planner' && page === 'results') ? 'nav-item nav-item-active' : 'nav-item'} onClick={() => navigate(item.id)}>{item.label}</button>)}
        </nav>
        <div className="header-actions">
          {location && directory?.places_fetched_at && <div className="header-fetch-time"><span><RefreshCw size={12}/> Ground list {directory.places_cache_hit ? 'cached from' : 'updated'} {formatDateTime(directory.places_fetched_at)}</span></div>}
          <button className="header-location-button" onClick={() => navigate('location')}><MapPin size={15}/><span>{location ? location.label.split(',').slice(0, 2).join(',') : 'Set location'}</span><b>{location ? 'Change' : 'Choose'}</b></button>
        </div>
      </header>

      <main className="main-content">
        {error && <div className="global-error" role="alert"><AlertCircle size={18}/><span>{error}</span><button onClick={() => setError('')} aria-label="Dismiss error"><X size={16}/></button></div>}
        {page === 'home' && <HomePage directory={directory} location={location} onNavigate={navigate} onRefresh={() => location && void refreshGrounds(location)} />}
        {page === 'location' && <LocationPage initialLocation={location} initialDirectory={directory} initialSelectedGroundIds={selectedGroundIds} onApply={handleLocationApply} onBack={() => navigate('home')} />}
        {page === 'planner' && <PlannerPage directory={directory} directoryLoading={directoryLoading} onSubmit={handlePlan} loading={submitting} onBack={() => navigate('home')} initialRequest={lastRequest} location={location} initialGroundIds={selectedGroundIds} onChangeLocation={() => navigate('location')} />}
        {page === 'results' && <ResultsPage result={result} onBack={() => navigate('planner')} onPlanAgain={() => navigate('planner')} onRefresh={() => lastRequest && void handlePlan(lastRequest)} />}
        {page === 'places' && <PlacesPage directory={directory} loading={directoryLoading} onRefresh={() => location && void refreshGrounds(location)} onChangeLocation={() => navigate('location')} />}
      </main>

      <footer className="site-footer"><div className="footer-brand"><span className="footer-brand-icon"><Leaf size={15}/></span><b>Clear Air Window</b></div><span>Outdoor plans, backed by clearer information.</span><span className="footer-disclaimer">Not a health clearance. Check official advisories.</span></footer>
    </div>
  );
}
