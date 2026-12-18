import { ArrowRight, CalendarClock, Compass, MapPin, RadioTower } from 'lucide-react';
import type { GroundDirectoryResponse } from '../types/api';
import { presets, type Preset } from '../services/planning';
import { formatDateTime } from '../components/Status';

interface Props {
  directory: GroundDirectoryResponse | null;
  loading: boolean;
  recorded: boolean;
  onNavigate: (page: 'planner' | 'location' | 'places' | 'insights') => void;
  onPreset: (preset: Preset) => void;
}

export function HomePage({ directory, loading, recorded, onNavigate, onPreset }: Props) {
  return <div className="page-stack home-screen">
    <section className="home-welcome-grid">
      <div className="home-welcome-copy">
        <h1>Find a better window <em>to be outdoors.</em></h1>
        <p>Compare venues and times using hourly PM2.5 forecasts, monitoring evidence and uncertainty.</p>
        {!recorded && <div className="home-welcome-actions">
          <button className="button button-primary" onClick={() => onNavigate(directory ? 'planner' : 'location')}>
            {directory ? 'Plan an activity' : 'Choose venues'} <ArrowRight size={17}/>
          </button>
          <button className="button button-outline" onClick={() => onNavigate('places')}>Monitoring evidence</button>
        </div>}
      </div>
      <aside className="home-area-panel">
        <div className="home-area-panel-top"><span className="eyebrow">{recorded ? 'PUBLIC DEMO' : 'PLANNING AREA'}</span>
          <span className="home-area-icon"><Compass size={18}/></span></div>
        <h2>{recorded ? 'Explore recorded forecasts' : directory?.campus_name ?? 'Add your first venue'}</h2>
        <p>{recorded ? 'Choose a scenario to explore verified AWS results with their original timestamps.'
          : directory ? `${directory.grounds.length} venues in your directory` : 'Search for a place, pin a ground on the map or enter coordinates.'}</p>
        {!recorded && <button className="home-area-change" onClick={() => onNavigate('location')}><MapPin size={15}/> Set venues <ArrowRight size={15}/></button>}
        {directory?.places_fetched_at && <p>Venue list · {formatDateTime(directory.places_fetched_at)}{directory.places_cache_hit ? ' · cached' : ''}</p>}
      </aside>
    </section>
    <section className="dashboard-section home-presets">
      <div className="section-heading"><div><h2>Demonstration presets</h2><p>{recorded ? 'Replay a saved activity recommendation.' : 'Run a two-hour activity using the next available IST hours.'}</p></div><CalendarClock size={23}/></div>
      <div className="preset-grid">{(Object.entries(presets) as [Preset, typeof presets[Preset]][]).map(([key,preset]) =>
        <button type="button" className="preset-card" key={key} disabled={loading} onClick={() => onPreset(key)}>
          <MapPin size={19}/><span><b>{preset.title}</b><small>{preset.description}</small></span><ArrowRight size={16}/>
        </button>)}</div>
      {loading && <p role="status" className="loading-card">{recorded ? 'Loading recorded forecasts…' : 'Comparing live forecasts…'}</p>}
    </section>
    <button className="home-quick-card" onClick={() => onNavigate('insights')}>
      <span className="home-quick-icon"><RadioTower size={21}/></span><span className="home-quick-copy"><b>Review model performance</b><small>Forecast error, uncertainty, recommendation quality and Bedrock evaluation.</small></span><ArrowRight size={18}/>
    </button>
  </div>;
}
