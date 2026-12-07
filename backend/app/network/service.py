"""Network loaded once at startup: the safepath_core walking graph, study area, coordinate transforms and snapping.

The graph and the scores are read from data/<profile>/processed/scored_segments.gpkg (layers `directed` and
`nodes`). Before scoring, the GraphML network is loaded instead (routes then answer 503).
"""

from __future__ import annotations

import networkx as nx
import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry

from safepath_core.graph import Graph, OutsideArea, Snap
from safepath_core.graph import TooFarFromNetwork as _CoreTooFar

from app import storage
from app.core.config import Settings

__all__ = ["NetworkService", "OutsideStudyArea", "TooFarFromNetwork", "Snap"]

# Edge columns the router and the API need (the scored file has many more).
ROUTING_COLUMNS = [
    "u", "v", "key", "highway", "footway", "crossing", "name", "length",
    *[f"{d}_{w}" for d in ("perceived_safety", "accessibility", "road_safety", "comfort")
      for w in ("score", "completeness", "observed_share")],
    "perceived_safety_score_day", "perceived_safety_completeness_day", "perceived_safety_observed_share_day",
    "steps_x", "closed_at_night",
    "perceived_safety_score_lit", "perceived_safety_completeness_lit", "perceived_safety_observed_share_lit",
    "perceived_safety_score_nightact", "perceived_safety_completeness_nightact",
    "perceived_safety_observed_share_nightact", "activity_x", "activity_night_x",
    "grade_pct",  # v0.3: elevation profile of a route (not used in the walking cost)
]


def bike_routing_columns() -> list[str]:
    """Columns of the cycling graph (v0.3 Phase 5): scores of its dimensions, speeds, route penalty and the values
    shown in the route cards."""
    from safepath_core.modes import BIKE
    return ["u", "v", "key", "highway", "name", "length", "grade_pct", "speed_kmh", "route_penalty",
            "cycle_infrastructure_raw", "riding_surface_raw", "tram_rails", "dismount",
            *[f"{d}_{w}" for d in BIKE.dimensions for w in ("score", "completeness", "observed_share")],
            # (GIRA) electric variant
            "speed_kmh_ebike", "slope_score_ebike", "slope_completeness_ebike", "slope_observed_share_ebike"]


class OutsideStudyArea(ValueError):
    pass


class TooFarFromNetwork(ValueError):
    pass


