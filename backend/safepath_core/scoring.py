"""Segment scoring: variables, dimensions, inheritance from parallel sidewalks and overall score.

Input is a set of generic layers (`Layers`): the walking network as directed edges with OSM-like tags,
its nodes, and point/polygon layers (lamps, live trees, activity points, parks, green areas), all in one
projected CRS in metres. Inventory layers can carry a coverage polygon: outside it their variables are
*unavailable* (not zero).

Labels:
  observed       read directly from a dataset (OSM tag, inventory, or derived from an observed tag)
  estimated      inferred by a documented rule (parallel sidewalk, class-median speed, road adjacency)
  proxy          stands in for something not measured (commercial activity, tree shade, parks)
  unavailable    the variable applies but no data exists for this segment
  not_applicable the variable does not apply (e.g. kerbs on a segment that is not a crossing)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely import STRtree

from safepath_core import geometry as geo
from safepath_core.modes import WALK, Mode, get_mode
from safepath_core.normalize import categorical, categorical_array, is_missing, piecewise, renormalize_weights, \
    weighted_rows
from safepath_core.params import ScoringParams

OBSERVED, ESTIMATED, PROXY, UNAVAILABLE, NA = "observed", "estimated", "proxy", "unavailable", "not_applicable"

ROAD_CLASSES = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street", "service", "road", "busway",
}
PEDESTRIAN_WAYS = {"footway", "path", "pedestrian", "steps", "corridor", "track", "bridleway", "cycleway", "elevator"}
SIDEWALK_KEYS = ["sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right"]
SIDEWALK_YES = {"yes", "both", "left", "right"}
SIDEWALK_NO = {"no", "none"}

# Walking-mode dimensions and variables (defined in safepath_core.modes; kept here under their v0.2 names).
DIMENSION_VARIABLES = {d: list(vs) for d, vs in WALK.dimension_variables.items()}
DIMENSIONS = WALK.dimensions
# Column holding the normalized value of a variable inside a dimension
# (crossing type is scored differently for accessibility and for road safety).
X_COLUMN = dict(WALK.x_columns)

STREET, GREEN = "street", "green_area_path"

Progress = Callable[[str], None]


def _quiet(_msg: str) -> None:
    pass


def x_column(dim: str, var: str, mode: str | Mode | None = None) -> str:
    return get_mode(mode).x_column(dim, var)


# --- layers ------------------------------------------------------------------------------------------

def _empty(crs) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(geometry=[], crs=crs)


@dataclass
class Layers:
    """Generic input layers (one projected CRS, metres).

    edges   directed walking edges: columns u, v (node ids), geometry, and the tags used when present:
            highway, footway, crossing, surface, maxspeed, lanes, lit, sidewalk, sidewalk:both|left|right;
            optional slope columns (v0.3): grade_pct (signed, direction of travel), grade_max10_pct, slope_source
            ("lidar", "interpolated", ...); without them the slope variable is unavailable
    nodes   network nodes: column osmid (= u/v ids), geometry; tags highway, crossing, kerb, barrier
    lamps, live_trees, activity: points; parks, green_areas: polygons
    lamps_coverage, trees_coverage: polygons where those inventories are valid (None = everywhere)
    """
    edges: gpd.GeoDataFrame
    nodes: gpd.GeoDataFrame
    lamps: gpd.GeoDataFrame | None = None
    live_trees: gpd.GeoDataFrame | None = None
    activity: gpd.GeoDataFrame | None = None
    activity_night: gpd.GeoDataFrame | None = None   # experimental: activity points open at night (None = unavailable)
    parks: gpd.GeoDataFrame | None = None
    green_areas: gpd.GeoDataFrame | None = None
    lamps_coverage: object = None
    trees_coverage: object = None
    # areas where the lighting inventory may not apply (lighting not managed by the inventory's owner): a segment
    # there with no inventory lamp near it is unavailable, not weakly lit
    lamps_mask: object = None
    # areas closed at night (cemeteries): lighting not applicable there; routes leave them out at night
    closed_at_night: object = None
    # cycling mode (v0.3): lines of a cycling-network inventory with column infra_class (segregated, shared_path,
    # painted_lane, shared_calm, contraflow) and its coverage polygon; tram rails (lines)
    cycle_lanes: gpd.GeoDataFrame | None = None
    cycle_coverage: object = None
    tram_rails: gpd.GeoDataFrame | None = None
    kerb_nodes: gpd.GeoDataFrame | None = None       # derived from `nodes` when not given (column kerb_value)
    crossing_nodes: gpd.GeoDataFrame | None = None   # derived from `nodes` when not given (columns osmid, crossing)

    def __post_init__(self):
        crs = self.edges.crs
        for name in ("lamps", "live_trees", "activity", "parks"):
            if getattr(self, name) is None:
                setattr(self, name, _empty(crs))
        if crs is not None and crs.is_geographic:
            raise ValueError("layers must be in a projected CRS (metres)")


def _col(df: pd.DataFrame, name: str) -> np.ndarray:
    if name in df.columns:
        return df[name].to_numpy(dtype=object)
    return np.full(len(df), None, dtype=object)


def _clean(values: np.ndarray) -> np.ndarray:
    """Object array of strings, None where missing."""
    return np.array([None if is_missing(v) else str(v) for v in values], dtype=object)


def _parts(v) -> list[str]:
    return [] if v is None else [p.strip() for p in v.split(";") if p.strip()]


def main_class(highway) -> str:
    parts = _parts(None if is_missing(highway) else str(highway))
    return parts[0].removesuffix("_link") if parts else ""


def is_road(highway) -> bool:
    return any(p in ROAD_CLASSES for p in _parts(None if is_missing(highway) else str(highway)))


def node_features(nodes: gpd.GeoDataFrame) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame]:
    """Kerb nodes (kerb=* or barrier=kerb; barrier=kerb without kerb=* stays unknown) and crossing nodes."""
    def tag(name):
        return nodes[name] if name in nodes else pd.Series([None] * len(nodes), index=nodes.index, dtype=object)

    kerb_mask = tag("kerb").notna() | (tag("barrier").astype(str) == "kerb")
    kerb_nodes = nodes[kerb_mask].copy()
    kerb_nodes["kerb_value"] = tag("kerb")[kerb_mask]
    crossing_nodes = nodes[tag("highway").astype(str).str.contains("crossing", na=False)].copy()
    crossing_nodes["crossing"] = tag("crossing")[crossing_nodes.index]
    if "osmid" not in crossing_nodes:
        crossing_nodes["osmid"] = crossing_nodes.index
    return kerb_nodes, crossing_nodes


def maxspeed_class_medians(edges: gpd.GeoDataFrame) -> dict[str, float]:
    """Median observed maxspeed per main highway class over the road edges (used to estimate missing values)."""
    hw = _col(edges, "highway")
    road = np.array([is_road(h) for h in hw])
    ms = pd.to_numeric(pd.Series(_col(edges, "maxspeed")).astype(str).str.extract(r"^(\d+)")[0], errors="coerce")
    cls = pd.Series([main_class(h) for h in hw])
    return ms[road].groupby(cls[road]).median().dropna().to_dict()


def _inside(geoms: np.ndarray, area) -> np.ndarray:
    """Midpoint of each line covered by `area` (all True if area is None)."""
    if area is None:
        return np.ones(len(geoms), dtype=bool)
    mids = shapely.line_interpolate_point(geoms, 0.5, normalized=True)
    shapely.prepare(area)
    return shapely.covers(area, mids)


# --- variables ---------------------------------------------------------------------------------------

def compute_variables(layers: Layers, params: ScoringParams, maxspeed_medians: dict[str, float] | None = None,
                      progress: Progress = _quiet) -> pd.DataFrame:
    """Walking-mode variables. One row per edge (same index as layers.edges) with <var>_raw, <var>_x, <var>_label columns and context
    columns (is_road, along_road, parallel_sidewalk, is_crossing, setting, ...)."""
    nz, est = params.normalization, params.estimation
    edges = layers.edges
    n = len(edges)
    g = geo.as_array(edges.geometry)
    L = shapely.length(g)
    hw = _clean(_col(edges, "highway"))
    footway = _clean(_col(edges, "footway"))
    road = np.array([is_road(h) for h in hw], dtype=bool)
    cls = np.array([main_class(h) for h in hw], dtype=object)
    if maxspeed_medians is None:
        maxspeed_medians = maxspeed_class_medians(edges)
    out = pd.DataFrame(index=edges.index)

    def put(var, raw, x, label):
        out[f"{var}_raw"] = list(raw) if not isinstance(raw, np.ndarray) else raw
        out[f"{var}_x"] = np.asarray(x, dtype="float64")
        out[f"{var}_label"] = np.asarray(label, dtype=object)

    # --- road adjacency (estimated): footways along a road, roads with a separate parallel sidewalk ---
    progress("road adjacency and sidewalk inference")
    roads_idx = np.flatnonzero(road)
    along_share = geo.share_near(g, g[roads_idx], nz.road_adjacency_m)
    nearest, _ = geo.nearest_within(g, g[roads_idx], nz.road_adjacency_m)
    is_crossing_way = np.array([f == "crossing" for f in footway])
    along_road = ((~road) & (along_share >= est.sidewalk_inference_min_share) & (nearest >= 0)) | (
        is_crossing_way & (nearest >= 0))
    adj_row = np.where(along_road, roads_idx[np.clip(nearest, 0, None)] if len(roads_idx) else -1, -1)

    is_sidewalk = np.array([f == "sidewalk" for f in footway])
    sw_lines = g[is_sidewalk]
    sw_share = geo.share_near(g, sw_lines, est.sidewalk_inference_buffer_m)
    parallel_no_angle = road & (sw_share >= est.sidewalk_inference_min_share)
    par_points = np.full(n, np.nan)
    if est.sidewalk_inference_max_angle_deg is not None:
        idx = np.flatnonzero(parallel_no_angle)
        par_points[idx] = geo.parallel_points_share(g[idx], sw_lines, est.sidewalk_inference_buffer_m,
                                                    est.sidewalk_inference_max_angle_deg, nz.sample_step_m)
        parallel_sidewalk = parallel_no_angle & (np.nan_to_num(par_points) >= est.sidewalk_inference_min_share)
    else:
        parallel_sidewalk = parallel_no_angle

    # --- perceived safety (lighting inventory valid only inside its coverage) ---
    progress("lighting")
    lamps_in = _inside(g, layers.lamps_coverage)
    lamp_g = geo.as_array(layers.lamps.geometry)
    lamp_d = np.full(n, np.nan)
    if len(lamp_g):
        ii = np.flatnonzero(lamps_in)
        lamp_d[ii] = geo.mean_distance_to_nearest(g[ii], lamp_g, nz.sample_step_m)
    closed = _inside(g, layers.closed_at_night) if layers.closed_at_night is not None else np.zeros(n, dtype=bool)
    lamp_d[closed] = np.nan
    masked = np.zeros(n, dtype=bool)
    if layers.lamps_mask is not None:
        in_mask = _inside(g, layers.lamps_mask)
        masked = in_mask & lamps_in & ~(lamp_d <= params.lamp_indicator.mask_trusted_distance_m)  # no lamp near it
        lamps_in = lamps_in & ~masked
        lamp_d[masked] = np.nan
    put("lamp_distance", np.round(lamp_d, 1), piecewise(lamp_d, nz.lamp_distance_m),
        np.where(closed, NA, np.where(np.isnan(lamp_d), UNAVAILABLE, OBSERVED)))
    dens = geo.count_within(g, lamp_g, nz.lamp_search_m) / np.maximum(L, nz.min_density_length_m) * 100
    lamp_ok = lamps_in & (len(lamp_g) > 0) & ~closed
    dens = np.where(lamp_ok, dens, np.nan)
    put("lamp_density", np.round(dens, 2), piecewise(dens, nz.lamp_density_per_100m),
        np.where(closed, NA, np.where(lamp_ok, OBSERVED, UNAVAILABLE)))
    progress("activity")
    act = geo.count_within(g, geo.as_array(layers.activity.geometry), nz.activity_search_m)
    mn = nz.activity_min_score
    # Rescaled, not clamped: x = min + (100 - min) * f(count) / 100, so 0 shops -> min.
    put("activity", act, mn + (100 - mn) * piecewise(act, nz.activity_count) / 100, np.full(n, PROXY, dtype=object))
    # experimental (weight 0 by default): the same measure on the points open at night
    if layers.activity_night is not None:
        actn = geo.count_within(g, geo.as_array(layers.activity_night.geometry), nz.activity_search_m)
        put("activity_night", actn, mn + (100 - mn) * piecewise(actn, nz.activity_count) / 100,
            np.full(n, PROXY, dtype=object))
    else:
        put("activity_night", np.full(n, np.nan), np.full(n, np.nan), np.full(n, UNAVAILABLE, dtype=object))

    # --- accessibility ---
    progress("accessibility")
    sw_vals = [_clean(_col(edges, k)) for k in SIDEWALK_KEYS]
    sw_lower = [np.array([None if v is None else v.lower() for v in col], dtype=object) for col in sw_vals]
    yes_any = np.zeros(n, bool)
    sep_any = np.zeros(n, bool)
    no_any = np.zeros(n, bool)
    for col in sw_lower:
        yes_any |= np.array([v in SIDEWALK_YES for v in col])
        sep_any |= np.array([v == "separate" for v in col])
        no_any |= np.array([v in SIDEWALK_NO for v in col])
    ped_way = np.array([bool(set(_parts(h)) & PEDESTRIAN_WAYS) for h in hw]) & ~road
    living = cls == "living_street"
    conds = [ped_way, living, road & parallel_sidewalk, road & yes_any, road & sep_any, road & no_any]
    raws = ["pedestrian way", "living street", "road; separate sidewalk within %g m" % est.sidewalk_inference_buffer_m,
            "road; sidewalk tagged", "road; sidewalk=separate", "road; no sidewalk"]
    xs = [nz.pedestrian_way, nz.living_street_way, nz.road_with_parallel_sidewalk, nz.road_with_sidewalk_tag,
          nz.road_with_parallel_sidewalk, nz.road_without_sidewalk_tag]
    labs = [OBSERVED, OBSERVED, ESTIMATED, OBSERVED, OBSERVED, OBSERVED]
    put("pedestrian_infrastructure", np.select(conds, raws, default=None),
        np.select(conds, xs, default=np.nan), np.select(conds, labs, default=UNAVAILABLE))

    surf = _clean(_col(edges, "surface"))
    sx = categorical_array(surf, nz.surface, "min")
    put("surface", surf, sx, np.where(np.isnan(sx), UNAVAILABLE, OBSERVED))

    steps = np.array(["steps" in _parts(h) for h in hw])
    put("steps", np.where(steps, "steps", "no steps"), np.where(steps, 0.0, 100.0), np.full(n, OBSERVED, dtype=object))

    # slope (v0.3): unsigned mean grade along the edge, scored against the DL 163/2006 limits (nz.slope_grade_pct).
    # Steps are not applicable (the steps variable scores them); bridges and tunnels are estimated (interpolated).
    if "grade_pct" in edges.columns:
        gr = np.abs(pd.to_numeric(edges["grade_pct"], errors="coerce").to_numpy(dtype=float))
        src = _col(edges, "slope_source")
        lab = np.where(np.isnan(gr), UNAVAILABLE, np.where(np.array([s == "lidar" for s in src]), OBSERVED, ESTIMATED))
        lab = np.where(steps, NA, lab).astype(object)
        put("slope", np.round(gr, 2), np.where(steps, np.nan, piecewise(gr, nz.slope_grade_pct)), lab)
    else:
        put("slope", np.full(n, np.nan), np.full(n, np.nan), np.where(steps, NA, UNAVAILABLE).astype(object))

    # crossings: crossing ways, or segments with a crossing node at an endpoint
    kerb_nodes, crossing_nodes = node_features(layers.nodes)
    if layers.kerb_nodes is not None:
        kerb_nodes = layers.kerb_nodes
    if layers.crossing_nodes is not None:
        crossing_nodes = layers.crossing_nodes
    cross_tag = dict(zip(crossing_nodes["osmid"].tolist(), crossing_nodes["crossing"].tolist()))
    way_cross = _col(edges, "crossing")
    crossing_raw = np.full(n, None, dtype=object)
    is_crossing = np.zeros(n, dtype=bool)
    for i, (u, v, way_c) in enumerate(zip(edges["u"].tolist(), edges["v"].tolist(), way_cross)):
        node_c = [cross_tag[x] for x in (u, v) if x in cross_tag]
        if is_crossing_way[i] or not is_missing(way_c) or node_c:
            is_crossing[i] = True
            known = [c for c in ([way_c] + node_c) if not is_missing(c)]
            crossing_raw[i] = ";".join(dict.fromkeys(str(c) for c in known)) if known else None
    cx = np.where(is_crossing, categorical_array(crossing_raw, nz.crossing_accessibility, "max"), np.nan)
    put("crossing_type", crossing_raw, cx, np.where(~is_crossing, NA, np.where(np.isnan(cx), UNAVAILABLE, OBSERVED)))
    out["crossing_type_rs_x"] = np.where(is_crossing, categorical_array(crossing_raw, nz.crossing_road_safety, "max"),
                                         np.nan)

    # kerbs near crossing segments (worst kerb within 10 m)
    kerb_raw = np.full(n, None, dtype=object)
    kerb_x = np.full(n, np.nan)
    kerb_lab = np.full(n, NA, dtype=object)
    ci = np.flatnonzero(is_crossing)
    if len(ci):
        found: dict[int, list] = {i: [] for i in ci}
        if len(kerb_nodes):
            src, tgt = STRtree(geo.as_array(kerb_nodes.geometry)).query(g[ci], predicate="dwithin", distance=10)
            kv = kerb_nodes["kerb_value"].to_numpy(dtype=object)
            for s_, t_ in zip(src, tgt):
                found[ci[s_]].append(kv[t_])
        for i in ci:
            vals = [str(v) for v in found[i] if not is_missing(v)]
            score = categorical(";".join(vals), nz.kerb, "min") if vals else None
            kerb_raw[i] = ";".join(sorted(set(vals))) if vals else None
            kerb_x[i] = np.nan if score is None else score
            kerb_lab[i] = OBSERVED if score is not None else UNAVAILABLE
    put("kerbs", kerb_raw, kerb_x, kerb_lab)

    # --- road safety ---
    progress("road safety")
    rc = nz.road_class
    exp_raw = np.full(n, None, dtype=object)
    exp_x = np.full(n, np.nan)
    exp_lab = np.full(n, UNAVAILABLE, dtype=object)
    base, share = nz.footway_along_road_base, nz.footway_along_road_share
    for i in range(n):
        c = cls[i]
        if road[i]:
            cs = rc.get(c)
            if cs is None:
                exp_raw[i] = c
            elif parallel_sidewalk[i]:
                exp_raw[i] = f"carriageway of {c} (separate sidewalk exists)"
                exp_x[i] = cs * nz.road_with_parallel_sidewalk_factor
                exp_lab[i] = ESTIMATED
            elif yes_any[i]:
                # the sidewalk is part of the road line: exposure of a sidewalk along this road (2026-11-17)
                exp_raw[i] = f"sidewalk of {c} (tagged on the road)"
                exp_x[i] = base + share * cs
                exp_lab[i] = OBSERVED
            else:
                exp_raw[i] = f"on {c}"
                exp_x[i] = cs
                exp_lab[i] = OBSERVED
        elif adj_row[i] >= 0:
            ac = cls[adj_row[i]]
            cs = rc.get(ac)
            exp_raw[i] = f"along {ac}"
            if cs is not None:
                exp_x[i] = base + share * cs
                exp_lab[i] = ESTIMATED
        else:
            exp_raw[i] = "away from roads"
            exp_x[i] = 100.0
            exp_lab[i] = OBSERVED
    put("traffic_exposure", exp_raw, exp_x, exp_lab)

    ms_obs = pd.to_numeric(pd.Series(_col(edges, "maxspeed")).astype(str).str.extract(r"^(\d+)")[0],
                           errors="coerce").to_numpy()
    ln_obs = pd.to_numeric(pd.Series(_col(edges, "lanes")).astype(str).str.extract(r"^(\d+)")[0],
                           errors="coerce").to_numpy()
    ms_raw = np.full(n, np.nan)
    ms_lab = np.full(n, NA, dtype=object)
    ln_raw = np.full(n, np.nan)
    ln_lab = np.full(n, NA, dtype=object)
    for i in range(n):
        if road[i]:
            j, adj = i, False
        elif adj_row[i] >= 0:
            j, adj = adj_row[i], True
        else:
            continue
        if not np.isnan(ms_obs[j]):
            ms_raw[i], ms_lab[i] = ms_obs[j], (ESTIMATED if adj else OBSERVED)
        elif cls[j] in maxspeed_medians:
            ms_raw[i], ms_lab[i] = maxspeed_medians[cls[j]], ESTIMATED
        else:
            ms_raw[i], ms_lab[i] = est.maxspeed_fallback_kmh, ESTIMATED
        if not np.isnan(ln_obs[j]):
            ln_raw[i], ln_lab[i] = ln_obs[j], (ESTIMATED if adj else OBSERVED)
        else:
            ln_lab[i] = UNAVAILABLE
    put("maxspeed", ms_raw, piecewise(ms_raw, nz.maxspeed_kmh), ms_lab)
    put("lanes", ln_raw, piecewise(ln_raw, nz.lanes), ln_lab)

    # --- comfort (tree inventory valid only inside its coverage) ---
    progress("trees and parks")
    tree_g = geo.as_array(layers.live_trees.geometry)
    trees_ok = _inside(g, layers.trees_coverage) & (len(tree_g) > 0)
    trees = geo.count_within(g, tree_g, nz.tree_search_m) / np.maximum(L, nz.min_density_length_m) * 100
    trees = np.where(trees_ok, trees, np.nan)
    put("trees", np.round(trees, 2), piecewise(trees, nz.trees_per_100m), np.where(trees_ok, PROXY, UNAVAILABLE))
    park_g = geo.as_array(layers.parks.geometry)
    pshare = geo.share_near(g, park_g, nz.park_search_m) if len(park_g) else np.zeros(n)
    put("parks", np.round(pshare, 3), piecewise(pshare, nz.park_share), np.full(n, PROXY, dtype=object))

    # --- context (not scored) ---
    out["osm_lit"] = _col(edges, "lit")
    out["is_road"] = road
    out["along_road"] = along_road
    out["parallel_sidewalk"] = parallel_sidewalk
    out["parallel_sidewalk_no_angle"] = parallel_no_angle
    out["sidewalk_parallel_points_share"] = par_points
    out["is_crossing"] = is_crossing
    out["in_lamps_coverage"] = lamps_in
    out["lighting_masked"] = masked
    out["closed_at_night"] = closed
    # road class that sets the lighting layout: the road itself, or the road a sidewalk/footway runs along
    out["road_class_context"] = np.where(road, cls, np.where(adj_row >= 0, cls[np.clip(adj_row, 0, None)], ""))
    out["no_lamps_nearby"] = no_lamps_nearby(out, params.lamp_indicator)
    # setting: paths inside parks, gardens and woodland vs streets (roads, sidewalks along them, other urban ways)
    if layers.green_areas is not None and len(layers.green_areas):
        progress("green areas")
        gshare = geo.share_inside(g, geo.as_array(layers.green_areas.geometry))
        green = (~road) & (~along_road) & ~is_sidewalk & ~is_crossing_way & (gshare >= params.green_min_share)
        out["green_share"] = np.round(gshare, 3)
        out["setting"] = np.where(green, GREEN, STREET)
    else:
        out["green_share"] = np.nan
        out["setting"] = None
    return out


def no_lamps_nearby(v: pd.DataFrame, ind) -> np.ndarray:
    """Category "sem candeeiros públicos próximos": 1.0 where the mean distance to the nearest inventory lamp is above
    ind.far_threshold_m, 0.0 otherwise (no mark), NaN where the inventory is unavailable or not applicable."""
    d = v["lamp_distance_raw"].to_numpy(dtype=float)
    return np.where(np.isnan(d), np.nan, (d > ind.far_threshold_m).astype(float))


def longest_lamp_gap(lines, lamps, search_m: float = 20.0) -> np.ndarray:
    """Exploratory (proposal 3): longest stretch of each line without an inventory lamp within search_m, measured
    between consecutive lamps projected onto the line, including the stretches to both ends (metres)."""
    lines, lamps = geo.as_array(lines), geo.as_array(lamps)
    L = shapely.length(lines)
    out = L.copy()
    if len(lamps) == 0 or len(lines) == 0:
        return out
    src, tgt = STRtree(lamps).query(lines, predicate="dwithin", distance=search_m)
    pos = shapely.line_locate_point(lines[src], lamps[tgt])
    for i in np.unique(src):
        p = np.sort(np.concatenate([[0.0], pos[src == i], [L[i]]]))
        out[i] = float(np.max(np.diff(p)))
    return out


# --- dimensions --------------------------------------------------------------------------------------

def aggregate(vars_df: pd.DataFrame, variable_weights: dict[str, dict[str, float]],
              unavailable_dimensions=frozenset(), exclude_variables=frozenset(),
              mode: str | Mode | None = None) -> pd.DataFrame:
    """Per segment and dimension:
      <dim>_score             weighted mean of the variables with a value (NaN if none)
      <dim>_completeness      share of applicable variables with a value (observed, estimated or proxy)
      <dim>_observed_share    share of applicable variables with an observed value
      <dim>_estimated_or_proxy  number of variables in the score that are estimated or proxy
    """
    m = get_mode(mode)
    out = pd.DataFrame(index=vars_df.index)
    n = len(vars_df)
    for dim in m.dimensions:
        if dim in unavailable_dimensions:
            out[f"{dim}_score"] = np.nan
            out[f"{dim}_completeness"] = np.nan
            out[f"{dim}_observed_share"] = np.nan
            out[f"{dim}_estimated_or_proxy"] = 0
            continue
        variables = list(m.dimension_variables[dim])
        weights = variable_weights[dim]
        X = np.column_stack([vars_df[m.x_column(dim, v)].to_numpy(dtype=float) for v in variables])
        lab = np.column_stack([vars_df[f"{v}_label"].to_numpy(dtype=object) for v in variables])
        w = np.array([float(weights.get(v, 0.0)) for v in variables])
        # a variable left out of the period or given weight 0 is not used: it does not count in completeness either
        excl = np.array([v in exclude_variables or float(weights.get(v, 0.0)) <= 0 for v in variables])
        applicable = (lab != NA) & ~excl[None, :]
        has = applicable & ~np.isnan(X)
        n_app = applicable.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[f"{dim}_score"] = weighted_rows(X, has, w)
            out[f"{dim}_completeness"] = np.where(n_app > 0, has.sum(axis=1) / n_app, np.nan)
            out[f"{dim}_observed_share"] = np.where(n_app > 0, (has & (lab == OBSERVED)).sum(axis=1) / n_app, np.nan)
        out[f"{dim}_estimated_or_proxy"] = (has & (lab != OBSERVED)).sum(axis=1) if n else 0
    return out


def inherit_from_parallel_sidewalks(geoms, is_carriageway, is_sidewalk, dim_df: pd.DataFrame, buffer_m: float,
                                    dimensions=("accessibility", "road_safety"),
                                    max_angle_deg: float | None = None) -> pd.DataFrame:
    """A road segment whose sidewalk is mapped as a separate parallel footway takes the dimension scores of that
    sidewalk (length-weighted over the sidewalk length within buffer_m), so a route's score does not change
    only because OSM draws the sidewalk separately. Inherited values are estimated: observed share 0.
    With max_angle_deg, only sidewalk pieces running within that angle of the carriageway count.
    Adds <dim>_inherited flags."""
    out = dim_df.copy()
    geoms = geo.as_array(geoms)
    car_idx = np.flatnonzero(np.asarray(is_carriageway))
    sw_idx = np.flatnonzero(np.asarray(is_sidewalk))
    for dim in dimensions:
        out[f"{dim}_inherited"] = False
    if len(car_idx) == 0 or len(sw_idx) == 0:
        return out
    tree = STRtree(geoms[sw_idx])
    zones = shapely.buffer(geoms[car_idx], buffer_m)
    src, tgt = tree.query(zones, predicate="intersects")
    pieces = shapely.intersection(geoms[sw_idx][tgt], zones[src])
    overlap = shapely.length(pieces)
    if max_angle_deg is not None and len(src):
        sw_l, car_l = geoms[sw_idx][tgt], geoms[car_idx][src]
        mid = shapely.line_interpolate_point(pieces, 0.5, normalized=True)
        ang = geo.angle_between(geo.direction_deg(sw_l, shapely.line_locate_point(sw_l, mid)),
                                geo.direction_deg(car_l, shapely.line_locate_point(car_l, mid)))
        overlap = np.where(ang <= max_angle_deg, overlap, 0.0)
    for dim in dimensions:
        sc = dim_df[f"{dim}_score"].to_numpy(dtype=float)[sw_idx][tgt]
        comp = dim_df[f"{dim}_completeness"].to_numpy(dtype=float)[sw_idx][tgt]
        ok = ~np.isnan(sc) & (overlap > 0)
        num = np.zeros(len(car_idx))
        den = np.zeros(len(car_idx))
        cnum = np.zeros(len(car_idx))
        np.add.at(num, src[ok], sc[ok] * overlap[ok])
        np.add.at(cnum, src[ok], np.nan_to_num(comp[ok]) * overlap[ok])
        np.add.at(den, src[ok], overlap[ok])
        has = den > 0
        rows = out.index[car_idx[has]]
        out.loc[rows, f"{dim}_score"] = num[has] / den[has]
        out.loc[rows, f"{dim}_completeness"] = cnum[has] / den[has]
        out.loc[rows, f"{dim}_observed_share"] = 0.0
        out.loc[rows, f"{dim}_inherited"] = True
    return out


def overall(dim_df: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Overall segment score: weighted mean of the dimension scores present on the segment (weights renormalized
    over them). NaN where no dimension has a score."""
    w_all = renormalize_weights(weights)
    dims = list(w_all)
    X = np.column_stack([dim_df[f"{d}_score"].to_numpy(dtype=float) for d in dims])
    w = np.array([w_all[d] for d in dims])
    return pd.Series(weighted_rows(X, ~np.isnan(X), w), index=dim_df.index, dtype="float64")


