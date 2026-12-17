import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { ArrowLeft, Check, Crosshair, LocateFixed, MapPin, Plus, Search, ShieldCheck, X } from 'lucide-react';
import { LocationMap } from '../components/LocationMap';
import { coordinateName, createGroundDirectory, discoverNearbyGrounds, distanceBetweenKm, getCurrentPosition, locationFromCoordinates, reverseGeocode, searchLocations } from '../services/osm';
import type { GroundDirectoryResponse, NearbyGround, NearbyGroundSearchResult, UserLocation } from '../types/api';
import { coordinatesAreValid, MAX_VENUES, toggleVenue } from '../services/planning';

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
  const [grounds, setGrounds] = useState<NearbyGround[]>(() => (initialDirectory?.grounds ?? []).map(ground => ({
    ...ground, source: ground.location_source ?? 'campus_directory',
    distance_km: initialLocation ? distanceBetweenKm(initialLocation.latitude, initialLocation.longitude, ground.latitude, ground.longitude) : 0,
  })));
  const [selectedIds, setSelectedIds] = useState<string[]>(initialSelectedGroundIds.slice(0, MAX_VENUES));
  const [radius, setRadius] = useState(String(initialDirectory?.search_radius_km ?? 5));
  const [loading, setLoading] = useState(false);
  const [placesFetchedAt, setPlacesFetchedAt] = useState<string | null>(initialDirectory?.places_fetched_at ?? null);
  const [placesCacheHit, setPlacesCacheHit] = useState(initialDirectory?.places_cache_hit ?? false);
  const [placesCacheStale, setPlacesCacheStale] = useState(initialDirectory?.places_cache_stale ?? false);
  const [placesSource, setPlacesSource] = useState<NearbyGroundSearchResult['source']>(initialDirectory?.places_fetch_source ?? 'openstreetmap');
  const [searching, setSearching] = useState(false);
  const [pinMode, setPinMode] = useState(false);
  const [pinDraft, setPinDraft] = useState<{ latitude: number; longitude: number } | null>(null);
  const [pinName, setPinName] = useState('');
  const pinLookup = useRef(0);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [manualName, setManualName] = useState('');
  const [manualLatitude, setManualLatitude] = useState('');
  const [manualLongitude, setManualLongitude] = useState('');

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
      const results = await searchLocations(query, location);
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
    setSelectedIds(current => toggleVenue(current, id));
  }

  function addPinnedGround() {
    if (!pinDraft || pinName.trim().length < 2) return;
    addGround(pinDraft.latitude, pinDraft.longitude, pinName);
    pinLookup.current++;
    setPinDraft(null); setPinName(''); setPinMode(false);
  }

  function addGround(latitude: number, longitude: number, name: string) {
    const id = `custom:${latitude.toFixed(5)}:${longitude.toFixed(5)}`;
    const place: NearbyGround = {
      ground_id: id, ground_name: name.trim(), area: 'Added by you',
      latitude, longitude,
      distance_km: location ? distanceBetweenKm(location.latitude, location.longitude, latitude, longitude) : 0,
      source: 'custom_pin',
    };
    if (!location) setLocation(locationFromCoordinates(latitude, longitude, name.trim(), 'map_pin'));
    setGrounds((current) => [...current.filter((item) => item.ground_id !== id), place]);
    setError('');
    setNotice('Venue added. Select it from the list to include it in the plan.');
  }

  function manualSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const latitude = Number(manualLatitude), longitude = Number(manualLongitude);
    if (!manualLatitude.trim() || !manualLongitude.trim() || !coordinatesAreValid(latitude, longitude)) {
      setError('Enter a latitude from −90 to 90 and a longitude from −180 to 180.');
      return;
    }
    addGround(latitude, longitude, manualName.trim() || coordinateName(latitude, longitude));
    setManualName(''); setManualLatitude(''); setManualLongitude('');
  }

  function applySelection() {
    if (!location) { setError('Choose a location first.'); return; }
    const selected = sortedGrounds.filter((ground) => selectedIds.includes(ground.ground_id));
    if (!selected.length) { setError('Select at least one ground to continue.'); return; }
    const directory = createGroundDirectory(location, sortedGrounds, placesFetchedAt, Number(radius), placesCacheHit, placesCacheStale, placesSource);
    void onApply(location, directory, selectedIds);
  }

  function cancelPin() {
    pinLookup.current++;
    setPinDraft(null);
  }

  const pinHandler = useCallback((latitude: number, longitude: number) => {
    const lookup = ++pinLookup.current;
    const fallback = coordinateName(latitude, longitude);
    const mapped = grounds.find(ground => distanceBetweenKm(latitude, longitude, ground.latitude, ground.longitude) <= 0.04);
    const suggested = (mapped?.ground_name || fallback).slice(0, 140);
    setPinDraft({ latitude, longitude });
    setPinName(suggested);
    if (mapped) return;
    void reverseGeocode(latitude, longitude).then(name => {
      if (pinLookup.current === lookup) setPinName(current => current === suggested ? name.slice(0, 140) : current);
    }).catch(() => { /* The coordinate label remains ready to use. */ });
  }, [grounds]);
  const groundHandler = useCallback((id: string) => {
    if (!pinMode) { setSelectedIds(current => toggleVenue(current, id)); return; }
    const ground = grounds.find(item => item.ground_id === id);
    if (ground) pinHandler(ground.latitude, ground.longitude);
  }, [grounds, pinHandler, pinMode]);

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
        <details className="phase6-disclosure"><summary>Add a venue by coordinates</summary>
          <form className="phase6-form-grid" onSubmit={manualSubmit}>
            <label className="field"><span>Venue name (optional)</span><input value={manualName} onChange={event => setManualName(event.target.value)} minLength={2} maxLength={140} /></label>
            <label className="field"><span>Latitude</span><input value={manualLatitude} onChange={event => setManualLatitude(event.target.value)} type="number" step="any" required /></label>
            <label className="field"><span>Longitude</span><input value={manualLongitude} onChange={event => setManualLongitude(event.target.value)} type="number" step="any" required /></label>
            <button type="submit" className="button button-outline">Add venue</button>
          </form>
        </details>
      </section>

      {error && <div className="form-error" role="alert">{error}</div>}
      {location && <>
        <section className="location-map-section">
          <div className="location-section-heading"><div><h2>Nearby sports venues</h2><p>Based around <b>{location.label.split(',').slice(0, 2).join(',')}</b></p><small>Venue discovery radius is separate from the 50 km monitoring-station search.</small></div>
            <label className="radius-select"><span>Venue radius</span><select value={radius} disabled={loading} onChange={event => setRadius(event.target.value)}><option value="3">3 km</option><option value="5">5 km</option><option value="10">10 km</option></select></label>
            <button type="button" className="button button-outline button-small" disabled={loading} onClick={() => void loadGrounds(location)}>Discover nearby venues</button>
          </div>
          <div className="location-map-toolbar"><span><MapPin size={14} /> Your location and mapped grounds</span><button className={`button ${pinMode ? 'button-primary' : 'button-outline'} button-small`} onClick={() => { setPinMode((value) => !value); cancelPin(); }}><Plus size={15} /> {pinMode ? 'Cancel pin' : 'Add a ground by pin'}</button></div>
          <div className="map-help-line">{pinMode ? 'Click the map at the centre of your playing area to place a ground pin.' : 'Map results are candidate venues, not verified cricket pitches. Confirm the right playing field, or add an unmapped campus field by pin.'}</div>
          <div className="map-legend"><span><i className="map-legend-origin"/> Search centre</span><span><i className="map-legend-ground"/> Available ground</span><span><i className="map-legend-selected"/> Selected ground</span></div>
          <LocationMap location={location} grounds={grounds} selectedIds={selectedIds} pinMode={pinMode} onGroundSelect={groundHandler} onPin={pinHandler} draft={pinDraft} onSearchCenter={loading ? undefined : (latitude, longitude) => {
            const next = locationFromCoordinates(latitude, longitude, coordinateName(latitude, longitude), 'map_pin');
            setLocation(next); void loadGrounds(next);
          }} />
          <div className="map-attribution-note">Map data © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a></div>
          {placesFetchedAt && <p className="places-fetched-time">Ground list {placesCacheStale ? 'shown from an older cached result' : placesCacheHit ? 'shown from cache' : 'fetched'} {new Date(placesFetchedAt).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' })} ({placesSource === 'amazon_location' ? 'Amazon Location' : placesSource === 'backend' ? 'connected place service' : 'OpenStreetMap'}). This is not an air-quality fetch; station report times are shown separately.</p>}
          {pinDraft && <form className="pin-ground-form" onSubmit={(event) => { event.preventDefault(); addPinnedGround(); }}><div><b>Name this ground</b><small>{pinDraft.latitude.toFixed(5)}, {pinDraft.longitude.toFixed(5)}</small></div><input aria-label="Ground name" value={pinName} onChange={(event) => { pinLookup.current++; setPinName(event.target.value); }} required minLength={2} maxLength={140} /><button className="button button-primary button-small" type="submit" disabled={pinName.trim().length < 2}>Add ground</button><button className="icon-button" type="button" onClick={cancelPin} aria-label="Cancel pin"><X size={17}/></button></form>}
        </section>

        <section className="ground-selection-section">
          <div className="selection-heading"><div><h2>Choose venues to compare</h2><p>{selectedCount} of {MAX_VENUES} selected</p></div></div>
          {loading && <div className="loading-card">Finding sports grounds around your location…</div>}
          {!loading && sortedGrounds.length === 0 && <div className="empty-state location-empty"><MapPin size={24}/><h3>No mapped grounds found</h3><p>Some campus fields are not listed on OpenStreetMap. Use the pin tool above to add them manually.</p></div>}
          <div className="nearby-ground-grid">{sortedGrounds.map((ground) => <button type="button" key={ground.ground_id} onClick={() => toggleGround(ground.ground_id)} className={`nearby-ground-option ${selectedIds.includes(ground.ground_id) ? 'is-selected' : ''}`} aria-pressed={selectedIds.includes(ground.ground_id)} disabled={selectedCount >= MAX_VENUES && !selectedIds.includes(ground.ground_id)}><span className="ground-option-check">{selectedIds.includes(ground.ground_id) && <Check size={14}/>}</span><span className="nearby-ground-copy"><b>{ground.ground_name}</b><small>{ground.area}</small><small>{ground.distance_km.toFixed(1)} km away · {ground.source === 'custom_pin' ? 'Your pin' : 'Mapped venue · confirm field'}</small></span></button>)}</div>
          {notice && <div className="location-notice"><ShieldCheck size={17}/>{notice}</div>}
          <div className="location-selection-footer"><span>{selectedCount} ground{selectedCount === 1 ? '' : 's'} selected</span><button className="button button-primary" onClick={applySelection} disabled={selectedCount === 0 || loading}>Use selected grounds <ArrowRightText /></button></div>
        </section>
        <p className="location-data-note">Mapped venues may include facilities outside your selected sport. Confirm each selected pin before comparing it. Air-quality readings are fetched separately and may not exist near every ground.</p>
      </>}
      {!location && <div className="location-first-state"><Crosshair size={25}/><h2>Choose an area to get started</h2><p>Your location is only accessed when you press the button above. You can also search without sharing your device location.</p><button className="button button-outline" onClick={() => setLocation(locationFromCoordinates(22.7, 79.5, 'Browse India', 'map_pin'))}>Browse map</button></div>}
    </div>
  );
}

function ArrowRightText() { return <span aria-hidden="true">→</span>; }
