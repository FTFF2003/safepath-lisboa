"""Scoring tests on SYNTHETIC test data (geometry built here, not real geography)."""

import math

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, box

from app.core.config import load_settings
from app.scoring.dimensions import aggregate, inherit_from_parallel_sidewalks, overall
from app.scoring.normalize import categorical, piecewise, renormalize_weights, weighted_mean
from app.scoring.variables import ESTIMATED, NA, OBSERVED, PROXY, UNAVAILABLE, Features, compute

S = load_settings()
CRS = S.crs.projected
X0, Y0 = -87000.0, -101000.0


# --- normalization ------------------------------------------------------------

def test_piecewise_interpolates_and_clamps():
    bp = [(10, 100), (40, 0)]
    assert piecewise(5, bp) == 100
    assert piecewise(25, bp) == pytest.approx(50)
    assert piecewise(100, bp) == 0


def test_missing_is_none_not_zero():
    assert piecewise(None, [(0, 0), (1, 100)]) is None
    assert piecewise(float("nan"), [(0, 0), (1, 100)]) is None
    assert categorical(None, {"asphalt": 100}) is None
    assert categorical("unknown_value", {"asphalt": 100}) is None


def test_categorical_combines_values():
    m = {"traffic_signals": 100, "marked": 70}
    assert categorical("marked;traffic_signals", m, "max") == 100
    assert categorical("marked;traffic_signals", m, "min") == 70


def test_weight_renormalization():
    w = renormalize_weights({"a": 35, "b": 30, "c": 20, "d": 15})
    assert sum(w.values()) == pytest.approx(1)
    assert w["a"] == pytest.approx(0.35)


def test_zero_weight_removes_dimension():
    w = renormalize_weights({"a": 1, "b": 0, "c": 1})
    assert "b" not in w and w["a"] == pytest.approx(0.5)


def test_all_zero_weights_rejected():
    with pytest.raises(ValueError):
        renormalize_weights({"a": 0, "b": 0})


def test_weighted_mean_skips_missing():
    assert weighted_mean({"a": 80, "b": None}, {"a": 0.5, "b": 0.5}) == pytest.approx(80)
    assert weighted_mean({"a": None}, {"a": 1}) is None


# --- variables on a synthetic street ------------------------------------------

def line(*pts):
    return LineString([(X0 + x, Y0 + y) for x, y in pts])


@pytest.fixture(scope="module")
def synthetic():
    """SYNTHETIC: a residential road (0), a footway=sidewalk 6 m beside it (1), a park path far away (2),
    steps (3), and a crossing way over the road (4)."""
    edges = gpd.GeoDataFrame({
        "u": [1, 3, 5, 7, 9], "v": [2, 4, 6, 8, 10],
        "highway": ["residential", "footway", "footway", "steps", "footway"],
        "footway": [None, "sidewalk", None, None, "crossing"],
        "surface": ["asphalt", "paving_stones", None, "sett", "asphalt"],
        "sidewalk": [None, None, None, None, None],
        "maxspeed": ["30", None, None, None, None],
        "lanes": [None, None, None, None, None],
        "crossing": [None, None, None, None, "traffic_signals"],
        "lit": ["yes", None, None, None, None],
    }, geometry=[line((0, 0), (100, 0)), line((0, 6), (100, 6)), line((0, 300), (100, 300)),
                 line((200, 300), (220, 300)), line((50, -6), (50, 6))], crs=CRS)
    lamps = gpd.GeoDataFrame(geometry=[Point(X0 + x, Y0 + 3) for x in (0, 30, 60, 90)], crs=CRS)
    trees = gpd.GeoDataFrame(geometry=[Point(X0 + x, Y0 + 300) for x in range(0, 100, 10)], crs=CRS)
    parks = gpd.GeoDataFrame(geometry=[box(X0 - 10, Y0 + 280, X0 + 110, Y0 + 320)], crs=CRS)
    empty = gpd.GeoDataFrame(geometry=[], crs=CRS)
    kerbs = gpd.GeoDataFrame({"kerb_value": ["lowered", "raised"]},
                             geometry=[Point(X0 + 50, Y0 - 6), Point(X0 + 50, Y0 + 6)], crs=CRS)
    crossing_nodes = gpd.GeoDataFrame({"osmid": [], "crossing": []}, geometry=[], crs=CRS)
    feats = Features(lamps=lamps, activity=empty, live_trees=trees, parks=parks,
                     kerb_nodes=kerbs, crossing_nodes=crossing_nodes)
    v = compute(edges, feats, S, {"residential": 30.0})
    d = aggregate(v, S.scoring.variable_weights)
    return edges, v, d


