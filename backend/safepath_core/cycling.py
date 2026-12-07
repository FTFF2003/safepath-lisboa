"""Cycling-mode variables (v0.3 Phase 4). NOT VALIDATED: every value is an illustrative starting point.

Input: the directed edges of the cycling network (Layers.edges) with OSM tags and, optionally, the slope columns
(grade_pct signed in the direction of travel, slope_source) and the flags of scripts/build_bike_network.py
(dismount, contraflow); a cycling-network inventory (Layers.cycle_lanes, column infra_class) with its coverage;
tram rails (Layers.tram_rails); lamps as in the walking mode. Parameters: ScoringParams.cycling (config `cycling`).

Variables (one row per directed edge):
  cycle_infrastructure  best class found on the edge, OSM and inventory combined: segregated > shared_path >
                        painted_lane > shared_calm > shared_bus > residential_estimated (minor street, no tagged
                        speed limit; estimated) > traffic; dismount overrides. The inventory's
                        segregated and shared-path lines are credited only to non-road edges (or roads OSM tags with
                        a track): a road beside a separate track does not get the track's score.
  traffic_exposure, maxspeed, lanes   as in the walking mode for roads (class, speed, lanes); off-road ways 100 / n.a.
  directional_slope     uphill and downhill scored apart, from the signed grade in the direction of travel
  riding_surface        surface tag; capped when tram rails run within tram_rails_m along the edge
  lamp_distance, lamp_density         as in the walking mode (weight 0 by default)
Context columns: speed_kmh (travel time) and route_penalty (cost factor of the best-score route; dismount).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import shapely

from safepath_core import geometry as geo
from safepath_core.modes import BIKE
from safepath_core.normalize import piecewise
from safepath_core.scoring import (ESTIMATED, NA, OBSERVED, UNAVAILABLE, VARIABLE_FUNCTIONS, _clean, _col, _inside,
                                   _parts, _quiet, is_road, main_class)

CLASS_ORDER = ["traffic", "residential_estimated", "shared_bus", "shared_calm", "painted_lane", "shared_path",
               "segregated"]
# minor streets that, without a tagged speed limit, are probably quieter than a main road (estimated class)
MINOR_STREETS = {"residential", "service", "living_street"}
SIDE_KEYS = ["cycleway", "cycleway:left", "cycleway:right", "cycleway:both"]
ROUGH = {"sett", "cobblestone", "unhewn_cobblestone"}
UNPAVED = {"dirt", "earth", "ground", "unpaved", "gravel", "grass", "sand", "mud", "fine_gravel", "compacted"}


def _num(values) -> np.ndarray:
    return pd.to_numeric(pd.Series(values).astype(str).str.extract(r"^(\d+(?:\.\d+)?)")[0], errors="coerce").to_numpy()


def _flag(values) -> np.ndarray:
    return np.array([str(v).lower() in ("true", "1", "yes") for v in values], dtype=bool)


def _along(lines: np.ndarray, targets: np.ndarray, dist: float, share: float, max_angle: float) -> np.ndarray:
    if len(targets) == 0 or len(lines) == 0:
        return np.zeros(len(lines), dtype=bool)
    near = geo.share_near(lines, targets, dist)
    out = np.zeros(len(lines), dtype=bool)
    idx = np.flatnonzero(near >= share)
    if len(idx):
        par = geo.parallel_points_share(lines[idx], targets, dist, max_angle, 2.0)
        out[idx] = np.nan_to_num(par) >= 0.5
    return out


def osm_class(hw, side: str, bicycle, segregated, busway, ms, calm_kmh: float) -> str:
    """Cycling infrastructure class from OSM tags."""
    parts = _parts(hw)
    if "cycleway" in parts or "track" in side:
        return "segregated"
    if set(parts) & {"footway", "path", "pedestrian", "track"}:
        return "segregated" if (bicycle == "designated" and segregated == "yes") else "shared_path"
    if "lane" in side.replace("shared_lane", "").replace("opposite_lane", "lane"):
        return "painted_lane"
    if "shared_lane" in side or "living_street" in parts or (not np.isnan(ms) and ms <= calm_kmh):
        return "shared_calm"
    if "share_busway" in side or (busway or "").startswith("lane"):
        return "shared_bus"
    return "traffic"


def compute_bike_variables(layers, params, maxspeed_medians=None, progress=_quiet) -> pd.DataFrame:
    cy = params.cycling
    nzc = cy.get("normalization", {})
    nz, est = params.normalization, params.estimation
    edges = layers.edges
    n = len(edges)
    g = geo.as_array(edges.geometry)
    L = shapely.length(g)
    hw = _clean(_col(edges, "highway"))
    road = np.array([is_road(h) for h in hw], dtype=bool)
    cls = np.array([main_class(h) for h in hw], dtype=object)
    bicycle = _clean(_col(edges, "bicycle"))
    side = np.array([" ".join(str(v) for v in vals if v is not None)
                     for vals in zip(*[_clean(_col(edges, k)) for k in SIDE_KEYS])], dtype=object)
    segregated = _clean(_col(edges, "segregated"))
    busway = _clean(_col(edges, "busway"))
    dismount = _flag(_col(edges, "dismount")) | np.array([b == "dismount" for b in bicycle])
    ms_obs = _num(_col(edges, "maxspeed"))
    maxspeed_medians = maxspeed_medians or {}
    out = pd.DataFrame(index=edges.index)

    def put(var, raw, x, label):
        out[f"{var}_raw"] = list(raw) if not isinstance(raw, np.ndarray) else raw
        out[f"{var}_x"] = np.asarray(x, dtype="float64")
        out[f"{var}_label"] = np.asarray(label, dtype=object)

    # --- cycling infrastructure (OSM + inventory) ---
    progress("cycling infrastructure")
    calm = float(nzc.get("calm_maxspeed_kmh", 30))
    # a calm street needs an observed speed limit (estimated class medians do not make a street calm)
    o_cls = np.array([osm_class(h, s_, b, sg, bw, m, calm)
                      for h, s_, b, sg, bw, m in zip(hw, side, bicycle, segregated, busway, ms_obs)], dtype=object)
    # (2026-11-29) a minor street with nothing for bicycles and no tagged speed limit: "rua residencial (estimada)",
    # between the calm street and the road with traffic; main roads (primary, secondary, tertiary...) stay "traffic"
    o_cls = np.where((o_cls == "traffic") & road & np.isin(cls, list(MINOR_STREETS)) & np.isnan(ms_obs),
                     "residential_estimated", o_cls)
    best = np.array([CLASS_ORDER.index(c) for c in o_cls])
    src = np.full(n, "osm", dtype=object)
    lanes = layers.cycle_lanes
    if lanes is not None and len(lanes):
        lc = lanes["infra_class"].astype(str).to_numpy()
        lg = geo.as_array(lanes.geometry)
        d, sh, ang = (float(cy.get("network", {}).get(k, v)) for k, v in
                      (("cml_match_m", 8), ("cml_match_share", 0.5), ("cml_match_max_angle_deg", 30)))
        track_tag = np.array(["track" in s_ for s_ in side])
        for c in ["segregated", "shared_path", "painted_lane", "shared_calm", "contraflow"]:
            m = _along(g, lg[lc == c], d, sh, ang)
            if c in ("segregated", "shared_path"):
                m &= ~road | track_tag
            k = CLASS_ORDER.index("painted_lane" if c == "contraflow" else c)
            up = m & (k > best)
            best = np.where(up, k, best)
            src = np.where(up, "inventory", src)
    infra = np.array([CLASS_ORDER[i] for i in best], dtype=object)
    infra = np.where(dismount, "dismount", infra)
    scores = nzc.get("infrastructure", {})
    ix = np.array([float(scores.get(c, np.nan)) for c in infra])
    covered = _inside(g, layers.cycle_coverage)
    # no infrastructure found: certain inside the inventory's coverage, estimated outside it
    lab = np.where(((infra == "traffic") & ~covered) | (infra == "residential_estimated"), ESTIMATED,
                   OBSERVED).astype(object)
    put("cycle_infrastructure", infra, ix, lab)
    out["cycle_infrastructure_source"] = np.where(infra == "dismount", "osm", src)

    # --- road safety (roads only; off-road ways are away from traffic) ---
    progress("road safety")
    rc = nz.road_class
    exp_x = np.array([rc.get(c, np.nan) if r else 100.0 for c, r in zip(cls, road)])
    exp_raw = np.array([f"on {c}" if r else "away from roads" for c, r in zip(cls, road)], dtype=object)
    put("traffic_exposure", exp_raw, exp_x, np.where(np.isnan(exp_x), UNAVAILABLE, OBSERVED))
    ms_raw = np.where(road, np.where(np.isnan(ms_obs), [maxspeed_medians.get(c, est.maxspeed_fallback_kmh)
                                                        for c in cls], ms_obs), np.nan)
    ms_lab = np.where(~road, NA, np.where(np.isnan(ms_obs), ESTIMATED, OBSERVED))
    put("maxspeed", ms_raw, piecewise(ms_raw, nz.maxspeed_kmh), ms_lab)
    ln = np.where(road, _num(_col(edges, "lanes")), np.nan)
    put("lanes", ln, piecewise(ln, nz.lanes), np.where(~road, NA, np.where(np.isnan(ln), UNAVAILABLE, OBSERVED)))

    # --- slope by direction of travel ---
    progress("slope")
    if "grade_pct" in edges.columns:
        gr = pd.to_numeric(edges["grade_pct"], errors="coerce").to_numpy(dtype=float)
        up = piecewise(np.maximum(gr, 0), nzc.get("uphill_pct", [[0, 100], [3, 85], [6, 45], [8, 20], [12, 0]]))
        down = piecewise(np.maximum(-gr, 0), nzc.get("downhill_pct", [[0, 100], [6, 100], [8, 80], [12, 40], [20, 0]]))
        sx = np.where(np.isnan(gr), np.nan, np.where(gr >= 0, up, down))
        ssrc = _col(edges, "slope_source")
        slab = np.where(np.isnan(gr), UNAVAILABLE, np.where(np.array([v == "lidar" for v in ssrc]), OBSERVED, ESTIMATED))
        put("directional_slope", np.round(gr, 2), sx, slab)
        # (GIRA) electric bicycle: the same grade, uphill penalized much less (variant "ebike", weight 0 otherwise)
        up_e = piecewise(np.maximum(gr, 0), nzc.get("uphill_pct_ebike", [[0, 100], [4, 95], [8, 75], [12, 45], [16, 15], [20, 0]]))
        put("directional_slope_ebike", np.round(gr, 2), np.where(np.isnan(gr), np.nan, np.where(gr >= 0, up_e, down)), slab)
    else:
        gr = np.full(n, np.nan)
        put("directional_slope", gr, gr, np.full(n, UNAVAILABLE, dtype=object))
        put("directional_slope_ebike", gr, gr, np.full(n, UNAVAILABLE, dtype=object))

    # --- riding surface and tram rails ---
    progress("surface and tram rails")
    surf = np.array([(_parts(v) or [None])[0] for v in _clean(_col(edges, "surface"))], dtype=object)
    smap = nzc.get("surface", {})
    sfx = np.array([float(smap[s_]) if s_ in smap else np.nan for s_ in surf])
    tram = np.zeros(n, dtype=bool)
    if layers.tram_rails is not None and len(layers.tram_rails):
        share = geo.share_near(g, geo.as_array(layers.tram_rails.geometry), float(cy.get("tram_rails_m", 3)))
        tram = share >= float(cy.get("tram_rails_min_share", 0.3))
    cap = float(nzc.get("tram_rails_score", 15))
    sfx = np.where(tram, np.fmin(sfx, cap), sfx)
    raw = np.where(tram, [f"{s_ or 'unknown'}; tram rails" for s_ in surf], surf)
    put("riding_surface", raw, sfx, np.where(np.isnan(sfx), UNAVAILABLE, OBSERVED))
    out["tram_rails"] = tram

    # --- lighting (weight 0 by default, as in the walking mode) ---
    progress("lighting")
    lamps_in = _inside(g, layers.lamps_coverage)
    lamp_g = geo.as_array(layers.lamps.geometry)
    lamp_d = np.full(n, np.nan)
    if len(lamp_g):
        ii = np.flatnonzero(lamps_in)
        lamp_d[ii] = geo.mean_distance_to_nearest(g[ii], lamp_g, nz.sample_step_m)
    put("lamp_distance", np.round(lamp_d, 1), piecewise(lamp_d, nz.lamp_distance_m),
        np.where(np.isnan(lamp_d), UNAVAILABLE, OBSERVED))
    dens = geo.count_within(g, lamp_g, nz.lamp_search_m) / np.maximum(L, nz.min_density_length_m) * 100
    lamp_ok = lamps_in & (len(lamp_g) > 0)
    dens = np.where(lamp_ok, dens, np.nan)
    put("lamp_density", np.round(dens, 2), piecewise(dens, nz.lamp_density_per_100m),
        np.where(lamp_ok, OBSERVED, UNAVAILABLE))

    # --- travel time and route penalty ---
    base = float(cy.get("base_speed_kmh", 15))
    v = base * np.maximum(1 - float(cy.get("uphill_speed_loss_per_pct", 0.08)) * np.nan_to_num(np.maximum(gr, 0)), 0)
    v = v * np.where(np.isin(surf, list(ROUGH)), float(cy.get("rough_surface_speed_factor", 0.75)),
                     np.where(np.isin(surf, list(UNPAVED)), float(cy.get("unpaved_speed_factor", 0.8)), 1.0))
    v = np.maximum(v, float(cy.get("min_speed_kmh", 4)))
    v = np.where(dismount, float(cy.get("dismount_speed_kmh", 5)), v)
    out["speed_kmh"] = np.round(v, 2)
    # (GIRA) electric bicycle: assisted speed on the flat, smaller loss uphill, higher minimum
    ve = float(cy.get("ebike_base_speed_kmh", 18)) * np.maximum(
        1 - float(cy.get("ebike_uphill_speed_loss_per_pct", 0.02)) * np.nan_to_num(np.maximum(gr, 0)), 0)
    ve = ve * np.where(np.isin(surf, list(ROUGH)), float(cy.get("rough_surface_speed_factor", 0.75)),
                       np.where(np.isin(surf, list(UNPAVED)), float(cy.get("unpaved_speed_factor", 0.8)), 1.0))
    ve = np.maximum(ve, float(cy.get("ebike_min_speed_kmh", 10)))
    out["speed_kmh_ebike"] = np.round(np.where(dismount, float(cy.get("dismount_speed_kmh", 5)), ve), 2)
    out["route_penalty"] = np.where(dismount, float(cy.get("dismount_cost_factor", 2)), 1.0)
    out["dismount"] = dismount
    out["contraflow"] = _flag(_col(edges, "contraflow"))
    out["is_road"] = road
    return out


VARIABLE_FUNCTIONS[BIKE.name] = compute_bike_variables
