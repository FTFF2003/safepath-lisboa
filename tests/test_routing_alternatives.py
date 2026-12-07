"""Best-score and most-accessible routes on SYNTHETIC test data (not real geography).

    O --- A ------------ B --- D        direct A-B: 100 m, low scores
           \\          /
            \\---C----/                  detour A-C-B: configurable length, high scores
"""

import math

import networkx as nx
import pytest
from shapely.geometry import LineString, Point, box

from app.core.config import load_settings
from app.network.service import NetworkService
from app.routing.alternatives import compute_routes, mutual_overlap

X0, Y0 = -87000.0, -101000.0
DIMS = ("perceived_safety", "accessibility", "road_safety", "comfort")


def xy(x, y):
    return (X0 + x, Y0 + y)


def build(detour_len: float, direct_score=20.0, detour_score=100.0, detour_highway="footway",
          detour_completeness=1.0, lam=1.0, direct_highway="footway", isolated=False):
    """SYNTHETIC graph. detour_len = length of A-C-B. isolated adds an edge E-F not connected to the rest."""
    h = math.sqrt((detour_len / 2) ** 2 - 50 ** 2)
    nodes = {"O": (-20, 0), "A": (0, 0), "B": (100, 0), "D": (120, 0), "C": (50, h)}
    if isolated:
        nodes.update({"E": (60, 100), "F": (100, 100)})
    ids = {k: i + 1 for i, k in enumerate(nodes)}
    G = nx.MultiDiGraph(crs="EPSG:3763", synthetic=True)
    for k, (x, y) in nodes.items():
        G.add_node(ids[k], x=xy(x, y)[0], y=xy(x, y)[1])

    def edge(a, b, score, hw="footway", comp=1.0):
        for u, v in ((a, b), (b, a)):
            line = LineString([xy(*nodes[u]), xy(*nodes[v])])
            data = {"highway": hw, "length": line.length, "geometry": line}
            for d in DIMS:
                data[f"{d}_score"] = score
                data[f"{d}_completeness"] = comp
                data[f"{d}_observed_share"] = comp
            G.add_edge(ids[u], ids[v], **data)

    edge("O", "A", 80)
    edge("B", "D", 80)
    edge("A", "B", direct_score, direct_highway)
    edge("A", "C", detour_score, detour_highway, detour_completeness)
    edge("C", "B", detour_score, detour_highway, detour_completeness)
    if isolated:
        edge("E", "F", 80)
    s = load_settings()
    s.routing.lambda_ = lam
    svc = NetworkService.from_networkx(G, box(*xy(-40, -40), *xy(140, 120)), s)
    return svc


def snaps(svc):
    def ll(x, y):
        p = svc.to_geographic(Point(*xy(x, y)))
        return p.x, p.y
    return svc.snap(*ll(-10, 0), "Origin"), svc.snap(*ll(110, 0), "Destination")


def run(svc, step_free=False, weights=None, period="night"):
    o, d = snaps(svc)
    w = weights or svc.settings.weights.model_dump()
    return {r.route_type: r for r in compute_routes(svc, o, d, w, period, step_free, set())}


def test_shortest_takes_direct_edge():
    r = run(build(120))
    assert r["shortest"].path.length_m == pytest.approx(120, abs=0.01)


def test_best_score_takes_better_detour_within_limit():
    r = run(build(120))  # total 140 m vs 120 m: ratio 1.17
    b = r["best_score"]
    assert b.path.length_m == pytest.approx(140, abs=0.01)
    assert b.lambda_used == 1.0 and not any("Lambda lowered" in w for w in b.warnings)


def test_detour_limit_lowers_lambda():
    r = run(build(150))  # total 170 m vs 120 m: ratio 1.42 > 1.4
    b = r["best_score"]
    assert b.path.length_m <= 1.4 * 120 + 1e-6
    assert b.lambda_used < 1.0
    assert any("detour" in w.lower() for w in b.warnings)


