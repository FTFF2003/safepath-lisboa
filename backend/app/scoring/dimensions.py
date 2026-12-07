"""Dimension aggregation, inheritance from parallel sidewalks and overall score (implemented in safepath_core)."""

from safepath_core.scoring import (  # noqa: F401
    DIMENSIONS, X_COLUMN, aggregate, inherit_from_parallel_sidewalks, overall, overall_completeness, x_column,
)

INHERITED_DIMENSIONS = ("accessibility", "road_safety")
