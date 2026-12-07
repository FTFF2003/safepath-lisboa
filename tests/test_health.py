from fastapi.testclient import TestClient

from app.core.config import load_settings
from app.main import app

client = TestClient(app)


def test_health_ok():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["version"].startswith("0.")
    assert body["profile"] == "areeiro"
    assert isinstance(body["network_available"], bool)


def test_config_loads_and_uses_portugal_tm06():
    s = load_settings()
    assert s.crs.projected == "EPSG:3763"
    assert s.routing.max_detour_ratio >= 1
    assert s.routing.overlap_method == "geometry_buffer"
    assert s.routing.overlap_buffer_m == 15
    assert sum(s.weights.model_dump().values()) > 0
