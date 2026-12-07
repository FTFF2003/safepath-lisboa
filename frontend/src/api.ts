import type { AppConfig, GiraTrip, LonLat, Period, RouteResponse, TravelMode } from "./types";

export interface RouteOptions {
  period: Period;
  weights?: Record<string, number>;
  stepFree?: boolean;
  mode?: TravelMode;
}

async function parse<T>(res: Response): Promise<T> {
  if (res.ok) return (await res.json()) as T;
  let message = `Request failed (${res.status})`;
  try {
    const body = await res.json();
    if (typeof body.detail === "string") message = body.detail;
    else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join("; ");
  } catch {
    /* keep the generic message */
  }
  throw new Error(message);
}

export async function getConfig(): Promise<AppConfig> {
  return parse<AppConfig>(await fetch("/api/config"));
}

export async function getSegments(): Promise<GeoJSON.FeatureCollection> {
  return parse<GeoJSON.FeatureCollection>(await fetch("/api/segments"));
}

/** Segments in a bounding box (WGS84), from the configured minimum zoom. */
export async function getSegmentsBbox(bbox: [number, number, number, number], zoom: number,
  signal?: AbortSignal): Promise<GeoJSON.FeatureCollection> {
  const q = new URLSearchParams({ bbox: bbox.map((v) => v.toFixed(6)).join(","), zoom: zoom.toFixed(2) });
  return parse<GeoJSON.FeatureCollection>(await fetch(`/api/segments?${q}`, { signal }));
}

/** Every variable of one segment (raw value, score, label). */
export async function getSegmentDetail(id: number): Promise<Record<string, unknown>> {
  const r = await parse<{ id: number; properties: Record<string, unknown> }>(await fetch(`/api/segments/${id}`));
  return r.properties;
}

export async function getParishes(): Promise<GeoJSON.FeatureCollection> {
  return parse<GeoJSON.FeatureCollection>(await fetch("/api/parishes"));
}

/** Segments in the category "sem candeeiros públicos próximos" (whole city). */
export async function getFarFromLamps(): Promise<GeoJSON.FeatureCollection> {
  return parse<GeoJSON.FeatureCollection>(await fetch("/api/lighting/far"));
}

/** Cycling infrastructure of the cycling network (v0.3, not validated). */
export async function getBikeNetwork(): Promise<GeoJSON.FeatureCollection> {
  return parse<GeoJSON.FeatureCollection>(await fetch("/api/bike/network"));
}

export async function calculateRoutes(origin: LonLat, destination: LonLat, opts: RouteOptions,
  signal?: AbortSignal): Promise<RouteResponse> {
  const body: Record<string, unknown> = { origin, destination, period: opts.period };
  if (opts.weights) body.weights = opts.weights;
  if (opts.stepFree !== undefined) body.options = { step_free: opts.stepFree };
  if (opts.mode) body.mode = opts.mode;
  const res = await fetch("/api/routes/calculate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  return parse<RouteResponse>(res);
}

/** (v0.3 GIRA) All stations: in service and checked as out of service, with the data date and attribution. */
export async function getGiraStations(): Promise<GeoJSON.FeatureCollection & { data_date: string; attribution: string }> {
  return parse(await fetch("/api/gira/stations"));
}

/** (v0.3 GIRA) Walk + shared bicycle + walk trip (not validated). */
export async function giraTrip(origin: LonLat, destination: LonLat, opts: { electric: boolean; period: Period;
  weights?: Record<string, number> }, signal?: AbortSignal): Promise<GiraTrip> {
  const body: Record<string, unknown> = { origin, destination, electric: opts.electric, period: opts.period };
  if (opts.weights) body.weights = opts.weights;
  const res = await fetch("/api/gira/trip", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal,
  });
  return parse<GiraTrip>(res);
}
