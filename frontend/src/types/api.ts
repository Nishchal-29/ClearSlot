import type { components } from './generated';

export type ActivityRequest = components['schemas']['RecommendationRequest'];
export type RecommendationResponse = components['schemas']['RecommendationResponse'];
export type Candidate = components['schemas']['ActivityWindow'];
export type Ranking = components['schemas']['Ranking'];
export type ForecastSeries = components['schemas']['LocationForecast'];
export type ForecastPoint = components['schemas']['LocationPoint'];
export type Contribution = components['schemas']['Contribution'];
export type Station = components['schemas']['StationView'];
export type Explanation = components['schemas']['Explanation'] & {
  planning_sections?: { title: string; text: string }[];
};
export type ExplanationRequest = components['schemas']['ExplainRequest'];
export type RecordedExplanation = Omit<Explanation, 'recommendation_id'>;
export const planningTopics = ['preferred', 'alternative', 'flexibility', 'evidence', 'regional',
  'limitations', 'shift', 'duration', 'clarify'] as const;
export type PlanningTopic = typeof planningTopics[number];
export interface PlanningAnswer {
  recommendation_id: string;
  topic: PlanningTopic;
  answer: string;
  recalculated: boolean;
}
export type Strategy = NonNullable<ActivityRequest['ranking_strategy']>;
export type ForecastMode = NonNullable<ActivityRequest['forecast_mode']>;
export type Venue = components['schemas']['Venue'];
export type DataMode = 'aws' | 'local' | 'recorded';
export type LocationSource = 'device' | 'search' | 'map_pin';
export type GroundSource = 'amazon_location' | 'openstreetmap' | 'custom_pin' | 'campus_directory';

export interface UserLocation {
  latitude: number;
  longitude: number;
  label: string;
  source: LocationSource;
  accuracy_m?: number;
}
export interface Ground {
  ground_id: string;
  ground_name: string;
  area: string;
  latitude: number;
  longitude: number;
  location_source?: GroundSource;
}
export interface NearbyGround extends Omit<Ground, 'location_source'> {
  distance_km: number;
  source: GroundSource;
}
export interface GroundDirectoryResponse {
  campus_name: string;
  places_fetched_at: string | null;
  places_fetch_source?: 'amazon_location' | 'backend' | 'openstreetmap';
  places_cache_hit?: boolean;
  places_cache_stale?: boolean;
  search_origin?: UserLocation;
  search_radius_km?: number;
  grounds: Ground[];
}
export interface NearbyGroundSearchResult {
  grounds: NearbyGround[];
  fetched_at: string | null;
  cache_hit: boolean;
  cache_stale?: boolean;
  source: 'amazon_location' | 'backend' | 'openstreetmap';
}
export type GeocodedLocation = UserLocation;
export interface NearbyGroundSearchCache {
  grounds: NearbyGround[];
  fetched_at: string;
}
