"""API tests on the real persisted pilot network. Skipped if the network has not been downloaded."""

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Point

from app.core.config import load_settings

s = load_settings()
pytestmark = pytest.mark.skipif(not s.resolve(s.network.graph_file).exists(),
                                reason="pilot network not downloaded (run scripts/download_network.py)")


@pytest.fixture(scope="module")
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def two_points(client):
    """Two points inside the study area taken from network nodes (so they snap)."""
    svc = client.app.state.network
    # only nodes inside the study area (the network also covers a margin where clicks are rejected)
    pts = [Point(x, y) for x, y in zip(svc.graph.node_x, svc.graph.node_y)]
    pts = [p for p in pts if svc.boundary.buffer(-30).contains(p)]
    a_p = pts[0]
    b_p = max(pts[:800], key=lambda p: p.distance(a_p))
    a, b = svc.to_geographic(a_p), svc.to_geographic(b_p)
    return {"lat": a.y, "lon": a.x}, {"lat": b.y, "lon": b.x}


def test_config(client):
    r = client.get("/api/config")
    assert r.status_code == 200
    body = r.json()
    assert body["study_area"]["boundary"]["type"] in ("Polygon", "MultiPolygon")
    assert {d["id"] for d in body["dimensions"]} == {"perceived_safety", "accessibility", "road_safety", "comfort"}


def test_statistics_and_sources(client):
    assert client.get("/api/network/statistics").json()["crs"] == "EPSG:3763"
    assert len(client.get("/api/data/sources").json()["sources"]) == 3


def test_shortest_route(client, two_points):
    o, d = two_points
    r = client.post("/api/routes/calculate", json={"origin": o, "destination": d})
    assert r.status_code == 200, r.text
    route = r.json()["routes"][0]
    assert route["route_type"] == "shortest"
    assert route["distance_m"] > 0
    assert route["geometry"]["type"] == "LineString"
    assert route["explanation"]
    assert 0 <= route["data_completeness"] <= 1
    if route["overall_score"] is None:  # below the completeness threshold: stated, never 0
        assert any("Insufficient data" in w for w in route["warnings"])
    else:
        assert 0 <= route["overall_score"] <= 100
    for d in ("perceived_safety", "accessibility", "road_safety", "comfort"):
        v = route[f"{d}_score"]
        assert v is None or 0 <= v <= 100


def test_weights_change_overall_score(client, two_points):
    o, d = two_points
    a = client.post("/api/routes/calculate", json={"origin": o, "destination": d, "weights":
                    {"perceived_safety": 0, "accessibility": 1, "road_safety": 0, "comfort": 0}}).json()["routes"][0]
    b = client.post("/api/routes/calculate", json={"origin": o, "destination": d, "weights":
                    {"perceived_safety": 0, "accessibility": 0, "road_safety": 1, "comfort": 0}}).json()["routes"][0]
    if a["overall_score"] is not None:
        assert a["overall_score"] == pytest.approx(a["accessibility_score"], abs=0.11)
    if b["overall_score"] is not None:
        assert b["overall_score"] == pytest.approx(b["road_safety_score"], abs=0.11)


def test_period_day_changes_perceived_safety_only(client, two_points):
    o, d = two_points
    night = client.post("/api/routes/calculate", json={"origin": o, "destination": d, "period": "night"}).json()
    day = client.post("/api/routes/calculate", json={"origin": o, "destination": d, "period": "day"}).json()
    assert night["period"] == "night" and day["period"] == "day"
    rn, rd = night["routes"][0], day["routes"][0]
    assert rn["perceived_safety_score"] != rd["perceived_safety_score"]
    assert rn["accessibility_score"] == rd["accessibility_score"]


def test_three_routes_with_comparison(client, two_points):
    o, d = two_points
    body = client.post("/api/routes/calculate", json={"origin": o, "destination": d,
                                                       "options": {"step_free": True}}).json()
    types = [r["route_type"] for r in body["routes"]]
    assert types == ["shortest", "best_score", "most_accessible"]
    short = body["routes"][0]["distance_m"]
    for r in body["routes"][1:]:
        assert r["detour_ratio"] <= 1.4 + 1e-6 or any("detour limit" in w for w in r["warnings"])
        assert r["comparison"]["extra_m"] == pytest.approx(r["distance_m"] - short, abs=0.2)
        assert r["same_as"] in (None, "shortest", "best_score")
        assert "steps" not in str(r["composition"]) or r["route_type"] != "most_accessible" \
            or r["composition"]["steps_segments"] == 0


def test_response_matches_schema(client, two_points):
    from app.schemas.routes import RouteResponse
    o, d = two_points
    body = client.post("/api/routes/calculate", json={"origin": o, "destination": d}).json()
    parsed = RouteResponse.model_validate(body)  # raises if a field is missing or of the wrong type
    for r in parsed.routes:
        assert r.geometry["type"] == "LineString" and len(r.geometry["coordinates"]) >= 2
        assert 0 < r.duration_min and r.distance_m > 0
        assert isinstance(r.explanation, str) and r.explanation


