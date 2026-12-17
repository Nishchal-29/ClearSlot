import { Activity, BarChart3, Compass, LayoutDashboard, Map, Wind } from 'lucide-react';

export type Page = 'overview' | 'planner' | 'locations' | 'insights';

interface Props {
  activePage: Page;
  onNavigate: (page: Page) => void;
}

const items: { id: Page; label: string; icon: typeof LayoutDashboard }[] = [
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'planner', label: 'Plan activity', icon: Compass },
  { id: 'locations', label: 'Grounds & stations', icon: Map },
  { id: 'insights', label: 'Model insights', icon: BarChart3 },
];

export function Sidebar({ activePage, onNavigate }: Props) {
  return (
    <aside className="sidebar">
      <div className="brand-lockup">
        <div className="brand-mark"><Wind size={21} strokeWidth={2.2} /></div>
        <div><strong>clear air</strong><span>WINDOW</span></div>
      </div>
      <div className="workspace-label">WORKSPACE</div>
      <nav className="side-nav" aria-label="Main navigation">
        {items.map(({ id, label, icon: Icon }) => (
          <button className={`nav-item ${activePage === id ? 'active' : ''}`} key={id} onClick={() => onNavigate(id)}>
            <Icon size={18} strokeWidth={1.9} /><span>{label}</span>
            {id === 'planner' && <span className="nav-new">NEW</span>}
          </button>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <div className="sidebar-tip-icon"><Activity size={17} /></div>
        <strong>Plan with context</strong>
        <p>Compare forecast windows, not just a single AQI reading.</p>
        <span className="sidebar-version">CLEAR AIR WINDOW · MVP 1.0</span>
      </div>
    </aside>
  );
}
