import { ArrowRight, CalendarClock, Clock3, Compass, Leaf, MapPin, RefreshCw, ShieldCheck, Wind } from 'lucide-react';
import type { Page } from '../App';
import type { GroundDirectoryResponse, UserLocation } from '../types/api';
import { formatDateTime, SourceBadge } from '../components/Status';

interface Props {
  directory: GroundDirectoryResponse | null;
  location: UserLocation | null;
  onNavigate: (page: Page) => void;
  onRefresh: () => void;
}

export function HomePage({ directory, location, onNavigate, onRefresh }: Props) {
  const groundsCount = directory?.grounds.length ?? 0;
  return (
    <div className="page-stack home-screen">
      <section className="home-welcome-grid">
        <div className="home-welcome-copy">
          <span className="eyebrow"><Leaf size={14} /> MADE FOR OUTDOOR PRACTICE</span>
          <h1>Plan practice with <em>better information.</em></h1>
          <p>Compare nearby grounds, review air-quality information and check when each monitoring station last reported—before you set the time.</p>
          <div className="home-welcome-actions">
            <button className="button button-primary" onClick={() => onNavigate(location ? 'planner' : 'location')}>{location ? 'Plan a practice session' : 'Choose your location'} <ArrowRight size={17} /></button>
            <button className="button button-outline" onClick={() => onNavigate('places')}>Explore grounds</button>
          </div>
          <div className="home-location-inline"><MapPin size={15} /><span>{location ? location.label : 'No area selected'}</span><button className="text-link" onClick={() => onNavigate('location')}>{location ? 'Change' : 'Set location'}</button></div>
        </div>
        <aside className="home-area-panel">
          <div className="home-area-panel-top"><span className="eyebrow">YOUR PLANNING AREA</span><span className="home-area-icon"><Compass size={18} /></span></div>
          <h2>{location ? location.label.split(',').slice(0, 2).join(',') : 'Choose your area'}</h2>
          <p>{location ? `${groundsCount} ground${groundsCount === 1 ? '' : 's'} currently available to compare.` : 'Use your device location or search for a campus, neighbourhood or city.'}</p>
          <button className="home-area-change" onClick={() => onNavigate('location')}><MapPin size={15} /> {location ? 'Change area' : 'Choose area'} <ArrowRight size={15} /></button>
          <div className="home-area-divider" />
          <div className="home-freshness-row"><span><Clock3 size={14} /> Ground list updated</span><b>{directory?.places_fetched_at ? `${formatDateTime(directory.places_fetched_at)}${directory.places_cache_hit ? ' · cached' : ''}` : 'Not fetched yet'}</b></div>
          <div className="home-freshness-row"><span><Wind size={14} /> Air-quality data fetched</span><b>{directory?.fetched_at ? formatDateTime(directory.fetched_at) : directory?.source === 'live' ? 'Timestamp missing' : 'Not connected'}</b></div>
          {directory?.places_cache_hit && <small className="home-cache-note">Showing a previously fetched place list{directory.places_cache_stale ? ' because the latest refresh was unavailable' : ''}.</small>}
        </aside>
      </section>

      <section className="home-quick-grid">
        <button className="home-quick-card home-quick-primary" onClick={() => onNavigate(location ? 'planner' : 'location')}>
          <span className="home-quick-icon"><CalendarClock size={21} /></span>
          <span className="home-quick-copy"><b>Plan your next session</b><small>Choose a date, practice duration and available grounds.</small></span>
          <ArrowRight size={18} />
        </button>
        <button className="home-quick-card" onClick={() => onNavigate(location ? 'places' : 'location')}>
          <span className="home-quick-icon"><MapPin size={21} /></span>
          <span className="home-quick-copy"><b>Review grounds and stations</b><small>Check nearby places, station distances and report times.</small></span>
          <ArrowRight size={18} />
        </button>
      </section>

      <section className="home-process-section">
        <div className="home-section-heading"><div><span className="eyebrow">A SIMPLE WAY TO PLAN</span><h2>Three steps. Clearer decisions.</h2></div><p>No air-quality expertise required.</p></div>
        <div className="home-process-grid">
          <article><span className="home-process-number">01</span><span className="home-process-icon"><MapPin size={20} /></span><h3>Choose your grounds</h3><p>Use your current location, search for an area or add a ground on the map.</p></article>
          <article><span className="home-process-number">02</span><span className="home-process-icon"><CalendarClock size={20} /></span><h3>Set your practice window</h3><p>Tell us how long you need and when you are available.</p></article>
          <article><span className="home-process-number">03</span><span className="home-process-icon"><Wind size={20} /></span><h3>Review the evidence</h3><p>Compare estimates alongside station distance, report age and uncertainty.</p></article>
        </div>
      </section>

      <section className="home-trust-row">
        <div className="home-trust-icon"><ShieldCheck size={22} /></div>
        <div><b>We show what we know—and what we don't.</b><p>A monitoring station measures air at its own location, not directly on a sports field. We keep the data fetch time separate from each station's last report. When information is not good enough, we do not present a confident recommendation.</p></div>
        <div className="home-trust-data">{directory ? <SourceBadge source={directory.source} /> : <span className="source-badge source-sample">No data source yet</span>}<button className="text-link" onClick={onRefresh} disabled={!location}><RefreshCw size={13} /> Refresh</button></div>
      </section>
      {directory?.source === 'sample' && <div className="home-preview-note"><Wind size={16} /><span><b>Air-quality service not connected.</b> Ground listings may be real, but pollution figures and comparisons are not live until the environmental data service is connected.</span></div>}
      <p className="health-note"><Clock3 size={14} /> This tool supports planning; it does not provide medical advice or declare an activity safe. Follow current official advisories before strenuous outdoor activity.</p>
    </div>
  );
}
