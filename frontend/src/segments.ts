import type { ExpressionSpecification } from "maplibre-gl";
import type { Period } from "./types";

export type ScoreField =
  | "overall_default"
  | "perceived_safety_score"
  | "accessibility_score"
  | "road_safety_score"
  | "comfort_score";

export const SCORE_FIELDS: { field: ScoreField; label: string; completeness: string; hasDay: boolean }[] = [
  { field: "overall_default", label: "Overall (default weights)", completeness: "completeness_default", hasDay: true },
  { field: "perceived_safety_score", label: "Perceived safety (activity nearby)", completeness: "perceived_safety_completeness", hasDay: true },
  { field: "accessibility_score", label: "Accessibility", completeness: "accessibility_completeness", hasDay: false },
  { field: "road_safety_score", label: "Road safety", completeness: "road_safety_completeness", hasDay: false },
  { field: "comfort_score", label: "Environmental comfort", completeness: "comfort_completeness", hasDay: false },
];

/** Property names to read for a score field in a period (day variants carry a _day suffix). */
export function propsFor(field: ScoreField, period: Period): { score: string; completeness: string } {
  const f = SCORE_FIELDS.find((x) => x.field === field)!;
  const day = period === "day" && f.hasDay ? "_day" : "";
  return { score: field + day, completeness: f.completeness + day };
}

// Purple–green diverging ramp (ColorBrewer PRGn ends), readable with the common colour-vision
// deficiencies and on a light basemap. Low = purple, high = green.
export const RAMP: [number, string][] = [
  [0, "#762a83"],
  [40, "#af8dc3"],
  [60, "#7fbf7b"],
  [100, "#1b7837"],
];
export const NO_DATA_COLOR = "#8c8c8c";

export function hasData(field: ScoreField, period: Period, threshold: number): ExpressionSpecification {
  const p = propsFor(field, period);
  return ["all",
    ["!=", ["get", p.score], null],
    [">=", ["coalesce", ["get", p.completeness], 0], threshold]];
}

export function colorExpression(field: ScoreField, period: Period): ExpressionSpecification {
  const p = propsFor(field, period);
  return ["interpolate", ["linear"], ["to-number", ["get", p.score]], ...RAMP.flat()] as unknown as ExpressionSpecification;
}

// Fields shown when a segment is inspected: [label, value field, label field]
export const DETAIL_ROWS: [string, string, string | null][] = [
  ["Mean distance to lamp (m)", "lamp_distance_raw", "lamp_distance_label"],
  ["Lamps within 20 m per 100 m", "lamp_density_raw", null],
  ["Commercial POIs within 75 m", "activity_raw", "activity_label"],
  ["Pedestrian infrastructure", "pedestrian_infrastructure_raw", "pedestrian_infrastructure_label"],
  ["Surface", "surface_raw", "surface_label"],
  ["Steps", "steps_raw", null],
  ["Slope, mean (%)", "slope_raw", "slope_label"],
  ["Slope, steepest 10 m (%)", "grade_max10_pct", null],
  ["Crossing type", "crossing_type_raw", "crossing_type_label"],
  ["Kerbs", "kerbs_raw", "kerbs_label"],
  ["Traffic exposure", "traffic_exposure_raw", "traffic_exposure_label"],
  ["Speed limit (km/h)", "maxspeed_raw", "maxspeed_label"],
  ["Lanes", "lanes_raw", "lanes_label"],
  ["Live trees per 100 m", "trees_raw", "trees_label"],
  ["Share near a park", "parks_raw", null],
  ["OSM lit (secondary)", "osm_lit", null],
];