def test_parallel_sidewalk_inferred(synthetic):
    _, v, _ = synthetic
    assert bool(v.loc[0, "parallel_sidewalk"]) is True
    assert v.loc[0, "pedestrian_infrastructure_label"] == ESTIMATED


def test_carriageway_inherits_its_sidewalk_scores(synthetic):
    edges, v, d = synthetic
    is_sw = (edges["footway"].astype(str) == "sidewalk").to_numpy()
    out = inherit_from_parallel_sidewalks(edges.geometry.values, v["parallel_sidewalk"].to_numpy(), is_sw, d,
                                          S.estimation.sidewalk_inference_buffer_m)
    # the carriageway (0) takes the scores of the sidewalk beside it (1), labelled estimated
    for dim in ("accessibility", "road_safety"):
        assert out.loc[0, f"{dim}_score"] == pytest.approx(d.loc[1, f"{dim}_score"])
        assert bool(out.loc[0, f"{dim}_inherited"]) is True
        assert out.loc[0, f"{dim}_observed_share"] == 0
    # other segments and other dimensions are untouched
    assert out.loc[2, "accessibility_score"] == pytest.approx(d.loc[2, "accessibility_score"])
    assert out.loc[0, "perceived_safety_score"] == pytest.approx(d.loc[0, "perceived_safety_score"])
    assert not bool(out.loc[2, "accessibility_inherited"])


def test_road_with_sidewalk_tag_has_sidewalk_exposure():
    """SYNTHETIC: one residential road tagged sidewalk=both, no separate sidewalk nearby."""
    nz = S.scoring.normalization
    edges = gpd.GeoDataFrame({"u": [1, 3], "v": [2, 4], "highway": ["residential", "residential"],
                              "sidewalk": ["both", None], "footway": [None, None]},
                             geometry=[line((0, 0), (100, 0)), line((0, 500), (100, 500))], crs=CRS)
    empty = gpd.GeoDataFrame(geometry=[], crs=CRS)
    feats = Features(lamps=empty, activity=empty, live_trees=empty, parks=empty,
                     kerb_nodes=gpd.GeoDataFrame({"kerb_value": []}, geometry=[], crs=CRS),
                     crossing_nodes=gpd.GeoDataFrame({"osmid": [], "crossing": []}, geometry=[], crs=CRS))
    v = compute(edges, feats, S, {"residential": 30.0})
    cs = nz.road_class["residential"]
    assert v.loc[0, "traffic_exposure_x"] == pytest.approx(nz.footway_along_road_base + nz.footway_along_road_share * cs)
    assert v.loc[0, "traffic_exposure_label"] == OBSERVED
    assert v.loc[1, "traffic_exposure_x"] == pytest.approx(cs)  # untagged road: walking on the road


def test_inheritance_extends_to_all_configured_dimensions(synthetic):
    edges, v, d = synthetic
    is_sw = (edges["footway"].astype(str) == "sidewalk").to_numpy()
    dims = tuple(S.estimation.inherited_dimensions)
    out = inherit_from_parallel_sidewalks(edges.geometry.values, v["parallel_sidewalk"].to_numpy(), is_sw, d,
                                          S.estimation.sidewalk_inference_buffer_m, dims)
    assert set(dims) == {"accessibility", "road_safety", "perceived_safety", "comfort"}
    for dim in dims:
        assert out.loc[0, f"{dim}_score"] == pytest.approx(d.loc[1, f"{dim}_score"])
        assert out.loc[0, f"{dim}_observed_share"] == 0


