"""Slopes (v0.3 Phase 2) on SYNTHETIC terrain and SYNTHETIC edges (not real geography)."""

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import LineString, Point

CRS = "EPSG:3763"
X0, Y0 = -87000.0, -101000.0


def _terrain(tmp_path, f):
    """One 2 m tile, 400 m × 400 m, heights f(x, y) at the cell centres."""
    res, n = 2.0, 200
    xs = X0 - 100 + res * (np.arange(n) + 0.5)
    ys = Y0 + 300 - res * (np.arange(n) + 0.5)
    X, Y = np.meshgrid(xs, ys)
    z = f(X - X0, Y - Y0).astype("float32")
    p = tmp_path / "MDT-2m-test.tif"
    with rasterio.open(p, "w", driver="GTiff", height=n, width=n, count=1, dtype="float32", crs=CRS, nodata=-999,
                       transform=from_origin(X0 - 100, Y0 + 300, res, res)) as dst:
        dst.write(z, 1)
    from app.scoring.slopes import TerrainModel
    return TerrainModel(str(tmp_path))


def _network(pairs, pts, tags=None):
    rows, geoms = [], []
    for i, (u, v) in enumerate(pairs):
        for a, b in ((u, v), (v, u)):
            line = LineString([(X0 + pts[a][0], Y0 + pts[a][1]), (X0 + pts[b][0], Y0 + pts[b][1])])
            rows.append({"u": a, "v": b, "key": 0, "highway": "residential", **((tags or {}).get(i, {}))})
            geoms.append(line)
    edges = gpd.GeoDataFrame(rows, geometry=geoms, crs=CRS)
    nodes = gpd.GeoDataFrame({"osmid": list(pts)}, geometry=[Point(X0 + x, Y0 + y) for x, y in pts.values()], crs=CRS)
    return edges, nodes


def test_signed_grade_per_direction(tmp_path):
    """SYNTHETIC: a plane rising 8% towards +x; an edge along x and a short one (< 10 m)."""
    from app.scoring.slopes import edge_slopes
    terrain = _terrain(tmp_path, lambda x, y: 50 + 0.08 * x)
    edges, nodes = _network([(1, 2), (2, 3)], {1: (0, 0), 2: (100, 0), 3: (106, 0)})
    s = edges.join(edge_slopes(edges, nodes, terrain))
    up = s[(s.u == 1) & (s.v == 2)].iloc[0]
    down = s[(s.u == 2) & (s.v == 1)].iloc[0]
    assert up.grade_pct == pytest.approx(8.0, abs=0.05) and down.grade_pct == pytest.approx(-8.0, abs=0.05)
    assert up.grade_max10_pct == pytest.approx(8.0, abs=0.05) and up.slope_source == "lidar"
    short = s[(s.u == 2) & (s.v == 3)].iloc[0]   # 6 m: 10 m baseline centred on the edge
    assert short.grade_pct == pytest.approx(8.0, abs=0.05)


def test_bridge_interpolated_between_ground_nodes(tmp_path):
    """SYNTHETIC: flat ground at 20 m with a 15 m deep valley; a bridge in two pieces crosses it level."""
    from app.scoring.slopes import edge_slopes
    terrain = _terrain(tmp_path, lambda x, y: np.where((x > 30) & (x < 170), 5.0, 20.0))
    pts = {1: (0, 0), 2: (20, 0), 3: (100, 0), 4: (180, 0), 5: (200, 0)}
    tags = {1: {"bridge": "yes"}, 2: {"bridge": "yes"}}
    edges, nodes = _network([(1, 2), (2, 3), (3, 4), (4, 5)], pts, tags)
    s = edges.join(edge_slopes(edges, nodes, terrain))
    br = s[s.bridge.astype(str) == "yes"]
    assert (br.slope_source == "interpolated").all()
    assert br.grade_pct.abs().max() == pytest.approx(0.0, abs=0.01)   # the deck stays level, not down into the valley


def test_slope_variable_scores_and_labels():
    """SYNTHETIC: grades scored with the DL 163/2006 breakpoints; steps not applicable; no columns = unavailable."""
    from app.core.config import load_settings
    from safepath_core import Layers, ScoringParams, compute_variables
    sp = ScoringParams.from_dict(load_settings().model_dump(by_alias=True))
    lines = [LineString([(X0 + 60 * i, Y0), (X0 + 60 * i + 50, Y0)]) for i in range(5)]
    edges = gpd.GeoDataFrame({"u": range(5), "v": range(10, 15),
                              "highway": ["residential", "residential", "residential", "steps", "footway"],
                              "grade_pct": [3.0, -6.0, 12.5, 20.0, np.nan],
                              "slope_source": ["lidar", "lidar", "interpolated", "lidar", None]}, geometry=lines, crs=CRS)
    v = compute_variables(Layers(edges=edges, nodes=gpd.GeoDataFrame(geometry=[], crs=CRS)), sp)
    assert list(v.slope_x[:3]) == pytest.approx([100, 70, 0])
    assert list(v.slope_label) == ["observed", "observed", "estimated", "not_applicable", "unavailable"]
    v2 = compute_variables(Layers(edges=edges.drop(columns=["grade_pct", "slope_source"]),
                                  nodes=gpd.GeoDataFrame(geometry=[], crs=CRS)), sp)
    assert (v2.slope_label[:3] == "unavailable").all() and v2.slope_label[3] == "not_applicable"
