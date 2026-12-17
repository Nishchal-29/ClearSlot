import { useEffect, useRef, useState } from 'react';
import type { NearbyGround, UserLocation } from '../types/api';

interface LeafletClickEvent { latlng: { lat: number; lng: number } }
interface LeafletMap {
  setView(center: [number, number], zoom: number): LeafletMap;
  on(event: 'click', handler: (event: LeafletClickEvent) => void): LeafletMap;
  remove(): void;
  invalidateSize(): void;
}
interface LeafletLayer { addTo(map: LeafletMap): this; remove(): void; }
interface LeafletMarker extends LeafletLayer {
  on(event: 'click', handler: (event?: { originalEvent?: { stopPropagation?: () => void } }) => void): LeafletMarker;
  bindPopup(content: string): LeafletMarker;
}
interface LeafletNamespace {
  map(element: HTMLElement, options?: Record<string, unknown>): LeafletMap;
  tileLayer(url: string, options: Record<string, unknown>): LeafletLayer;
  marker(point: [number, number], options?: Record<string, unknown>): LeafletMarker;
  circleMarker(point: [number, number], options?: Record<string, unknown>): LeafletLayer;
  divIcon(options: Record<string, unknown>): unknown;
}
declare global { interface Window { L?: LeafletNamespace } }

interface Props {
  location: UserLocation;
  grounds: NearbyGround[];
  selectedIds: string[];
  pinMode: boolean;
  onGroundSelect: (id: string) => void;
  onPin: (latitude: number, longitude: number) => void;
}

const LEAFLET_URL = 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js';

export function LocationMap({ location, grounds, selectedIds, pinMode, onGroundSelect, onPin }: Props) {
  const [leafletReady, setLeafletReady] = useState(Boolean(window.L));
  const [leafletError, setLeafletError] = useState(false);
  const mapElement = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<LeafletMap | null>(null);
  const markerLayers = useRef<LeafletLayer[]>([]);
  const pinModeRef = useRef(pinMode);
  const onPinRef = useRef(onPin);
  const onGroundSelectRef = useRef(onGroundSelect);
  pinModeRef.current = pinMode;
  onPinRef.current = onPin;
  onGroundSelectRef.current = onGroundSelect;

  useEffect(() => {
    if (window.L) { setLeafletReady(true); return; }
    const existing = document.querySelector<HTMLScriptElement>('script[data-caw-leaflet="true"]');
    const script = existing ?? document.createElement('script');
    const handleLoad = () => setLeafletReady(Boolean(window.L));
    const handleError = () => setLeafletError(true);
    script.addEventListener('load', handleLoad);
    script.addEventListener('error', handleError);
    if (!existing) {
      script.src = LEAFLET_URL;
      script.async = true;
      script.dataset.cawLeaflet = 'true';
      document.head.appendChild(script);
    }
    return () => {
      script.removeEventListener('load', handleLoad);
      script.removeEventListener('error', handleError);
    };
  }, []);

  useEffect(() => {
    if (!leafletReady || !mapElement.current || !window.L || mapRef.current) return;
    const L = window.L;
    const map = L.map(mapElement.current, { zoomControl: true, scrollWheelZoom: false }).setView([location.latitude, location.longitude], 14);
    const tileUrl = import.meta.env.VITE_MAP_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
    const attribution = import.meta.env.VITE_MAP_ATTRIBUTION || '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a>';
    L.tileLayer(tileUrl, { maxZoom: 19, attribution }).addTo(map);
    map.on('click', (event) => { if (pinModeRef.current) onPinRef.current(event.latlng.lat, event.latlng.lng); });
    mapRef.current = map;
    window.setTimeout(() => map.invalidateSize(), 150);
    return () => {
      markerLayers.current.forEach((layer) => layer.remove());
      markerLayers.current = [];
      map.remove();
      mapRef.current = null;
    };
  }, [leafletReady, location.latitude, location.longitude]);

  useEffect(() => {
    const map = mapRef.current;
    const L = window.L;
    if (!map || !L) return;
    map.setView([location.latitude, location.longitude], 14);
    markerLayers.current.forEach((layer) => layer.remove());
    markerLayers.current = [];
    const homeMarker = L.circleMarker([location.latitude, location.longitude], { radius: 9, color: '#ffffff', weight: 3, fillColor: '#245c43', fillOpacity: 1 }).addTo(map);
    markerLayers.current.push(homeMarker);
    grounds.forEach((ground) => {
      const selected = selectedIds.includes(ground.ground_id);
      const marker = L.marker([ground.latitude, ground.longitude], {
        icon: L.divIcon({ className: 'caw-map-pin-wrap', html: `<span class="caw-map-pin ${selected ? 'is-selected' : ''}"><i>${selected ? '✓' : '•'}</i></span>`, iconSize: [28, 34], iconAnchor: [14, 30] }),
      }).addTo(map).bindPopup(`<strong>${escapeHtml(ground.ground_name)}</strong><br>${ground.distance_km.toFixed(1)} km from your location`);
      marker.on('click', (event) => { event?.originalEvent?.stopPropagation?.(); onGroundSelectRef.current(ground.ground_id); });
      markerLayers.current.push(marker);
    });
  }, [grounds, location.latitude, location.longitude, selectedIds, leafletReady]);

  if (leafletError) return <div className="map-unavailable">The map service did not load. You can still choose from the ground list, or <a href={`https://www.openstreetmap.org/?mlat=${location.latitude}&mlon=${location.longitude}#map=15/${location.latitude}/${location.longitude}`} target="_blank" rel="noreferrer">open this area in OpenStreetMap</a>.</div>;
  return <div className={`location-map ${pinMode ? 'location-map-pin-mode' : ''}`} ref={mapElement} aria-label="Map showing your selected location and nearby sports grounds">{!leafletReady && <span className="map-loading-label">Loading map…</span>}</div>;
}

function escapeHtml(value: string) {
  return value.replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character] ?? character);
}
