"""GIRA trips (v0.3) on SYNTHETIC networks (not real geography): a straight street 4 km long, walking and cycling."""

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point, box

CRS = "EPSG:3763"
X0, Y0 = -87000.0, -101000.0
XS = list(range(0, 4001, 250))   # nodes every 250 m along x


def _graph(mode, extra):
    from safepath_core import Graph
    rows, geoms = [], []
    for a, b in zip(XS[:-1], XS[1:]):
        for u, v in ((a, b), (b, a)):
            line = LineString([(X0 + u, Y0), (X0 + v, Y0)])
            rows.append({"u": u + 1, "v": v + 1, "key": 0, "length": line.length, "highway": "residential", **extra})
            geoms.append(line)
    e = gpd.GeoDataFrame(rows, geometry=geoms, crs=CRS)
    nodes = gpd.GeoDataFrame({"osmid": [x + 1 for x in XS], "x": [X0 + x for x in XS], "y": [Y0] * len(XS)},
                             geometry=[Point(X0 + x, Y0) for x in XS], crs=CRS)
    return Graph(e, nodes, box(X0 - 50, Y0 - 50, X0 + 4050, Y0 + 50), mode=mode)


def _setup():
    from safepath_core import BIKE
    from safepath_core.gira import GiraParams, Stations
    walk = _graph("walk", {})
    scores = {f"{d}_{w}": (80.0 if w == "score" else 1.0) for d in BIKE.dimensions for w in ("score", "completeness", "observed_share")}
    bike = _graph("bike", {**scores, "speed_kmh": 15.0, "speed_kmh_ebike": 18.0, "route_penalty": 1.0})
    # two stations: near x = 250 and x = 3750 (nodes 251 and 3751), 20 m and 10 m from their nodes
    st = Stations(ids=np.array(["1", "2"]), names=np.array(["Start St", "End St"]),
                  x=np.array([X0 + 250, X0 + 3750]), y=np.array([Y0 + 20, Y0 + 10]),
                  walk_node=np.array([251, 3751]), bike_node=np.array([251, 3751]),
                  walk_link_m=np.array([20.0, 10.0]), bike_link_m=np.array([20.0, 10.0]))
    return walk, bike, st, GiraParams(walk_speed_kmh=4.8)


def _rp():
    from safepath_core import RoutingParams
    return RoutingParams(lambda_=2.0)


W = {"cycling_infrastructure": 30, "road_safety": 25, "slope": 30, "surface": 15}


def test_three_parts_times_and_links():
    from safepath_core.gira import plan_gira
    walk, bike, st, p = _setup()
    o, d = walk.snap(X0, Y0), walk.snap(X0 + 4000, Y0)
    tr = plan_gira(walk, bike, o, d, st, W, p, _rp(), electric=True)
    assert tr.status == "ok" and tr.worth and (tr.start, tr.end) == (0, 1)
    assert tr.walk1.length_m == pytest.approx(250, abs=1) and tr.walk2.length_m == pytest.approx(250, abs=1)
    assert tr.walk1_m == pytest.approx(250 + 40, abs=1)          # station links (walking + cycling network) counted
    assert tr.walk2_m == pytest.approx(250 + 20, abs=1) and tr.link_m == pytest.approx(60)
    assert tr.bike.length_m == pytest.approx(3500, abs=1)
    assert tr.bike_min == pytest.approx(3500 / (18 * 1000 / 60), rel=1e-6)
    assert tr.walk_min == pytest.approx((290 + 270) / 80, rel=1e-6) and tr.dock_min == 2
    assert tr.total_min == pytest.approx(tr.walk_min + tr.bike_min + 2, rel=1e-9)
    assert tr.walking_only_min == pytest.approx(4000 / 80, rel=1e-6)
    assert tr.saving_min == pytest.approx(tr.walking_only_min - tr.total_min, rel=1e-9)
    classic = plan_gira(walk, bike, o, d, st, W, p, _rp(), electric=False)
    assert classic.bike_min == pytest.approx(3500 / 250, rel=1e-6) and classic.total_min > tr.total_min


def test_links_count_in_the_total():
    from safepath_core.gira import plan_gira
    walk, bike, st, p = _setup()
    o, d = walk.snap(X0, Y0), walk.snap(X0 + 4000, Y0)
    base = plan_gira(walk, bike, o, d, st, W, p, _rp())
    st.bike_link_m = st.bike_link_m + np.array([115.0, 0.0])      # the start station 115 m further from its node
    far = plan_gira(walk, bike, o, d, st, W, p, _rp())
    assert far.walk1_m - base.walk1_m == pytest.approx(115, abs=0.01)
    assert far.total_min - base.total_min == pytest.approx(115 / 80, rel=1e-6)


