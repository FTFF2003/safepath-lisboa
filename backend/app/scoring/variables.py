"""Per-segment variables (implemented in safepath_core.scoring). This module keeps the v0.1 interface:
`compute(edges, Features, settings, medians)`."""

from __future__ import annotations

from dataclasses import dataclass

import geopandas as gpd
import pandas as pd

from safepath_core.scoring import (  # noqa: F401
    DIMENSION_VARIABLES, ESTIMATED, NA, OBSERVED, PEDESTRIAN_WAYS, PROXY, SIDEWALK_KEYS, SIDEWALK_NO, SIDEWALK_YES,
    UNAVAILABLE, Layers, compute_variables, is_road, main_class,
)

from app.core.config import Settings
from app.core.core_params import scoring_params


@dataclass
class Features:
    lamps: gpd.GeoDataFrame
    activity: gpd.GeoDataFrame
    live_trees: gpd.GeoDataFrame
    parks: gpd.GeoDataFrame
    kerb_nodes: gpd.GeoDataFrame
    crossing_nodes: gpd.GeoDataFrame


def compute(edges: gpd.GeoDataFrame, feats: Features, settings: Settings,
            maxspeed_class_median: dict[str, float]) -> pd.DataFrame:
    layers = Layers(edges=edges, nodes=gpd.GeoDataFrame(geometry=[], crs=edges.crs), lamps=feats.lamps,
                    live_trees=feats.live_trees, activity=feats.activity, parks=feats.parks,
                    kerb_nodes=feats.kerb_nodes, crossing_nodes=feats.crossing_nodes)
    return compute_variables(layers, scoring_params(settings), maxspeed_class_median)