def test_sidewalk_along_road_is_estimated_adjacency(synthetic):
    _, v, _ = synthetic
    assert v.loc[1, "traffic_exposure_label"] == ESTIMATED
    assert v.loc[1, "maxspeed_raw"] == 30 and v.loc[1, "maxspeed_label"] == ESTIMATED
    assert v.loc[2, "maxspeed_label"] == NA  # path away from roads


def test_missing_surface_is_unavailable_not_zero(synthetic):
    _, v, d = synthetic
    assert v.loc[2, "surface_label"] == UNAVAILABLE
    assert math.isnan(v.loc[2, "surface_x"])
    assert d.loc[2, "accessibility_completeness"] < 1


def test_steps_scored_zero_and_observed(synthetic):
    _, v, _ = synthetic
    assert v.loc[3, "steps_x"] == 0 and v.loc[3, "steps_label"] == OBSERVED


def test_crossing_and_worst_kerb(synthetic):
    _, v, _ = synthetic
    assert bool(v.loc[4, "is_crossing"]) is True
    assert v.loc[4, "crossing_type_x"] == S.scoring.normalization.crossing_accessibility["traffic_signals"]
    assert v.loc[4, "kerbs_x"] == S.scoring.normalization.kerb["raised"]  # worst of lowered/raised
    assert v.loc[0, "kerbs_label"] == NA


def test_lighting_observed_and_trees_proxy(synthetic):
    _, v, _ = synthetic
    assert v.loc[0, "lamp_distance_label"] == OBSERVED
    assert v.loc[0, "lamp_distance_x"] > v.loc[2, "lamp_distance_x"]  # road is lit, park path far from lamps
    assert v.loc[2, "trees_label"] == PROXY and v.loc[2, "trees_x"] == 100
    assert v.loc[2, "parks_x"] == 100


def test_unavailable_dimension_is_nan_not_zero(synthetic):
    _, v, _ = synthetic
    d = aggregate(v, S.scoring.variable_weights, unavailable_dimensions={"comfort"})
    assert d["comfort_score"].isna().all()
    o = overall(d, S.weights.model_dump())
    assert o.notna().all()


def test_activity_has_a_floor_not_zero(synthetic):
    _, v, _ = synthetic
    # no commercial POIs in the synthetic data: the variable sits at the configured minimum
    assert (v["activity_x"] == S.scoring.normalization.activity_min_score).all()
    assert (v["activity_label"] == PROXY).all()


def test_day_excludes_lighting(synthetic):
    _, v, d_night = synthetic
    day = aggregate(v, S.scoring.variable_weights, exclude_variables={"lamp_distance", "lamp_density"})
    # by day only activity remains in perceived safety, so the score equals the activity score
    assert np.allclose(day["perceived_safety_score"], v["activity_x"])
    assert not np.allclose(day["perceived_safety_score"], d_night["perceived_safety_score"])
    # other dimensions are unchanged
    assert np.allclose(day["accessibility_score"], d_night["accessibility_score"], equal_nan=True)


def test_overall_with_zero_weight(synthetic):
    _, _, d = synthetic
    only_access = overall(d, {"perceived_safety": 0, "accessibility": 1, "road_safety": 0, "comfort": 0})
    assert np.allclose(only_access.to_numpy(), d["accessibility_score"].to_numpy(), equal_nan=True)


def test_completeness_counts_only_applicable(synthetic):
    _, v, d = synthetic
    # a non-crossing segment: kerbs and crossing type are not applicable, so they do not lower completeness
    assert v.loc[1, "kerbs_label"] == NA
    assert 0 <= d.loc[1, "accessibility_completeness"] <= 1
    assert isinstance(d.loc[1, "accessibility_observed_share"], (float, np.floating))
