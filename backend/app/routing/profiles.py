"""Route summaries shown in the interface (v0.3 Phase 5): elevation profile (both modes) and the cycling summary."""

from __future__ import annotations

import numpy as np
import shapely

PROTECTED_OR_CALM = ("segregated", "shared_path", "painted_lane", "shared_calm")
ROUGH = ("sett", "cobblestone", "unhewn_cobblestone")


def elevation_profile(path, terrain, max_points: int = 400) -> list[list[float]] | None:
    """[[distance m, altitude m], ...] along the route: the terrain height at the start, then the signed grade of
    each edge integrated over its length (bridges and tunnels already interpolated: methodology section 19).
    None when the network has no grades or no terrain model is available."""
    g = path.graph
    gr = g.numeric("grade_pct")
    if gr is None or terrain is None or not len(path.edge_ids):
        return None
    start = shapely.get_point(path.line(), 0)
    z0 = float(terrain.heights(np.array([start.x]), np.array([start.y]))[0])
    if not np.isfinite(z0):
        return None
    L = path.lengths
    dz = np.nan_to_num(gr[path.edge_ids]) * L / 100
    d = np.concatenate([[0.0], np.cumsum(L)])
    z = z0 + np.concatenate([[0.0], np.cumsum(dz)])
    if len(d) > max_points:  # keep the shape: regular subsample plus the extremes
        keep = np.unique(np.concatenate([np.linspace(0, len(d) - 1, max_points).astype(int), [np.argmin(z), np.argmax(z)]]))
        d, z = d[keep], z[keep]
    return [[round(float(a), 1), round(float(b), 1)] for a, b in zip(d, z)]


def climb_m(path) -> float | None:
    gr = path.graph.numeric("grade_pct")
    if gr is None:
        return None
    return round(float(np.nansum(np.maximum(gr[path.edge_ids], 0) * path.lengths / 100)), 0)


def cycling_summary(path) -> dict:
    """Cycling route card: climb, km on segregated or calm ways, on main roads without infrastructure, on setts /
    calçada or along tram rails, and walking with the bicycle."""
    g, ids, L = path.graph, path.edge_ids, path.lengths
    infra = g.attrs["cycle_infrastructure_raw"].fillna("").astype(str).to_numpy()[ids]
    surf = g.attrs["riding_surface_raw"].fillna("").astype(str).to_numpy()[ids]
    tram = g.attrs["tram_rails"].fillna("").astype(str).str.lower().isin(["true", "1"]).to_numpy()[ids]
    rough = np.array([s.startswith(ROUGH) for s in surf])
    km = lambda m: round(float(L[m].sum()) / 1000, 2)  # noqa: E731
    return {
        "climb_m": climb_m(path),
        "segregated_km": km(np.isin(infra, ["segregated", "shared_path"])),
        "calm_or_lane_km": km(np.isin(infra, ["painted_lane", "shared_calm"])),
        "protected_or_calm_km": km(np.isin(infra, PROTECTED_OR_CALM)),
        "minor_street_km": km(infra == "residential_estimated"),
        "main_road_km": km(infra == "traffic"),
        "rough_km": km(rough),
        "tram_rails_km": km(tram),
        "rough_or_tram_km": km(rough | tram),
        "dismount_m": round(float(L[infra == "dismount"].sum()), 0),
        "validated": False,
    }