def frames_from_networkx(G: nx.MultiDiGraph) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Edges (u, v, key, attributes, geometry) and nodes (osmid, x, y) of a NetworkX graph, in edge order."""
    rows, geoms = [], []
    for u, v, k, data in G.edges(keys=True, data=True):
        rows.append({"u": u, "v": v, "key": k, **{a: b for a, b in data.items() if a != "geometry"}})
        g = data.get("geometry")
        geoms.append(g if g is not None else LineString([(G.nodes[u]["x"], G.nodes[u]["y"]),
                                                         (G.nodes[v]["x"], G.nodes[v]["y"])]))
    edges = pd.DataFrame(rows)
    edges["geometry"] = geoms
    for c in edges.columns:  # None -> NaN in score columns
        if c.endswith(("_score", "_completeness", "_observed_share", "_day")):
            edges[c] = pd.to_numeric(edges[c], errors="coerce")
    nodes = pd.DataFrame([{"osmid": n, "x": d["x"], "y": d["y"]} for n, d in G.nodes(data=True)])
    return edges, nodes


class ModeNotAvailable(ValueError):
    """The requested travel mode is not enabled or its network is not loaded."""


class NetworkService:
    def __init__(self, graph: Graph, boundary_proj: BaseGeometry, settings: Settings):
        # one graph per travel mode (v0.3); `graph` is the walking (default) one
        self.graphs: dict[str, Graph] = {graph.mode: graph}
        self.graph = graph
        self.settings = settings
        self.boundary = boundary_proj
        self._to_proj = Transformer.from_crs(settings.crs.geographic, settings.crs.projected, always_xy=True)
        self._to_geo = Transformer.from_crs(settings.crs.projected, settings.crs.geographic, always_xy=True)
        self.boundary_wgs84 = self.to_geographic(boundary_proj)

    network_area_wgs84: BaseGeometry | None = None
    scored_segments = None
    parishes = None

    @classmethod
    def from_networkx(cls, G: nx.MultiDiGraph, boundary_proj: BaseGeometry, settings: Settings) -> "NetworkService":
        crs = str(G.graph.get("crs", "")).upper()
        if crs != settings.crs.projected.upper():
            raise ValueError(f"graph CRS is {crs}, expected {settings.crs.projected}")
        edges, nodes = frames_from_networkx(G)
        return cls(Graph(edges, nodes, boundary_proj, settings.network.snap_max_distance_m, mode="walk"), boundary_proj,
                   settings)

    @classmethod
    def from_files(cls, settings: Settings) -> "NetworkService":
        b_path = settings.resolve(settings.network.boundary_file)
        boundary = storage.read_layer(b_path, "study_area").to_crs(settings.crs.projected).union_all()
        scored = settings.resolve(settings.scoring.scored_file)
        layers = storage.list_layers(scored)
        if {"directed", "nodes"} <= set(layers):
            import pyogrio
            have = set(pyogrio.read_info(scored, layer="directed")["fields"])
            edges = storage.read_layer(scored, "directed", columns=[c for c in ROUTING_COLUMNS if c in have])
            nodes = storage.read_layer(scored, "nodes")
            svc = cls(Graph(edges, nodes, boundary, settings.network.snap_max_distance_m, mode="walk"), boundary,
                      settings)
            svc.scored_segments = SegmentStore(scored, settings)
            svc.load_bike_graph()
        else:
            G = storage.load_graph(settings.resolve(settings.network.graph_file))
            svc = cls.from_networkx(G, boundary, settings)
        layers_b = storage.list_layers(b_path)
        if "network_area" in layers_b:
            net = storage.read_layer(b_path, "network_area").to_crs(settings.crs.projected).union_all()
            svc.network_area_wgs84 = svc.to_geographic(net)
        if "parishes" in layers_b:
            svc.parishes = storage.read_layer(b_path, "parishes").to_crs(settings.crs.geographic)
        return svc

    # --- coordinates ---------------------------------------------------------

    @staticmethod
    def _apply(tr: Transformer, geom: BaseGeometry) -> BaseGeometry:
        return shapely.transform(geom, lambda c: np.column_stack(tr.transform(c[:, 0], c[:, 1])))

    def to_projected(self, geom: BaseGeometry) -> BaseGeometry:
        return self._apply(self._to_proj, geom)

    def to_geographic(self, geom: BaseGeometry) -> BaseGeometry:
        return self._apply(self._to_geo, geom)

    # --- snapping ------------------------------------------------------------

    def load_bike_graph(self) -> None:
        """(v0.3 Phase 5) The cycling graph, when the mode is enabled and its network has been scored."""
        s = self.settings
        f = s.resolve(s.cycling.scored_file)
        if "bike" not in s.modes.enabled or not f.exists():
            return
        import pyogrio
        have = set(pyogrio.read_info(f, layer="directed")["fields"])
        edges = storage.read_layer(f, "directed", columns=[c for c in bike_routing_columns() if c in have])
        nodes = storage.read_layer(f, "nodes")
        self.graphs["bike"] = Graph(edges, nodes, self.boundary, s.network.snap_max_distance_m, mode="bike")

    _terrain = None

    def terrain(self):
        """Terrain model (DGT LiDAR MDT) for the elevation profiles, or None if the tiles are not there."""
        if self._terrain is None:
            from app.scoring.slopes import TerrainModel
            d = self.settings.resolve(self.settings.slopes.terrain_dir)
            try:
                self._terrain = TerrainModel(str(d), cache=True) if self.settings.slopes.enabled else False
            except FileNotFoundError:
                self._terrain = False
        return self._terrain or None

    def graph_for(self, mode: str | None = None) -> Graph:
        """The graph of a travel mode (None = the default mode). ModeNotAvailable if the mode is not enabled in the
        configuration or its network is not loaded."""
        name = mode or self.settings.modes.default
        if name not in self.settings.modes.enabled or name not in self.graphs:
            raise ModeNotAvailable(f"Mode '{name}' is not available. Available: "
                                   f"{', '.join(m for m in self.settings.modes.enabled if m in self.graphs)}.")
        return self.graphs[name]

    def snap(self, lon: float, lat: float, label: str, period: str | None = None, mode: str | None = None) -> Snap:
        """At night, points snap to the nearest path that is open at night (cemeteries close)."""
        from safepath_core.routing import closed_edges
        g = self.graph_for(mode)
        p = self.to_projected(Point(lon, lat))
        exclude = closed_edges(g, period) if period else None
        try:
            return g.snap(p.x, p.y, label, self.settings.network.snap_max_distance_m, exclude)
        except OutsideArea:
            raise OutsideStudyArea(f"{label} is outside the study area ({self.settings.study_area.place_name}).") from None
        except _CoreTooFar as exc:
            raise TooFarFromNetwork(str(exc)) from None


class SegmentStore:
    """Scored segments for the map: slim properties and a spatial index in WGS84; details read on demand."""

    SLIM = ["overall_default", "completeness_default", "overall_default_day", "completeness_default_day",
            *[f"{d}_score" for d in ("perceived_safety", "accessibility", "road_safety", "comfort")],
            *[f"{d}_completeness" for d in ("perceived_safety", "accessibility", "road_safety", "comfort")],
            "perceived_safety_score_day", "perceived_safety_completeness_day", "lamp_distance_raw", "no_lamps_nearby", "lighting_masked", "setting",
            "parish", "length_m"]

    def __init__(self, path, settings: Settings):
        import pyogrio
        self.path = path
        have = set(pyogrio.read_info(path, layer="segments")["fields"])
        cols = [c for c in self.SLIM if c in have]
        seg = storage.read_layer(path, "segments", columns=cols).to_crs(settings.crs.geographic)
        seg["geometry"] = seg.geometry.simplify(0.000005)  # ~0.5 m
        self.frame = seg.reset_index(drop=True)
        self.columns = cols
        self.tree = shapely.STRtree(self.frame.geometry.values)
        self._details = None
        self.feature_json = self._serialize()

    def _serialize(self) -> np.ndarray:
        """One GeoJSON Feature string per segment (slim properties, coordinates to 6 decimals), built once so a
        bounding-box request only joins strings."""
        import json
        import math
        f = self.frame
        geoms = f.geometry.values
        coords = np.round(shapely.get_coordinates(geoms), 6).tolist()
        counts = shapely.get_num_coordinates(geoms)
        cols = {c: f[c].to_numpy(dtype=object) for c in self.columns}

        def clean(v):
            if v is None:
                return None
            if isinstance(v, float):
                return None if math.isnan(v) else round(v, 3)
            if isinstance(v, (np.floating,)):
                return None if np.isnan(v) else round(float(v), 3)
            if isinstance(v, (np.integer,)):
                return int(v)
            return v

        out, k = [], 0
        for i in range(len(f)):
            n = int(counts[i])
            props = {"id": i, **{c: clean(cols[c][i]) for c in self.columns}}
            out.append(json.dumps({"type": "Feature", "id": i, "geometry": {"type": "LineString",
                                   "coordinates": coords[k:k + n]}, "properties": props}, separators=(",", ":")))
            k += n
        return np.array(out, dtype=object)

    def __len__(self) -> int:
        return len(self.frame)

    def in_bbox(self, minx: float, miny: float, maxx: float, maxy: float) -> np.ndarray:
        return np.sort(self.tree.query(shapely.box(minx, miny, maxx, maxy)))

    def details(self) -> pd.DataFrame:
        if self._details is None:
            self._details = storage.read_layer(self.path, "segments", ignore_geometry=True).reset_index(drop=True)
        return self._details
