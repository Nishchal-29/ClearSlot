import { ArrowUpRight, Clock3, MapPin, Radio, ShieldCheck, LocateFixed } from 'lucide-react';
import type { GroundDirectoryResponse, StationObservation } from '../types/api';
import { EvidenceBadge, formatDateTime, formatObservedAge, FreshnessBadge } from '../components/Status';

interface Props { directory: GroundDirectoryResponse | null; loading: boolean; onRefresh: () => void; onChangeLocation: () => void; }

function StationRow({ item }: { item: StationObservation }) {
  return (
    <div className="station-row">
      <div className="station-row-main"><span className="station-icon"><Radio size={15} /></span><div><b>{item.station_name}</b><small>{item.contribution === 'used' ? 'Contributes to this comparison' : 'Nearest reference station'}</small></div></div>
      <div className="station-row-value"><b>{item.latest_value === null ? '—' : `${item.latest_value} µg/m³`}</b><small>{item.distance_km.toFixed(1)} km away</small></div>
      <div className="station-row-time"><FreshnessBadge status={item.freshness_status} /><small>Reported {formatDateTime(item.last_reported_at)} · {formatObservedAge(item.last_reported_at, item.age_minutes)}</small></div>
    </div>
  );
}

export function PlacesPage({ directory, loading, onRefresh, onChangeLocation }: Props) {
  return (
    <div className="page-stack">
      <div className="page-title-row"><div className="page-title-block"><span className="eyebrow">YOUR AREA</span><h1>Grounds & nearby stations</h1><p>See mapped sports grounds, available monitoring stations and when each source last reported.</p></div><div className="places-page-actions"><button className="button button-outline" onClick={onChangeLocation}><LocateFixed size={16}/> Change area</button><button className="button button-primary" onClick={onRefresh} disabled={loading}><Clock3 size={16} /> {loading ? 'Refreshing…' : 'Refresh data'}</button></div></div>
      {directory?.source === 'sample' && <div className="sample-banner"><ShieldCheck size={18} /><div><b>Air-quality service not connected</b><span>Ground locations can be discovered on the map, but live station readings and pollution data are not available in this preview.</span></div></div>}
      {!directory && !loading && <div className="empty-state"><MapPin size={28} /><h2>Campus information unavailable</h2><p>We could not load the ground directory. Try refreshing or check the connected service.</p><button className="button button-primary" onClick={onRefresh}>Try again</button></div>}
      {loading && <div className="loading-card">Loading grounds and nearby station information…</div>}
      {directory && <>
        <div className="directory-summary"><div><span className="eyebrow">LOCATION</span><h2>{directory.campus_name}</h2><p>{directory.city}</p></div><div className="directory-timestamps"><div className="directory-updated"><span>Ground list last fetched</span><b>{formatDateTime(directory.places_fetched_at)}</b><small>{directory.places_cache_stale ? 'Older cached result — refresh failed' : directory.places_cache_hit ? 'Previously fetched and reused' : directory.places_fetch_source === 'backend' ? 'Timestamp supplied by place service' : 'Fetched from OpenStreetMap'}</small></div><div className="directory-updated"><span>Air-quality data last fetched</span><b>{directory.fetched_at ? formatDateTime(directory.fetched_at) : directory.source === 'live' ? 'Timestamp missing' : 'Not connected'}</b><small>{directory.fetch_time_source === 'server' ? 'Timestamp supplied by environmental service' : directory.fetch_time_source === 'client' ? 'Timestamp recorded by this app' : 'No environmental data snapshot available'}</small></div></div></div>
        <div className="ground-directory-list">
          {directory.grounds.map((ground) => <article className="directory-ground-card" key={ground.ground_id}>
            <div className="directory-ground-heading"><div><div className="ground-name-line"><MapPin size={17} /><h2>{ground.ground_name}</h2></div><p>{ground.area}</p></div><EvidenceBadge status={ground.evidence_status} /></div>
            <div className="ground-verification-line">{ground.location_source === 'custom_pin' ? <><MapPin size={14}/> Added by you — confirm the pin is on the playing area</> : ground.location_verified ? <><ShieldCheck size={14}/> Location from OpenStreetMap; please confirm it</> : <><Clock3 size={14}/> Ground coordinates not verified</>}</div>
            {ground.latitude !== null && ground.longitude !== null && ground.location_verified && <a className="text-link map-link" href={`https://www.openstreetmap.org/?mlat=${ground.latitude}&mlon=${ground.longitude}#map=17/${ground.latitude}/${ground.longitude}`} target="_blank" rel="noreferrer">Open ground map <ArrowUpRight size={14}/></a>}
            <div className="station-list-heading"><h3>Nearby monitoring stations</h3><span>{ground.stations.length} listed</span></div>
            {ground.stations.length ? <div className="station-list">{ground.stations.map((item) => <StationRow key={`${ground.ground_id}-${item.station_id}`} item={item} />)}</div> : <div className="empty-inline">No nearby station information is available for this ground.</div>}
          </article>)}
        </div>
        <div className="coverage-explainer"><div className="coverage-explainer-icon"><ShieldCheck size={20} /></div><div><h3>Why station distance and freshness matter</h3><p>A station measures air at its own location, not directly at a sports ground. Recent readings from nearby stations provide stronger local context than old or distant readings. The comparison should reflect those limitations.</p></div></div>
      </>}
    </div>
  );
}
