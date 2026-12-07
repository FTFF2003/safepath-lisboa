"""Walking graph in compressed sparse row form, with snapping and shortest paths (scipy.sparse.csgraph).

The graph is immutable: a query adds the snapped origin and destination as two extra nodes in its own
sparse matrix, so concurrent queries need no lock.

A point snapped within 1 cm of an edge's end is joined to that end node. (SafePath v0.1 joined it only to
the other end, so a route starting at a node went along one edge and back; `v01_endpoints=True` reproduces
that, for the regression test only.)

Snapping and the choice among parallel edges reproduce SafePath v0.1 (NetworkX): the nearest edge in edge
order, the snapped edge split at the snapped point, and the cheapest parallel edge between two nodes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import shapely
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from shapely import STRtree
from shapely.geometry import LineString, Point
from shapely.ops import substring

END_TOLERANCE_M = 0.01


class OutsideArea(ValueError):
    pass


class TooFarFromNetwork(ValueError):
    pass


class NoRoute(ValueError):
    pass


@dataclass(frozen=True)
class Snap:
    """A point projected onto the nearest edge."""
    edge: int             # edge index
    point: Point          # snapped point (projected CRS)
    offset_m: float       # distance from the edge's start along its geometry
    edge_length_m: float
    distance_m: float     # input point to network
    u: int | None = None  # node ids of the edge's ends (information only)
    v: int | None = None


@dataclass
class PathEdge:
    """Compatibility view of one traversed edge: attributes as a dict and the oriented line."""
    data: dict
    line: LineString


@dataclass
class Path:
    """Edges traversed, as indices of the (parent) graph edges, with their oriented lines; the first and last
    pieces are parts of the snapped edges."""
    edge_ids: np.ndarray
    lines: list
    graph: "Graph" = field(repr=False, default=None)

    @property
    def lengths(self) -> np.ndarray:
        return shapely.length(np.asarray(self.lines, dtype=object)) if self.lines else np.zeros(0)

    @property
    def length_m(self) -> float:
        return float(sum(line.length for line in self.lines))

    def line(self) -> LineString:
        coords: list = []
        for ln in self.lines:
            pts = list(ln.coords)
            coords.extend(pts if not coords else pts[1:])
        return LineString(coords)

    @property
    def edges(self) -> list[PathEdge]:
        return [PathEdge(self.graph.edge_data(int(e)), ln) for e, ln in zip(self.edge_ids, self.lines)]


def _orient(lines: np.ndarray, ux: np.ndarray, uy: np.ndarray) -> np.ndarray:
    """Reverse lines whose first vertex is farther from the u node than their last vertex."""
    first = shapely.get_coordinates(shapely.get_point(lines, 0))
    last = shapely.get_coordinates(shapely.get_point(lines, -1))
    rev = (first[:, 0] - ux) ** 2 + (first[:, 1] - uy) ** 2 > (last[:, 0] - ux) ** 2 + (last[:, 1] - uy) ** 2
    out = lines.copy()
    if rev.any():
        out[rev] = shapely.reverse(lines[rev])
    return out


class Graph:
    """Directed graph of one travel mode (safepath_core.modes), built from that mode's network.

    edges: DataFrame/GeoDataFrame with columns u, v (node ids), length (cost length, metres) and geometry
           (LineString, any orientation); any other columns are kept as edge attributes.
    nodes: DataFrame with columns osmid, x, y (projected).
    area:  polygon where origins and destinations are accepted.
    mode:  travel mode of the network ("walk" by default); scoring and routing read its dimensions from it.
    """

    def __init__(self, edges: pd.DataFrame, nodes: pd.DataFrame, area, snap_max_distance_m: float = 50.0,
                 mode: str = "walk"):
        from safepath_core.modes import get_mode
        self.mode = get_mode(mode).name
        self.node_ids = nodes["osmid"].to_numpy(dtype=np.int64)
        order = np.argsort(self.node_ids, kind="stable")
        self._sorted_ids, self._sorted_pos = self.node_ids[order], order
        self.node_x = nodes["x"].to_numpy(dtype=float)
        self.node_y = nodes["y"].to_numpy(dtype=float)
        self.n_nodes = len(self.node_ids)
        self.src = self.node_index(edges["u"].to_numpy(dtype=np.int64))
        self.dst = self.node_index(edges["v"].to_numpy(dtype=np.int64))
        self.length = edges["length"].to_numpy(dtype=float)
        lines = np.asarray(edges.geometry.values if hasattr(edges, "geometry") else edges["geometry"], dtype=object)
        self.lines = _orient(lines, self.node_x[self.src], self.node_y[self.src])
        self.line_length = shapely.length(self.lines)
        self.attrs = pd.DataFrame(edges.drop(columns=[c for c in ("geometry",) if c in edges.columns])).reset_index(drop=True)
        self._numeric_cache: dict[str, np.ndarray] = {}
        self.area = area
        shapely.prepare(self.area)
        self.snap_max_distance_m = snap_max_distance_m
        self._tree = STRtree(self.lines)
        # parallel edges: group edges by (src, dst) for the per-query minimum
        key = self.src.astype(np.int64) * (self.n_nodes + 2) + self.dst
        self._pair_order = np.argsort(key, kind="stable")
        sk = key[self._pair_order]
        self._pair_starts = np.flatnonzero(np.r_[True, sk[1:] != sk[:-1]])
        self._pair_src = self.src[self._pair_order][self._pair_starts]
        self._pair_dst = self.dst[self._pair_order][self._pair_starts]
        self._pair_keys = sk[self._pair_starts]
        self.highway = self.attrs["highway"].astype(object).to_numpy() if "highway" in self.attrs else \
            np.full(len(self.src), None, dtype=object)
        self.is_steps = np.array(["steps" in str(h or "").split(";") for h in self.highway])

    # --- attributes ----------------------------------------------------------------------------------

    @property
    def n_edges(self) -> int:
        return len(self.src)

    def node_index(self, ids: np.ndarray) -> np.ndarray:
        pos = np.searchsorted(self._sorted_ids, ids)
        pos = np.clip(pos, 0, len(self._sorted_ids) - 1)
        if not np.all(self._sorted_ids[pos] == ids):
            raise ValueError("edge endpoint not among the nodes")
        return self._sorted_pos[pos]

    def numeric(self, column: str) -> np.ndarray | None:
        """Edge attribute as a float array (NaN where missing); None if the column does not exist."""
        if column not in self.attrs.columns:
            return None
        if column not in self._numeric_cache:
            self._numeric_cache[column] = pd.to_numeric(self.attrs[column], errors="coerce").to_numpy(dtype=float)
        return self._numeric_cache[column]

    def set_values(self, mask, column: str, value) -> None:
        """Set an edge attribute on the edges selected by `mask` (e.g. to test or to override scores)."""
        if column not in self.attrs.columns:
            self.attrs[column] = np.nan
        self.attrs.loc[np.asarray(mask), column] = value
        self._numeric_cache.pop(column, None)

    def edge_data(self, i: int) -> dict:
        row = self.attrs.iloc[i].to_dict()
        return {k: (None if (isinstance(v, float) and v != v) else v) for k, v in row.items()}

    # --- snapping ------------------------------------------------------------------------------------

    def snap(self, x: float, y: float, label: str = "Point", max_distance_m: float | None = None,
             exclude: np.ndarray | None = None) -> Snap:
        """Nearest edge to (x, y). `exclude` (boolean per edge, e.g. paths closed at night) skips those edges."""
        limit = self.snap_max_distance_m if max_distance_m is None else max_distance_m
        p = Point(x, y)
        if not self.area.covers(p):
            raise OutsideArea(f"{label} is outside the study area.")
        idx, dist = self._tree.query_nearest(p, return_distance=True)
        i, d = int(idx[0]), float(dist[0])
        if exclude is not None and exclude[i]:
            cand = np.array([c for c in self._tree.query(p, predicate="dwithin", distance=limit) if not exclude[c]])
            if len(cand) == 0:
                raise TooFarFromNetwork(f"{label} is more than {limit:g} m from any walkable segment open at this time.")
            dc = shapely.distance(self.lines[cand], p)
            order = np.lexsort((cand, dc))
            i, d = int(cand[order[0]]), float(dc[order[0]])
        if d > limit:
            raise TooFarFromNetwork(f"{label} is {d:.0f} m from the nearest walkable segment (maximum {limit:g} m).")
        line = self.lines[i]
        offset = float(line.project(p))
        return Snap(i, line.interpolate(offset), offset, float(line.length), d,
                    int(self.node_ids[self.src[i]]), int(self.node_ids[self.dst[i]]))

    # --- search --------------------------------------------------------------------------------------

    def searcher(self, origin: Snap, destination: Snap, v01_endpoints: bool = False) -> "Searcher":
        return Searcher(self, origin, destination, v01_endpoints)


# v0.2 name of the graph class (the walking graph); kept so existing code keeps working
WalkGraph = Graph


class Searcher:
    """Shortest paths between one snapped origin and destination for any number of cost factors."""

    def __init__(self, g: Graph, o: Snap, d: Snap, v01_endpoints: bool = False):
        self.g = g
        self.v01 = v01_endpoints
        self.O, self.D = g.n_nodes, g.n_nodes + 1
        # temporary edges: (from, to, parent edge, line oriented from -> to)
        self.temp: list[tuple[int, int, int, LineString]] = []
        self._attach(o, self.O)
        self._attach(d, self.D)
        if self._same_edge(o, d):
            self._attach_same_edge(o, d)
        self.t_from = np.array([t[0] for t in self.temp], dtype=np.int64)
        self.t_to = np.array([t[1] for t in self.temp], dtype=np.int64)
        self.t_parent = np.array([t[2] for t in self.temp], dtype=np.int64)
        self.t_len = np.array([t[3].length for t in self.temp])

    def _attach(self, s: Snap, node: int) -> None:
        g = self.g
        line = g.lines[s.edge]
        u, v = int(g.src[s.edge]), int(g.dst[s.edge])
        parts = []
        at_u = LineString([(g.node_x[u], g.node_y[u]), (s.point.x, s.point.y)])
        at_v = LineString([(g.node_x[v], g.node_y[v]), (s.point.x, s.point.y)])
        if s.offset_m > END_TOLERANCE_M:
            parts.append((u, substring(line, 0, s.offset_m)))
        elif not self.v01:
            parts.append((u, at_u))  # the point is at node u: join it there (fix of 2026-11-18)
        if s.offset_m < s.edge_length_m - END_TOLERANCE_M:
            parts.append((v, LineString(list(substring(line, s.offset_m, s.edge_length_m).coords)[::-1])))
        elif not self.v01:
            parts.append((v, at_v))  # the point is at node v
        if not parts:  # degenerate edge: connect to u
            parts.append((u, at_u))
        for end, seg in parts:  # seg runs end -> node
            self.temp.append((end, node, s.edge, seg))
            self.temp.append((node, end, s.edge, LineString(list(seg.coords)[::-1])))

    def _ends(self, s: Snap) -> tuple[int, int]:
        return int(self.g.src[s.edge]), int(self.g.dst[s.edge])

    def _same_edge(self, o: Snap, d: Snap) -> bool:
        # same endpoints and same length: the same physical segment, possibly the reverse directed edge
        return set(self._ends(o)) == set(self._ends(d)) and abs(o.edge_length_m - d.edge_length_m) < END_TOLERANCE_M

    def _attach_same_edge(self, o: Snap, d: Snap) -> None:
        line = self.g.lines[o.edge]
        # d may be snapped to the reverse directed edge; express its offset along o's orientation
        d_offset = d.offset_m if self._ends(d) == self._ends(o) else d.edge_length_m - d.offset_m
        a, b = sorted([o.offset_m, d_offset])
        seg = substring(line, a, b)
        if seg.length <= END_TOLERANCE_M:
            return
        forward = seg if o.offset_m <= d_offset else LineString(list(seg.coords)[::-1])
        self.temp.append((self.O, self.D, o.edge, forward))
        self.temp.append((self.D, self.O, o.edge, LineString(list(forward.coords)[::-1])))

    def search(self, factor: np.ndarray | None = None) -> Path:
        """Least-cost path with edge cost = cost length x factor (factor NaN = edge excluded; None = 1).
        Temporary pieces use their own length times the factor of their parent edge."""
        M, cost, t_cost = self._matrix(factor)
        dist, pred = dijkstra(M, directed=True, indices=self.O, return_predecessors=True)
        if not np.isfinite(dist[self.D]):
            raise NoRoute("No walking route connects these points.")
        seq = [self.D]
        while seq[-1] != self.O:
            seq.append(int(pred[seq[-1]]))
        seq.reverse()
        return self._materialize(seq, cost, t_cost)

    def node_costs(self, factor: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        """(v0.3, GIRA) Least costs from the origin to every node and from every node to the destination
        (arrays of length n_nodes + 2: the last two are the origin and the destination; inf = unreachable)."""
        M, _, _ = self._matrix(factor)
        from_o = dijkstra(M, directed=True, indices=self.O)
        to_d = dijkstra(M.T.tocsr(), directed=True, indices=self.D)
        return from_o, to_d

    def _matrix(self, factor: np.ndarray | None):
        """Sparse cost matrix of the graph plus the temporary origin and destination pieces."""
        g = self.g
        f = np.ones(g.n_edges) if factor is None else np.asarray(factor, dtype=float)
        cost = g.length * f if factor is not None else g.length.copy()
        cost = np.where(np.isnan(cost), np.inf, cost)
        pair_cost = np.minimum.reduceat(cost[g._pair_order], g._pair_starts)
        ok = np.isfinite(pair_cost)
        t_cost = self.t_len if factor is None else self.t_len * f[self.t_parent]
        tmin: dict[tuple[int, int], float] = {}  # parallel temporary pieces (e.g. a snapped self-loop): cheapest
        for a, b, c in zip(self.t_from, self.t_to, t_cost):
            if np.isfinite(c):
                tmin[(int(a), int(b))] = min(c, tmin.get((int(a), int(b)), np.inf))
        rows = np.concatenate([g._pair_src[ok], np.array([k[0] for k in tmin], dtype=np.int64)])
        cols = np.concatenate([g._pair_dst[ok], np.array([k[1] for k in tmin], dtype=np.int64)])
        data = np.maximum(np.concatenate([pair_cost[ok], np.array(list(tmin.values()), dtype=float)]), 1e-12)
        n = g.n_nodes + 2
        M = csr_matrix((data, (rows, cols)), shape=(n, n))
        return M, cost, t_cost

    def _materialize(self, seq: list[int], cost: np.ndarray, t_cost: np.ndarray) -> Path:
        g = self.g
        ids, lines = [], []
        n = g.n_nodes
        for a, b in zip(seq[:-1], seq[1:]):
            if a >= n or b >= n:
                cand = [i for i in range(len(self.temp)) if self.t_from[i] == a and self.t_to[i] == b]
                best = min(cand, key=lambda i: t_cost[i])
                ids.append(int(self.t_parent[best]))
                lines.append(self.temp[best][3])
            else:
                k = a * (n + 2) + b
                j = int(np.searchsorted(g._pair_keys, k))
                start = g._pair_starts[j]
                end = g._pair_starts[j + 1] if j + 1 < len(g._pair_starts) else len(g._pair_order)
                cand = g._pair_order[start:end]  # in edge order
                best = int(min(cand, key=lambda i: cost[i]))
                ids.append(best)
                lines.append(g.lines[best])
        return Path(np.array(ids, dtype=np.int64), lines, g)
