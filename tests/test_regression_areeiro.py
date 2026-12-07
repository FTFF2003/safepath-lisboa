"""The Areeiro profile reproduces the v0.1 routes and scores (fixture built with the v0.1 code by
tests/regression/build_areeiro_fixture.py). Skipped if the Areeiro data are missing.

The comparison runs with routing.v01_endpoints = True, which reproduces the v0.1 handling of points snapped
onto a node (fixed in v0.2): with it, the v0.2 scoring and CSR router must give the v0.1 numbers exactly.
test_endpoint_fix_* checks the fix itself."""

import json
from pathlib import Path

import pytest

from app.core.config import load_settings

S = load_settings(profile="areeiro")
S.routing.v01_endpoints = True
FIXTURE = Path(__file__).parent / "regression" / "areeiro_v0_1_routes.json"
pytestmark = pytest.mark.skipif(not S.resolve(S.network.graph_file).exists(), reason="Areeiro data not present")


@pytest.fixture(scope="module")
def svc():
    from app.network.service import NetworkService
    return NetworkService.from_files(S)


def test_areeiro_routes_match_v0_1(svc):
    from app.api.routes import unavailable_dimensions
    from app.routing.alternatives import compute_routes
    from app.routing.scores import route_scores

    from itertools import islice

    from app.routing.sampling import random_pairs

    fx = json.loads(FIXTURE.read_text(encoding="utf-8"))
    unav = unavailable_dimensions(S)
    th = S.scoring.completeness_threshold
    mismatches = []
    # Regenerate the pairs exactly as the fixture builder did (seed 42, >= 500 m, 30 m inside): the stored
    # coordinates are rounded to 1e-6 degrees, and re-snapping rounded points can pick a different edge.
    sampled = list(islice(random_pairs(svc, 42, 500, 30), len(fx["pairs"])))
    for i, (pair, p) in enumerate(zip(fx["pairs"], sampled)):
        assert (p.o_lat, p.o_lon, p.d_lat, p.d_lon) == (pair["o_lat"], pair["o_lon"], pair["d_lat"], pair["d_lon"])
        o, d = p.origin, p.destination
        for name, v in fx["variants"].items():
            w = S.sensitivity.weight_sets[v["weights"]]
            res = {r.route_type: r for r in compute_routes(svc, o, d, w, v["period"], v["step_free"], unav, lam=v["lam"])}
            for rtype, expected in pair["variants"][name].items():
                rs = route_scores(res[rtype].path, w, th, unav, v["period"])
                got = {"length_m": res[rtype].path.length_m, "overall": rs["overall"],
                       **{dname: x["score"] for dname, x in rs["dimensions"].items()}}
                for key, exp in expected.items():
                    g = got[key]
                    if (exp is None) != (g is None) or (exp is not None and abs(g - exp) > 1e-5):
                        mismatches.append((i, name, rtype, key, exp, g))
    assert not mismatches, f"{len(mismatches)} mismatches, first: {mismatches[:5]}"


def test_endpoint_fix_never_lengthens_the_shortest_route():
    """With the fix, a route from a point at a node can start in any direction: never longer than v0.1."""
    from itertools import islice
    from app.core.config import load_settings as ls
    from app.network.service import NetworkService
    from app.routing.paths import find_path
    from app.routing.sampling import random_pairs
    fixed = ls(profile="areeiro")
    svc = NetworkService.from_files(fixed)
    shorter = 0
    for p in islice(random_pairs(svc, 42, 500, 30), 30):
        new = find_path(svc, p.origin, p.destination).length_m
        old = svc.graph.searcher(p.origin, p.destination, True).search(None).length_m
        assert new <= old + 1e-6
        shorter += new < old - 1e-6
    assert shorter > 0


def test_no_route_walks_a_piece_back_and_forth():
    """With the fix, routes from points at nodes never retrace a piece of an edge (v0.1 did at starts and ends)."""
    from itertools import islice
    import numpy as np
    from app.core.config import load_settings as ls
    from app.network.service import NetworkService
    from app.routing.alternatives import compute_routes
    from app.routing.sampling import random_pairs
    s = ls(profile="areeiro")
    svc = NetworkService.from_files(s)
    for p in islice(random_pairs(svc, 7, 500, 30), 20):
        for r in compute_routes(svc, p.origin, p.destination, s.weights.model_dump(), "night", False, set()):
            c = np.round(np.array(r.path.line().coords), 7)
            segs = {tuple(map(tuple, c[i:i + 2])) for i in range(len(c) - 1)}
            assert not any((b, a) in segs for a, b in segs if a != b), (p.pair_id, r.route_type)
