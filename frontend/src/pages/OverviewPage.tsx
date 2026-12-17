import { ArrowRight, ArrowUpRight, CalendarDays, Clock3, MapPin, Wind } from 'lucide-react';
import type { Page } from '../App';
import type { RecommendationResponse } from '../types/api';

interface Props {
  result: RecommendationResponse | null;
  onNavigate: (page: Page) => void;
}

const todayLabel = new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' });
const demoForecast = [
  { time: '9 AM', value: 86 }, { time: '10 AM', value: 78 }, { time: '11 AM', value: 70 },
  { time: '12 PM', value: 65 }, { time: '1 PM', value: 59 }, { time: '2 PM', value: 62 }, { time: '3 PM', value: 71 },
];

function ForecastLine({ values }: { values: number[] }) {
  const min = Math.min(...values) - 8;
  const max = Math.max(...values) + 8;
  const points = values.map((value, index) => {
    const x = 18 + (index * 420) / (values.length - 1);
    const y = 112 - ((value - min) / (max - min)) * 82;
    return `${x},${y}`;
  }).join(' ');
  const area = `18,120 ${points} 438,120`;
  return (
    <svg className="forecast-svg" viewBox="0 0 456 144" role="img" aria-label="Illustrative PM2.5 trend over the next few hours">
      {[30, 70, 110].map((y) => <line key={y} x1="18" x2="438" y1={y} y2={y} className="chart-gridline" />)}
      <polygon points={area} className="chart-area" />
      <polyline points={points} className="chart-line" />
      {values.map((value, index) => {
        const x = 18 + (index * 420) / (values.length - 1);
        const y = 112 - ((value - min) / (max - min)) * 82;
        return <circle key={index} cx={x} cy={y} r="3.4" className="chart-dot" />;
      })}
      {['9 AM', '10 AM', '11 AM', '12 PM', '1 PM', '2 PM', '3 PM'].map((label, index) => (
        <text key={label} x={18 + (index * 420) / 6} y="139" textAnchor="middle" className="chart-label">{label}</text>
      ))}
    </svg>
  );
}

export function OverviewPage({ result, onNavigate }: Props) {
  const best = result?.recommendations?.[0];
  const values = result?.forecast?.length ? result.forecast.map((item) => item.pm25_q50) : demoForecast.map((item) => item.value);
  const trend = result?.forecast?.length ? result.forecast : null;
  const currentValue = trend?.[0]?.pm25_q50 ?? 72;

  return (
    <div className="page-content">
      <section className="hero-section">
        <div className="hero-copy">
          <div className="eyebrow"><span className="eyebrow-dot" /> OUTDOOR PLANNING, MADE SIMPLE</div>
          <h1>Make time outside<br /><em>count.</em></h1>
          <p>Find a time and place with a clearer picture of local air conditions. A little planning can make outdoor days feel easier.</p>
          <div className="hero-actions">
            <button className="button-primary" onClick={() => onNavigate('planner')}>Plan an activity <ArrowRight size={17} /></button>
            <button className="button-text" onClick={() => onNavigate('places')}>Explore places <ArrowUpRight size={16} /></button>
          </div>
          <div className="hero-meta"><span><CalendarDays size={15} /> {todayLabel}</span><span><MapPin size={15} /> Dhanbad, India</span></div>
        </div>
        <div className="hero-visual" role="img" aria-label="Sunlight falling through a green forest">
          <div className="hero-photo-overlay" />
          <div className="hero-visual-note"><span className="note-leaf"><Wind size={18} /></span><span><b>Step outside with a plan</b><small>Compare the place. Check the time.</small></span></div>
          <span className="hero-image-caption">A clearer view of your day</span>
        </div>
      </section>

      <div className="demo-notice"><span className="notice-dot" /><span>{result?.source === 'live' ? 'Latest information from your connected service.' : 'Preview view · sample figures are shown until live data is connected.'}</span></div>

      <section className="section-block">
        <div className="section-heading-row">
          <div><div className="eyebrow">YOUR LOCAL SNAPSHOT</div><h2>A quick look at the air</h2><p>Use the trend as a guide, then check the latest local advisories.</p></div>
          <button className="small-link" onClick={() => onNavigate('planner')}>Find a better time <ArrowRight size={15} /></button>
        </div>

        <div className="outlook-grid">
          <article className="snapshot-card">
            <div className="snapshot-topline"><span className="snapshot-icon"><Wind size={18} /></span><span className="preview-label">{result?.source === 'live' ? 'LATEST READING' : 'SAMPLE READING'}</span></div>
            <div className="snapshot-value">{currentValue}<small>µg/m³</small></div>
            <h3>PM2.5 concentration</h3>
            <p>{result?.source === 'live' ? 'Latest value in the returned forecast.' : 'An example figure to show how local air information will appear.'}</p>
            <div className="snapshot-foot"><span>Fine particles</span><span>Updated {result?.source === 'live' ? 'just now' : 'preview'}</span></div>
          </article>

          <article className="forecast-card">
            <div className="card-heading-inline"><div><span className="eyebrow">COMING HOURS</span><h3>Air quality outlook</h3></div><span className="unit-chip">PM2.5 · µg/m³</span></div>
            <div className="forecast-chart-wrap"><ForecastLine values={values} /></div>
            <div className="forecast-legend"><span><i /> Expected concentration</span><span>Lower is generally preferable</span></div>
          </article>
        </div>
      </section>

      <section className="section-block next-step-section">
        <div className="section-heading-row compact-heading">
          <div><div className="eyebrow">START WITH A SIMPLE PLAN</div><h2>What are you heading out for?</h2></div>
          <span className="section-aside">A few details are all we need.</span>
        </div>
        <div className="activity-cards">
          <button className="activity-card" onClick={() => onNavigate('planner')}><span className="activity-emoji activity-cricket">🏏</span><span><b>Sports & practice</b><small>Cricket, football, school sports</small></span><ArrowRight size={17} /></button>
          <button className="activity-card" onClick={() => onNavigate('planner')}><span className="activity-emoji activity-walk">🚶</span><span><b>Walks & fitness</b><small>Walking, running, outdoor workouts</small></span><ArrowRight size={17} /></button>
          <button className="activity-card" onClick={() => onNavigate('planner')}><span className="activity-emoji activity-event">🌿</span><span><b>Outdoor gatherings</b><small>Events, meetups and celebrations</small></span><ArrowRight size={17} /></button>
        </div>
      </section>

      {best && (
        <section className="latest-plan-card">
          <div className="latest-plan-icon"><CalendarDays size={20} /></div>
          <div className="latest-plan-copy"><span className="eyebrow">YOUR LATEST COMPARISON</span><h3>{best.ground_name}</h3><p>{best.start_time}–{best.end_time} · Estimated average PM2.5 {best.avg_pm25_q50} µg/m³</p></div>
          <button className="button-secondary" onClick={() => onNavigate('planner')}>View details <ArrowRight size={15} /></button>
        </section>
      )}

      <div className="gentle-reminder"><span className="reminder-icon"><Clock3 size={17} /></span><p><b>A helpful reminder</b> Air conditions can change. Check official local advisories before strenuous activity, especially when pollution levels are elevated.</p></div>
    </div>
  );
}
