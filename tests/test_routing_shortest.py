"""Shortest-path and snapping tests on SYNTHETIC test data (tests/synthetic.py)."""

import pytest
from shapely.geometry import Point

from app.network.service import OutsideStudyArea, Snap, TooFarFromNetwork
from app.routing.paths import find_path
from synthetic import synthetic_service, xy


@pytest.fixture(scope="module")
def svc():
    return synthetic_service()


def lonlat(svc, x, y):
    p = svc.to_geographic(Point(*xy(x, y)))
    return p.x, p.y


def test_snap_to_nearest_edge(svc):
    s = svc.snap(*lonlat(svc, 50, 5), "Origin")
    assert {s.u, s.v} == {1, 2}
    assert s.distance_m == pytest.approx(5, abs=0.01)
    assert min(s.offset_m, s.edge_length_m - s.offset_m) == pytest.approx(50, abs=0.01)


def test_reject_outside_study_area(svc):
    with pytest.raises(OutsideStudyArea):
        svc.snap(*lonlat(svc, 500, 500), "Origin")


def test_reject_too_far_from_network(svc):
    svc.settings.network.snap_max_distance_m = 10
    try:
        with pytest.raises(TooFarFromNetwork):
            svc.snap(*lonlat(svc, 50, 50), "Origin")  # 50 m from every edge
    finally:
        svc.settings.network.snap_max_distance_m = 50


def test_shortest_between_mid_edge_points(svc):
    o = svc.snap(*lonlat(svc, 50, 0), "Origin")
    d = svc.snap(*lonlat(svc, 150, 0), "Destination")
    assert find_path(svc, o, d).length_m == pytest.approx(100, abs=0.01)


def test_shortest_uses_known_length_around_grid(svc):
    o = svc.snap(*lonlat(svc, 0, 50), "Origin")      # on 1-4
    d = svc.snap(*lonlat(svc, 200, 50), "Destination")  # on 3-6
    # 50 down + 200 along the bottom + 50 up, or via 2-5 steps: also 300
    assert find_path(svc, o, d).length_m == pytest.approx(300, abs=0.01)


def test_same_edge_goes_directly(svc):
    o = svc.snap(*lonlat(svc, 20, 0), "Origin")
    d = svc.snap(*lonlat(svc, 80, 0), "Destination")
    assert find_path(svc, o, d).length_m == pytest.approx(60, abs=0.01)


def test_same_edge_on_reverse_directed_edges(svc):
    g = svc.graph
    e12 = int(next(i for i in range(g.n_edges) if g.attrs.u[i] == 1 and g.attrs.v[i] == 2))
    e21 = int(next(i for i in range(g.n_edges) if g.attrs.u[i] == 2 and g.attrs.v[i] == 1))
    line12 = g.lines[e12]
    o = Snap(e12, line12.interpolate(20), 20.0, 100.0, 0.0)
    d = Snap(e21, line12.interpolate(80), 20.0, 100.0, 0.0)  # 20 m from node 2 along the reverse edge
    assert find_path(svc, o, d).length_m == pytest.approx(60, abs=0.01)


def test_graph_unchanged_by_queries(svc):
    g = svc.graph
    n, m = g.n_nodes, g.n_edges
    o = svc.snap(*lonlat(svc, 50, 0), "Origin")
    d = svc.snap(*lonlat(svc, 150, 100), "Destination")
    find_path(svc, o, d)
    assert (g.n_nodes, g.n_edges) == (n, m)


def test_path_geometry_is_continuous(svc):
    o = svc.snap(*lonlat(svc, 50, 0), "Origin")
    d = svc.snap(*lonlat(svc, 150, 100), "Destination")
    path = find_path(svc, o, d)
    for a, b in zip(path.edges[:-1], path.edges[1:]):
        assert Point(a.line.coords[-1]).distance(Point(b.line.coords[0])) < 1e-6
    assert path.line().length == pytest.approx(path.length_m, abs=0.01)
