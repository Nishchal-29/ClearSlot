import { useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import type { NearbyGround, UserLocation } from '../types/api';

interface Props {
  location: UserLocation;
  grounds: NearbyGround[];
  selectedIds: string[];
  pinMode?: boolean;
  onGroundSelect?: (id: string) => void;
  onPin?: (latitude: number, longitude: number) => void;
  stations?: { id: string; name: string; latitude: number; longitude: number }[];
  offline?: boolean;
  draft?: { latitude: number; longitude: number } | null;
  onSearchCenter?: (latitude: number, longitude: number) => void;
}

export function LocationMap({ location, grounds, selectedIds, pinMode, onGroundSelect, onPin, stations, offline, draft, onSearchCenter }: Props) {
  const element = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const handlers = useRef({ pinMode, onPin, onGroundSelect });
  handlers.current = { pinMode, onPin, onGroundSelect };
  const [tileError, setTileError] = useState(false);
  const { latitude, longitude, label } = location;

  useEffect(() => {
    if (!element.current) return;
    setTileError(false);
    const current = L.map(element.current, { scrollWheelZoom: true }).setView([latitude, longitude], label === 'Browse India' ? 5 : 14);
    const tileUrl = import.meta.env.VITE_MAP_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
    if (!offline && tileUrl) L.tileLayer(tileUrl, { maxZoom: 19,
      attribution: import.meta.env.VITE_MAP_ATTRIBUTION || '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
    }).on('tileerror', () => setTileError(true)).addTo(current);
    current.on('click', event => {
      if (handlers.current.pinMode) handlers.current.onPin?.(event.latlng.lat, event.latlng.lng);
    });
    map.current = current;
    const resize = new ResizeObserver(() => current.invalidateSize());
    resize.observe(element.current);
    return () => { resize.disconnect(); current.remove(); map.current = null; };
  }, [latitude, longitude, label, offline]);

  useEffect(() => {
    const current = map.current;
    if (!current) return;
    const layers = L.layerGroup().addTo(current);
    L.circleMarker([latitude, longitude], { radius: 8, color: '#235548', fillOpacity: 0.27, interactive: false }).addTo(layers);
    for (const venue of grounds) {
      const selected = selectedIds.includes(venue.ground_id);
      const title = document.createElement('strong');
      title.textContent = venue.ground_name;
      L.marker([venue.latitude, venue.longitude], {
        title: venue.ground_name,
        icon: L.divIcon({ className: 'caw-map-pin-wrap', html: `<span class="caw-map-pin ${selected ? 'is-selected' : ''}"><i>${selected ? '✓' : '•'}</i></span>`,
          iconSize: [28,34], iconAnchor:[14,30] }),
      }).bindPopup(title).on('click', event => {
        L.DomEvent.stopPropagation(event.originalEvent);
        handlers.current.onGroundSelect?.(venue.ground_id);
      }).addTo(layers);
    }
    if (draft) L.circleMarker([draft.latitude, draft.longitude], { radius: 8, color: '#ad6038', fillOpacity: 0.75, interactive: false }).addTo(layers);
    for (const station of stations ?? []) {
      const title = document.createElement('strong');
      title.textContent = `${station.name} (${station.id})`;
      L.circleMarker([station.latitude, station.longitude], { radius: 7, color: '#225d91', fillOpacity: 0.55 })
        .bindPopup(title).addTo(layers);
    }
    if (stations && grounds.length + stations.length > 1) {
      current.fitBounds(L.latLngBounds([...grounds, ...stations].map(item => [item.latitude,item.longitude])), {
        padding: [24,24], maxZoom: 14,
      });
    }
    return () => { layers.remove(); };
  }, [latitude, longitude, label, offline, grounds, selectedIds, stations, draft]);

  return <>
    <div className={`location-map ${pinMode ? 'location-map-pin-mode' : ''}`} ref={element} aria-label="Interactive map of venues and monitoring coordinates" />
    {onSearchCenter && <button type="button" className="button button-outline button-small" onClick={() => {
      const center = map.current?.getCenter().wrap();
      if (center) onSearchCenter(center.lat, center.lng);
    }}>Discover around map centre</button>}
    {offline && <small>Recorded map markers. Background tiles are disabled in replay mode.</small>}
    {!offline && tileError && <small>Map tiles could not load. You can use the coordinates form or venue list.</small>}
  </>;
}
