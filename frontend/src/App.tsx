import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Map as MlMap, Marker, NavigationControl, Popup,
  type ExpressionSpecification, type GeoJSONSource, type MapLayerMouseEvent, type MapMouseEvent, type StyleSpecification,
} from "maplibre-gl";
import { calculateRoutes, getBikeNetwork, getConfig, getGiraStations, getParishes, getSegmentDetail, getSegments, getSegmentsBbox, getFarFromLamps, giraTrip } from "./api";
import { colorExpression, DETAIL_ROWS, hasData, NO_DATA_COLOR, propsFor, RAMP, SCORE_FIELDS, type ScoreField } from "./segments";
import { clock, sunState, type SunState } from "./sun";
import type { AppConfig, Basemap, GiraInfo, GiraTrip, LonLat, ModeInfo, ParishStats, Period, Route, RouteResponse, RouteType, TravelMode } from "./types";

// Okabe–Ito colours: distinguishable with the common forms of colour blindness.
// Each route also gets its own dash pattern, so colour is never the only cue.
export const ROUTE_STYLE: Record<RouteType, { color: string; label: string; dash: number[] }> = {
  shortest: { color: "#0072B2", label: "Shortest", dash: [1] },
  best_score: { color: "#D55E00", label: "Best score", dash: [2, 1] },
  most_accessible: { color: "#009E73", label: "Most accessible", dash: [0.5, 1.5] },
};
const ROUTE_LAYERS = Object.keys(ROUTE_STYLE).map((t) => `route-${t}`);
const EMPTY: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

// Lamp-distance view ("distância à iluminação pública"): the only category marked is "sem candeeiros públicos
// próximos". Streets in it are thick dark orange; paths in parks, gardens and woodland in it are thinner and dashed in
// light blue, so the two are told apart without colour too.
const FAR_STREET = "#B35806";
const FAR_GREEN = "#56B4E9";
const NOTE_OUTLINE = "#3f007d"; // parishes to be confirmed (dark purple, distinct from the orange streets)
// Parish fill for the share of street length without nearby public lamps (sequential, light to dark purple).
const LIGHT_RAMP: [number, string][] = [[0, "#f2f0f7"], [0.05, "#cbc9e2"], [0.1, "#9e9ac8"], [0.15, "#6a51a3"]];

type LayerMode = "none" | "scores" | "lighting";

// Cycling network layer (v0.3): one colour and one line style per class, so colour is not the only cue. The colours
// (ColorBrewer Dark2) avoid the blue and vermillion of the routes drawn on top.
export const BIKE_CLASSES: { id: string; label: string; color: string; width: number; dash?: number[] }[] = [
  { id: "segregated", label: "Segregated track", color: "#1B9E77", width: 3.5 },
  { id: "shared_path", label: "Path shared with pedestrians", color: "#7570B3", width: 2.5, dash: [2, 1] },
  { id: "painted_lane", label: "Painted lane / contraflow", color: "#E7298A", width: 2.5, dash: [1, 1] },
  { id: "shared_calm", label: "Calm shared street (30+Bici, zona 30)", color: "#A6761D", width: 2 },
];

// GIRA trip (v0.3): walking parts dashed dark grey, the ride solid vermillion, each with a white casing; stations in
// service are filled blue circles, stations checked as out of service hollow grey circles (fill, not only colour).
const GIRA_WALK = "#222222";
const GIRA_BIKE = "#D55E00";
const GIRA_ON = "#0072B2";
const GIRA_OFF = "#8a8a8a";

function giraFeatures(t: GiraTrip | null): GeoJSON.FeatureCollection {
  if (!t || t.status !== "ok") return EMPTY;
  return { type: "FeatureCollection", features: t.parts.map((p, i) => ({
    type: "Feature", properties: { part: p.part, i }, geometry: p.geometry })) };
}

/** Stations closed now? (Lisbon time; closed from open_until to open_from, e.g. 02:00-06:00) */
function giraClosedNow(info: { open_from: string; open_until: string }): boolean {
  const now = new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Lisbon", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
    .format(new Date());
  return info.open_until < info.open_from ? now >= info.open_until && now < info.open_from
    : now >= info.open_until || now < info.open_from;
}

function routeFeatures(routes: Route[], selected: string | null): GeoJSON.FeatureCollection {
  return {
    type: "FeatureCollection",
    // A route reported as the same as another is not drawn as an alternative (unless it is selected).
    features: routes.filter((r) => !r.same_as || r.route_id === selected).map((r) => ({
      type: "Feature",
      properties: { route_id: r.route_id, route_type: r.route_type, selected: r.route_id === selected },
      geometry: r.geometry,
    })),
  };
}

function basemapStyle(b: Basemap): string | StyleSpecification {
  if (b.type === "style" && b.style_url) return b.style_url;
  return {
    version: 8,
    sources: { basemap: { type: "raster", tiles: [b.tile_url!], tileSize: 256, attribution: b.attribution, maxzoom: b.max_zoom } },
    layers: [{ id: "basemap", type: "raster", source: "basemap" }],
  };
}

/** (v0.3) Hybrid map: a raster (orthophotos) with only the label layers of a vector style on top, restyled as
 *  white text with a dark halo so they read on imagery. Falls back to the raster alone if the style cannot be read. */
async function hybridStyle(b: Basemap): Promise<StyleSpecification> {
  const base = basemapStyle(b) as StyleSpecification;
  if (!b.labels_style_url || !b.labels_layers?.length) return base;
  try {
    const res = await fetch(b.labels_style_url);
    if (!res.ok) return base;
    const vs = (await res.json()) as StyleSpecification;
    const keep = new Set(b.labels_layers);
    const layers = (vs.layers ?? []).filter((l) => keep.has(l.id) && l.type === "symbol" && "source" in l
      && !!vs.sources?.[(l as { source: string }).source]);
    if (!layers.length) return base;
    const sources: StyleSpecification["sources"] = { ...base.sources };
    for (const l of layers) {
      const sid = (l as { source: string }).source;
      sources[sid] = { ...(vs.sources[sid] as object), attribution: b.labels_attribution ?? "" } as StyleSpecification["sources"][string];
    }
    const labels = layers.map((l) => {
      const c = JSON.parse(JSON.stringify(l)) as StyleSpecification["layers"][number] & { paint?: Record<string, unknown> };
      c.paint = { ...(c.paint ?? {}), "text-color": "#ffffff", "text-halo-color": "rgba(0,0,0,0.85)", "text-halo-width": 1.6,
        "text-halo-blur": 0.4 };
      return c;
    });
    return { ...base, glyphs: vs.glyphs, sprite: vs.sprite, sources, layers: [...base.layers, ...labels] };
  } catch {
    return base;
  }
}

/** Point in polygon (ray casting), for clicks: origin and destination must lie in the study area. */
function ringContains(ring: number[][], x: number, y: number): boolean {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i], [xj, yj] = ring[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}
function contains(geom: GeoJSON.Polygon | GeoJSON.MultiPolygon, lon: number, lat: number): boolean {
  const polys = geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates;
  return polys.some((rings) => ringContains(rings[0], lon, lat) && !rings.slice(1).some((h) => ringContains(h, lon, lat)));
}

const OVERLAY_SOURCES = ["network-area", "boundary", "parishes", "segments", "far", "bike-network", "routes",
  "gira-stations", "gira-trip"];
const GIRA_STATION_LAYERS = ["gira-stations-off", "gira-stations-on"];
const OVERLAY_LAYERS = ["parishes-fill", "parishes-line", "parishes-note", "network-area-line", "boundary-line",
  "segments-casing", "segments-nodata", "segments-scored", "far-green", "far-street-casing", "far-street",
  "bike-network-casing", ...BIKE_CLASSES.map((c) => `bike-network-${c.id}`),
  "routes-outer", "routes-casing", ...ROUTE_LAYERS,
  ...GIRA_STATION_LAYERS, "gira-casing", "gira-bike", "gira-walk"];

/** Our own sources and layers, added once on the first style load. Theme switches carry them over
 *  to the new style with setStyle's transformStyle (see the theme effect). */
