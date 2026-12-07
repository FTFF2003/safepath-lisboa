"""Travel modes in safepath_core (v0.3 Phase 3), on SYNTHETIC data (not real geography)."""

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, box

CRS = "EPSG:3763"
X0, Y0 = -87000.0, -101000.0


def test_mode_registry():
    from safepath_core import DEFAULT_MODE, MODES, WALK, UnknownMode, get_mode
    from safepath_core.scoring import DIMENSION_VARIABLES, DIMENSIONS, X_COLUMN
    assert DEFAULT_MODE == "walk" and set(MODES) == {"walk", "bike"} and get_mode() is WALK and get_mode("walk") is WALK
    with pytest.raises(UnknownMode):
        get_mode("car")
    # the v0.2 names still describe the walking mode
    assert DIMENSIONS == WALK.dimensions
    assert DIMENSION_VARIABLES == {d: list(v) for d, v in WALK.dimension_variables.items()}
    assert X_COLUMN == dict(WALK.x_columns) and WALK.x_column("road_safety", "crossing_type") == "crossing_type_rs_x"
    assert WALK.route_types == ("best_score", "most_accessible")


def test_params_for_mode_and_overrides():
    from safepath_core.params import RoutingParams, ScoringParams, for_mode
    from app.core.config import load_settings
    cfg = load_settings().model_dump(by_alias=True)
    assert ScoringParams.from_dict(cfg).mode == "walk" and RoutingParams.from_dict(cfg).mode == "walk"
    over = {**cfg, "modes": {"default": "walk", "enabled": ["walk"],
                             "overrides": {"other": {"routing": {"lambda": 3.0}, "weights": {"comfort": 0}}}}}
    name, merged = for_mode(over, "other")
    assert name == "other" and merged["routing"]["lambda"] == 3.0 and merged["weights"]["comfort"] == 0
    assert merged["weights"]["accessibility"] == cfg["weights"]["accessibility"]  # deep merge keeps the rest
    assert for_mode(over)[1]["routing"] == cfg["routing"]                          # walking: no override


def test_graph_carries_its_mode():
    """SYNTHETIC: a two-edge network; WalkGraph (v0.2 name) is the same class as Graph."""
    from safepath_core import Graph, UnknownMode, WalkGraph
    assert WalkGraph is Graph
    lines = [LineString([(X0, Y0), (X0 + 50, Y0)]), LineString([(X0 + 50, Y0), (X0, Y0)])]
    edges = gpd.GeoDataFrame({"u": [1, 2], "v": [2, 1], "length": [50.0, 50.0]}, geometry=lines, crs=CRS)
    nodes = gpd.GeoDataFrame({"osmid": [1, 2], "x": [X0, X0 + 50], "y": [Y0, Y0]},
                             geometry=[Point(X0, Y0), Point(X0 + 50, Y0)], crs=CRS)
    assert Graph(edges, nodes, box(X0 - 10, Y0 - 10, X0 + 60, Y0 + 10)).mode == "walk"
    with pytest.raises(UnknownMode):
        Graph(edges, nodes, box(X0 - 10, Y0 - 10, X0 + 60, Y0 + 10), mode="car")
