"""safepath_core is an independent library: no web framework, no OSM download library, no app imports.
Exercised here on SYNTHETIC test data (not real geography), through its own API only."""

import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

BACKEND = Path(__file__).resolve().parents[1] / "backend"
X0, Y0 = -87000.0, -101000.0
CRS = "EPSG:3763"


def test_core_imports_no_framework():
    code = ("import sys; import safepath_core, safepath_core.graph, safepath_core.routing, safepath_core.scoring; "
            "bad = [m for m in ('fastapi', 'osmnx', 'networkx', 'pydantic', 'app', 'yaml') if m in sys.modules]; "
            "print(','.join(bad))")
    out = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "", f"safepath_core imported {out.stdout.strip()}"


def _params():
    from app.core.config import load_settings
    from safepath_core import RoutingParams, ScoringParams
    cfg = load_settings().model_dump(by_alias=True)
    return ScoringParams.from_dict(cfg), RoutingParams.from_dict(cfg)


def test_score_and_route_on_generic_layers():
    """SYNTHETIC: a road A-B (100 m) and a lit, tree-lined footway detour A-C-B (2 x 60 m)."""
    from safepath_core import Layers, WalkGraph, compute_routes, score_network
    sp, rp = _params()
    pts = {1: (0, 0), 2: (100, 0), 3: (50, 33.2)}
    pairs = [(1, 2, "secondary"), (1, 3, "footway"), (3, 2, "footway")]
    rows, geoms = [], []
    for u, v, hw in pairs:
        for a, b in ((u, v), (v, u)):
            line = LineString([(X0 + pts[a][0], Y0 + pts[a][1]), (X0 + pts[b][0], Y0 + pts[b][1])])
            rows.append({"u": a, "v": b, "key": 0, "highway": hw, "length": line.length})
            geoms.append(line)
    edges = gpd.GeoDataFrame(rows, geometry=geoms, crs=CRS)
    nodes = gpd.GeoDataFrame({"osmid": list(pts), "x": [X0 + p[0] for p in pts.values()],
                              "y": [Y0 + p[1] for p in pts.values()]},
                             geometry=[Point(X0 + x, Y0 + y) for x, y in pts.values()], crs=CRS)
    lamps = gpd.GeoDataFrame(geometry=[Point(X0 + x, Y0 + 20) for x in range(10, 100, 10)], crs=CRS)
    trees = gpd.GeoDataFrame(geometry=[Point(X0 + x, Y0 + 25) for x in range(10, 100, 5)], crs=CRS)
    scored = score_network(Layers(edges=edges, nodes=nodes, lamps=lamps, live_trees=trees), sp)
    e = edges.join(scored.dimensions)
    assert e.loc[e.highway == "footway", "overall_default"].min() > e.loc[e.highway == "secondary", "overall_default"].max()
    g = WalkGraph(e, nodes, box(X0 - 50, Y0 - 50, X0 + 150, Y0 + 100))
    o, d = g.snap(X0 - 0.5, Y0 + 0.1), g.snap(X0 + 100.5, Y0 + 0.1)
    res = {r.route_type: r for r in compute_routes(g, o, d, sp.dimension_weights, "night", False, rp, lam=4)}
    assert res["shortest"].path.length_m == pytest.approx(100, abs=1)
    assert res["best_score"].path.length_m > 110  # takes the lit footway within the 1.4x detour limit
    assert np.isfinite(res["best_score"].path.lengths).all()


def test_inventory_unavailable_outside_coverage():
    """SYNTHETIC: lamps exist, but the second segment lies outside the inventory's coverage polygon."""
    from safepath_core import Layers, compute_variables
    sp, _ = _params()
    lines = [LineString([(X0, Y0), (X0 + 50, Y0)]), LineString([(X0 + 500, Y0), (X0 + 550, Y0)])]
    edges = gpd.GeoDataFrame({"u": [1, 3], "v": [2, 4], "highway": ["footway", "footway"]}, geometry=lines, crs=CRS)
    lamps = gpd.GeoDataFrame(geometry=[Point(X0 + 25, Y0 + 5), Point(X0 + 525, Y0 + 5)], crs=CRS)
    cover = box(X0 - 10, Y0 - 10, X0 + 100, Y0 + 10)
    v = compute_variables(Layers(edges=edges, nodes=gpd.GeoDataFrame(geometry=[], crs=CRS), lamps=lamps,
                                 live_trees=lamps, lamps_coverage=cover, trees_coverage=cover), sp)
    assert v.loc[0, "lamp_distance_label"] == "observed" and v.loc[1, "lamp_distance_label"] == "unavailable"
    assert np.isnan(v.loc[1, "lamp_distance_x"]) and np.isnan(v.loc[1, "lamp_density_x"])
    assert v.loc[1, "trees_label"] == "unavailable" and np.isnan(v.loc[1, "trees_x"])