def test_no_improvement_when_detour_scores_lower():
    r = run(build(120, direct_score=90, detour_score=10))
    assert r["best_score"].path.length_m == pytest.approx(120, abs=0.01)


def test_steps_excluded_when_step_free():
    svc = build(120, detour_highway="steps", direct_score=10, detour_score=100)
    with_steps = run(svc, step_free=False)
    free = run(svc, step_free=True)
    assert free["most_accessible"].steps_excluded
    assert not any("steps" in str(e.data.get("highway")) for e in free["most_accessible"].path.edges)
    # without the option, steps are penalized x5: 40 m of steps-free direct beats the steps detour
    assert with_steps["most_accessible"].path.length_m == pytest.approx(120, abs=0.01)


def test_step_free_with_no_alternative_reports_it():
    # both the direct edge and the detour are steps: no step-free route exists
    svc = build(120, direct_highway="steps", detour_highway="steps")
    r = run(svc, step_free=True)
    assert any("no step-free route" in w.lower() for w in r["most_accessible"].warnings)


def test_insufficient_data_uses_neutral_and_warns():
    r = run(build(120, detour_completeness=0.2))  # detour below the 0.5 threshold -> neutral 50
    b = r["best_score"]
    if b.path.length_m > 121:  # detour chosen: it must carry the neutral-score warning
        assert b.neutral_share > 0 and any("neutral score" in w for w in b.warnings)
    else:
        assert b.neutral_share == 0


def test_identical_routes_detected_by_geometry():
    r = run(build(120, direct_score=90, detour_score=10))
    a, b = r["shortest"].path.line(), r["best_score"].path.line()
    assert mutual_overlap(a, b, 15) > 0.99


def test_different_routes_not_flagged_identical():
    r = run(build(160))  # C is ~62 m off the direct line: well outside the 15 m buffer
    a, b = r["shortest"].path.line(), r["best_score"].path.line()
    if r["best_score"].path.length_m > 121:
        assert mutual_overlap(a, b, 15) < 0.8


def test_zero_weight_dimension_is_ignored():
    svc = build(120)
    r = run(svc, weights={"perceived_safety": 0, "accessibility": 1, "road_safety": 0, "comfort": 0})
    assert r["best_score"].path.length_m == pytest.approx(140, abs=0.01)


@pytest.mark.parametrize("weights", [
    {"perceived_safety": 15, "accessibility": 60, "road_safety": 15, "comfort": 10},
    {"perceived_safety": 35, "accessibility": 30, "road_safety": 20, "comfort": 15},
])
def test_best_score_never_below_shortest_when_dimensions_missing(weights):
    """SYNTHETIC: the detour lacks accessibility and road-safety scores (only perceived safety and comfort,
    high); the direct edge has all four, medium. This is the case where averaging each dimension along the
    route and then weighting could disagree with the cost; with one aggregation it cannot."""
    from app.routing.scores import route_scores
    svc = build(120, direct_score=60, detour_score=95)
    g = svc.graph
    detour = (g.length - 60).__abs__() < 0.5  # the two detour edges (both directions)
    for dim in ("accessibility", "road_safety"):
        g.set_values(detour, f"{dim}_score", float("nan"))
        g.set_values(detour, f"{dim}_completeness", 0.0)
    r = run(svc, weights=weights)
    th = svc.settings.scoring.completeness_threshold
    s_short = route_scores(r["shortest"].path, weights, th)["overall"]
    s_best = route_scores(r["best_score"].path, weights, th)["overall"]
    assert s_short is not None and s_best is not None
    assert s_best >= s_short - 1e-9


def test_disconnected_destination_raises_no_route():
    from app.routing.paths import NoRoute
    svc = build(120, isolated=True)
    o, _ = snaps(svc)
    p = svc.to_geographic(Point(*xy(80, 100)))
    d = svc.snap(p.x, p.y, "Destination")  # snaps to the isolated edge E-F
    with pytest.raises(NoRoute):
        compute_routes(svc, o, d, svc.settings.weights.model_dump(), "night", False, set())
