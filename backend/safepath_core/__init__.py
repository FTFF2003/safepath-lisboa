"""safepath_core: multicriteria scoring and routing by travel mode (walking; cycling planned in v0.3) on generic layers.

Independent of any web framework or OSM download library. Dependencies: numpy, scipy, shapely, geopandas
(and pandas, which geopandas brings). Inputs are GeoDataFrames in one projected CRS (metres):

    from safepath_core import Layers, ScoringParams, RoutingParams, score_network, Graph, compute_routes

    layers = Layers(edges=edges, nodes=nodes, lamps=lamps, live_trees=trees, activity=pois, parks=parks)
    scored = score_network(layers, ScoringParams.from_dict(config))
    graph = Graph(edges_with_scores, nodes, area_polygon, mode="walk")   # one graph per travel mode
    routes = compute_routes(graph, graph.snap(x0, y0), graph.snap(x1, y1), weights, "night", False,
                            RoutingParams.from_dict(config))

Scores are analytical indicators based on available data; they do not guarantee personal safety.
"""

from safepath_core.graph import Graph, NoRoute, OutsideArea, Path, Snap, TooFarFromNetwork, WalkGraph
from safepath_core.modes import BIKE, DEFAULT_MODE, MODES, WALK, Mode, UnknownMode, get_mode
from safepath_core.params import Estimation, Normalization, RoutingParams, ScoringParams
from safepath_core.routing import RouteResult, compute_routes, composition, mutual_overlap, overlap_share, \
    route_scores
from safepath_core.scoring import DIMENSIONS, Layers, ScoredNetwork, aggregate, compute_variables, overall, \
    score_network

from safepath_core import cycling  # noqa: E402,F401  (registers the cycling-mode variables)

__version__ = "0.3.0.dev0"

__all__ = [
    "DEFAULT_MODE", "DIMENSIONS", "Estimation", "Graph", "Layers", "MODES", "Mode", "NoRoute", "Normalization",
    "OutsideArea", "Path", "RouteResult", "RoutingParams", "ScoredNetwork", "ScoringParams", "Snap",
    "TooFarFromNetwork", "UnknownMode", "WALK", "BIKE", "WalkGraph", "aggregate", "get_mode",
    "composition", "compute_routes", "compute_variables", "mutual_overlap", "overall", "overlap_share",
    "route_scores", "score_network",
]
