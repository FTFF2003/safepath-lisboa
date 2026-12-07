"""The three routes (implemented in safepath_core.routing), called with the application's settings."""

from __future__ import annotations

from safepath_core.routing import RouteResult, mutual_overlap, overlap_share  # noqa: F401
from safepath_core import routing as core

from app.core.core_params import routing_params
from app.network.service import NetworkService, Snap


def compute_routes(svc: NetworkService, o: Snap, d: Snap, weights: dict[str, float], period: str,
                   step_free: bool, unavailable: set[str], lam: float | None = None,
                   types: tuple[str, ...] = ("best_score", "most_accessible"),
                   mode: str | None = None) -> list[RouteResult]:
    """Routes of one travel mode (None = the default, walking), on that mode's graph and parameters."""
    g = svc.graph_for(mode)
    return core.compute_routes(g, o, d, weights, period, step_free, routing_params(svc.settings, g.mode),
                               unavailable, lam, types)
