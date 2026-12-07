"""Route composition and explanation, generated from the edges actually traversed."""

from __future__ import annotations

from safepath_core.routing import composition  # noqa: F401


def explain_shortest_bike(distance_m: float, duration_min: float, cyc: dict) -> str:
    """Cycling mode (v0.3, not validated)."""
    parts = [f"Shortest cycling route on the OpenStreetMap network (one-way streets respected): {distance_m / 1000:.2f} km, "
             f"about {duration_min:.0f} min."]
    if cyc.get("climb_m") is not None:
        parts.append(f"Climb {cyc['climb_m']:.0f} m.")
    parts.append(f"{cyc['protected_or_calm_km']:.1f} km on cycle tracks, lanes or calm streets and "
                 f"{cyc['main_road_km']:.1f} km on main roads without infrastructure.")
    return " ".join(parts)


def explain_shortest(distance_m: float, duration_min: float, comp: dict) -> str:
    parts = [f"Shortest walking route on the OpenStreetMap network: {distance_m / 1000:.2f} km, "
             f"about {duration_min:.0f} min."]
    ped = comp["sidewalk_footway_m"] + comp["other_pedestrian_m"]
    total = ped + comp["road_m"]
    if total > 0:
        parts.append(f"{100 * ped / total:.0f}% of the length is on mapped footways or paths and "
                     f"{100 * comp['road_m'] / total:.0f}% along road segments (where the sidewalk is not mapped separately).")
    if comp["steps_segments"]:
        parts.append(f"It includes {comp['steps_segments']} segment(s) of steps ({comp['steps_m']:.0f} m).")
    else:
        parts.append("It includes no mapped steps.")
    if comp["crossing_segments"]:
        parts.append(f"It uses {comp['crossing_segments']} mapped crossing segment(s).")
    return " ".join(parts)