def test_worth_it_needs_both_conditions():
    from dataclasses import replace
    from safepath_core.gira import plan_gira
    walk, bike, st, p = _setup()
    o, d = walk.snap(X0, Y0), walk.snap(X0 + 4000, Y0)
    ok = plan_gira(walk, bike, o, d, st, W, p, _rp())
    assert ok.saving_min > 3 and ok.saving_share > 0.15 and ok.worth
    many_min = plan_gira(walk, bike, o, d, st, W, replace(p, min_saving_min=ok.saving_min + 1), _rp())
    big_share = plan_gira(walk, bike, o, d, st, W, replace(p, min_saving_share=ok.saving_share + 0.01), _rp())
    assert not many_min.worth and not big_share.worth            # either condition failing is enough
    assert many_min.reason.startswith("Not worth") and big_share.reason.startswith("Not worth")


def test_short_trip_not_worth_and_no_station():
    from dataclasses import replace
    from safepath_core.gira import Stations, plan_gira
    walk, bike, st, p = _setup()
    # only one station near both ends: the same station, walk
    same = plan_gira(walk, bike, walk.snap(X0, Y0), walk.snap(X0 + 750, Y0), st, W, p, _rp())
    assert same.status == "same_station" and not same.worth and same.reason.startswith("Not worth")
    # two stations 500 m apart on a 1 km trip: GIRA saves about 2 min (< 3 min): not worth it
    near = Stations(ids=np.array(["1", "2"]), names=np.array(["A", "B"]), x=np.array([X0 + 250, X0 + 750]),
                    y=np.array([Y0, Y0]), walk_node=np.array([251, 751]), bike_node=np.array([251, 751]),
                    walk_link_m=np.array([10.0, 10.0]), bike_link_m=np.array([10.0, 10.0]))
    short = plan_gira(walk, bike, walk.snap(X0, Y0), walk.snap(X0 + 1000, Y0), near, W, p, _rp())
    assert short.status == "ok" and 0 < short.saving_min < 3 and not short.worth and short.reason.startswith("Not worth")
    none = plan_gira(walk, bike, walk.snap(X0 + 2000, Y0), walk.snap(X0 + 4000, Y0), st, W,
                     replace(p, max_walk_m=300), _rp())
    assert none.status == "no_station" and "origin" in none.reason


def test_disabled_stations_left_out_of_routes(tmp_path):
    """Stations in gira.disabled_stations (checked as out of service) are not used by the routes but stay listed."""
    from types import SimpleNamespace

    from app import storage
    from app.core.config import DisabledStation, Gira, Settings
    from app.routing.gira import load_stations
    st = gpd.GeoDataFrame({"station_id": ["1", "2", "3"], "name": ["A", "B", "C"], "walk_node": [251, 2001, 3751],
                           "bike_node": [251, 2001, 3751], "walk_snap_m": [20.0, 5.0, 10.0], "bike_snap_m": [20.0, 5.0, 10.0]},
                          geometry=[Point(X0 + 250, Y0), Point(X0 + 2000, Y0), Point(X0 + 3750, Y0)], crs=CRS)
    f = tmp_path / "gira_stations.gpkg"
    storage.write_layer(st, f, "stations")
    gira = Gira(stations_file=f, raw_dir=tmp_path / "raw",
                disabled_stations=[DisabledStation(ref="2", name="B", checked="2026-12-01")])
    settings = Settings.model_construct(gira=gira)
    svc = SimpleNamespace(settings=settings)
    stations, meta = load_stations(svc)
    assert list(stations.ids) == ["1", "3"]
    assert meta["count"] == 3 and meta["in_service"] == 2
    assert meta["disabled"] == [{"ref": "2", "name": "B", "checked": "2026-12-01", "note": "verificado na app GIRA"}]


def test_no_station_names_the_nearest():
    """No station within the walking limit: the message says how far the nearest one is (links included)."""
    from safepath_core.gira import plan_gira
    from safepath_core.params import RoutingParams
    walk, bike, st, p = _setup()
    p.max_walk_m = 100
    o = walk.snap(X0 + 1000, Y0, "o", 5)
    d = walk.snap(X0 + 3750, Y0, "d", 5)
    w = {"cycling_infrastructure": 30, "road_safety": 25, "slope": 30, "surface": 15, "perceived_safety": 0}
    tr = plan_gira(walk, bike, o, d, st, w, p, RoutingParams())
    assert tr.status == "no_station"
    assert tr.nearest_start == 0 and abs(tr.nearest_start_m - (750 + 40)) < 1e-6   # 750 m on the street + 20 + 20 m
    assert tr.nearest_end == 1 and abs(tr.nearest_end_m - 20) < 1e-6
    assert "of the origin (the nearest, Start St, is 790 m away on foot)" in tr.reason
    assert "destination" not in tr.reason
