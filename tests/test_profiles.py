"""Configuration profiles (v0.2): base + profile merge, per-profile paths, unknown profile, 503 without data."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.deps import require_network
from app.core.config import DEFAULT_PROFILE, available_profiles, load_settings


def test_both_profiles_load_with_their_own_paths():
    a, b = load_settings(profile="areeiro"), load_settings(profile="lisboa")
    assert a.profile == "areeiro" and b.profile == "lisboa"
    assert "areeiro" in str(a.network.graph_file) and "lisboa" in str(b.network.graph_file)
    assert "areeiro" in str(a.audit.report_file) and "lisboa" in str(b.audit.report_file)
    assert a.study_area.place_name.startswith("Areeiro")
    # shared values come from config/base.yaml
    assert a.weights == b.weights and a.routing.lambda_ == b.routing.lambda_
    # user-supplied CML lighting files are shared by the profiles
    assert a.external.cml_lighting.source_zip == b.external.cml_lighting.source_zip


def test_no_placeholder_left():
    s = load_settings(profile="areeiro")
    assert "{profile}" not in s.model_dump_json()


def test_default_profile_is_lisboa(monkeypatch):
    monkeypatch.delenv("SAFEPATH_PROFILE", raising=False)
    monkeypatch.delenv("SAFEPATH_CONFIG", raising=False)
    assert DEFAULT_PROFILE == "lisboa"
    assert load_settings().profile == "lisboa"


def test_unknown_profile_is_rejected():
    assert {"areeiro", "lisboa"} <= set(available_profiles())
    with pytest.raises(ValueError, match="unknown profile"):
        load_settings(profile="porto")


def test_missing_network_gives_503():
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(network=None, network_error="graph not found")))
    with pytest.raises(HTTPException) as exc:
        require_network(req)
    assert exc.value.status_code == 503 and "graph not found" in exc.value.detail
