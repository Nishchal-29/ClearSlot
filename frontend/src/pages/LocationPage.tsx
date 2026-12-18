import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import { ArrowLeft, Check, Crosshair, LocateFixed, MapPin, Plus, Search, ShieldCheck, X } from 'lucide-react';
import { LocationMap } from '../components/LocationMap';
import { createGroundDirectory, discoverNearbyGrounds, distanceBetweenKm, getCurrentPosition, locationFromCoordinates, reverseGeocode, searchLocations } from '../services/osm';
import type { GroundDirectoryResponse, NearbyGround, UserLocation } from '../types/api';

interface Props {
  initialLocation: UserLocation | null;
  initialDirectory: GroundDirectoryResponse | null;
  initialSelectedGroundIds: string[];
  onApply: (location: UserLocation, directory: GroundDirectoryResponse, selectedIds: string[]) => void | Promise<void>;
  onBack: () => void;
}

export function LocationPage({ initialLocation, initialDirectory, initialSelectedGroundIds, onApply, onBack }: Props) {
  const [location, setLocation] = useState<UserLocation | null>(initialLocation);
  const [query, setQuery] = useState('');
  const [searchResults, setSearchResults] = useState<UserLocation[]>([]);
  const [grounds, setGrounds] = useState<NearbyGround[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>(initialSelectedGroundIds);
  const [radius, setRadius] = useState(String(initialDirectory?.search_radius_km ?? 5));
  const [loading, setLoading] = useState(false);
  const [placesFetchedAt, setPlacesFetchedAt] = useState<string | null>(initialDirectory?.places_fetched_at ?? null);
  const [placesCacheHit, setPlacesCacheHit] = useState(initialDirectory?.places_cache_hit ?? false);
  const [placesCacheStale, setPlacesCacheStale] = useState(initialDirectory?.places_cache_stale ?? false);
  const [placesSource, setPlacesSource] = useState<'backend' | 'openstreetmap'>(initialDirectory?.places_fetch_source ?? 'openstreetmap');
  const [searching, setSearching] = useState(false);
  const [pinMode, setPinMode] = useState(false);
  const [pinDraft, setPinDraft] = useState<{ latitude: number; longitude: number } | null>(null);
  const [pinName, setPinName] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadGrounds = useCallback(async (nextLocation: UserLocation, nextRadius = Number(radius)) => {
    setLoading(true);
    setError('');
    setNotice('');
    try {
      const discovery = await discoverNearbyGrounds(nextLocation, nextRadius);
      const knownPins = new Map<string, NearbyGround>();
      (initialDirectory?.grounds ?? []).forEach((ground) => {
        if (ground.location_source === 'custom_pin' && ground.latitude !== null && ground.longitude !== null) {
          knownPins.set(ground.ground_id, { ground_id: ground.ground_id, ground_name: ground.ground_name, area: ground.area, latitude: ground.latitude, longitude: ground.longitude, distance_km: 0, source: 'custom_pin' });
        }
      });
      grounds.filter((ground) => ground.source === 'custom_pin').forEach((ground) => knownPins.set(ground.ground_id, ground));
      const customPins: NearbyGround[] = Array.from(knownPins.values()).flatMap((ground) => {
        const distance = distanceBetweenKm(nextLocation.latitude, nextLocation.longitude, ground.latitude, ground.longitude);
        if (distance > nextRadius) return [];
        return [{ ...ground, distance_km: distance }];
      });
      const found = [...discovery.grounds, ...customPins.filter((pin) => !discovery.grounds.some((item) => item.ground_id === pin.ground_id))].sort((a, b) => a.distance_km - b.distance_km);
      setPlacesFetchedAt(discovery.fetched_at);
      setPlacesCacheHit(discovery.cache_hit);
      setPlacesCacheStale(discovery.cache_stale ?? false);
      setPlacesSource(discovery.source);
      setGrounds(found);
      setSelectedIds((current) => {
        const stillAvailable = current.filter((id) => found.some((item) => item.ground_id === id));
        return stillAvailable;
      });
      if (!found.length) setNotice('No mapped sports grounds were found in this area. You can add a campus ground by placing a pin on the map.');
    } catch (cause) {
      setGrounds([]);
      setSelectedIds([]);
      setNotice('Nearby place search is temporarily unavailable. You can still add a ground manually by placing a pin on the map.');
      setError(cause instanceof Error ? cause.message : 'Nearby grounds could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [radius, initialDirectory, grounds]);

  useEffect(() => {
    if (!initialLocation || location) return;
    setLocation(initialLocation);
  }, [initialLocation, location]);

  useEffect(() => {
    if (location && grounds.length === 0 && !loading && !notice) void loadGrounds(location);
  }, [location, grounds.length, loading, notice, loadGrounds]);

  const selectedCount = selectedIds.length;
  const sortedGrounds = useMemo(() => [...grounds].sort((a, b) => a.distance_km - b.distance_km), [grounds]);

  async function useDeviceLocation() {
    setError(''); setNotice(''); setSearching(true);
    try {
      const position = await getCurrentPosition();
      const { latitude, longitude, accuracy } = position.coords;
      let label = `${latitude.toFixed(5)}, ${longitude.toFixed(5)}`;
      try { label = await reverseGeocode(latitude, longitude); } catch { /* Coordinates remain usable if reverse geocoding fails. */ }
      const next = { ...locationFromCoordinates(latitude, longitude, label, 'device'), accuracy_m: Math.round(accuracy) };
      setLocation(next); setSearchResults([]); setGrounds([]); setNotice('');
      await loadGrounds(next);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not access your location.');
    } finally { setSearching(false); }
  }

  async function handleSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(''); setSearching(true); setSearchResults([]);
    try {
      const results = await searchLocations(query);
      setSearchResults(results.map((item) => ({ ...item, source: 'search' as const })));
      if (!results.length) setNotice('No matching places found. Try a campus name, neighbourhood or city.');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Place search failed.');
    } finally { setSearching(false); }
  }

  async function chooseLocation(next: UserLocation) {
    setLocation(next); setSearchResults([]); setGrounds([]); setSelectedIds([]); setNotice('');
    await loadGrounds(next);
  }

  function toggleGround(id: string) {
    setSelectedIds((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id]);
  }

  function addPinnedGround() {
    if (!pinDraft || pinName.trim().length < 2) return;
    const id = `custom:${pinDraft.latitude.toFixed(5)}:${pinDraft.longitude.toFixed(5)}`;
    const place: NearbyGround = {
      ground_id: id, ground_name: pinName.trim(), area: 'Added by you',
      latitude: pinDraft.latitude, longitude: pinDraft.longitude,
      distance_km: location ? distanceBetweenKm(location.latitude, location.longitude, pinDraft.latitude, pinDraft.longitude) : 0,
      source: 'custom_pin',
    };
    setGrounds((current) => [...current.filter((item) => item.ground_id !== id), place]);
    setSelectedIds((current) => current.includes(id) ? current : [...current, id]);
    setPinDraft(null); setPinName(''); setPinMode(false); setNotice('Ground added to your selected places. Confirm the pin is on the correct playing area.');
  }

  function applySelection() {
    if (!location) { setError('Choose a location first.'); return; }
    const selected = sortedGrounds.filter((ground) => selectedIds.includes(ground.ground_id));
    if (!selected.length) { setError('Select at least one ground to continue.'); return; }
    const directory = createGroundDirectory(location, selected, placesFetchedAt, Number(radius), placesCacheHit, placesCacheStale, placesSource);
    void onApply(location, directory, selectedIds);
  }

  const pinHandler = useCallback((latitude: number, longitude: number) => {
    setPinDraft({ latitude, longitude });
    setPinName('');
  }, []);
  const groundHandler = useCallback((id: string) => toggleGround(id), []);

  return (
    <div className="page-stack location-page">
      <button className="back-link" onClick={onBack}><ArrowLeft size={16} /> Back</button>
      <div className="page-title-block location-title"><span className="eyebrow">SET YOUR AREA</span><h1>Where do you want to practise?</h1><p>Use your current location or search for a campus, neighbourhood or city. Then choose the grounds you want to compare.</p>{location?.source === 'device' && location.accuracy_m !== undefined && <small className="location-accuracy">Device location accuracy: approximately {location.accuracy_m.toLocaleString('en-IN')} metres. You can adjust the map centre if needed.</small>}</div>

      <section className="location-search-card">
        <div className="location-search-actions">
          <button className="button button-primary" type="button" onClick={() => void useDeviceLocation()} disabled={searching}><LocateFixed size={17} /> {searching ? 'Finding location…' : 'Use my current location'}</button>
          <span className="location-privacy">One-time location access. We do not track you in the background.</span>
        </div>
        <div className="location-or"><span>OR SEARCH MANUALLY</span></div>
        <form className="location-search-form" onSubmit={handleSearch}>
          <label className="field"><span>Campus, area or city</span><span className="input-wrap"><Search size={17} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="e.g. IIT (ISM), Dhanbad" minLength={3} /></span></label>
          <button className="button button-outline" type="submit" disabled={searching || query.trim().length < 3}>{searching ? 'Searching…' : 'Search places'}</button>
        </form>
        {searchResults.length > 0 && <div className="location-search-results"><b>Choose the correct result</b>{searchResults.map((result, index) => <button type="button" key={`${result.latitude}-${result.longitude}-${index}`} onClick={() => void chooseLocation(result)}><MapPin size={16} /><span>{result.label}</span><ArrowRightText /></button>)}</div>}
      </section>

      {error && <div className="form-error" role="alert">{error}</div>}
      {location && <>
        <section className="location-map-section">
          <div className="location-section-heading"><div><span className="eyebrow">SELECT YOUR GROUNDS</span><h2>Nearby sports venues</h2><p>Based around <b>{location.label.split(',').slice(0, 2).join(',')}</b></p></div><label className="radius-select"><span>Search radius</span><select value={radius} onChange={(event) => { setRadius(event.target.value); void loadGrounds(location, Number(event.target.value)); }}><option value="3">3 km</option><option value="5">5 km</option><option value="10">10 km</option></select></label></div>
          <div className="location-map-toolbar"><span><MapPin size={14} /> Your location and mapped grounds</span><button className={`button ${pinMode ? 'button-primary' : 'button-outline'} button-small`} onClick={() => { setPinMode((value) => !value); setPinDraft(null); }}><Plus size={15} /> {pinMode ? 'Cancel pin' : 'Add a ground by pin'}</button></div>
          <div className="map-help-line">{pinMode ? 'Click the map at the centre of your playing area to place a ground pin.' : 'Map results are candidate venues, not verified cricket pitches. Confirm the right playing field, or add an unmapped campus field by pin.'}</div>
          <div className="map-legend"><span><i className="map-legend-origin"/> Search centre</span><span><i className="map-legend-ground"/> Available ground</span><span><i className="map-legend-selected"/> Selected ground</span></div>
          <LocationMap location={location} grounds={grounds} selectedIds={selectedIds} pinMode={pinMode} onGroundSelect={groundHandler} onPin={pinHandler} />
          <div className="map-attribution-note">Map data © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a></div>
          {placesFetchedAt && <p className="places-fetched-time">Ground list {placesCacheStale ? 'shown from an older cached result' : placesCacheHit ? 'shown from cache' : 'fetched'} {new Date(placesFetchedAt).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' })} ({placesSource === 'backend' ? 'connected place service' : 'OpenStreetMap'}). This is not an air-quality fetch; station report times are shown separately.</p>}
          {pinDraft && <form className="pin-ground-form" onSubmit={(event) => { event.preventDefault(); addPinnedGround(); }}><div><b>Name this ground</b><small>{pinDraft.latitude.toFixed(5)}, {pinDraft.longitude.toFixed(5)}</small></div><input value={pinName} onChange={(event) => setPinName(event.target.value)} placeholder="e.g. College cricket field" required minLength={2} /><button className="button button-primary button-small" type="submit" disabled={pinName.trim().length < 2}>Add ground</button><button className="icon-button" type="button" onClick={() => setPinDraft(null)} aria-label="Cancel pin"><X size={17}/></button></form>}
        </section>

        <section className="ground-selection-section">
          <div className="selection-heading"><div><h2>Choose the playing grounds to compare</h2><p>{selectedCount} selected · You can choose more than one.</p></div><button className="text-link" onClick={() => setSelectedIds(sortedGrounds.map((item) => item.ground_id))}>Select all</button></div>
          {loading && <div className="loading-card">Finding sports grounds around your location…</div>}
          {!loading && sortedGrounds.length === 0 && <div className="empty-state location-empty"><MapPin size={24}/><h3>No mapped grounds found</h3><p>Some campus fields are not listed on OpenStreetMap. Use the pin tool above to add them manually.</p></div>}
          <div className="nearby-ground-grid">{sortedGrounds.map((ground) => <button type="button" key={ground.ground_id} onClick={() => toggleGround(ground.ground_id)} className={`nearby-ground-option ${selectedIds.includes(ground.ground_id) ? 'is-selected' : ''}`} aria-pressed={selectedIds.includes(ground.ground_id)}><span className="ground-option-check">{selectedIds.includes(ground.ground_id) && <Check size={14}/>}</span><span className="nearby-ground-copy"><b>{ground.ground_name}</b><small>{ground.area}</small><small>{ground.distance_km.toFixed(1)} km away · {ground.source === 'custom_pin' ? 'Your pin' : 'Mapped venue · confirm field'}</small></span></button>)}</div>
          {notice && <div className="location-notice"><ShieldCheck size={17}/>{notice}</div>}
          <div className="location-selection-footer"><span>{selectedCount} ground{selectedCount === 1 ? '' : 's'} selected</span><button className="button button-primary" onClick={applySelection} disabled={selectedCount === 0 || loading}>Use selected grounds <ArrowRightText /></button></div>
        </section>
        <p className="location-data-note">Mapped venues come from OpenStreetMap and may include facilities that are not your cricket field. Confirm each selected pin before comparing it. Air-quality readings are fetched separately and may not exist near every ground.</p>
      </>}
      {!location && <div className="location-first-state"><Crosshair size={25}/><h2>Choose an area to get started</h2><p>Your location is only accessed when you press the button above. You can also search without sharing your device location.</p></div>}
    </div>
  );
}

function ArrowRightText() { return <span aria-hidden="true">→</span>; }
