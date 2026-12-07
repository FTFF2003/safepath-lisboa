"""Path search between two snapped points (safepath_core.graph)."""

from __future__ import annotations

from safepath_core.graph import NoRoute, Path, PathEdge, Snap  # noqa: F401

from app.network.service import NetworkService


def find_path(svc: NetworkService, origin: Snap, destination: Snap) -> Path:
    """Shortest path by length."""
    return svc.graph.searcher(origin, destination, svc.settings.routing.v01_endpoints).search(None)
