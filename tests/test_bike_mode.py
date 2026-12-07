"""Cycling mode (v0.3 Phase 4) on SYNTHETIC edges and layers (not real geography)."""

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, box

CRS = "EPSG:3763"
X0, Y0 = -87000.0, -101000.0


def _params():
    from app.core.config import load_settings
    from safepath_core import RoutingParams, ScoringParams
    cfg = load_settings().model_dump(by_alias=True)
    return ScoringParams.from_dict(cfg, "bike"), RoutingParams.from_dict(cfg, "bike")


def _line(x0, y0, x1, y1):
    return LineString([(X0 + x0, Y0 + y0), (X0 + x1, Y0 + y1)])


def test_bike_params_from_overrides():
    sp, rp = _params()
    assert sp.mode == "bike" and rp.mode == "bike"
    assert sp.dimension_weights == {"cycling_infrastructure": 30, "road_safety": 25, "slope": 30, "surface": 15,
                                    "perceived_safety": 0}
    assert set(sp.variable_weights) == set(sp.dimension_weights)       # walking dimensions left out
    assert sp.variable_weights["perceived_safety"] == {"lamp_distance": 0, "lamp_density": 0}
    assert rp.max_detour_ratio == 1.3 and rp.lambda_ == 2
    # GIRA: only the e-bike variant (the walking lighting / night-activity variants are not inherited)
    assert sp.experimental_variants == {"ebike": {"slope": {"directional_slope": 0, "directional_slope_ebike": 1}}}
    assert sp.variable_weights["slope"] == {"directional_slope": 1, "directional_slope_ebike": 0}


def test_bike_variables():
    """SYNTHETIC: one edge per case, 100 m each, spread 200 m apart so they do not interact."""
    from safepath_core import Layers
    from safepath_core.cycling import compute_bike_variables
    sp, _ = _params()
    rows = [  # highway, extra tags, grade
        ("cycleway", {}, 0.0),                                 # 0 segregated
        ("residential", {"maxspeed": "30"}, 6.0),               # 1 calm (observed 30), uphill 6%
        ("residential", {}, -6.0),                              # 2 traffic; downhill 6% not penalized
        ("footway", {"bicycle": "designated"}, 3.0),            # 3 shared path; uphill 3%
        ("residential", {"bicycle": "dismount"}, 0.0),          # 4 dismount
        ("residential", {"surface": "sett"}, 0.0),              # 5 setts
        ("tertiary", {"surface": "asphalt"}, 0.0),              # 6 tram rails along it; CML painted lane
        ("tertiary", {}, 0.0),                                  # 7 a CML track runs beside this road
    ]
    lines, recs = [], []
    for i, (hw, tags, gr) in enumerate(rows):
        lines.append(_line(0, 200 * i, 100, 200 * i))
        recs.append({"u": i, "v": 100 + i, "key": 0, "highway": hw, "grade_pct": gr, "slope_source": "lidar", **tags})
    edges = gpd.GeoDataFrame(pd.DataFrame(recs), geometry=lines, crs=CRS)
    tram = gpd.GeoDataFrame(geometry=[_line(0, 200 * 6 + 1, 100, 200 * 6 + 1)], crs=CRS)
    lanes = gpd.GeoDataFrame({"infra_class": ["painted_lane", "segregated"]},
                             geometry=[_line(0, 200 * 6 + 2, 100, 200 * 6 + 2), _line(0, 200 * 7 + 5, 100, 200 * 7 + 5)],
                             crs=CRS)
    v = compute_bike_variables(Layers(edges=edges, nodes=gpd.GeoDataFrame(geometry=[], crs=CRS), cycle_lanes=lanes,
                                      tram_rails=tram), sp)
    infra = list(v.cycle_infrastructure_raw)
    # minor streets with no tagged limit: residential (estimated); main roads without infrastructure: traffic;
    # the road beside a CML track does not get the track's class
    assert infra == ["segregated", "shared_calm", "residential_estimated", "shared_path", "dismount",
                     "residential_estimated", "painted_lane", "traffic"]
    assert v.cycle_infrastructure_x[0] == 100 and v.cycle_infrastructure_x[2] == 40 and v.cycle_infrastructure_x[7] == 20
    assert v.cycle_infrastructure_label[2] == "estimated"
    assert v.directional_slope_x[1] == pytest.approx(45) and v.directional_slope_x[2] == pytest.approx(100)
    assert v.directional_slope_x[3] == pytest.approx(85)
    assert v.riding_surface_x[5] == 20 and v.riding_surface_x[6] == 15 and bool(v.tram_rails[6])
    assert v.speed_kmh[0] == pytest.approx(15) and v.speed_kmh[3] == pytest.approx(15 * (1 - 0.08 * 3), abs=0.01)
    assert v.speed_kmh[4] == 5 and v.route_penalty[4] == 2 and v.route_penalty[0] == 1
    assert v.speed_kmh[5] == pytest.approx(15 * 0.75)
    # GIRA e-bike: 6% uphill costs much less (piecewise 4% -> 95, 8% -> 75: 85 at 6%); downhill unchanged
    assert v.directional_slope_ebike_x[1] == pytest.approx(85) and v.directional_slope_ebike_x[2] == pytest.approx(100)
    assert v.speed_kmh_ebike[1] == pytest.approx(max(18 * (1 - 0.02 * 6), 10), abs=0.01)
    assert v.speed_kmh_ebike[4] == 5   # walking the bicycle stays at walking speed
    assert v.traffic_exposure_x[0] == 100 and v.maxspeed_label[0] == "not_applicable"