def test_coordinates_are_not_logged(client, two_points, caplog):
    o, d = two_points
    with caplog.at_level("DEBUG"):
        client.post("/api/routes/calculate", json={"origin": o, "destination": d})
    text = caplog.text
    assert f"{o['lat']}" not in text and f"{d['lon']}" not in text


def test_small_gain_is_not_presented_as_alternative(client, two_points):
    o, d = two_points
    svc = client.app.state.network
    old = svc.settings.routing.min_alternative_gain
    svc.settings.routing.min_alternative_gain = 1000  # every gain is now "too small"
    try:
        body = client.post("/api/routes/calculate", json={"origin": o, "destination": d}).json()
    finally:
        svc.settings.routing.min_alternative_gain = old
    best = body["routes"][1]
    assert best["same_as"] == "shortest"
    assert best["same_reason"] in ("small_gain", "corridor")
    if best["same_reason"] == "small_gain":
        assert "not presented as" in best["explanation"]


def test_best_never_below_shortest_on_real_pairs(client):
    """Real network: the shown overall score of the best-score route is never below the shortest route's."""
    from itertools import islice
    from app.api.routes import unavailable_dimensions
    from app.routing.alternatives import compute_routes
    from app.routing.sampling import random_pairs
    from app.routing.scores import route_scores
    svc = client.app.state.network
    s = svc.settings
    unav = unavailable_dimensions(s)
    th = s.scoring.completeness_threshold
    for weights in s.sensitivity.weight_sets.values():
        for pair in islice(random_pairs(svc, 5, 500, 30), 5):
            res = {r.route_type: r for r in compute_routes(svc, pair.origin, pair.destination, weights, "night",
                                                           False, unav, lam=2, types=("best_score",))}
            a = route_scores(res["shortest"].path, weights, th, unav, "night")["overall"]
            b = route_scores(res["best_score"].path, weights, th, unav, "night")["overall"]
            if a is not None and b is not None:
                assert b >= a - 1e-9


def test_default_period_is_night(client, two_points):
    o, d = two_points
    assert client.post("/api/routes/calculate", json={"origin": o, "destination": d}).json()["period"] == "night"


def test_config_lists_basemap_themes(client):
    body = client.get("/api/config").json()
    ids = [b["id"] for b in body["basemaps"]]
    assert {"light", "normal", "satellite"} <= set(ids)
    assert all(b["attribution"] for b in body["basemaps"])


def test_segments_geojson(client):
    r = client.get("/api/segments")
    assert r.status_code == 200
    fc = r.json()
    assert fc["type"] == "FeatureCollection" and len(fc["features"]) > 100
    props = fc["features"][0]["properties"]
    for d in ("perceived_safety", "accessibility", "road_safety", "comfort"):
        assert f"{d}_score" in props and f"{d}_completeness" in props
    assert "lamp_distance_label" in props


def test_outside_study_area_rejected(client, two_points):
    o, _ = two_points
    r = client.post("/api/routes/calculate", json={"origin": o, "destination": {"lat": 38.70, "lon": -9.20}})
    assert r.status_code == 422
    assert "outside the study area" in r.json()["detail"]


@pytest.mark.parametrize("payload", [
    {"origin": {"lat": 95, "lon": -9.1}, "destination": {"lat": 38.74, "lon": -9.13}},
    {"origin": {"lat": 38.74}, "destination": {"lat": 38.74, "lon": -9.13}},
    {"origin": {"lat": 38.74, "lon": -9.13}, "destination": {"lat": 38.74, "lon": -9.13}, "extra": 1},
    {"origin": {"lat": 38.74, "lon": -9.13}, "destination": {"lat": 38.741, "lon": -9.13},
     "weights": {"perceived_safety": 0, "accessibility": 0, "road_safety": 0, "comfort": 0}},
])
def test_invalid_requests(client, payload):
    assert client.post("/api/routes/calculate", json=payload).status_code == 422


def test_same_point_rejected(client, two_points):
    o, _ = two_points
    r = client.post("/api/routes/calculate", json={"origin": o, "destination": o})
    assert r.status_code == 422


def test_segments_by_bbox_and_zoom(client):
    svc = client.app.state.network
    x0, y0, x1, y1 = svc.boundary_wgs84.bounds
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    bbox = f"{cx - 0.003},{cy - 0.003},{cx + 0.003},{cy + 0.003}"
    assert client.get("/api/segments", params={"bbox": bbox, "zoom": 14}).status_code == 400  # city view below 15
    r = client.get("/api/segments", params={"bbox": bbox, "zoom": 15})
    assert r.status_code == 200
    feats = r.json()["features"]
    assert feats and {"id", "overall_default", "accessibility_score"} <= set(feats[0]["properties"])
    assert "lamp_distance_label" not in feats[0]["properties"]  # details only on click
    det = client.get(f"/api/segments/{feats[0]['id']}").json()["properties"]
    assert "lamp_distance_label" in det and "surface_label" in det
    assert client.get("/api/segments", params={"bbox": "1,2,3", "zoom": 15}).status_code == 422
    assert client.get("/api/segments/99999999").status_code == 404