function addOverlays(m: MlMap, cfg: AppConfig) {
  if (m.getSource("boundary")) return;
  const sa = cfg.study_area;
  m.addSource("parishes", { type: "geojson", data: EMPTY });
  m.addLayer({ id: "parishes-fill", type: "fill", source: "parishes", layout: { visibility: "none" },
    paint: { "fill-color": "#ccc", "fill-opacity": 0.6 } });
  m.addLayer({ id: "parishes-line", type: "line", source: "parishes", paint: { "line-color": "#555", "line-width": 0.8 } });
  // parishes whose lighting figures are to be confirmed (possible inventory gap): thick dashed outline
  m.addLayer({ id: "parishes-note", type: "line", source: "parishes", layout: { visibility: "none" },
    filter: ["!=", ["get", "lighting_note"], null],
    paint: { "line-color": NOTE_OUTLINE, "line-width": 3.5, "line-dasharray": [1.5, 1] } });
  if (sa.network_area) {
    m.addSource("network-area", { type: "geojson", data: { type: "Feature", properties: {}, geometry: sa.network_area } });
    m.addLayer({ id: "network-area-line", type: "line", source: "network-area", paint: { "line-color": "#777", "line-width": 1, "line-dasharray": [1, 2] } });
  }
  m.addSource("boundary", { type: "geojson", data: { type: "Feature", properties: {}, geometry: sa.boundary } });
  m.addLayer({ id: "boundary-line", type: "line", source: "boundary", paint: { "line-color": "#222", "line-width": 2, "line-dasharray": [3, 2] } });

  m.addSource("segments", { type: "geojson", data: EMPTY });
  m.addLayer({ id: "segments-casing", type: "line", source: "segments", layout: { visibility: "none", "line-cap": "round" },
    paint: { "line-color": "#111", "line-width": ["interpolate", ["linear"], ["zoom"], 13, 3.5, 17, 8] } });
  m.addLayer({ id: "segments-nodata", type: "line", source: "segments", layout: { visibility: "none" },
    paint: { "line-color": NO_DATA_COLOR, "line-width": 2, "line-dasharray": [1, 1.5] } });
  m.addLayer({ id: "segments-scored", type: "line", source: "segments", layout: { visibility: "none", "line-cap": "round" },
    paint: { "line-color": NO_DATA_COLOR, "line-width": ["interpolate", ["linear"], ["zoom"], 13, 1.5, 17, 5] } });

  m.addSource("far", { type: "geojson", data: EMPTY });
  m.addLayer({ id: "far-green", type: "line", source: "far", layout: { visibility: "none" },
    filter: ["==", ["get", "setting"], "green_area_path"],
    paint: { "line-color": FAR_GREEN, "line-width": ["interpolate", ["linear"], ["zoom"], 11, 0.8, 17, 3], "line-dasharray": [2, 1.5] } });
  m.addLayer({ id: "far-street-casing", type: "line", source: "far", layout: { visibility: "none", "line-cap": "round" },
    filter: ["==", ["get", "setting"], "street"],
    paint: { "line-color": "#fff", "line-width": ["interpolate", ["linear"], ["zoom"], 11, 2.6, 17, 9] } });
  m.addLayer({ id: "far-street", type: "line", source: "far", layout: { visibility: "none", "line-cap": "round" },
    filter: ["==", ["get", "setting"], "street"],
    paint: { "line-color": FAR_STREET, "line-width": ["interpolate", ["linear"], ["zoom"], 11, 1.4, 17, 6] } });

  // cycling network (v0.3): casing + one layer per class (dashes cannot be data-driven)
  m.addSource("bike-network", { type: "geojson", data: EMPTY });
  m.addLayer({ id: "bike-network-casing", type: "line", source: "bike-network", layout: { visibility: "none", "line-cap": "round" },
    paint: { "line-color": "#fff", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 2.5, 17, 7] } });
  for (const c of BIKE_CLASSES) {
    m.addLayer({ id: `bike-network-${c.id}`, type: "line", source: "bike-network", filter: ["==", ["get", "class"], c.id],
      layout: { visibility: "none", "line-cap": c.dash ? "butt" : "round" },
      paint: { "line-color": c.color, "line-opacity": 0.85, "line-width": ["interpolate", ["linear"], ["zoom"], 12, 0.5 * c.width, 17, 1.5 * c.width],
        ...(c.dash ? { "line-dasharray": c.dash } : {}) } });
  }

  m.addSource("routes", { type: "geojson", data: EMPTY });
  m.addLayer({ id: "routes-outer", type: "line", source: "routes", layout: { visibility: "none", "line-cap": "round", "line-join": "round" },
    paint: { "line-color": "#111", "line-width": ["case", ["get", "selected"], 13, 10] } });
  m.addLayer({ id: "routes-casing", type: "line", source: "routes", layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": "#fff", "line-width": ["case", ["get", "selected"], 10, 7] } });
  for (const [type, st] of Object.entries(ROUTE_STYLE)) {
    m.addLayer({
      id: `route-${type}`, type: "line", source: "routes", filter: ["==", ["get", "route_type"], type],
      layout: { "line-cap": "butt", "line-join": "round" },
      paint: { "line-color": st.color, "line-width": ["case", ["get", "selected"], 6, 4], "line-dasharray": st.dash },
    });
  }

  // GIRA (v0.3): all stations (optional layer, off by default) and the three parts of a trip
  m.addSource("gira-stations", { type: "geojson", data: EMPTY });
  m.addLayer({ id: "gira-stations-off", type: "circle", source: "gira-stations", filter: ["!", ["get", "in_service"]],
    layout: { visibility: "none" },
    paint: { "circle-color": "#ffffff", "circle-stroke-color": GIRA_OFF, "circle-stroke-width": 2.5,
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 11, 3.5, 16, 7] } });
  m.addLayer({ id: "gira-stations-on", type: "circle", source: "gira-stations", filter: ["get", "in_service"],
    layout: { visibility: "none" },
    paint: { "circle-color": GIRA_ON, "circle-stroke-color": "#ffffff", "circle-stroke-width": 1.5,
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 11, 3.5, 16, 7] } });
  m.addSource("gira-trip", { type: "geojson", data: EMPTY });
  m.addLayer({ id: "gira-casing", type: "line", source: "gira-trip", layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": "#fff", "line-width": ["case", ["==", ["get", "part"], "bike"], 10, 7] } });
  m.addLayer({ id: "gira-bike", type: "line", source: "gira-trip", filter: ["==", ["get", "part"], "bike"],
    layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": GIRA_BIKE, "line-width": 6 } });
  m.addLayer({ id: "gira-walk", type: "line", source: "gira-trip", filter: ["==", ["get", "part"], "walk"],
    layout: { "line-cap": "butt", "line-join": "round" },
    paint: { "line-color": GIRA_WALK, "line-width": 4, "line-dasharray": [1.2, 1] } });
}

type StyleLayer = StyleSpecification["layers"][number];

/** Our layer with the theme-dependent properties for an outline (satellite) theme or a plain one. */
function themed(l: StyleLayer, outline: boolean, showSegments: boolean): StyleLayer {
  const c = JSON.parse(JSON.stringify(l)) as StyleLayer & { layout?: Record<string, unknown>; paint?: Record<string, unknown> };
  c.layout = c.layout ?? {};
  c.paint = c.paint ?? {};
  if (c.id === "segments-casing") c.layout.visibility = outline && showSegments ? "visible" : "none";
  if (c.id === "routes-outer") c.layout.visibility = outline ? "visible" : "none";
  if (c.id === "boundary-line") c.paint["line-color"] = outline ? "#fff" : "#222";
  if (c.id === "parishes-line") c.paint["line-color"] = outline ? "#eee" : "#555";
  if (c.id === "network-area-line") c.paint["line-color"] = outline ? "#ddd" : "#777";
  if (c.id === "segments-nodata") c.paint["line-color"] = outline ? "#e0e0e0" : NO_DATA_COLOR;
  return c;
}

/** Property of the parish statistics for a score field and period. */
function parishProp(field: ScoreField, period: Period): string {
  return propsFor(field, period).score;
}

/** Range of a parish property, used to stretch the colour ramp: parish means differ by a few points only. */
function parishRange(fc: GeoJSON.FeatureCollection | null, prop: string): [number, number] {
  const v = (fc?.features ?? []).map((f) => Number(f.properties?.[prop])).filter((x) => Number.isFinite(x));
  if (!v.length) return [0, 100];
  const lo = Math.floor(Math.min(...v)), hi = Math.ceil(Math.max(...v));
  return hi > lo ? [lo, hi] : [lo, lo + 1];
}

function parishScoreFill(field: ScoreField, period: Period, range: [number, number]): ExpressionSpecification {
  const p = parishProp(field, period);
  const [lo, hi] = range;
  const stops = RAMP.flatMap(([v, c]) => [lo + ((hi - lo) * v) / 100, c]);
  return ["case", ["==", ["get", p], null], "#cccccc",
    ["interpolate", ["linear"], ["to-number", ["get", p]], ...stops]] as unknown as ExpressionSpecification;
}

function lightingFill(): ExpressionSpecification {
  return ["case", ["==", ["get", "no_lamps_street_share"], null], "#cccccc",
    ["interpolate", ["linear"], ["to-number", ["get", "no_lamps_street_share"]], ...LIGHT_RAMP.flat()]] as unknown as ExpressionSpecification;
}

type Inspected = Record<string, unknown> | null;
type View = { zoom: number; bounds: [number, number, number, number] };

export default function App() {
  const mapDiv = useRef<HTMLDivElement>(null);
  const map = useRef<MlMap | null>(null);
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [styleVersion, setStyleVersion] = useState(0); // bumps after every style load
  const [theme, setTheme] = useState<string | null>(null);
  const [period, setPeriod] = useState<Period>("night");
  // (v0.3) day or night chosen automatically from Lisbon's sunrise and sunset until the user picks one by hand
  const [periodAuto, setPeriodAuto] = useState(true);
  const [sun, setSun] = useState<SunState | null>(null);
  const [origin, setOrigin] = useState<LonLat | null>(null);
  const [destination, setDestination] = useState<LonLat | null>(null);
  const [result, setResult] = useState<RouteResponse | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [layerMode, setLayerMode] = useState<LayerMode>("none");
  const [showExperimental, setShowExperimental] = useState(false); // experimental layers are off by default
  const [scoreField, setScoreField] = useState<ScoreField>("overall_default");
  const [segments, setSegments] = useState<GeoJSON.FeatureCollection | null>(null);
  const [segmentsLoading, setSegmentsLoading] = useState(false);
  const [parishes, setParishes] = useState<GeoJSON.FeatureCollection | null>(null);
  const [far, setFar] = useState<GeoJSON.FeatureCollection | null>(null);
  const [farLoading, setFarLoading] = useState(false);
  const [view, setView] = useState<View | null>(null);
  const [inspectMode, setInspectMode] = useState(false);
  const [inspected, setInspected] = useState<Inspected>(null);
  // travel mode (v0.3): walking by default; the bicycle button switches to cycling and back
  const [mode, setMode] = useState<TravelMode>("walk");
  const [weightsByMode, setWeightsByMode] = useState<Record<string, Record<string, number>>>({});
  const weights = weightsByMode[mode] ?? null;
  const setWeights = useCallback((w: Record<string, number>) => setWeightsByMode((all) => ({ ...all, [mode]: w })), [mode]);
  const [debounced, setDebounced] = useState<{ mode: TravelMode; weights: Record<string, number> } | null>(null);
  const debouncedWeights = debounced && debounced.mode === mode ? debounced.weights : null;
  const [stepFree, setStepFree] = useState(false);
  const [showBikeNet, setShowBikeNet] = useState(false); // off by default (2026-11-30)
  const [bikeNet, setBikeNet] = useState<GeoJSON.FeatureCollection | null>(null);
  const [bikeNetLoading, setBikeNetLoading] = useState(false);
  // GIRA (v0.3, not validated): walk + shared bicycle + walk, from the cycling mode
  const [useGira, setUseGira] = useState(false);
  const [electricChoice, setElectricChoice] = useState<boolean | null>(null); // null -> the configured default
  const [gira, setGira] = useState<GiraTrip | null>(null);
  const [giraLoading, setGiraLoading] = useState(false);
  const [showStations, setShowStations] = useState(false); // optional layer, off by default
  const [stations, setStations] = useState<(GeoJSON.FeatureCollection & { data_date: string; attribution: string }) | null>(null);
  const giraInfo: GiraInfo | null = config?.gira?.available ? config.gira : null;
  const giraOn = mode === "bike" && useGira && !!giraInfo;
  const electric = electricChoice ?? giraInfo?.electric_default ?? true;
  const modeInfo: ModeInfo | undefined = config?.modes?.find((m) => m.id === mode);
  // (v0.3) linked hover between the elevation profile and the selected route: a fraction (0-1) of the route length
  const [hover, setHover] = useState<{ frac: number; from: "map" | "profile" } | null>(null);
  const selectedRoute = result?.routes.find((x) => x.route_id === selected) ?? null;
  const track = useMemo(() => routeTrack(selectedRoute), [selectedRoute]);
  const trackRef = useRef<RouteTrack | null>(null);
  trackRef.current = track;
  const hoverRef = useRef(hover);
  hoverRef.current = hover;
  const bikeAvailable = !!config?.modes?.some((m) => m.id === "bike");

  const bboxMode = !!config && config.segments_count != null && config.segments_count > config.segments_full_max;
  const minZoom = config?.segments_min_zoom ?? 15;
  const streetLevel = !bboxMode || (view?.zoom ?? 0) >= minZoom;
  const showSegments = layerMode === "scores" && streetLevel;
  const cityView = !!config?.has_parishes && layerMode !== "none" && (layerMode === "lighting" || !streetLevel);
  const scoreRange = useMemo(() => parishRange(parishes, parishProp(scoreField, period)), [parishes, scoreField, period]);

  const clickState = useRef<{ origin: LonLat | null; destination: LonLat | null }>({ origin: null, destination: null });
  const inspectRef = useRef(false);
  inspectRef.current = inspectMode && showSegments;
  const showSegmentsRef = useRef(false);
  showSegmentsRef.current = showSegments;
  const configRef = useRef<AppConfig | null>(null);
  configRef.current = config;
  const segmentsSet = useRef<GeoJSON.FeatureCollection | null>(null); // data last given to the map source
  const fetchedBbox = useRef<[number, number, number, number] | null>(null);

  useEffect(() => {
    getConfig()
      .then((c) => {
        setConfig(c); setTheme(c.basemap.provider);
        const w = Object.fromEntries(Object.entries(c.default_weights).map(([k, v]) => [k, Math.round(v * 100)]));
        const all: Record<string, Record<string, number>> = { walk: w };
        for (const mi of c.modes ?? []) if (mi.id !== "walk") all[mi.id] = Object.fromEntries(
          Object.entries(mi.default_weights).map(([k, v]) => [k, Math.round(v)]));
        setWeightsByMode(all); setDebounced({ mode: "walk", weights: w });
        if (c.has_parishes) getParishes().then(setParishes).catch((e: Error) => setError(`Could not load the parishes: ${e.message}`));
      })
      .catch((e: Error) => setError(`Could not load the configuration: ${e.message}`));
  }, []);

  // automatic day / night: re-evaluated every minute while the user has not chosen by hand
  useEffect(() => {
    if (!config || !periodAuto) return;
    const update = () => {
      const s = sunState(new Date(), config.study_area.center.lat, config.study_area.center.lon);
      setSun(s);
      setPeriod(s.night ? "night" : "day");
    };
    update();
    const t = setInterval(update, 60000);
    return () => clearInterval(t);
  }, [config, periodAuto]);

  const basemap = config?.basemaps.find((b) => b.id === theme) ?? config?.basemap ?? null;

  // --- map setup (once) ---
  useEffect(() => {
    if (!config || !mapDiv.current || map.current || !basemap) return;
    const m = new MlMap({
      container: mapDiv.current,
      style: basemapStyle(basemap),
      center: [config.study_area.center.lon, config.study_area.center.lat],
      zoom: 14,
      maxZoom: 20,
    });
    m.addControl(new NavigationControl({ showCompass: false }), "top-right");
    let first = true;
    const updateView = () => {
      const b = m.getBounds();
      setView({ zoom: m.getZoom(), bounds: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()] });
    };
    m.on("moveend", updateView);
    m.on("style.load", () => {
      addOverlays(m, config);
      if (first) {
        const [w, s, e, n] = config.study_area.bounds;
        m.fitBounds([[w, s], [e, n]], { padding: 24, duration: 0 });
        first = false;
        updateView();
      }
      setStyleVersion((v) => v + 1);
    });
    for (const id of ROUTE_LAYERS) {
      m.on("click", id, (ev: MapLayerMouseEvent) => {
        const rid = ev.features?.[0]?.properties?.route_id;
        if (rid && !inspectRef.current) setSelected(rid);
      });
      m.on("mouseenter", id, () => (m.getCanvas().style.cursor = "pointer"));
      m.on("mouseleave", id, () => (m.getCanvas().style.cursor = ""));
    }
    m.on("mousemove", (ev: MapMouseEvent) => {
      const tr = trackRef.current;
      if (!tr) return;
      const ids = ROUTE_LAYERS.filter((id) => m.getLayer(id));
      const r = 8;
      const near = ids.length && m.queryRenderedFeatures([[ev.point.x - r, ev.point.y - r], [ev.point.x + r, ev.point.y + r]], { layers: ids })
        .some((f) => f.properties?.route_id === tr.id);
      if (near) setHover({ frac: nearestFraction(m, tr, ev.point.x, ev.point.y), from: "map" });
      else if (hoverRef.current?.from === "map") setHover(null);
    });
    m.on("mouseout", () => { if (hoverRef.current?.from === "map") setHover(null); });
    // GIRA stations layer: name (and out-of-service note) on hover
    const stationPopup = new Popup({ closeButton: false, closeOnClick: false, offset: 10, className: "gira-popup" });
    for (const id of GIRA_STATION_LAYERS) {
      m.on("mousemove", id, (ev: MapLayerMouseEvent) => {
        const p = ev.features?.[0]?.properties;
        if (!p) return;
        const el = document.createElement("div");
        const b = document.createElement("strong");
        b.textContent = `GIRA ${p.id}`;
        el.append(b, document.createTextNode(` ${p.name}`));
        if (p.note) { const n = document.createElement("div"); n.className = "note"; n.textContent = String(p.note); el.append(n); }
        stationPopup.setLngLat(ev.lngLat).setDOMContent(el).addTo(m);
      });
      m.on("mouseleave", id, () => stationPopup.remove());
    }
    m.on("click", (ev: MapMouseEvent) => {
      if (inspectRef.current) {
        // Show the segment nearest to the click; a small box makes thin lines easy to hit on a phone.
        const r = 8;
        const hits = m.queryRenderedFeatures([[ev.point.x - r, ev.point.y - r], [ev.point.x + r, ev.point.y + r]],
          { layers: ["segments-scored", "segments-nodata"] });
        const id = hits[0]?.properties?.id;
        if (id === undefined || id === null) { setInspected(null); return; }
        setInspected({ loading: true });
        getSegmentDetail(Number(id)).then((p) => setInspected(p)).catch((e: Error) => { setInspected(null); setError(e.message); });
        return;
      }
      const routeLayers = ROUTE_LAYERS.filter((id) => m.getLayer(id));
      if (routeLayers.length && m.queryRenderedFeatures(ev.point, { layers: routeLayers }).length) return;
      const p = { lat: ev.lngLat.lat, lon: ev.lngLat.lng };
      const cfg = configRef.current;
      if (cfg && !contains(cfg.study_area.boundary, p.lon, p.lat)) {
        // Clicks are limited to the study area (the municipality for the lisboa profile); routes may still use the margin.
        setError(`Click inside ${cfg.study_area.name}: origin and destination must be in the study area `
          + `(routes may use paths up to ${cfg.study_area.network_buffer_m} m outside it).`);
        return;
      }
      const st = clickState.current;
      if (!st.origin || st.destination) {
        clickState.current = { origin: p, destination: null };
        setOrigin(p); setDestination(null); setResult(null); setSelected(null); setError(null);
      } else {
        clickState.current = { origin: st.origin, destination: p };
        setDestination(p); setError(null);
      }
    });
    map.current = m;
    if (import.meta.env.DEV) (window as unknown as { __map?: MlMap }).__map = m; // dev-only, for automated UI checks
    return () => { m.remove(); map.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config]);

  // --- theme switch ---
  const appliedTheme = useRef<string | null>(null);
  useEffect(() => {
    if (!map.current || !basemap || !theme) return;
    const initial = appliedTheme.current === null;
    if (initial && !basemap.labels_style_url) { appliedTheme.current = theme; return; } // initial style set at creation
    if (appliedTheme.current === theme) return;
    appliedTheme.current = theme;
    const m = map.current;
    const outline = !!basemap.outline_overlays;
    let cancelled = false;
    (basemap.labels_style_url ? hybridStyle(basemap) : Promise.resolve(basemapStyle(basemap))).then((style) => {
    if (cancelled || appliedTheme.current !== theme) return;
    const segVisible = showSegmentsRef.current;
    m.setStyle(style, {
      // Keep our sources (with their current data) and layers on top of the new basemap, with the
      // theme-dependent properties already set in the style itself (nothing left to patch after load).
      transformStyle: (prev, next) => {
        if (!prev) return next;
        const sources = { ...next.sources };
        for (const id of OVERLAY_SOURCES) if (prev.sources[id]) sources[id] = prev.sources[id];
        const ours = prev.layers.filter((l) => OVERLAY_LAYERS.includes(l.id)).map((l) => themed(l, outline, segVisible));
        return { ...next, sources, layers: [...next.layers.filter((l) => !OVERLAY_LAYERS.includes(l.id)), ...ours] };
      },
    });
    m.once("styledata", () => setStyleVersion((v) => v + 1));
    });
    return () => { cancelled = true; };
  }, [theme, basemap]);

  // --- segments data: the whole network (small profiles) or the visible box from the minimum zoom ---
  useEffect(() => {
    if (!styleVersion || layerMode !== "scores" || !config) return;
    if (!bboxMode) {
      if (segments || segmentsLoading) return;
      setSegmentsLoading(true);
      getSegments()
        .then(setSegments)
        .catch((e: Error) => { setError(`Could not load the scored segments: ${e.message}`); setLayerMode("none"); })
        .finally(() => setSegmentsLoading(false));
      return;
    }
    if (!view || view.zoom < minZoom) return;
    const [w, s, e, n] = view.bounds;
    const f = fetchedBbox.current;
    if (f && w >= f[0] && s >= f[1] && e <= f[2] && n <= f[3]) return; // still inside the last box fetched
    const dx = (e - w) * 0.3, dy = (n - s) * 0.3; // fetch a margin around the view so small pans need no request
    const box: [number, number, number, number] = [w - dx, s - dy, e + dx, n + dy];
    const ctrl = new AbortController();
    setSegmentsLoading(true);
    getSegmentsBbox(box, view.zoom, ctrl.signal)
      .then((fc) => { fetchedBbox.current = box; setSegments(fc); })
      .catch((err: Error) => { if (err.name !== "AbortError") setError(`Could not load the segments: ${err.message}`); })
      .finally(() => setSegmentsLoading(false));
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [styleVersion, layerMode, view, bboxMode, minZoom, config]);

  // --- segments without nearby public lamps (whole city, loaded once) ---
  useEffect(() => {
    if (layerMode !== "lighting" || far || farLoading || !config?.has_parishes || !config.lamp_indicator.show_category) return;
    setFarLoading(true);
    getFarFromLamps().then(setFar).catch((e: Error) => setError(`Could not load the lamp-distance layer: ${e.message}`))
      .finally(() => setFarLoading(false));
  }, [layerMode, far, farLoading, config]);

  // --- apply overlay state (after every style load too) ---
  useEffect(() => {
    const m = map.current;
    if (!m || !styleVersion || !config || !m.getLayer("segments-scored")) return;
    const outline = !!basemap?.outline_overlays;
    if (segments && segmentsSet.current !== segments) { // only push features to the worker when they change
      (m.getSource("segments") as GeoJSONSource).setData(segments);
      segmentsSet.current = segments;
    }
    if (parishes) (m.getSource("parishes") as GeoJSONSource).setData(parishes);
    if (far) (m.getSource("far") as GeoJSONSource).setData(far);
    const setLayout = (id: string, v: boolean) => {
      const val = v ? "visible" : "none";
      if (m.getLayer(id) && m.getLayoutProperty(id, "visibility") !== val) m.setLayoutProperty(id, "visibility", val);
    };
    setLayout("segments-scored", showSegments);
    setLayout("segments-nodata", showSegments);
    setLayout("segments-casing", showSegments && outline);
    setLayout("routes-outer", outline);
    const lighting = layerMode === "lighting" && config.lamp_indicator.show_category;
    setLayout("far-street", lighting);
    setLayout("far-street-casing", lighting && !outline);
    setLayout("far-green", lighting);
    setLayout("parishes-note", lighting);
    setLayout("parishes-fill", cityView && (layerMode !== "lighting" || lighting) && !(lighting && (view?.zoom ?? 0) >= minZoom));
    setLayout("parishes-line", !!config.has_parishes);
    m.setPaintProperty("parishes-fill", "fill-color", lighting ? lightingFill() : parishScoreFill(scoreField, period, scoreRange));
    m.setPaintProperty("parishes-fill", "fill-opacity", lighting ? 0.45 : 0.6);
    const ok = hasData(scoreField, period, config.completeness_threshold);
    m.setFilter("segments-scored", ok);
    m.setFilter("segments-nodata", ["!", ok]);
    m.setPaintProperty("segments-scored", "line-color", colorExpression(scoreField, period));
    m.setPaintProperty("segments-nodata", "line-color", outline ? "#e0e0e0" : NO_DATA_COLOR);
    m.setPaintProperty("boundary-line", "line-color", outline ? "#fff" : "#222");
    m.setPaintProperty("parishes-line", "line-color", outline ? "#eee" : "#555");
    if (m.getLayer("network-area-line")) m.setPaintProperty("network-area-line", "line-color", outline ? "#ddd" : "#777");
    if (!showSegments) setInspected(null);
  }, [styleVersion, showSegments, layerMode, cityView, scoreField, period, segments, parishes, far, config, basemap, view, minZoom, scoreRange]);

  // --- weights: recalculate 400 ms after the last slider change ---
  const lastMode = useRef<TravelMode>("walk");
  useEffect(() => {
    if (!weights) return;
    // a mode switch recalculates at once; slider changes wait 400 ms after the last move
    const delay = lastMode.current !== mode ? 0 : 400;
    lastMode.current = mode;
    const t = setTimeout(() => setDebounced({ mode, weights }), delay);
    return () => clearTimeout(t);
  }, [weights, mode]);
  const weightsValid = !!debouncedWeights && Object.values(debouncedWeights).some((v) => v > 0);

  // --- route request ---
  useEffect(() => {
    if (giraOn) { setResult(null); return; } // a GIRA trip replaces the cycling routes (separate request below)
    if (!origin || !destination || !debouncedWeights) return;
    if (!weightsValid) { setError("At least one weight must be above 0."); return; }
    const ctrl = new AbortController();
    setLoading(true); setError(null);
    calculateRoutes(origin, destination, { period, weights: debouncedWeights, stepFree: mode === "walk" ? stepFree : undefined, mode }, ctrl.signal)
      .then((r) => { setResult(r); setSelected((s) => r.routes.find((x) => x.route_id === s)?.route_id ?? r.routes[1]?.route_id ?? r.routes[0]?.route_id ?? null); })
      .catch((e: Error) => { if (e.name !== "AbortError") { setResult(null); setError(e.message); } })
      .finally(() => setLoading(false));
    return () => ctrl.abort();
  }, [origin, destination, period, debouncedWeights, stepFree, weightsValid, mode, giraOn]);

  // --- GIRA trip request (v0.3) ---
  useEffect(() => {
    if (!giraOn || !origin || !destination || !debouncedWeights) { setGira(null); return; }
    if (!weightsValid) { setError("At least one weight must be above 0."); return; }
    const ctrl = new AbortController();
    setGiraLoading(true); setError(null);
    giraTrip(origin, destination, { electric, period, weights: debouncedWeights }, ctrl.signal)
      .then(setGira)
      .catch((e: Error) => { if (e.name !== "AbortError") { setGira(null); setError(e.message); } })
      .finally(() => setGiraLoading(false));
    return () => ctrl.abort();
  }, [giraOn, origin, destination, electric, period, debouncedWeights, weightsValid]);

  // --- GIRA stations layer (loaded once, when first shown) and the trip on the map ---
  useEffect(() => {
    if (mode !== "bike" || !showStations || stations || !giraInfo) return;
    getGiraStations().then(setStations).catch((e: Error) => setError(`Could not load the GIRA stations: ${e.message}`));
  }, [mode, showStations, stations, giraInfo]);
  useEffect(() => {
    const m = map.current;
    if (!m || !styleVersion || !m.getSource("gira-trip")) return;
    if (stations) (m.getSource("gira-stations") as GeoJSONSource).setData(stations);
    const vis = mode === "bike" && showStations ? "visible" : "none";
    for (const id of GIRA_STATION_LAYERS) if (m.getLayoutProperty(id, "visibility") !== vis) m.setLayoutProperty(id, "visibility", vis);
    (m.getSource("gira-trip") as GeoJSONSource).setData(giraOn ? giraFeatures(gira) : EMPTY);
  }, [styleVersion, stations, mode, showStations, gira, giraOn]);

  // --- cycling network layer (loaded once, when first shown) ---
  useEffect(() => {
    if (mode !== "bike" || !showBikeNet || bikeNet || bikeNetLoading || !bikeAvailable) return;
    setBikeNetLoading(true);
    getBikeNetwork().then(setBikeNet).catch((e: Error) => setError(`Could not load the cycling network: ${e.message}`))
      .finally(() => setBikeNetLoading(false));
  }, [mode, showBikeNet, bikeNet, bikeNetLoading, bikeAvailable]);
  useEffect(() => {
    const m = map.current;
    if (!m || !styleVersion || !m.getSource("bike-network")) return;
    if (bikeNet) (m.getSource("bike-network") as GeoJSONSource).setData(bikeNet);
    const vis = mode === "bike" && showBikeNet ? "visible" : "none";
    for (const id of ["bike-network-casing", ...BIKE_CLASSES.map((c) => `bike-network-${c.id}`)]) {
      if (m.getLayer(id) && m.getLayoutProperty(id, "visibility") !== vis) m.setLayoutProperty(id, "visibility", vis);
    }
  }, [styleVersion, bikeNet, mode, showBikeNet]);

  // --- markers and routes ---
  const markers = useRef<{ O?: Marker; D?: Marker; S?: Marker; E?: Marker }>({});
  useEffect(() => {
    const m = map.current;
    if (!m || !styleVersion || !m.getSource("routes")) return;
    const g = giraOn ? gira : null;
    const ok = g?.status === "ok";
    const pts = {
      O: g ? g.origin : result ? result.origin : origin,
      D: g ? g.destination : result ? result.destination : destination,
      S: ok ? g!.start_station : null, // GIRA start and end stations
      E: ok ? g!.end_station : null,
    };
    const labels = { O: "Origin", D: "Destination", S: "GIRA start station", E: "GIRA end station" };
    for (const role of ["O", "D", "S", "E"] as const) {
      const p = pts[role];
      if (!p) { markers.current[role]?.remove(); markers.current[role] = undefined; continue; }
      if (!markers.current[role]) {
        const el = document.createElement("div");
        el.className = role === "S" || role === "E" ? "marker marker-gira" : `marker marker-${role}`;
        el.textContent = role === "S" || role === "E" ? "G" : role;
        el.setAttribute("aria-label", labels[role]);
        markers.current[role] = new Marker({ element: el });
      }
      const el = markers.current[role]!.getElement();
      if (role === "S" || role === "E") el.title = `${labels[role]}: ${(p as { name: string }).name}`;
      markers.current[role]!.setLngLat([p.lon, p.lat]).addTo(m);
    }
    (m.getSource("routes") as GeoJSONSource).setData(result && !giraOn ? routeFeatures(result.routes, selected) : EMPTY);
  }, [styleVersion, origin, destination, result, selected, gira, giraOn]);

  // --- hover point on the map (from the profile or from the route itself) ---
  const hoverMarker = useRef<Marker | null>(null);
  useEffect(() => {
    const m = map.current;
    if (!m) return;
    if (!hover || !track || !selectedRoute) { hoverMarker.current?.remove(); return; }
    const [lon, lat] = pointAt(track, hover.frac);
    const prof = selectedRoute.elevation_profile;
    const z = prof && prof.length > 1 ? altitudeAt(prof, hover.frac) : null;
    if (!hoverMarker.current) {
      const el = document.createElement("div");
      el.className = "hover-marker";
      el.innerHTML = '<span class="hover-dot"></span><span class="hover-label"></span>';
      hoverMarker.current = new Marker({ element: el, anchor: "center" });
    }
    const label = hoverMarker.current.getElement().querySelector(".hover-label") as HTMLElement;
    // distances as in the profile (route length on the projected network) so both labels agree
    const total = prof && prof.length > 1 ? prof[prof.length - 1][0] : track.total;
    label.textContent = `${((hover.frac * total) / 1000).toFixed(2)} km${z == null ? "" : ` · ${Math.round(z)} m`}`;
    hoverMarker.current.setLngLat([lon, lat]).addTo(m);
  }, [hover, track, selectedRoute]);
  useEffect(() => { setHover(null); }, [selected, result]);

  const reset = useCallback(() => {
    clickState.current = { origin: null, destination: null };
    setOrigin(null); setDestination(null); setResult(null); setSelected(null); setError(null);
  }, []);

  const zoomTo = useCallback((z: number) => { map.current?.easeTo({ zoom: z }); }, []);

  const indicatorStatus = (parishes as unknown as { indicator_status?: string } | null)?.indicator_status ?? null;
  const parishRows = useMemo(
    () => (parishes?.features ?? []).map((f) => f.properties as ParishStats).sort((a, b) => a.parish.localeCompare(b.parish, "pt")),
    [parishes]);

  const instruction = inspectMode && showSegments
    ? "Inspection mode: click a segment to see its values."
    : !origin ? "Click the map to set the origin." : !destination ? "Click again to set the destination."
    : loading || giraLoading ? "Calculating…" : "Click the map to start a new route.";

  return (
    <div className="app">
      <div ref={mapDiv} className="map" aria-label="Map of the study area" />
      <aside className="panel">
        <header className="panel-head">
          <h1>SafePath <span className="tag">test v0.3</span></h1>
          <button onClick={reset} disabled={!origin && !destination}>Reset</button>
        </header>
        {config && <p className="area">{config.study_area.name}: clicks inside the boundary; routes may use a {config.study_area.network_buffer_m} m margin.</p>}

        {bikeAvailable && (
          <div className="mode-switch" role="group" aria-label="Travel mode">
            <button className={`mode-btn ${mode === "walk" ? "on" : ""}`} aria-pressed={mode === "walk"}
              onClick={() => setMode("walk")} title="Walking (default)">
              <WalkIcon /> <span>Walk</span>
            </button>
            <button className={`mode-btn ${mode === "bike" ? "on" : ""}`} aria-pressed={mode === "bike"}
              onClick={() => { if (mode !== "bike") { setLayerMode("none"); setInspectMode(false); } setMode(mode === "bike" ? "walk" : "bike"); }}
              title={mode === "bike" ? "Back to walking" : "Cycling routes (not validated)"}>
              <BikeIcon /> <span>Bicycle</span>
            </button>
            {mode === "bike" && <span className="badge warn-badge">não validado</span>}
          </div>
        )}
        {mode === "bike" && giraInfo && (
          <label className="toggle gira-toggle">
            <input type="checkbox" role="switch" checked={useGira} onChange={(e) => setUseGira(e.target.checked)} />
            <span><strong>Uso a GIRA</strong> <span className="muted">— walk to a station, ride a shared bicycle, walk from a station (not validated)</span></span>
          </label>
        )}
        <div className="controls">
          <div className="segmented" role="radiogroup" aria-label="Time of day">
            {(["day", "night"] as Period[]).map((p) => (
              <button key={p} role="radio" aria-checked={period === p} className={period === p ? "on" : ""} onClick={() => { setPeriodAuto(false); setPeriod(p); }}>
                {p === "day" ? "Day" : "Night"}
              </button>
            ))}
          </div>
          {config && config.basemaps.length > 1 && (
            <label className="inline">Map
              <select value={theme ?? ""} onChange={(e) => setTheme(e.target.value)}>
                {config.basemaps.map((b) => <option key={b.id} value={b.id}>{b.label}</option>)}
              </select>
            </label>
          )}
        </div>
        {periodAuto && sun && (
          <p className="period-auto" aria-live="polite">
            Chosen automatically: {sun.night ? "night" : "day"} in Lisbon now (sunrise {clock(sun.sunrise)}, sunset {clock(sun.sunset)}).
          </p>
        )}
        {!periodAuto && (
          <p className="period-auto">
            Chosen by hand. <button className="link" onClick={() => setPeriodAuto(true)}>Back to automatic</button>
          </p>
        )}
        <p className="period-note">{period === "day"
          ? "Day: paths in cemeteries are open."
          : "Night: paths in cemeteries are closed and left out of routes."}
          {" "}Public lighting is not used in the scores: it could not be validated.</p>

        {weights && (
          <WeightSliders weights={weights} onChange={setWeights} note={config?.weights_note ?? ""}
            stepFree={stepFree} onStepFree={setStepFree}
            labels={modeInfo ? modeInfo.dimensions.map((d) => [d.id, d.label] as [string, string]) : WEIGHT_LABELS}
            showStepFree={mode === "walk"} title={mode === "bike" ? "Cycling weights" : "Weights"} />
        )}

        <p className="instruction" aria-live="polite">{instruction}</p>
        {error && <p className="error" role="alert">{error}</p>}
        {(loading || giraLoading) && <p className="loading">{giraLoading ? "Calculating the GIRA trip…" : "Calculating routes…"}</p>}
        {giraOn && giraInfo && (
          <GiraCard trip={gira} info={giraInfo} electric={electric} onElectric={setElectricChoice}
            waiting={!origin || !destination} />
        )}
        {result?.routes.map((r) => (
          <RouteCard key={r.route_id} route={r} selected={r.route_id === selected} onSelect={() => setSelected(r.route_id)}
            modeInfo={config?.modes?.find((m) => m.id === (r.mode ?? "walk"))} />
        ))}
        {(() => {
          const r = result?.routes.find((x) => x.route_id === selected);
          return r?.elevation_profile && r.elevation_profile.length > 1
            ? <ElevationProfile route={r} hoverFrac={hover?.frac ?? null} onHover={(f) => setHover(f == null ? null : { frac: f, from: "profile" })} /> : null;
        })()}
        {mode === "bike" && bikeAvailable && (
          <section className="bike-net">
            <label className="toggle">
              <input type="checkbox" checked={showBikeNet} onChange={(e) => setShowBikeNet(e.target.checked)} />
              Show the cycling network
            </label>
            {showBikeNet && <BikeLegend loading={bikeNetLoading} />}
            {giraInfo && (
              <label className="toggle">
                <input type="checkbox" checked={showStations} onChange={(e) => setShowStations(e.target.checked)} />
                Show the GIRA stations
              </label>
            )}
            {giraInfo && showStations && <GiraLegend info={giraInfo} loading={!stations} />}
          </section>
        )}
        {result && (
          <p className="snap">
            Origin snapped {result.origin.snap_distance_m.toFixed(0)} m, destination {result.destination.snap_distance_m.toFixed(0)} m to the network.
          </p>
        )}

        {config?.segments_scored && mode === "walk" && (
          <section className="layer-box">
            <div className="segmented wide-seg" role="radiogroup" aria-label="Map layer">
              {([["none", "Routes only"], ["scores", "Scores"], ...(config.has_parishes && showExperimental ? [["lighting", "Iluminação (experimental)"]] : [])] as [LayerMode, string][]).map(([k, label]) => (
                <button key={k} role="radio" aria-checked={layerMode === k} className={layerMode === k ? "on" : ""} onClick={() => setLayerMode(k)}>
                  {label}
                </button>
              ))}
            </div>

            {config.has_parishes && (
              <label className="toggle small">
                <input type="checkbox" checked={showExperimental}
                  onChange={(e) => { setShowExperimental(e.target.checked); if (!e.target.checked && layerMode === "lighting") setLayerMode("none"); }} />
                Show experimental layers (not validated)
              </label>
            )}

            {layerMode === "scores" && (
              <>
                <label className="field">Colour by
                  <select value={scoreField} onChange={(e) => setScoreField(e.target.value as ScoreField)}>
                    {SCORE_FIELDS.map((f) => <option key={f.field} value={f.field}>{f.label}{f.hasDay ? ` (${period})` : ""}</option>)}
                  </select>
                </label>
                <Legend threshold={config.completeness_threshold} city={cityView} range={cityView ? scoreRange : undefined} />
                {bboxMode && !streetLevel && (
                  <p className="muted small">City view: mean score by parish (length-weighted). Segments appear from zoom {minZoom}
                    {" "}<button className="link" onClick={() => zoomTo(minZoom)}>zoom in</button>.</p>
                )}
                {segmentsLoading && <p className="muted small">Loading segments…</p>}
                {showSegments && (
                  <>
                    <label className="toggle">
                      <input type="checkbox" checked={inspectMode} onChange={(e) => setInspectMode(e.target.checked)} />
                      Inspect segments (clicks show details instead of setting points)
                    </label>
                    {inspectMode && (inspected ? <SegmentDetails p={inspected} period={period} /> : <p className="muted">No segment selected: click on or next to a coloured line.</p>)}
                  </>
                )}
                {cityView && <ParishScoreTable rows={parishRows} field={scoreField} period={period} />}
              </>
            )}

            {layerMode === "lighting" && config.has_parishes && (
              <>
                {indicatorStatus && <p className="validation-note" role="note">{indicatorStatus}</p>}
                {config.lamp_indicator.show_category ? (
                  <>
                    <LightingLegend ind={config.lamp_indicator} anyNote={parishRows.some((r) => !!r.lighting_note)} />
                    {farLoading && <p className="muted small">Loading the lamp-distance layer…</p>}
                    <ParishLightingTable rows={parishRows} category={config.lamp_indicator.category} />
                  </>
                ) : (
                  <LampDistanceDescription name={config.lamp_indicator.name} rows={parishRows} />
                )}
              </>
            )}
          </section>
        )}

        <p className="disclaimer">
          {config?.disclaimer ?? "Scores depend on the chosen weights and on available data, and do not guarantee personal safety."}
          {config && ` ${config.weights_note}`}
        </p>
      </aside>
    </div>
  );
}

const WEIGHT_LABELS: [string, string][] = [
  ["perceived_safety", "Perceived safety"], ["accessibility", "Accessibility"],
  ["road_safety", "Road safety"], ["comfort", "Environmental comfort"],
];

function WeightSliders({ weights, onChange, note, stepFree, onStepFree, labels, showStepFree, title }: {
  weights: Record<string, number>; onChange: (w: Record<string, number>) => void; note: string;
  stepFree: boolean; onStepFree: (v: boolean) => void;
  labels: [string, string][]; showStepFree: boolean; title: string;
}) {
  const total = labels.reduce((a, [k]) => a + (weights[k] ?? 0), 0);
  return (
    <details className="weights" open>
      <summary>{title} {total > 0 ? "" : "(at least one must be above 0)"}</summary>
      {labels.map(([k, label]) => (
        <label key={k} className="slider">
          <span>{label}</span>
          <input type="range" min={0} max={100} step={5} value={weights[k] ?? 0}
            onChange={(e) => onChange({ ...weights, [k]: Number(e.target.value) })} />
          <output>{total > 0 ? `${Math.round(((weights[k] ?? 0) / total) * 100)}%` : "—"}</output>
        </label>
      ))}
      <p className="muted small">Shown as shares after renormalization; 0 removes a dimension. {note}</p>
      {showStepFree && (
        <label className="toggle">
          <input type="checkbox" checked={stepFree} onChange={(e) => onStepFree(e.target.checked)} />
          Step-free (exclude steps from the most-accessible route)
        </label>
      )}
    </details>
  );
}

function Legend({ threshold, city, range }: { threshold: number; city: boolean; range?: [number, number] }) {
  const gradient = `linear-gradient(to right, ${RAMP.map(([v, c]) => `${c} ${v}%`).join(", ")})`;
  const [lo, hi] = range ?? [0, 100];
  return (
    <div className="legend" aria-label="Score colour legend">
      <div className="legend-bar" style={{ background: gradient }} />
      <div className="legend-scale"><span>{lo}</span><span>{Math.round((lo + hi) / 2)}</span><span>{hi}</span></div>
      {range && <p className="muted small">Colours stretched to the range of the parish means ({lo}–{hi}); differences between parishes are small.</p>}
      {!city && (
        <div className="legend-nodata">
          <svg width="28" height="6" aria-hidden="true"><line x1="0" y1="3" x2="28" y2="3" stroke={NO_DATA_COLOR} strokeWidth="2" strokeDasharray="2 3" /></svg>
          No score or completeness below {Math.round(threshold * 100)}%
        </div>
      )}
    </div>
  );
}

function LightingLegend({ ind, anyNote }: { ind: AppConfig["lamp_indicator"]; anyNote: boolean }) {
  const gradient = `linear-gradient(to right, ${LIGHT_RAMP.map(([v, c]) => `${c} ${(v / 0.15) * 100}%`).join(", ")})`;
  const cat = ind.category.charAt(0).toUpperCase() + ind.category.slice(1);
  return (
    <div className="legend" aria-label="Lamp distance legend">
      <p className="legend-title"><strong>{ind.name.charAt(0).toUpperCase() + ind.name.slice(1)}</strong></p>
      <div className="legend-row">
        <svg width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4" stroke={FAR_STREET} strokeWidth="5" /></svg>
        <span><strong>{cat}</strong>: mean distance to the nearest public lamp of the inventory &gt; {ind.far_threshold_m} m (street)</span>
      </div>
      <div className="legend-row">
        <svg width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4" stroke={FAR_GREEN} strokeWidth="2" strokeDasharray="5 3" /></svg>
        <span>{cat}: path in a park, garden or woodland</span>
      </div>
      <p className="muted small">Other segments are not marked: closer lamps do not show that a sidewalk is well lit.</p>
      {anyNote && (
        <div className="legend-row">
          <svg width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4" stroke={NOTE_OUTLINE} strokeWidth="3.5" strokeDasharray="5 3" /></svg>
          <span>Parish to be confirmed (possible gap in the lighting inventory)</span>
        </div>
      )}
      <p className="muted small">Parish fill (below zoom 15): share of street length {ind.category}, 0% to 15%+.</p>
      <div className="legend-bar" style={{ background: gradient }} />
      <p className="muted small">Public lighting from the CML inventory (2020). Not shown (unavailable): outside the
        municipality, and where no CML lamp is near in areas whose lighting the municipality does not manage (port,
        airport, campuses, religious and military grounds). Cemeteries close at night: lighting does not apply there and
        night routes avoid them. The inventory does not tell road lighting from sidewalk
        lighting, nor covers underpasses; shop windows and private lighting are not included.</p>
    </div>
  );
}

function ParishScoreTable({ rows, field, period }: { rows: ParishStats[]; field: ScoreField; period: Period }) {
  const p = propsFor(field, period);
  return (
    <div className="details">
      <table>
        <thead><tr><th>Parish</th><th>Score</th><th>Compl.</th><th /></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.parish} title={r.warning ?? undefined}>
              <td>{r.parish}</td>
              <td>{r[p.score] == null ? "—" : Math.round(Number(r[p.score]))}</td>
              <td>{pct(r[p.completeness])}</td>
              <td className="warn-cell">{r.warning ? "⚠" : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">⚠ low data completeness (below 65% in at least one dimension): treat the scores with caution.</p>
    </div>
  );
}

/** The indicator as a description of the data only (no category on the map): it was not validated. */
function LampDistanceDescription({ name, rows }: { name: string; rows: ParishStats[] }) {
  return (
    <div className="details">
      <p className="legend-title"><strong>{name.charAt(0).toUpperCase() + name.slice(1)}</strong></p>
      <p className="muted small">Description of the data only. Three manual checks in Street View found no relation
        between the distance to the nearest lamp of the 2020 inventory and the light on the sidewalk, so no street is
        marked on the map. The distance of each segment is shown with <em>Inspect segments</em>.</p>
      <table>
        <caption className="muted small">Streets: median distance to the nearest CML lamp (length-weighted)</caption>
        <thead><tr><th>Parish</th><th>Median distance</th><th>Street length with data</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.parish}>
              <td>{r.parish}</td>
              <td>{r.median_lamp_distance_m == null ? "—" : `${Math.round(r.median_lamp_distance_m)} m`}</td>
              <td>{pct(r.lamp_data_street_share)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ParishLightingTable({ rows, category }: { rows: ParishStats[]; category: string }) {
  return (
    <div className="details">
      <table>
        <caption className="muted small">Share of length {category}</caption>
        <thead><tr><th>Parish</th><th>Streets</th><th>Green-area paths</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.parish}>
              <td>{r.parish}{r.lighting_note && <div className="note">{r.lighting_note}</div>}</td>
              <td>{pct(r.no_lamps_street_share)} <span className="muted">of {r.street_km} km</span></td>
              <td>{pct(r.no_lamps_green_share)} <span className="muted">of {r.green_km} km</span></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function fmt(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(2);
  return String(v);
}

function pct(v: unknown): string {
  return v == null ? "—" : `${Math.round(Number(v) * 100)}%`;
}

function SegmentDetails({ p, period }: { p: Record<string, unknown>; period: Period }) {
  if (p.loading) return <p className="muted">Loading the segment…</p>;
  const dims: [string, string][] = [["Perceived safety", "perceived_safety"], ["Accessibility", "accessibility"],
    ["Road safety", "road_safety"], ["Comfort", "comfort"]];
  const key = (d: string, what: string) => (period === "day" && d === "perceived_safety" ? `${d}_${what}_day` : `${d}_${what}`);
  const ov = propsFor("overall_default", period);
  return (
    <div className="details">
      <strong>{fmt(p.name) !== "—" ? fmt(p.name) : fmt(p.highway)}</strong> <span className="muted">({fmt(p.highway)}, {fmt(p.length_m)} m{p.parish ? `, ${fmt(p.parish)}` : ""})</span>
      <p className="muted">Overall ({period}, default weights): {p[ov.score] == null ? "—" : Math.round(Number(p[ov.score]))}</p>
      <table>
        <thead><tr><th>Dimension</th><th>Score</th><th>Compl.</th><th>Observed</th></tr></thead>
        <tbody>
          {dims.map(([label, d]) => (
            <tr key={d}><td>{label}</td><td>{p[key(d, "score")] == null ? "—" : Math.round(Number(p[key(d, "score")]))}</td>
              <td>{pct(p[key(d, "completeness")])}</td><td>{pct(p[key(d, "observed_share")])}</td></tr>
          ))}
        </tbody>
      </table>
      <table>
        <thead><tr><th>Variable</th><th>Value</th><th>Label</th></tr></thead>
        <tbody>
          {DETAIL_ROWS.map(([label, f, lf]) => (
            <tr key={f}><td>{label}{f.startsWith("lamp_") ? " (not in the score: not validated)" : ""}</td><td>{fmt(p[f])}</td><td className="muted">{lf ? fmt(p[lf]) : ""}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function fmtScore(v: number | null): string {
  return v === null ? "—" : v.toFixed(0);
}

function RouteCard({ route, selected, onSelect, modeInfo }: { route: Route; selected: boolean; onSelect: () => void; modeInfo?: ModeInfo }) {
  if (route.mode === "bike" && route.cycling) return <BikeRouteCard route={route} selected={selected} onSelect={onSelect} modeInfo={modeInfo} />;
  const st = ROUTE_STYLE[route.route_type];
  const unavailable = new Set(route.unavailable_dimensions);
  const dimScore = (id: string, v: number | null) => (unavailable.has(id) ? "unavailable" : fmtScore(v));
  return (
    <button className={`card ${selected ? "selected" : ""}`} onClick={onSelect} aria-pressed={selected}
      style={{ borderLeftColor: st.color }}>
      <div className="card-title">
        <svg width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4" stroke={st.color} strokeWidth="4"
          strokeDasharray={st.dash.length > 1 ? st.dash.map((d) => d * 4).join(" ") : undefined} /></svg>
        <strong>{st.label}</strong>
        {route.same_as && (
          <span className="badge">
            {route.same_reason === "small_gain"
              ? `same as ${ROUTE_STYLE[route.same_as].label.toLowerCase()} (gain too small)`
              : `same corridor as ${ROUTE_STYLE[route.same_as].label.toLowerCase()}`}
          </span>
        )}
      </div>
      {route.route_type !== "shortest" && route.comparison.extra_m !== undefined && (
        <p className="compare">
          vs shortest: {route.comparison.extra_m >= 0 ? "+" : ""}{route.comparison.extra_m.toFixed(0)} m
          ({(route.comparison.extra_pct ?? 0) >= 0 ? "+" : ""}{(route.comparison.extra_pct ?? 0).toFixed(0)}%)
          {route.comparison.overall_gain != null && <>, score {route.comparison.overall_gain >= 0 ? "+" : ""}{route.comparison.overall_gain.toFixed(0)}</>}
        </p>
      )}
      <dl className="stats">
        <div><dt>Distance</dt><dd>{(route.distance_m / 1000).toFixed(2)} km</dd></div>
        <div><dt>Duration</dt><dd>{route.duration_min.toFixed(0)} min</dd></div>
        <div><dt>Detour</dt><dd>×{route.detour_ratio.toFixed(2)}</dd></div>
        <div><dt>Completeness</dt><dd>{route.data_completeness === null ? "—" : `${Math.round(route.data_completeness * 100)}%`}</dd></div>
        <div className="wide"><dt>Overall score</dt><dd>{route.overall_score === null ? "insufficient data" : route.overall_score.toFixed(0)}</dd></div>
        <div><dt>Perceived safety</dt><dd>{dimScore("perceived_safety", route.perceived_safety_score)}</dd></div>
        <div><dt>Accessibility</dt><dd>{dimScore("accessibility", route.accessibility_score)}</dd></div>
        <div><dt>Road safety</dt><dd>{dimScore("road_safety", route.road_safety_score)}</dd></div>
        <div><dt>Comfort</dt><dd>{dimScore("comfort", route.comfort_score)}</dd></div>
      </dl>
      {route.warnings.length > 0 && (
        <ul className="warnings">{route.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
      )}
      <p className="explanation">{route.explanation}</p>
    </button>
  );
}

const mins = (v: number) => `${v.toFixed(0)} min`;

/** (v0.3) GIRA trip card: the three parts, the stations, the "worth it" verdict, the bicycle type and the warnings. */
function GiraCard({ trip, info, electric, onElectric, waiting }: {
  trip: GiraTrip | null; info: GiraInfo; electric: boolean; onElectric: (v: boolean) => void; waiting: boolean;
}) {
  const closed = giraClosedNow(info);
  const ok = trip?.status === "ok";
  return (
    <section className="card gira-card" style={{ borderLeftColor: GIRA_BIKE }} aria-label="GIRA trip">
      <div className="card-title">
        <strong>GIRA</strong><span className="muted small">walk + shared bicycle + walk</span>
        <span className="badge warn-badge">não validado</span>
      </div>
      <div className="segmented gira-type" role="radiogroup" aria-label="GIRA bicycle">
        <button role="radio" aria-checked={electric} className={electric ? "on" : ""} onClick={() => onElectric(true)}>Elétrica</button>
        <button role="radio" aria-checked={!electric} className={!electric ? "on" : ""} onClick={() => onElectric(false)}>Clássica</button>
      </div>
      {waiting && <p className="muted small">Set the origin and the destination on the map.</p>}
      {trip && ok && (
        <>
          <p className={`gira-verdict ${trip.worth ? "yes" : "no"}`}>
            {trip.worth
              ? `Worth it: saves ${mins(trip.saving_min)} (${Math.round(trip.saving_share * 100)}%) against walking the whole way.`
              : "Not worth using GIRA for this trip: walk."}
          </p>
          <p className="gira-stations">
            <span className="gira-g" aria-hidden="true">G</span> <strong>{trip.start_station!.name}</strong>
            {" → "}<span className="gira-g" aria-hidden="true">G</span> <strong>{trip.end_station!.name}</strong>
          </p>
          <dl className="stats">
            <div className="wide"><dt><LineSwatch color={GIRA_WALK} dash /> Walking (to and from the stations)</dt>
              <dd>{mins(trip.walk_min)} · {trip.walk_m.toFixed(0)} m</dd></div>
            <div className="wide"><dt><LineSwatch color={GIRA_BIKE} /> GIRA bicycle ({electric ? "elétrica" : "clássica"})</dt>
              <dd>{mins(trip.bike_min)} · {(trip.bike_m / 1000).toFixed(1)} km</dd></div>
            <div className="wide"><dt>Taking and returning the bicycle</dt><dd>{mins(trip.dock_min)}</dd></div>
            <div className="wide"><dt>Total with GIRA</dt><dd>{mins(trip.total_min)}</dd></div>
            <div className="wide"><dt>Walking the whole way</dt><dd>{mins(trip.walking_only_min)} · {(trip.walking_only_m / 1000).toFixed(1)} km</dd></div>
          </dl>
          <p className="muted small">The walk includes {trip.link_m.toFixed(0)} m between the stations and the streets.</p>
          {!trip.worth && <p className="explanation">{trip.reason}</p>}
        </>
      )}
      {trip && !ok && (
        <>
          <p className="gira-verdict no">{trip.status === "no_station" ? "No GIRA station near enough: walk or ride your own bicycle."
            : trip.status === "same_station" ? "Not worth using GIRA: walk." : "No GIRA trip found."}</p>
          <p className="explanation">{trip.reason}</p>
          <p className="muted small">Walking the whole way: {mins(trip.walking_only_min)} ({(trip.walking_only_m / 1000).toFixed(1)} km).</p>
        </>
      )}
      <ul className="warnings">
        {closed && <li><strong>GIRA stations are closed now</strong> ({info.open_until}–{info.open_from}).</li>}
        <li>{info.availability_note}</li>
        <li>Stations closed from {info.open_until} to {info.open_from}.</li>
        <li>Station locations: data of {info.data_date} ({info.in_service} stations in service).</li>
      </ul>
      <p className="muted small">{info.attribution}. Walking minutes weigh double in the choice of stations; worth it only if
        it saves at least {trip?.min_saving_min ?? 3} min and {Math.round((trip?.min_saving_share ?? 0.15) * 100)}% of the walking time.</p>
    </section>
  );
}

function LineSwatch({ color, dash }: { color: string; dash?: boolean }) {
  return (
    <svg width="22" height="8" aria-hidden="true" style={{ verticalAlign: "middle" }}>
      <line x1="0" y1="4" x2="22" y2="4" stroke={color} strokeWidth={dash ? 3 : 5} strokeDasharray={dash ? "4 3" : undefined} />
    </svg>
  );
}

function GiraLegend({ info, loading }: { info: GiraInfo; loading: boolean }) {
  return (
    <div className="legend" aria-label="GIRA stations legend">
      <div className="legend-row">
        <svg width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill={GIRA_ON} stroke="#fff" strokeWidth="1.5" /></svg>
        <span>Station in service ({info.in_service})</span>
      </div>
      <div className="legend-row">
        <svg width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="5.5" fill="#fff" stroke={GIRA_OFF} strokeWidth="2.5" /></svg>
        <span>Out of service, checked in the GIRA app ({info.count - info.in_service}); not used in trips</span>
      </div>
      <p className="muted small">Locations only, data of {info.data_date}. {info.availability_note} Stations closed from
        {" "}{info.open_until} to {info.open_from}. {info.attribution}.{loading ? " Loading…" : ""}</p>
    </div>
  );
}

function WalkIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="13" cy="4" r="2" /><path d="M10 22l2-7 3 3v4" /><path d="M7 12l3-4 4 2 2 3" /><path d="M10 8l-1 6" />
    </svg>
  );
}

function BikeIcon() {
  return (
    <svg width="20" height="18" viewBox="0 0 26 20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="5.5" cy="14" r="4.5" /><circle cx="20.5" cy="14" r="4.5" /><path d="M5.5 14l5-8h7l3 8" /><path d="M10.5 6l3 8h-8" /><path d="M8.5 3h4" /><path d="M17.5 6l-1-3h3" />
    </svg>
  );
}

function BikeLegend({ loading }: { loading: boolean }) {
  return (
    <div className="legend" aria-label="Cycling network legend">
      {BIKE_CLASSES.map((c) => (
        <div key={c.id} className="legend-row">
          <svg width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4" stroke={c.color} strokeWidth={c.width}
            strokeDasharray={c.dash ? c.dash.map((d) => d * c.width).join(" ") : undefined} /></svg>
          <span>{c.label}</span>
        </div>
      ))}
      <p className="muted small">CML "Rede Ciclável" and OpenStreetMap combined (not validated). Other streets are not cycling infrastructure.
        {loading ? " Loading…" : ""}</p>
    </div>
  );
}

const km = (v: number) => `${v.toFixed(1)} km`;

function BikeRouteCard({ route, selected, onSelect, modeInfo }: { route: Route; selected: boolean; onSelect: () => void; modeInfo?: ModeInfo }) {
  const st = ROUTE_STYLE[route.route_type];
  const c = route.cycling!;
  const dims = modeInfo?.dimensions ?? [];
  return (
    <button className={`card ${selected ? "selected" : ""}`} onClick={onSelect} aria-pressed={selected}
      style={{ borderLeftColor: st.color }}>
      <div className="card-title">
        <svg width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4" stroke={st.color} strokeWidth="4"
          strokeDasharray={st.dash.length > 1 ? st.dash.map((d) => d * 4).join(" ") : undefined} /></svg>
        <strong>{st.label}</strong>
        <span className="badge warn-badge">não validado</span>
        {route.same_as && (
          <span className="badge">
            {route.same_reason === "small_gain" ? "same as shortest (gain too small)" : "same corridor as shortest"}
          </span>
        )}
      </div>
      {route.route_type !== "shortest" && route.comparison.extra_m !== undefined && (
        <p className="compare">
          vs shortest: {route.comparison.extra_m >= 0 ? "+" : ""}{route.comparison.extra_m.toFixed(0)} m
          ({(route.comparison.extra_pct ?? 0) >= 0 ? "+" : ""}{(route.comparison.extra_pct ?? 0).toFixed(0)}%)
          {route.comparison.overall_gain != null && <>, score {route.comparison.overall_gain >= 0 ? "+" : ""}{route.comparison.overall_gain.toFixed(0)}</>}
        </p>
      )}
      <dl className="stats">
        <div><dt>Distance</dt><dd>{(route.distance_m / 1000).toFixed(2)} km</dd></div>
        <div><dt>Time</dt><dd>{route.duration_min.toFixed(0)} min</dd></div>
        <div><dt>Climb</dt><dd>{c.climb_m == null ? "—" : `${c.climb_m.toFixed(0)} m`}</dd></div>
        <div><dt>Detour</dt><dd>×{route.detour_ratio.toFixed(2)}</dd></div>
        <div className="wide"><dt>Track, lane or calm street</dt><dd>{km(c.protected_or_calm_km)}</dd></div>
        <div className="wide"><dt>Main road, no infrastructure</dt><dd>{km(c.main_road_km)}</dd></div>
        <div className="wide"><dt>Calçada, setts or tram rails</dt><dd>{km(c.rough_or_tram_km)}</dd></div>
        {c.dismount_m > 0 && <div className="wide"><dt>Walking the bicycle</dt><dd>{c.dismount_m.toFixed(0)} m</dd></div>}
        <div className="wide"><dt>Overall score</dt><dd>{route.overall_score === null ? "insufficient data" : route.overall_score.toFixed(0)}</dd></div>
        {dims.map((d) => (
          <div key={d.id}><dt>{d.label}</dt><dd>{fmtScore(route.dimension_scores?.[d.id] ?? null)}</dd></div>
        ))}
      </dl>
      {route.warnings.length > 0 && (
        <ul className="warnings">{route.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
      )}
      <p className="explanation">{route.explanation}</p>
    </button>
  );
}

/** Altitude along the selected route (distance on the horizontal axis). */
function ElevationProfile({ route, hoverFrac, onHover }: { route: Route; hoverFrac: number | null; onHover: (f: number | null) => void }) {
  const pts = route.elevation_profile!;
  const svgRef = useRef<SVGSVGElement>(null);
  const W = 320, H = 120, padL = 34, padB = 18, padT = 8, padR = 8;
  const dMax = pts[pts.length - 1][0] || 1;
  const zs = pts.map((p) => p[1]);
  let zMin = Math.min(...zs), zMax = Math.max(...zs);
  if (zMax - zMin < 20) { const m = (zMax + zMin) / 2; zMin = m - 10; zMax = m + 10; } // flat routes stay flat
  const x = (d: number) => padL + (d / dMax) * (W - padL - padR);
  const y = (z: number) => padT + (1 - (z - zMin) / (zMax - zMin)) * (H - padT - padB);
  const line = pts.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`).join(" ");
  const area = `${line} L${x(dMax).toFixed(1)},${(H - padB).toFixed(1)} L${x(0).toFixed(1)},${(H - padB).toFixed(1)} Z`;
  const st = ROUTE_STYLE[route.route_type];
  const climb = route.cycling?.climb_m ?? route.climb_m;
  // pointer (mouse, or a finger dragged along the profile) -> fraction of the route length
  const fracFrom = (clientX: number) => {
    const r = svgRef.current?.getBoundingClientRect();
    if (!r || r.width === 0) return null;
    const xv = ((clientX - r.left) / r.width) * W;
    return Math.min(1, Math.max(0, (xv - padL) / (W - padL - padR)));
  };
  const move = (e: React.PointerEvent<SVGSVGElement>) => onHover(fracFrom(e.clientX));
  const hd = hoverFrac == null ? null : hoverFrac * dMax;
  const hz = hd == null ? null : altitudeAt(pts, hoverFrac!);
  return (
    <section className="profile" aria-label="Elevation profile of the selected route">
      <p className="profile-title"><strong>Elevation profile</strong> — {st.label.toLowerCase()} route
        {climb != null && <span className="muted"> · climb {climb.toFixed(0)} m</span>}</p>
      <svg ref={svgRef} viewBox={`0 0 ${W} ${H}`} width="100%" role="img" className="profile-svg"
        onPointerMove={move} onPointerDown={(e) => { (e.target as Element).setPointerCapture?.(e.pointerId); move(e); }}
        onPointerLeave={(e) => { if (e.pointerType === "mouse") onHover(null); }}
        onPointerUp={(e) => { if (e.pointerType !== "mouse") onHover(null); }}
        aria-label={`Altitude from ${Math.round(zs[0])} m to ${Math.round(zs[zs.length - 1])} m over ${(dMax / 1000).toFixed(1)} km`}>
        <path d={area} fill={st.color} opacity="0.15" />
        <path d={line} fill="none" stroke={st.color} strokeWidth="2" />
        <line x1={padL} y1={H - padB} x2={W - padR} y2={H - padB} stroke="#999" strokeWidth="1" />
        <line x1={padL} y1={padT} x2={padL} y2={H - padB} stroke="#999" strokeWidth="1" />
        <text x={padL - 4} y={y(zMax) + 4} textAnchor="end" fontSize="10" fill="#555">{Math.round(zMax)} m</text>
        <text x={padL - 4} y={y(zMin)} textAnchor="end" fontSize="10" fill="#555">{Math.round(zMin)} m</text>
        <text x={padL} y={H - 4} fontSize="10" fill="#555">0</text>
        <text x={W - padR} y={H - 4} textAnchor="end" fontSize="10" fill="#555">{(dMax / 1000).toFixed(1)} km</text>
        {hd != null && hz != null && (
          <g pointerEvents="none">
            <line x1={x(hd)} y1={padT} x2={x(hd)} y2={H - padB} stroke="#111" strokeWidth="1" strokeDasharray="2 2" />
            <circle cx={x(hd)} cy={y(hz)} r="4" fill="#fff" stroke="#111" strokeWidth="2" />
            <text x={Math.min(Math.max(x(hd), padL + 40), W - padR - 40)} y={padT + 10} textAnchor="middle" fontSize="10"
              fill="#111" stroke="#fff" strokeWidth="3" paintOrder="stroke">{(hd / 1000).toFixed(2)} km · {Math.round(hz)} m</text>
          </g>
        )}
      </svg>
      <p className="muted small">Move the pointer (or a finger) along the profile to see the place on the map, or over the
        selected route on the map. Terrain heights from the DGT LiDAR 2024 (MDT 2 m); bridges and tunnels interpolated.</p>
    </section>
  );
}

/** A route's geometry with cumulative lengths (metres, local equirectangular approximation), for the linked hover. */
type RouteTrack = { id: string; coords: [number, number][]; cum: number[]; total: number };

function routeTrack(r: Route | null): RouteTrack | null {
  if (!r || !r.geometry?.coordinates?.length) return null;
  const coords = r.geometry.coordinates as [number, number][];
  const k = Math.cos((coords[0][1] * Math.PI) / 180) * 111320;
  const cum = [0];
  for (let i = 1; i < coords.length; i++) {
    const dx = (coords[i][0] - coords[i - 1][0]) * k, dy = (coords[i][1] - coords[i - 1][1]) * 110540;
    cum.push(cum[i - 1] + Math.hypot(dx, dy));
  }
  return { id: r.route_id, coords, cum, total: cum[cum.length - 1] || 1 };
}

function pointAt(t: RouteTrack, frac: number): [number, number] {
  const d = Math.min(1, Math.max(0, frac)) * t.total;
  let i = 1;
  while (i < t.cum.length - 1 && t.cum[i] < d) i++;
  const seg = t.cum[i] - t.cum[i - 1] || 1;
  const a = (d - t.cum[i - 1]) / seg;
  const p = t.coords[i - 1], q = t.coords[i];
  return [p[0] + (q[0] - p[0]) * a, p[1] + (q[1] - p[1]) * a];
}

/** Altitude of the profile at a fraction of the route length (profile distances run to the route length). */
function altitudeAt(pts: [number, number][], frac: number): number {
  const d = Math.min(1, Math.max(0, frac)) * pts[pts.length - 1][0];
  let i = 1;
  while (i < pts.length - 1 && pts[i][0] < d) i++;
  const span = pts[i][0] - pts[i - 1][0] || 1;
  return pts[i - 1][1] + ((pts[i][1] - pts[i - 1][1]) * (d - pts[i - 1][0])) / span;
}

/** Fraction of the route length at the point of the route nearest to a screen position. */
function nearestFraction(m: MlMap, t: RouteTrack, px: number, py: number): number {
  let best = Infinity, bestD = 0;
  let prev = m.project(t.coords[0]);
  for (let i = 1; i < t.coords.length; i++) {
    const cur = m.project(t.coords[i]);
    const vx = cur.x - prev.x, vy = cur.y - prev.y;
    const len2 = vx * vx + vy * vy;
    const a = len2 ? Math.min(1, Math.max(0, ((px - prev.x) * vx + (py - prev.y) * vy) / len2)) : 0;
    const dx = prev.x + a * vx - px, dy = prev.y + a * vy - py;
    const dist = dx * dx + dy * dy;
    if (dist < best) { best = dist; bestD = t.cum[i - 1] + a * (t.cum[i] - t.cum[i - 1]); }
    prev = cur;
  }
  return bestD / t.total;
}
