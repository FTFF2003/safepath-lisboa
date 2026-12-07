export type LonLat = { lat: number; lon: number };

export type RouteType = "shortest" | "best_score" | "most_accessible";

export type TravelMode = "walk" | "bike";

/** Cycling route summary (v0.3, not validated). */
export interface CyclingSummary {
  climb_m: number | null;
  segregated_km: number;
  calm_or_lane_km: number;
  protected_or_calm_km: number;
  minor_street_km: number;
  main_road_km: number;
  rough_km: number;
  tram_rails_km: number;
  rough_or_tram_km: number;
  dismount_m: number;
  validated: boolean;
}

export interface ModeInfo {
  id: TravelMode;
  label: string;
  default: boolean;
  validated: boolean;
  dimensions: { id: string; label: string }[];
  default_weights: Record<string, number>;
  lambda: number;
  max_detour_ratio: number;
  speed_kmh: number;
  route_types: RouteType[];
}

export interface Route {
  route_id: string;
  route_type: RouteType;
  distance_m: number;
  duration_min: number;
  detour_ratio: number;
  geometry: GeoJSON.LineString;
  overall_score: number | null;
  perceived_safety_score: number | null;
  accessibility_score: number | null;
  road_safety_score: number | null;
  comfort_score: number | null;
  data_completeness: number | null;
  unavailable_dimensions: string[];
  warnings: string[];
  explanation: string;
  composition: Record<string, number>;
  lambda_used: number | null;
  same_as: RouteType | null;
  same_reason: "corridor" | "small_gain" | null;
  comparison: {
    extra_m?: number;
    extra_pct?: number;
    overall_gain?: number | null;
    share_within_shortest?: number;
    mutual_overlap?: Record<string, number>;
  };
  mode?: TravelMode;
  dimension_scores?: Record<string, number | null>;
  climb_m?: number | null;
  elevation_profile?: [number, number][] | null;
  cycling?: CyclingSummary | null;
}

export type Period = "day" | "night";

export interface Basemap {
  label: string;
  type: "raster" | "style";
  tile_url: string | null;
  style_url: string | null;
  attribution: string;
  max_zoom: number;
  selectable: boolean;
  outline_overlays: boolean;
  labels_style_url?: string | null;
  labels_attribution?: string | null;
  labels_layers?: string[];
}

export interface RouteResponse {
  mode?: TravelMode;
  period: Period;
  origin: LonLat & { snap_distance_m: number };
  destination: LonLat & { snap_distance_m: number };
  routes: Route[];
  notes: string[];
}

export interface AppConfig {
  study_area: {
    name: string;
    boundary: GeoJSON.Polygon | GeoJSON.MultiPolygon;
    center: LonLat;
    bounds: [number, number, number, number];
    network_area: GeoJSON.Polygon | GeoJSON.MultiPolygon | null;
    network_buffer_m: number;
  };
  default_weights: Record<string, number>;
  weights_note: string;
  dimensions: { id: string; available: boolean; variables: string[]; proxy_only: boolean }[];
  walking_speed_kmh: number;
  snap_max_distance_m: number;
  basemap: Basemap & { provider: string };
  basemaps: (Basemap & { id: string })[];
  default_period: Period;
  segments_scored: boolean;
  completeness_threshold: number;
  disclaimer: string;
  profile: string;
  segments_min_zoom: number;
  segments_full_max: number;
  segments_count: number | null;
  has_parishes: boolean;
  lamp_indicator: { name: string; category: string; far_threshold_m: number; status: string | null; show_category: boolean };
  modes?: ModeInfo[];
  default_mode?: TravelMode;
  gira?: GiraInfo | null;
}

export interface ParishStats {
  parish: string;
  km: number;
  overall_default: number | null;
  overall_default_day: number | null;
  completeness_default: number | null;
  completeness_default_day: number | null;
  street_km: number;
  green_km: number;
  no_lamps_street_share: number | null;
  no_lamps_green_share: number | null;
  median_lamp_distance_m: number | null;
  lamp_data_street_share: number | null;
  low_completeness_dimensions: string[];
  warning: string | null;
  lighting_note: string | null;
  [key: string]: unknown;
}

/** (v0.3 GIRA, not validated) What the interface needs to offer GIRA trips. */
export interface GiraInfo {
  available: boolean;
  validated: boolean;
  electric_default: boolean;
  max_walk_m: number;
  data_date: string;
  attribution: string;
  count: number;
  in_service: number;
  open_from: string;   // "06:00"
  open_until: string;  // "02:00"
  availability_note: string;
}

export interface GiraStation { id: string; name: string; lat: number; lon: number; walk_m?: number }

export interface GiraPart { part: "walk" | "bike"; geometry: GeoJSON.LineString; distance_m: number; duration_min: number }

/** A walk + shared bicycle + walk trip (v0.3 GIRA, not validated). */
export interface GiraTrip {
  status: "ok" | "no_station" | "same_station" | "no_route";
  worth: boolean;
  reason: string;
  electric: boolean;
  validated: boolean;
  origin: LonLat & { snap_distance_m: number };
  destination: LonLat & { snap_distance_m: number };
  start_station: GiraStation | null;
  end_station: GiraStation | null;
  nearest_start: GiraStation | null;
  nearest_end: GiraStation | null;
  parts: GiraPart[];
  walk_m: number;
  link_m: number;
  walk_min: number;
  bike_m: number;
  bike_min: number;
  dock_min: number;
  total_min: number;
  walking_only_m: number;
  walking_only_min: number;
  saving_min: number;
  saving_share: number;
  max_walk_m: number;
  min_saving_min: number;
  min_saving_share: number;
  data_date: string;
  attribution: string;
  opening_hours: { open_from: string; open_until: string };
  availability_note: string;
  notes: string[];
}