def test_city_endpoints_need_parishes(client):
    """The Areeiro profile has no parishes layer: the city view endpoints say so instead of failing."""
    assert client.get("/api/config").json()["has_parishes"] is False
    assert client.get("/api/parishes").status_code == 404
    assert client.get("/api/lighting/far").status_code == 404  # no parishes here; in lisboa: category withdrawn


def test_mode_walk_is_the_default(client, two_points):
    """v0.3 Phase 3: mode walk gives the same response as no mode; an unavailable mode is refused (400)."""
    o, d = two_points
    a = client.post("/api/routes/calculate", json={"origin": o, "destination": d}).json()
    b = client.post("/api/routes/calculate", json={"origin": o, "destination": d, "mode": "walk"}).json()
    assert a["mode"] == b["mode"] == "walk" and a == b
    r = client.post("/api/routes/calculate", json={"origin": o, "destination": d, "mode": "bike"})
    assert r.status_code == 400 and "not available" in r.json()["detail"]
    cfg = client.get("/api/config").json()
    assert cfg["default_mode"] == "walk" and [m["id"] for m in cfg["modes"]] == ["walk"]


def test_weights_must_match_the_mode(client, two_points):
    """v0.3 Phase 5: cycling weights in a walking request are refused (400); walking routes carry a profile field."""
    o, d = two_points
    bike_w = {"cycling_infrastructure": 30, "road_safety": 25, "slope": 30, "surface": 15}
    r = client.post("/api/routes/calculate", json={"origin": o, "destination": d, "weights": bike_w})
    assert r.status_code == 400 and "do not match the mode" in r.json()["detail"]
    route = client.post("/api/routes/calculate", json={"origin": o, "destination": d}).json()["routes"][0]
    assert route["mode"] == "walk" and route["cycling"] is None and "elevation_profile" in route
    assert set(route["dimension_scores"]) == {"perceived_safety", "accessibility", "road_safety", "comfort"}


def _gira_available(client) -> bool:
    return bool((client.get("/api/config").json().get("gira") or {}).get("available"))


def test_gira_stations_layer(client):
    """(v0.3 GIRA) Stations layer: in service and checked out of service, with the data date and attribution."""
    if not _gira_available(client):
        pytest.skip("GIRA stations not prepared")
    fc = client.get("/api/gira/stations").json()
    assert fc["type"] == "FeatureCollection" and fc["validated"] is False
    assert fc["data_date"] and "OpenStreetMap" in fc["attribution"]
    on = [f for f in fc["features"] if f["properties"]["in_service"]]
    assert len(on) == fc["in_service"] <= fc["count"] == len(fc["features"])
    off = [f for f in fc["features"] if not f["properties"]["in_service"]]
    assert all("verificado na app GIRA" in f["properties"]["note"] for f in off)


def test_gira_trip_rossio_campo_grande(client):
    """(v0.3 GIRA) Three parts, stations, times; the walking and cycling routes are a separate endpoint."""
    if not _gira_available(client):
        pytest.skip("GIRA stations not prepared")
    body = {"origin": {"lat": 38.71395, "lon": -9.13940}, "destination": {"lat": 38.75980, "lon": -9.15800}}
    r = client.post("/api/gira/trip", json=body)
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["status"] == "ok" and t["worth"] and t["electric"] is True
    assert [p["part"] for p in t["parts"]] == ["walk", "bike", "walk"]
    assert t["start_station"]["name"] and t["end_station"]["name"]
    assert abs(t["total_min"] - (t["walk_min"] + t["bike_min"] + t["dock_min"])) < 0.2
    classic = client.post("/api/gira/trip", json={**body, "electric": False}).json()
    assert classic["electric"] is False and classic["bike_min"] > t["bike_min"]


def test_gira_no_station_says_how_far(client):
    """(v0.3 GIRA) Monsanto: no station within the limit; the message gives the distance to the nearest one."""
    if not _gira_available(client):
        pytest.skip("GIRA stations not prepared")
    body = {"origin": {"lat": 38.7290, "lon": -9.1900}, "destination": {"lat": 38.7525, "lon": -9.1450}}
    t = client.post("/api/gira/trip", json=body).json()
    assert t["status"] == "no_station" and t["parts"] == []
    assert t["nearest_start"]["walk_m"] > t["max_walk_m"]
    assert f"{t['nearest_start']['walk_m']:.0f} m away on foot" in t["reason"]
