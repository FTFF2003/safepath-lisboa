"""Travel modes (v0.3 Phase 3). Each mode has its own network and its own criteria; the routing engine is shared.

A mode defines:
  dimension_variables  the scoring dimensions of the mode and the variables of each (in order)
  x_columns            where a variable is normalized differently inside one dimension, the column that holds it
  route_types          the routes the mode offers besides the shortest one
  label                display name

Modes: walking (WALK, the default) and cycling (BIKE, v0.3 Phase 4, not validated).
A graph (safepath_core.graph.Graph) is built for one mode, from that mode's network, and the scoring and
routing functions read the mode from it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping


class UnknownMode(ValueError):
    """The mode is not defined in safepath_core.modes.MODES."""


@dataclass(frozen=True)
class Mode:
    name: str
    label: str
    dimension_variables: Mapping[str, tuple[str, ...]]
    route_types: tuple[str, ...]
    x_columns: Mapping[tuple[str, str], str] = field(default_factory=dict)
    # walking: a carriageway with a separately mapped sidewalk takes that sidewalk's scores (methodology, v0.1)
    inherits_sidewalk_scores: bool = True
    validated: bool = True   # False: every result of the mode is labelled "não validado"

    @property
    def dimensions(self) -> list[str]:
        return list(self.dimension_variables)

    @property
    def variables(self) -> list[str]:
        return list(dict.fromkeys(v for vs in self.dimension_variables.values() for v in vs))

    def x_column(self, dim: str, var: str) -> str:
        """Column holding the normalized value of `var` inside dimension `dim`."""
        return self.x_columns.get((dim, var), f"{var}_x")


WALK = Mode(
    name="walk",
    label="A pé",
    dimension_variables=MappingProxyType({
        "perceived_safety": ("lamp_distance", "lamp_density", "activity", "activity_night"),
        "accessibility": ("pedestrian_infrastructure", "surface", "steps", "kerbs", "crossing_type", "slope"),
        "road_safety": ("traffic_exposure", "maxspeed", "lanes", "crossing_type"),
        "comfort": ("trees", "parks"),
    }),
    route_types=("best_score", "most_accessible"),
    # crossing type is scored differently for accessibility and for road safety
    x_columns=MappingProxyType({("road_safety", "crossing_type"): "crossing_type_rs_x"}),
)

# (v0.3 Phase 4) Cycling: its own network (scripts/build_bike_network.py) and criteria (safepath_core.cycling).
# NOT VALIDATED. The grade is scored per direction of travel (uphill / downhill).
BIKE = Mode(
    name="bike",
    label="Bicicleta",
    dimension_variables=MappingProxyType({
        "cycling_infrastructure": ("cycle_infrastructure",),
        "road_safety": ("traffic_exposure", "maxspeed", "lanes"),
        "slope": ("directional_slope", "directional_slope_ebike"),  # e-bike: weight 0 except in the GIRA variant
        "surface": ("riding_surface",),
        "perceived_safety": ("lamp_distance", "lamp_density"),
    }),
    route_types=("best_score",),
    inherits_sidewalk_scores=False,
    validated=False,
)

MODES: Mapping[str, Mode] = MappingProxyType({WALK.name: WALK, BIKE.name: BIKE})
DEFAULT_MODE = WALK.name


def get_mode(mode: str | Mode | None = None) -> Mode:
    """The Mode object for a name (None = the default, walking)."""
    if isinstance(mode, Mode):
        return mode
    name = DEFAULT_MODE if mode is None else mode
    try:
        return MODES[name]
    except KeyError:
        raise UnknownMode(f"Unknown mode '{name}'. Available: {', '.join(MODES)}.") from None
