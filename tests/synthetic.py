"""SYNTHETIC TEST DATA — not real geography. A small grid in EPSG:3763 with known lengths.

    4 ---- 5 ---- 6        y = 100
    |      |      |
    1 ---- 2 ---- 3        y = 0
   x=0   x=100  x=200      (metres)
"""

import networkx as nx
from shapely.geometry import LineString, box

from app.core.config import load_settings
from app.network.service import NetworkService

NODES = {1: (0, 0), 2: (100, 0), 3: (200, 0), 4: (0, 100), 5: (100, 100), 6: (200, 100)}
EDGES = [(1, 2, "footway"), (2, 3, "footway"), (4, 5, "residential"), (5, 6, "residential"),
         (1, 4, "footway"), (2, 5, "steps"), (3, 6, "footway")]
OFFSET = (-87000.0, -101000.0)  # place the grid inside Lisbon's PT-TM06 range


def xy(x: float, y: float) -> tuple[float, float]:
    return (OFFSET[0] + x, OFFSET[1] + y)


def synthetic_graph() -> nx.MultiDiGraph:
    G = nx.MultiDiGraph(crs="EPSG:3763", synthetic=True)
    for n, (x, y) in NODES.items():
        G.add_node(n, x=xy(x, y)[0], y=xy(x, y)[1])
    for u, v, hw in EDGES:
        for a, b in ((u, v), (v, u)):
            line = LineString([xy(*NODES[a]), xy(*NODES[b])])
            G.add_edge(a, b, highway=hw, length=line.length, geometry=line)
    return G


def synthetic_service() -> NetworkService:
    settings = load_settings()
    area = box(*xy(-20, -20), *xy(220, 120))
    return NetworkService.from_networkx(synthetic_graph(), area, settings)
