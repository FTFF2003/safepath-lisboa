"""Route-level scores: length-weighted means of segment scores, completeness and explanation parts."""

from __future__ import annotations

from safepath_core.routing import route_scores  # noqa: F401

NAMES = {"perceived_safety": "perceived safety", "accessibility": "accessibility",
         "road_safety": "road safety", "comfort": "environmental comfort",
         # cycling mode (v0.3)
         "cycling_infrastructure": "cycling infrastructure", "slope": "slope", "surface": "surface"}
INSUFFICIENT = "Insufficient data for a reliable assessment"


def explain_scores(rs: dict, threshold: float) -> tuple[str, list[str]]:
    """Explanation sentences and warnings generated from the computed values."""
    dims = rs["dimensions"]
    warnings, parts = [], []
    scored = {d: v for d, v in dims.items() if v["score"] is not None}
    if scored:
        best = max(scored, key=lambda d: scored[d]["score"])
        worst = min(scored, key=lambda d: scored[d]["score"])
        parts.append(f"Highest dimension: {NAMES[best]} ({scored[best]['score']:.0f}); "
                     f"lowest: {NAMES[worst]} ({scored[worst]['score']:.0f}).")
    parts.append(f"Data completeness {rs['completeness']:.0%} (weighted by length and by the chosen weights).")
    soft = [f"{NAMES[d]} {1 - v['observed_share'] / v['completeness']:.0%}"
            for d, v in scored.items() if v["completeness"] and v["observed_share"] < v["completeness"] - 1e-9]
    if soft:
        parts.append("Share of the values used that are estimated or proxy: " + ", ".join(soft) + ".")
    for d in rs["unavailable"]:
        warnings.append(f"{NAMES[d].capitalize()} is unavailable for this route.")
    if not rs["reliable"]:
        warnings.append(f"{INSUFFICIENT}: completeness {rs['completeness']:.0%} is below {threshold:.0%}.")
    return " ".join(parts), warnings