def test_angle_check_rejects_perpendicular_sidewalk():
    """SYNTHETIC: a road with a sidewalk of a side street crossing it at 90 degrees within 15 m along most of it."""
    from safepath_core import Layers, compute_variables
    sp, _ = _params()
    sp.estimation.sidewalk_inference_max_angle_deg = 30
    road = LineString([(X0, Y0), (X0 + 20, Y0)])
    perpendicular = [LineString([(X0 + x, Y0 - 30), (X0 + x, Y0 + 30)]) for x in (2, 18)]
    parallel_road = LineString([(X0, Y0 + 100), (X0 + 20, Y0 + 100)])
    parallel_sw = LineString([(X0, Y0 + 106), (X0 + 20, Y0 + 106)])
    edges = gpd.GeoDataFrame({"u": [1, 3, 5, 7, 9], "v": [2, 4, 6, 8, 10],
                              "highway": ["residential", "footway", "footway", "residential", "footway"],
                              "footway": [None, "sidewalk", "sidewalk", None, "sidewalk"]},
                             geometry=[road, *perpendicular, parallel_road, parallel_sw], crs=CRS)
    v = compute_variables(Layers(edges=edges, nodes=gpd.GeoDataFrame(geometry=[], crs=CRS)), sp)
    assert bool(v.loc[0, "parallel_sidewalk_no_angle"]) and not bool(v.loc[0, "parallel_sidewalk"])
    assert bool(v.loc[3, "parallel_sidewalk"])


def test_lamp_distance_category_and_mask():
    """SYNTHETIC: two streets with lamps 30 m and 330 m away, and a footway inside a masked area with no lamps. Only the
    street far from lamps is in "sem candeeiros públicos próximos"; the footway in the mask is unavailable."""
    from safepath_core import Layers, compute_variables
    from safepath_core.params import LampDistanceIndicator
    from safepath_core.scoring import longest_lamp_gap, no_lamps_nearby
    sp, _ = _params()
    lines = [LineString([(X0, Y0), (X0 + 100, Y0)]), LineString([(X0, Y0 + 300), (X0 + 100, Y0 + 300)]),
             LineString([(X0 + 500, Y0), (X0 + 560, Y0)])]
    edges = gpd.GeoDataFrame({"u": [1, 3, 5], "v": [2, 4, 6], "highway": ["primary", "residential", "footway"]},
                             geometry=lines, crs=CRS)
    lamps = gpd.GeoDataFrame(geometry=[Point(X0 + x, Y0 + 30) for x in range(0, 101, 25)], crs=CRS)
    mask = box(X0 + 450, Y0 - 50, X0 + 650, Y0 + 50)
    v = compute_variables(Layers(edges=edges, nodes=gpd.GeoDataFrame(geometry=[], crs=CRS), lamps=lamps,
                                 lamps_mask=mask), sp)
    far = no_lamps_nearby(v, LampDistanceIndicator(far_threshold_m=60))
    assert list(far[:2]) == [0.0, 1.0]
    assert bool(v.loc[2, "lighting_masked"]) and np.isnan(far[2]) and v.loc[2, "lamp_distance_label"] == "unavailable"
    gaps = longest_lamp_gap(edges.geometry.values[:1], lamps.geometry.values, 40)
    assert gaps[0] == pytest.approx(25, abs=0.5)


def test_pedestrian_exclusions_rules():
    """SYNTHETIC ways: motorroad and foot=no are excluded; access=no only on fast roads and links; foot=yes wins."""
    from app.network.build import restricted_way_ids
    ways = gpd.GeoDataFrame({"id": [1, 2, 3, 4, 5], "highway": ["trunk", "service", "primary_link", "trunk", "footway"],
                             "motorroad": ["yes", None, None, "yes", None], "foot": [None, None, None, "yes", "no"],
                             "access": [None, "no", "no", None, None]},
                            geometry=[LineString([(0, 0), (1, 0)])] * 5, crs=CRS)
    r = restricted_way_ids(ways)
    assert r == {1: "motorroad=yes", 3: "access=no", 5: "foot=no"}