def _graph(edges_extra: dict):
    """SYNTHETIC: a direct road A-B (100 m) and a detour A-C-B (2 x 60 m) along a cycle track."""
    from safepath_core import Graph
    pts = {1: (0, 0), 2: (100, 0), 3: (50, 33.2)}
    rows, geoms = [], []
    for (u, v), extra in edges_extra.items():
        for a, b in ((u, v), (v, u)):
            line = _line(*pts[a], *pts[b])
            rows.append({"u": a, "v": b, "key": 0, "length": line.length, **extra})
            geoms.append(line)
    e = gpd.GeoDataFrame(rows, geometry=geoms, crs=CRS)
    nodes = gpd.GeoDataFrame({"osmid": list(pts), "x": [X0 + p[0] for p in pts.values()],
                              "y": [Y0 + p[1] for p in pts.values()]},
                             geometry=[Point(X0 + x, Y0 + y) for x, y in pts.values()], crs=CRS)
    return Graph(e, nodes, box(X0 - 50, Y0 - 50, X0 + 150, Y0 + 100), mode="bike")


def _scores(score, comp=1.0):
    from safepath_core import BIKE
    return {f"{d}_{w}": (score if w == "score" else comp) for d in BIKE.dimensions
            for w in ("score", "completeness", "observed_share")}


def test_bike_routes_penalty_and_travel_time():
    from safepath_core.routing import compute_routes, travel_time_min
    sp, rp = _params()
    road = {"highway": "secondary", **_scores(40), "speed_kmh": 15.0, "route_penalty": 1.0}
    track = {"highway": "cycleway", **_scores(100), "speed_kmh": 10.0, "route_penalty": 1.0}
    g = _graph({(1, 2): road, (1, 3): track, (3, 2): track})
    o, d = g.snap(X0 - 0.5, Y0 + 0.1), g.snap(X0 + 100.5, Y0 + 0.1)
    res = {r.route_type: r for r in compute_routes(g, o, d, sp.dimension_weights, "night", False, rp, lam=4)}
    assert set(res) == {"shortest", "best_score"}                  # the cycling mode offers no "most accessible"
    assert res["shortest"].path.length_m == pytest.approx(100, abs=1)
    assert res["best_score"].path.length_m > 110                   # the track, within the 1.3 detour limit
    assert travel_time_min(res["best_score"].path, 15) == pytest.approx(res["best_score"].path.length_m / (10 * 1000 / 60), rel=1e-6)
    # walking with the bicycle on the track (penalty 2) keeps the best-score route on the road
    track_d = {**track, "route_penalty": 2.0}
    g2 = _graph({(1, 2): {**road, **_scores(90)}, (1, 3): track_d, (3, 2): track_d})
    res2 = {r.route_type: r for r in compute_routes(g2, g2.snap(X0 - 0.5, Y0 + 0.1), g2.snap(X0 + 100.5, Y0 + 0.1),
                                                     sp.dimension_weights, "night", False, rp, lam=4)}
    assert res2["best_score"].path.length_m == pytest.approx(100, abs=1)
    assert res2["shortest"].path.length_m == pytest.approx(100, abs=1)


class _FlatTerrain:
    """SYNTHETIC terrain: 50 m everywhere (only the start height of a profile is read from it)."""
    def heights(self, x, y):
        return np.full(len(np.atleast_1d(x)), 50.0)


def test_elevation_profile_and_cycling_summary():
    """SYNTHETIC: a route up a 4% track (60 m x 2) — profile integrates the signed grade; summary sums the kinds."""
    from safepath_core.routing import compute_routes
    from app.routing.profiles import cycling_summary, elevation_profile
    sp, rp = _params()
    road = {"highway": "secondary", **_scores(40), "speed_kmh": 15.0, "route_penalty": 1.0, "grade_pct": 0.0,
            "cycle_infrastructure_raw": "traffic", "riding_surface_raw": "sett", "tram_rails": "True"}
    track = {"highway": "cycleway", **_scores(100), "speed_kmh": 10.0, "route_penalty": 1.0, "grade_pct": 4.0,
             "cycle_infrastructure_raw": "segregated", "riding_surface_raw": "asphalt", "tram_rails": "False"}
    g = _graph({(1, 2): road, (1, 3): track, (3, 2): track})
    res = {r.route_type: r for r in compute_routes(g, g.snap(X0 - 0.5, Y0 + 0.1), g.snap(X0 + 100.5, Y0 + 0.1),
                                                    sp.dimension_weights, "night", False, rp, lam=4)}
    best, short = res["best_score"].path, res["shortest"].path
    prof = elevation_profile(best, _FlatTerrain())
    assert prof[0] == [0.0, 50.0]
    assert prof[-1][0] == pytest.approx(best.length_m, abs=0.5)
    assert prof[-1][1] == pytest.approx(50 + 0.04 * best.length_m, abs=0.1)   # both reverse edges also carry +4%
    cb, cs = cycling_summary(best), cycling_summary(short)
    assert cb["segregated_km"] == pytest.approx(best.length_m / 1000, abs=0.001) and cb["main_road_km"] == 0
    assert cs["main_road_km"] == pytest.approx(0.1, abs=0.001) and cs["rough_or_tram_km"] == pytest.approx(0.1, abs=0.001)
    assert cb["climb_m"] == pytest.approx(0.04 * best.length_m, abs=1) and not cb["validated"]
