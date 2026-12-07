"""Bike-sharing trips (v0.3, GIRA): walk to a station, ride a shared bicycle, walk from a station. NOT VALIDATED.

A trip is chosen among the `candidates` stations nearest (by walking on the network) to the origin and to the
destination, within `max_walk_m` of walking, by the lowest generalized cost in minutes:

    walk_factor × walking minutes  +  pickup  +  Σ bike-edge minutes × (1 + λ (1 − S/100)) × route_penalty  +  return

Walking minutes include the walk from the origin to the start station's network node, the station ↔ node links of
both networks (walking network and cycling network, counted as walking, pushing the bicycle at the stations), and
the walk from the end station to the destination. The cycling part uses the cycling graph with per-edge speeds
(conventional or electric: columns speed_kmh / speed_kmh_ebike) and segment scores (period "<p>_ebike" for the
electric variant of the slope). Searches: one from the origin and one to the destination on the walking network,
one per candidate start station on the cycling network; the winning parts are then rebuilt with the same costs.

The trip is worth it only if it saves at least `min_saving_min` minutes AND at least `min_saving_share` of the time
of walking the whole way (shortest walking route). The result says why when it is not.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from safepath_core.graph import Graph, NoRoute, Path, Snap
from safepath_core.params import RoutingParams
from safepath_core.routing import make_scorer


@dataclass
class Stations:
    """Bike-sharing stations attached to both networks (node ids of each graph, and the station ↔ node distances)."""
    ids: np.ndarray
    names: np.ndarray
    x: np.ndarray
    y: np.ndarray
    walk_node: np.ndarray
    bike_node: np.ndarray
    walk_link_m: np.ndarray
    bike_link_m: np.ndarray

    def __len__(self) -> int:
        return len(self.ids)


@dataclass
class GiraParams:
    candidates: int = 4
    max_walk_m: float = 800.0
    walk_factor: float = 2.0
    pickup_min: float = 1.0
    return_min: float = 1.0
    min_saving_min: float = 3.0
    min_saving_share: float = 0.15
    walk_speed_kmh: float = 4.8


@dataclass
class GiraTrip:
    status: str                     # "ok", "no_station" (none within max_walk_m), "same_station", "no_route"
    worth: bool = False
    reason: str = ""
    electric: bool = True
    start: int | None = None        # station indices
    end: int | None = None
    walk1: Path | None = None       # origin -> start station node
    bike: Path | None = None        # start station node -> end station node
    walk2: Path | None = None       # end station node -> destination
    walk1_m: float = 0.0            # walking metres incl. the station links
    walk2_m: float = 0.0
    link_m: float = 0.0             # of which station <-> node links (both stations, both networks)
    walk_min: float = 0.0
    bike_min: float = 0.0
    dock_min: float = 0.0
    total_min: float = 0.0
    walking_only_m: float = 0.0
    walking_only_min: float = 0.0
    saving_min: float = 0.0
    saving_share: float = 0.0
    nearest_start: int | None = None        # nearest station to the origin / from the destination by walking (any
    nearest_start_m: float | None = None    # distance, links included; None when none can be reached on foot)
    nearest_end: int | None = None
    nearest_end_m: float | None = None
    candidates_start: list = field(default_factory=list)
    candidates_end: list = field(default_factory=list)
    combinations: int = 0


def _node_snap(g: Graph, node_id: int) -> Snap:
    i = int(g.node_index(np.array([node_id], dtype=np.int64))[0])
    return g.snap(g.node_x[i], g.node_y[i], "station", 1.0)


def bike_cost_factor(bike: Graph, weights: dict, period: str, p: RoutingParams, lam: float, electric: bool) -> np.ndarray:
    """Per-edge factor so that length × factor = generalized minutes: (60 / (1000 v)) × (1 + λ(1 − S/100)) × penalty."""
    v = bike.numeric("speed_kmh_ebike" if electric else "speed_kmh")
    if v is None:
        raise ValueError("the cycling graph has no speeds (speed_kmh / speed_kmh_ebike)")
    # the electric variant's columns are *_ebike (period "night_ebike"); for cycling, day and night differ only in the
    # lighting variables, which have weight 0
    score = make_scorer(bike, "overall", weights, "night_ebike" if electric else period, p)
    sc = np.where(np.isnan(score), p.neutral_score, score)
    pen = bike.numeric("route_penalty")
    pen = np.ones(bike.n_edges) if pen is None else np.where(np.isnan(pen), 1.0, pen)
    with np.errstate(divide="ignore"):
        return 60.0 / (1000.0 * np.where(v > 0, v, np.nan)) * (1 + lam * (1 - sc / 100.0)) * pen


def _pair_matrix(g: Graph, cost: np.ndarray) -> csr_matrix:
    cost = np.where(np.isnan(cost), np.inf, cost)
    pc = np.minimum.reduceat(cost[g._pair_order], g._pair_starts)
    ok = np.isfinite(pc)
    return csr_matrix((np.maximum(pc[ok], 1e-12), (g._pair_src[ok], g._pair_dst[ok])), shape=(g.n_nodes, g.n_nodes))


def plan_gira(walk: Graph, bike: Graph, o: Snap, d: Snap, st: Stations, weights: dict, p: GiraParams,
              rp: RoutingParams, electric: bool = True, period: str = "night") -> GiraTrip:
    """The best bike-sharing trip between two points snapped on the walking graph (see the module docstring)."""
    wspeed = p.walk_speed_kmh * 1000 / 60  # m/min
    search = walk.searcher(o, d, rp.v01_endpoints)
    from_o, to_d = search.node_costs(None)
    walking_only_m = float(from_o[search.D])
    trip = GiraTrip(status="no_station", electric=electric, walking_only_m=walking_only_m,
                    walking_only_min=walking_only_m / wspeed)
    wi = walk.node_index(st.walk_node.astype(np.int64))
    links = st.walk_link_m + st.bike_link_m
    to_station = from_o[wi] + links            # walking metres origin -> station (incl. links)
    from_station = to_d[wi] + links            # walking metres station -> destination
    for side, dist in (("start", to_station), ("end", from_station)):
        if np.isfinite(dist).any():
            k = int(np.nanargmin(np.where(np.isfinite(dist), dist, np.nan)))
            setattr(trip, f"nearest_{side}", k)
            setattr(trip, f"nearest_{side}_m", float(dist[k]))
    ok_s = np.flatnonzero(np.isfinite(to_station) & (to_station <= p.max_walk_m))
    ok_t = np.flatnonzero(np.isfinite(from_station) & (from_station <= p.max_walk_m))
    cs = ok_s[np.argsort(to_station[ok_s])][:p.candidates]
    ct = ok_t[np.argsort(from_station[ok_t])][:p.candidates]
    trip.candidates_start = [int(i) for i in cs]
    trip.candidates_end = [int(i) for i in ct]
    if not len(cs) or not len(ct):
        def nearest(side: str) -> str:
            k, m = getattr(trip, f"nearest_{side}"), getattr(trip, f"nearest_{side}_m")
            if k is None:
                return "no station can be reached on foot"
            return f"the nearest, {st.names[k]}, is {m:.0f} m away on foot"
        miss = [(w, side) for w, side, c in (("origin", "start", cs), ("destination", "end", ct)) if not len(c)]
        trip.reason = (f"No GIRA station within {p.max_walk_m:.0f} m of walking of the "
                       + " nor of the ".join(f"{w} ({nearest(side)})" for w, side in miss) + ".")
        return trip
    lam = rp.lambda_
    factor = bike_cost_factor(bike, weights, period, rp, lam, electric)
    bi = bike.node_index(st.bike_node.astype(np.int64))
    M = _pair_matrix(bike, bike.length * factor)
    gen = dijkstra(M, directed=True, indices=bi[cs])[:, bi[ct]]          # generalized minutes, start x end
    walk_gen = p.walk_factor * (to_station[cs][:, None] + from_station[ct][None, :]) / wspeed
    total = walk_gen + p.pickup_min + gen + p.return_min
    total = np.where(cs[:, None] == ct[None, :], np.inf, total)        # the same station: no ride
    trip.combinations = int(np.isfinite(total).sum())
    if not np.isfinite(total).any():
        if set(cs.tolist()) == set(ct.tolist()) and len(cs) == 1:
            trip.status = "same_station"
            trip.reason = (f"Not worth using GIRA: the only station within {p.max_walk_m:.0f} m of the origin and of the "
                           "destination is the same one; walk.")
        else:
            trip.status, trip.reason = "no_route", "No cycling route connects the candidate GIRA stations."
        return trip
    a, b = np.unravel_index(np.argmin(total), total.shape)
    s, t = int(cs[a]), int(ct[b])
    trip.start, trip.end = s, t
    # rebuild the three parts with the same costs
    try:
        trip.walk1 = walk.searcher(o, _node_snap(walk, int(st.walk_node[s])), rp.v01_endpoints).search(None)
        trip.walk2 = walk.searcher(_node_snap(walk, int(st.walk_node[t])), d, rp.v01_endpoints).search(None)
        trip.bike = bike.searcher(_node_snap(bike, int(st.bike_node[s])), _node_snap(bike, int(st.bike_node[t])),
                                  rp.v01_endpoints).search(factor)
    except NoRoute:
        trip.status, trip.reason = "no_route", "No route connects the chosen GIRA stations."
        return trip
    trip.link_m = float(links[s] + links[t])
    trip.walk1_m = trip.walk1.length_m + float(links[s])
    trip.walk2_m = trip.walk2.length_m + float(links[t])
    v = bike.numeric("speed_kmh_ebike" if electric else "speed_kmh")[trip.bike.edge_ids]
    trip.bike_min = float((trip.bike.lengths / (np.where(v > 0, v, np.nan) * 1000 / 60)).sum())
    trip.walk_min = (trip.walk1_m + trip.walk2_m) / wspeed
    trip.dock_min = p.pickup_min + p.return_min
    trip.total_min = trip.walk_min + trip.bike_min + trip.dock_min
    trip.saving_min = trip.walking_only_min - trip.total_min
    trip.saving_share = trip.saving_min / trip.walking_only_min if trip.walking_only_min > 0 else 0.0
    trip.status = "ok"
    trip.worth = trip.saving_min >= p.min_saving_min and trip.saving_share >= p.min_saving_share
    if trip.worth:
        trip.reason = (f"GIRA saves {trip.saving_min:.0f} min ({trip.saving_share:.0%}) against walking the whole way "
                       f"({trip.walking_only_min:.0f} min).")
    else:
        trip.reason = (f"Not worth using GIRA: walking the whole way takes {trip.walking_only_min:.0f} min; with GIRA "
                       f"{trip.total_min:.0f} min ({trip.walk_min:.0f} min of it walking to and from the stations). It "
                       f"must save at least {p.min_saving_min:g} min and {p.min_saving_share:.0%} of the walking time.")
    return trip