def overall_completeness(dim_df: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Weight-averaged completeness of the dimensions in use."""
    w = renormalize_weights(weights)
    return sum(w[d] * dim_df[f"{d}_completeness"].fillna(0) for d in w)


# --- full pipeline -----------------------------------------------------------------------------------

@dataclass
class ScoredNetwork:
    variables: pd.DataFrame
    dimensions: pd.DataFrame
    maxspeed_medians: dict = field(default_factory=dict)
    inherited_dimensions: tuple = ()
    mode: str = WALK.name


# variables of each mode: function(layers, params, maxspeed_medians, progress) -> DataFrame
VARIABLE_FUNCTIONS: dict[str, Callable] = {}


def score_network(layers: Layers, params: ScoringParams, unavailable_dimensions=frozenset(),
                  progress: Progress = _quiet, mode: str | Mode | None = None) -> ScoredNetwork:
    """Variables, night and day dimension scores, inheritance and overall scores for every edge.
    Night columns are <dim>_<what>; day variants of the dimensions that lose variables by day get a _day suffix,
    as do overall_default_day and completeness_default_day; each experimental variant (params.experimental_variants)
    gets a _<name> suffix."""
    m = get_mode(mode if mode is not None else params.mode)
    medians = maxspeed_class_medians(layers.edges)
    v = VARIABLE_FUNCTIONS[m.name](layers, params, medians, progress)
    progress("dimensions")
    est = params.estimation
    footway = _clean(_col(layers.edges, "footway"))
    is_sidewalk = np.array([f == "sidewalk" for f in footway])
    inh_dims = tuple(x for x in est.inherited_dimensions if x not in unavailable_dimensions and x in m.dimension_variables
                     and m.inherits_sidewalk_scores)

    def dims_for(period, variable_weights=None):
        d = aggregate(v, variable_weights or params.variable_weights, unavailable_dimensions,
                      set(params.periods.get(period, {}).get("exclude_variables", [])), m)
        if est.carriageway_inherits_sidewalk_scores and m.inherits_sidewalk_scores:
            d = inherit_from_parallel_sidewalks(layers.edges.geometry.values, v["parallel_sidewalk"].to_numpy(),
                                                is_sidewalk, d, est.sidewalk_inference_buffer_m, inh_dims,
                                                est.sidewalk_inference_max_angle_deg)
        return d

    d = dims_for("night")
    w = params.dimension_weights
    d["overall_default"] = overall(d, w)
    d["completeness_default"] = overall_completeness(d, w)
    day_excl = set(params.periods.get("day", {}).get("exclude_variables", []))
    progress("day variant")
    d_day = dims_for("day")
    changed = [dim for dim, vs in m.dimension_variables.items() if day_excl & set(vs)]
    day_view = d.copy()
    for dim in changed:
        for c in ("score", "completeness", "observed_share", "estimated_or_proxy"):
            d[f"{dim}_{c}_day"] = d_day[f"{dim}_{c}"]
        for c in ("score", "completeness", "observed_share"):
            day_view[f"{dim}_{c}"] = d_day[f"{dim}_{c}"]
    d["overall_default_day"] = overall(day_view, w)
    d["completeness_default_day"] = overall_completeness(day_view, w)
    for name, ew in params.experimental_variants.items():
        # experimental variant (not validated): other variable weights, e.g. lighting or night activity in perceived
        # safety; stored with a _<name> suffix for the dimensions whose weights differ, plus overall_default_<name>
        progress(f"experimental variant {name}")
        vw = {k: {**params.variable_weights[k], **ew.get(k, {})} for k in params.variable_weights}
        d_x = dims_for("night", vw)
        view = d.copy()
        for dim in ew:
            for c in ("score", "completeness", "observed_share"):
                d[f"{dim}_{c}_{name}"] = d_x[f"{dim}_{c}"]
                view[f"{dim}_{c}"] = d_x[f"{dim}_{c}"]
        d[f"overall_default_{name}"] = overall(view, w)
        d[f"completeness_default_{name}"] = overall_completeness(view, w)
    return ScoredNetwork(v, d, medians, inh_dims if (est.carriageway_inherits_sidewalk_scores
                                                     and m.inherits_sidewalk_scores) else (), m.name)


VARIABLE_FUNCTIONS[WALK.name] = compute_variables