def test_paths_closed_at_night():
    """SYNTHETIC: a short path through a cemetery (closed at night) and a longer street around it. By day the route
    crosses the cemetery; at night it goes around, and the cemetery path's lighting is not applicable."""
    from safepath_core import Layers, WalkGraph, compute_routes, score_network
    sp, rp = _params()
    pts = {1: (0, 0), 2: (100, 0), 3: (50, 60)}
    rows, geoms = [], []
    for u, v, hw in [(1, 2, "footway"), (1, 3, "residential"), (3, 2, "residential")]:
        for a, b in ((u, v), (v, u)):
            line = LineString([(X0 + pts[a][0], Y0 + pts[a][1]), (X0 + pts[b][0], Y0 + pts[b][1])])
            rows.append({"u": a, "v": b, "key": 0, "highway": hw, "length": line.length})
            geoms.append(line)
    edges = gpd.GeoDataFrame(rows, geometry=geoms, crs=CRS)
    nodes = gpd.GeoDataFrame({"osmid": list(pts), "x": [X0 + p[0] for p in pts.values()],
                              "y": [Y0 + p[1] for p in pts.values()]},
                             geometry=[Point(X0 + x, Y0 + y) for x, y in pts.values()], crs=CRS)
    cemetery = box(X0 + 20, Y0 - 20, X0 + 80, Y0 + 20)
    scored = score_network(Layers(edges=edges, nodes=nodes, closed_at_night=cemetery), sp)
    assert scored.variables.loc[0, "lamp_distance_label"] == "not_applicable"
    e = edges.join(scored.variables[["closed_at_night"]]).join(scored.dimensions)
    g = WalkGraph(e, nodes, box(X0 - 50, Y0 - 50, X0 + 150, Y0 + 120))
    from safepath_core.routing import closed_edges
    o, d = g.snap(X0 - 0.5, Y0 + 0.1), g.snap(X0 + 100.5, Y0 + 0.1)
    day = {r.route_type: r for r in compute_routes(g, o, d, sp.dimension_weights, "day", False, rp)}
    shut = closed_edges(g, "night")  # at night the points snap to the open street, not the cemetery path
    o, d = g.snap(X0 - 0.5, Y0 + 0.1, exclude=shut), g.snap(X0 + 100.5, Y0 + 0.1, exclude=shut)
    night = {r.route_type: r for r in compute_routes(g, o, d, sp.dimension_weights, "night", False, rp)}
    assert day["shortest"].path.length_m == pytest.approx(100, abs=1)
    assert night["shortest"].path.length_m > 150  # around the cemetery


def test_zero_weight_variable_is_not_used_and_experimental_variant():
    """SYNTHETIC: with lighting at weight 0, perceived safety equals the activity score and its completeness ignores
    the lighting variables; the experimental variant (v0.1 weights) is stored with a _lit suffix."""
    from safepath_core import Layers, score_network
    sp, _ = _params()
    sp.variable_weights = {**sp.variable_weights, "perceived_safety": {"lamp_distance": 0, "lamp_density": 0, "activity": 1}}
    sp.experimental_variants = {"lit": {"perceived_safety": {"lamp_distance": 0.4, "lamp_density": 0.3, "activity": 0.3}}}
    edges = gpd.GeoDataFrame({"u": [1], "v": [2], "highway": ["footway"]},
                             geometry=[LineString([(X0, Y0), (X0 + 50, Y0)])], crs=CRS)
    lamps = gpd.GeoDataFrame(geometry=[Point(X0 + 25, Y0 + 5)], crs=CRS)
    s = score_network(Layers(edges=edges, nodes=gpd.GeoDataFrame(geometry=[], crs=CRS), lamps=lamps), sp)
    v, d = s.variables, s.dimensions
    assert d.loc[0, "perceived_safety_score"] == pytest.approx(v.loc[0, "activity_x"])
    assert d.loc[0, "perceived_safety_completeness"] == 1.0
    assert d.loc[0, "perceived_safety_score_lit"] > d.loc[0, "perceived_safety_score"]  # lamp 5 m away scores high
    assert "overall_default_lit" in d.columns
