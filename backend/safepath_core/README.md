# safepath_core

Multicriteria pedestrian scoring and routing on generic layers. Independent of the SafePath web application:
no FastAPI, no OSMnx, no NetworkX, no configuration files. Dependencies: **numpy, scipy, shapely, geopandas**
(pandas and pyproj come with geopandas). Written so that a QGIS plugin can call it with layers it already has.

Scores are analytical indicators based on available data. They do not describe a route as safe and do not
guarantee personal safety.

## Inputs

All layers in one projected CRS in metres (SafePath uses EPSG:3763).

| Layer | Geometry | Columns used |
|---|---|---|
| `edges` | LineString, one row per **directed** edge | `u`, `v` (node ids), `length` (routing); tags when present: `highway`, `footway`, `crossing`, `surface`, `maxspeed`, `lanes`, `lit`, `sidewalk`, `sidewalk:both`, `sidewalk:left`, `sidewalk:right` |
| `nodes` | Point | `osmid` (= `u`/`v`), `x`, `y`; tags `highway`, `crossing`, `kerb`, `barrier` |
| `lamps` | Point | — (public lighting inventory) |
| `live_trees` | Point | — |
| `activity` | Point | — (shops and selected amenities; a proxy) |
| `parks` | Polygon | — (comfort variable) |
| `green_areas` | Polygon | — (optional: separates paths in parks/woodland from streets; not scored) |
| `lamps_coverage`, `trees_coverage` | Polygon or `None` | where the inventories are valid; outside, their variables are *unavailable* |

## Use

```python
from safepath_core import Layers, ScoringParams, RoutingParams, score_network, Graph, compute_routes, route_scores

params = ScoringParams.from_dict(config, mode="walk")   # dict with "scoring", "estimation", "weights", "modes"
scored = score_network(Layers(edges=edges, nodes=nodes, lamps=lamps, live_trees=trees, activity=pois,
                              parks=parks, lamps_coverage=municipality, trees_coverage=municipality), params)
edges_scored = edges.join(scored.variables).join(scored.dimensions)

graph = Graph(edges_scored, nodes, area_polygon, mode="walk")  # one graph per travel mode; nodes need osmid, x, y
rp = RoutingParams.from_dict(config, mode="walk")
o, d = graph.snap(x0, y0), graph.snap(x1, y1)
routes = compute_routes(graph, o, d, {"perceived_safety": 35, "accessibility": 30, "road_safety": 20, "comfort": 15},
                        "night", step_free=False, p=rp)
for r in routes:
    print(r.route_type, round(r.path.length_m), route_scores(r.path, params.dimension_weights, 0.5)["overall"])
```

Long steps accept `progress=callable` (one string per step), e.g. a QGIS feedback object's `pushInfo`.

## Travel modes (v0.3)

Each mode (`safepath_core.modes`) has its own network and its own criteria: `Mode.dimension_variables` (dimensions
and their variables), `Mode.x_columns` and `Mode.route_types`. A `Graph` is built for one mode from that mode's
network; `score_network(..., mode=)`, `aggregate(..., mode=)`, `compute_routes` and `route_scores` read the mode's
dimensions (from the params or the graph). The routing engine (CSR graph, cost = length × (1 + λ(1 − S/100)), detour
limit, overlap) is shared. Only the walking mode (`WALK`, the default) exists so far; `WalkGraph` and the module-level
`DIMENSIONS` / `DIMENSION_VARIABLES` remain as the v0.2 names of the walking graph and dimensions.
`params.for_mode(config, mode)` deep-merges `modes.overrides.<mode>` over the top-level (walking) configuration.

## Modules

| Module | Content |
|---|---|
| `modes` | `Mode`, `WALK`, `MODES`, `get_mode`: travel modes, their dimensions, variables and route types |
| `params` | `ScoringParams`, `RoutingParams` (dataclasses, built from a dict for one mode; `for_mode`) |
| `geometry` | vectorized measures: distance to nearest, counts within a distance, exact share of length near/inside a layer (no global unions), parallel check |
| `normalize` | piecewise and categorical normalization to 0–100, weight renormalization |
| `scoring` | `Layers`, `compute_variables`, `aggregate`, `inherit_from_parallel_sidewalks`, `overall`, `score_network` |
| `graph` | `Graph` of one mode (CSR, `scipy.sparse.csgraph.dijkstra`; `WalkGraph` = v0.2 name), snapping, `Searcher`, `Path` |
| `routing` | shortest / best-score / most-accessible routes, detour limit, score guard, route scores, composition, overlap |

The method (variables, normalization, weights, costs, missing data) is documented in
`documentation/methodology.md` of the SafePath repository.
