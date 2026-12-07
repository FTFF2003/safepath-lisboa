"""Reproducible random origin-destination pairs inside the study area."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterator

from shapely.geometry import Point

from app.network.service import NetworkService, Snap


@dataclass
class Pair:
    pair_id: int
    o_lat: float
    o_lon: float
    d_lat: float
    d_lon: float
    origin: Snap
    destination: Snap


def random_pairs(svc: NetworkService, seed: int, min_distance_m: float, edge_margin_m: float,
                 max_tries: int = 100_000) -> Iterator[Pair]:
    """Endless stream of pairs of network nodes at least edge_margin_m inside the study area and at
    least min_distance_m apart (straight line). Same seed -> same sequence."""
    inner = svc.boundary.buffer(-edge_margin_m)
    g = svc.graph
    pts = sorted((Point(x, y) for x, y in zip(g.node_x.tolist(), g.node_y.tolist())), key=lambda p: (p.x, p.y))
    pts = [p for p in pts if inner.contains(p)]
    rng = random.Random(seed)
    n = 0
    for _ in range(max_tries):
        a, b = rng.sample(pts, 2)
        if a.distance(b) < min_distance_m:
            continue
        ga, gb = svc.to_geographic(a), svc.to_geographic(b)
        n += 1
        yield Pair(n, round(ga.y, 6), round(ga.x, 6), round(gb.y, 6), round(gb.x, 6),
                   svc.snap(ga.x, ga.y, "Origin"), svc.snap(gb.x, gb.y, "Destination"))
