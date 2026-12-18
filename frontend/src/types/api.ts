export type EvidenceStatus = 'good_coverage' | 'limited_coverage' | 'insufficient_data';
export type FreshnessStatus = 'recent' | 'aging' | 'stale';
export type DataSource = 'live' | 'sample';
export type ResultStatus = 'success' | 'insufficient_data' | 'no_favourable_options';
export type LocationSource = 'device' | 'search' | 'map_pin';
export type GroundSource = 'openstreetmap' | 'custom_pin' | 'campus_directory';

export interface UserLocation {
  latitude: number;
  longitude: number;
  label: string;
  source: LocationSource;
  accuracy_m?: number;
}

export interface ActivityRequest {
  activity: 'Cricket practice';
  campus_id: string;
  date: string;
  duration_minutes: number;
  earliest_start: string;
  latest_end: string;
  ground_ids: string[];
  candidate_grounds: Array<{
    ground_id: string;
    ground_name: string;
    latitude: number;
    longitude: number;
    source: GroundSource;
  }>;
  search_origin: UserLocation;
  search_radius_km: number;
  timezone: string;
}

export interface StationObservation {
  station_id: string;
  station_name: string;
  distance_km: number;
  last_reported_at: string | null;
  age_minutes: number | null;
  pollutant: 'PM2.5';
  latest_value: number | null;
  freshness_status: FreshnessStatus;
  contribution: 'used' | 'nearest_only';
}

export interface Ground {
  ground_id: string;
  ground_name: string;
  area: string;
  latitude: number | null;
  longitude: number | null;
  location_verified: boolean;
  location_source?: GroundSource;
  evidence_status: EvidenceStatus;
  stations: StationObservation[];
}

export interface NearbyGround {
  ground_id: string;
  ground_name: string;
  area: string;
  latitude: number;
  longitude: number;
  distance_km: number;
  source: GroundSource;
}

export interface NearbyGroundSearchResult {
  grounds: NearbyGround[];
  fetched_at: string | null;
  cache_hit: boolean;
  cache_stale?: boolean;
  source: 'backend' | 'openstreetmap';
}

export interface GroundDirectoryResponse {
  campus_id: string;
  campus_name: string;
  city: string;
  /** Environmental snapshot fetch time. Null until a live air-quality service is connected. */
  fetched_at: string | null;
  fetch_time_source?: 'server' | 'client';
  /** When the nearby ground/place list was fetched. */
  places_fetched_at: string | null;
  places_fetch_source?: 'backend' | 'openstreetmap';
  places_cache_hit?: boolean;
  places_cache_stale?: boolean;
  updated_at?: string | null;
  search_origin?: UserLocation;
  search_radius_km?: number;
  places_source?: 'openstreetmap' | 'backend' | 'sample';
  source: DataSource;
  grounds: Ground[];
}

export interface HourlyForecast {
  timestamp: string;
  pm25_q10: number;
  pm25_q50: number;
  pm25_q90: number;
}

export interface RecommendationOption {
  option_id: string;
  ground_id: string;
  ground_name: string;
  area: string;
  start_time: string;
  end_time: string;
  average_pm25: {
    q10: number;
    q50: number;
    q90: number;
  };
  peak_pm25_q90: number;
  evidence_status: EvidenceStatus;
  contributing_stations: StationObservation[];
  hourly_forecast: HourlyForecast[];
  rationale: string[];
  limitations: string[];
}

export interface OfficialAdvisory {
  status: 'clear' | 'caution' | 'avoid_outdoor_activity' | 'unavailable';
  source_name: string | null;
  updated_at: string | null;
  message: string;
}

export interface RecommendationResponse {
  generated_at: string;
  /** When the environmental data snapshot was fetched. Null for a sample preview. */
  fetched_at: string | null;
  fetch_time_source?: 'server' | 'client';
  cache_hit?: boolean;
  source: DataSource;
  status: ResultStatus;
  recommendations: RecommendationOption[];
  official_advisory: OfficialAdvisory;
  data_coverage: {
    stations_used: number;
    stations_available: number;
    oldest_observation_minutes: number | null;
  };
  message?: string;
}

export interface GeocodedLocation {
  latitude: number;
  longitude: number;
  label: string;
  source: LocationSource;
}

export interface NearbyGroundSearchCache {
  grounds: NearbyGround[];
  fetched_at: string;
}
