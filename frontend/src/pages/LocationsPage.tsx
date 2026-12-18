import { ArrowRight, MapPin, RadioTower, Signal, SignalLow } from 'lucide-react';

interface Props {
  onChooseGround: (groundId: string) => void;
}

const places = [
  { id: 'ground_main', name: 'Main Sports Ground', area: 'Central campus', distance: '1.1 km', coverage: 'Closer coverage', coverageType: 'good', detail: 'A convenient central option for practice and school sports.' },
  { id: 'ground_sports', name: 'Sports Complex', area: 'North campus', distance: '1.8 km', coverage: 'Some coverage', coverageType: 'medium', detail: 'A larger outdoor space with nearby monitoring information.' },
  { id: 'ground_practice', name: 'Practice Field', area: 'East campus', distance: '3.9 km', coverage: 'Limited coverage', coverageType: 'limited', detail: 'Further from the currently listed monitoring locations.' },
];

export function LocationsPage({ onChooseGround }: Props) {
  return (
    <div className="page-content places-page">
      <div className="page-intro places-intro">
        <div className="eyebrow"><span className="eyebrow-dot" /> PLACES NEAR YOU</div>
        <h1>Know your nearby<br /><em>outdoor spaces.</em></h1>
        <p>Choose the grounds you use. We'll compare them using the monitoring information available nearby.</p>
      </div>

      <section className="places-overview-card">
        <div className="places-overview-copy"><span className="eyebrow">LOCAL AREA</span><h2>Dhanbad campus area</h2><p>Three example activity locations are listed below. Their coverage details are placeholders until connected to live location data.</p><div className="places-legend"><span><i className="legend-ground-dot" /> Activity ground</span><span><i className="legend-station-dot" /> Monitoring station</span></div></div>
        <div className="places-illustration" aria-label="Illustration showing grounds and monitoring stations">
          <div className="map-path path-one" /><div className="map-path path-two" /><div className="map-green patch-one" /><div className="map-green patch-two" />
          <span className="map-place-label label-main"><MapPin size={17} fill="currentColor" /> Main ground</span>
          <span className="map-place-label label-sports"><MapPin size={17} fill="currentColor" /> Sports complex</span>
          <span className="map-place-label label-practice"><MapPin size={17} fill="currentColor" /> Practice field</span>
          <span className="map-station station-one"><RadioTower size={15} /></span><span className="map-station station-two"><RadioTower size={15} /></span>
          <span className="map-caption">ILLUSTRATIVE LOCATION VIEW</span>
        </div>
      </section>

      <div className="places-list-heading"><div><div className="eyebrow">CANDIDATE LOCATIONS</div><h2>Choose a place to plan around</h2></div><span>3 places</span></div>
      <div className="places-list">
        {places.map((place) => (
          <article className="place-card" key={place.id}>
            <div className="place-icon"><MapPin size={20} /></div>
            <div className="place-main"><h3>{place.name}</h3><p>{place.area} · {place.detail}</p><div className={`coverage-status ${place.coverageType}`}>
              {place.coverageType === 'good' ? <Signal size={14} /> : <SignalLow size={14} />}{place.coverage}
            </div></div>
            <div className="place-distance"><span>Nearest station</span><b>{place.distance}</b></div>
            <button className="place-action" onClick={() => onChooseGround(place.id)}>Plan here <ArrowRight size={16} /></button>
          </article>
        ))}
      </div>

      <div className="coverage-note"><span className="coverage-note-icon"><RadioTower size={18} /></span><div><b>Why monitoring coverage matters</b><p>A nearby, recently updated station gives a more useful local reference. Distance alone doesn't tell us whether the air at a ground is the same as at a station.</p></div></div>
    </div>
  );
}
