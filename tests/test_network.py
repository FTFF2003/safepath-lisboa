"""Network tests (Section 11): CRS, valid geometries, connectivity, edge lengths, build rules.

Unit tests use SYNTHETIC graphs (built here, not real geography). The checks on the real pilot network
are skipped if it has not been downloaded.
"""

import networkx as nx
import pytest
from shapely.geometry import LineString

from app import storage
from app.core.config import load_settings
from app.network.build import remove_motor_tunnels, validate_graph

S = load_settings()
X0, Y0 = -87000.0, -101000.0


def synthetic(edges):
    """SYNTHETIC graph from (u, v, attrs) with straight geometry between node coordinates."""
    coords = {1: (0, 0), 2: (100, 0), 3: (200, 0), 4: (200, 100)}
    G = nx.MultiDiGraph(crs="EPSG:3763", synthetic=True)
    for n, (x, y) in coords.items():
        G.add_node(n, x=X0 + x, y=Y0 + y)
    for u, v, attrs in edges:
        for a, b in ((u, v), (v, u)):
            line = LineString([(G.nodes[a]["x"], G.nodes[a]["y"]), (G.nodes[b]["x"], G.nodes[b]["y"])])
            G.add_edge(a, b, geometry=line, length=attrs.get("length", line.length), length_gc=line.length,
                       **{k: v_ for k, v_ in attrs.items() if k != "length"})
    return G


def test_validation_detects_zero_length_and_components():
    G = synthetic([(1, 2, {"highway": "footway"}), (3, 4, {"highway": "footway", "length": 0.0})])
    v = validate_graph(G, S)
    assert v["crs_is_expected"]
    assert v["weakly_connected_components"] == 2
    assert v["zero_length_edges"] == 2  # both directions of 3-4
    assert v["directed_edges_without_reverse"] == 0


def test_validation_flags_length_mismatch():
    G = synthetic([(1, 2, {"highway": "footway", "length": 150.0})])  # geometry is 100 m
    assert validate_graph(G, S)["length_mismatch_vs_great_circle"] == 2


def test_motor_tunnel_removed_unless_foot_allowed():
    G = synthetic([(1, 2, {"highway": "primary", "tunnel": "yes"}),
                   (2, 3, {"highway": "primary", "tunnel": "yes", "foot": "yes"}),
                   (3, 4, {"highway": "footway", "tunnel": "yes"})])
    stats = remove_motor_tunnels(G)
    assert stats["directed_edges_removed"] == 2
    assert not G.has_edge(1, 2) and G.has_edge(2, 3) and G.has_edge(3, 4)


# --- real pilot network ---------------------------------------------------------

real = pytest.mark.skipif(not S.resolve(S.network.graph_file).exists(), reason="pilot network not downloaded")


@pytest.fixture(scope="module")
def G_real():
    return storage.load_graph(S.resolve(S.network.graph_file))


@real
def test_real_network_crs_and_connectivity(G_real):
    assert str(G_real.graph["crs"]).upper() == "EPSG:3763"
    assert nx.number_weakly_connected_components(G_real) == 1
    assert nx.number_of_isolates(G_real) == 0


@real
def test_real_network_geometries_and_lengths(G_real):
    for u, v, d in G_real.edges(data=True):
        geom = d["geometry"]
        assert geom.is_valid and not geom.is_empty
        assert d["length"] > 0
        assert d["length"] == pytest.approx(geom.length, rel=1e-6, abs=1e-6)  # lengths measured in EPSG:3763


@real
def test_real_network_is_bidirectional_and_has_no_motor_tunnels(G_real):
    for u, v, d in G_real.edges(data=True):
        assert G_real.has_edge(v, u)
        if str(d.get("tunnel")) == "yes" and str(d.get("highway")) in ("primary", "secondary", "tertiary", "trunk"):
            assert str(d.get("foot")) in ("yes", "designated", "permissive")
