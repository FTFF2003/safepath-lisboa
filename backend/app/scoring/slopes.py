"""Longitudinal slope of every directed walking edge from the DGT LiDAR terrain model (MDT 2 m), v0.3 Phase 2.

Heights come from the MDT tiles (bilinear). Per directed edge (u → v, geometry oriented u → v):
  grade_pct        signed mean grade in the direction of travel, % (positive = uphill); the reverse edge has the
                   opposite sign. Edges of at least `short_edge_baseline_m`: (height(v) − height(u)) / length.
                   Shorter edges: the grade over a baseline of that length centred on the edge midpoint along the
                   edge's direction (a 2 m model is noisy over a few metres; Phase 1 audit).
  grade_max10_pct  steepest `window_m` window along the edge, unsigned (ground edges at least that long), for display.
  slope_source     "lidar" (terrain heights), "interpolated" (bridges and tunnels: node heights interpolated along
                   the structure between the nodes where it meets the ground: the MDT is the ground, not the deck),
                   "lidar_structure_unanchored" (a structure with no ground node: terrain heights, flagged).
Tunnels tagged building_passage are at ground level and treated as ground.
"""

from __future__ import annotations

import glob
import os
from collections import defaultdict

import numpy as np
import pandas as pd
import rasterio
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components, dijkstra


class TerrainModel:
    """Bilinear heights from a folder of GeoTIFF tiles in the network CRS (nodata → NaN)."""

    def __init__(self, folder: str, cache: bool = False):
        self._cache = {} if cache else None   # tile arrays kept in memory (API: elevation profiles)
        self.tiles = []
        for f in sorted(glob.glob(os.path.join(folder, "*.tif"))):
            with rasterio.open(f) as r:
                self.tiles.append((f, r.bounds, r.res[0], r.nodata))
        if not self.tiles:
            raise FileNotFoundError(f"no terrain tiles (*.tif) in {folder}")

    def heights(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        x, y = np.asarray(x, float), np.asarray(y, float)
        z = np.full(len(x), np.nan)
        for f, b, res, nodata in self.tiles:
            m = (x >= b.left) & (x < b.right) & (y > b.bottom) & (y <= b.top)
            if not m.any():
                continue
            if self._cache is not None and f in self._cache:
                a = self._cache[f]
            else:
                with rasterio.open(f) as r:
                    a = r.read(1).astype(float)
                a[a == nodata] = np.nan
                if self._cache is not None:
                    self._cache[f] = a
            c = (x[m] - b.left) / res - 0.5
            rr = (b.top - y[m]) / res - 0.5
            c0 = np.clip(np.floor(c).astype(int), 0, a.shape[1] - 2)
            r0 = np.clip(np.floor(rr).astype(int), 0, a.shape[0] - 2)
            fc, fr = np.clip(c - c0, 0, 1), np.clip(rr - r0, 0, 1)
            z[m] = (a[r0, c0] * (1 - fc) * (1 - fr) + a[r0, c0 + 1] * fc * (1 - fr)
                    + a[r0 + 1, c0] * (1 - fc) * fr + a[r0 + 1, c0 + 1] * fc * fr)
        return z


def _tag_on(values, exclude=("no", "none", "nan", "false", "0")) -> np.ndarray:
    s = pd.Series(values, dtype=object).astype(str).str.lower().str.split(";").str[0].str.strip()
    return (~pd.Series(values, dtype=object).isna() & ~s.isin(exclude)).to_numpy()


def structure_mask(edges: pd.DataFrame) -> np.ndarray:
    bridge = _tag_on(edges["bridge"]) if "bridge" in edges else np.zeros(len(edges), bool)
    tunnel = (_tag_on(edges["tunnel"], exclude=("no", "none", "nan", "false", "0", "building_passage"))
              if "tunnel" in edges else np.zeros(len(edges), bool))
    return bridge | tunnel


def node_heights(terrain: TerrainModel, nodes: pd.DataFrame, edges: pd.DataFrame, structure: np.ndarray):
    """Height per node id: terrain, except nodes used only by bridge/tunnel edges, which get heights interpolated by
    network distance from the structure's ground nodes (inverse distance to the two nearest). Returns
    (dict id → height, set of node ids on structures without any ground node: they keep terrain heights)."""
    ids = nodes["osmid"].to_numpy()
    h = dict(zip(ids, terrain.heights(nodes.geometry.x.values, nodes.geometry.y.values)))
    u, v, L = edges["u"].to_numpy(), edges["v"].to_numpy(), edges.geometry.length.to_numpy()
    ground_nodes = set(u[~structure]) | set(v[~structure])
    su, sv, sl = u[structure], v[structure], L[structure]
    if len(su) == 0:
        return h, set()
    sids = np.unique(np.concatenate([su, sv]))
    pos = {k: i for i, k in enumerate(sids)}
    a, b = np.array([pos[k] for k in su]), np.array([pos[k] for k in sv])
    m = coo_matrix((np.maximum(sl, 0.01), (a, b)), shape=(len(sids), len(sids))).tocsr()
    m = m.maximum(m.T)
    ncomp, comp = connected_components(m, directed=False)
    unanchored: set = set()
    members = defaultdict(list)
    for i, c in enumerate(comp):
        members[c].append(i)
    for c, idx in members.items():
        anchors = [i for i in idx if sids[i] in ground_nodes and np.isfinite(h.get(sids[i], np.nan))]
        interior = [i for i in idx if sids[i] not in ground_nodes]
        if not interior:
            continue
        if not anchors:
            unanchored |= {sids[i] for i in interior}
            continue
        d = dijkstra(m, directed=False, indices=anchors)  # (n_anchors, n_nodes)
        ha = np.array([h[sids[i]] for i in anchors])
        for i in interior:
            di = d[:, i]
            ok = np.isfinite(di)
            if not ok.any():
                continue
            order = np.argsort(di[ok])[:2]
            dd, hh = di[ok][order], ha[ok][order]
            if dd[0] <= 1e-6 or len(dd) == 1:
                h[sids[i]] = float(hh[0])
            else:
                w = 1 / dd
                h[sids[i]] = float((hh * w).sum() / w.sum())
    return h, unanchored


def edge_slopes(edges: pd.DataFrame, nodes: pd.DataFrame, terrain: TerrainModel, short_edge_baseline_m: float = 10.0,
                window_m: float = 10.0, sample_step_m: float = 1.0) -> pd.DataFrame:
    """grade_pct, grade_max10_pct and slope_source for every edge (same index as edges)."""
    structure = structure_mask(edges)
    h, unanchored = node_heights(terrain, nodes, edges, structure)
    g = np.asarray(edges.geometry.values)
    L = shapely.length(g)
    hu = edges["u"].map(h).to_numpy(dtype=float)
    hv = edges["v"].map(h).to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        grade = np.where(L > 0, (hv - hu) / L * 100, np.nan)
    # short ground edges: baseline centred on the midpoint, along the edge's direction
    short = (~structure) & (L < short_edge_baseline_m) & (L > 0)
    if short.any():
        p0 = shapely.get_coordinates(shapely.get_point(g[short], 0))
        p1 = shapely.get_coordinates(shapely.get_point(g[short], -1))
        mid = shapely.get_coordinates(shapely.line_interpolate_point(g[short], 0.5, normalized=True))
        vec = p1 - p0
        nrm = np.hypot(vec[:, 0], vec[:, 1])
        unit = np.divide(vec, nrm[:, None], out=np.zeros_like(vec), where=nrm[:, None] > 0)
        half = short_edge_baseline_m / 2
        za = terrain.heights(mid[:, 0] - unit[:, 0] * half, mid[:, 1] - unit[:, 1] * half)
        zb = terrain.heights(mid[:, 0] + unit[:, 0] * half, mid[:, 1] + unit[:, 1] * half)
        gs = np.where(nrm > 0, (zb - za) / short_edge_baseline_m * 100, np.nan)
        grade[short] = gs
    # steepest window along ground edges at least window_m long
    gmax = np.full(len(edges), np.nan)
    long_ = np.flatnonzero((~structure) & (L >= window_m))
    if len(long_):
        n = np.floor(L[long_] / sample_step_m).astype(int) + 1
        idx = np.repeat(np.arange(len(long_)), n)
        start = np.concatenate([[0], np.cumsum(n)[:-1]])
        d = (np.arange(n.sum()) - np.repeat(start, n)) * sample_step_m
        pts = shapely.line_interpolate_point(g[long_][idx], d)
        z = terrain.heights(shapely.get_x(pts), shapely.get_y(pts))
        k = int(round(window_m / sample_step_m))
        for j, e in enumerate(long_):
            zz = z[start[j]:start[j] + n[j]]
            if len(zz) > k and not np.isnan(zz).any():
                gmax[e] = np.max(np.abs(zz[k:] - zz[:-k])) / window_m * 100
    gmax = np.where(structure | (L < window_m), np.abs(grade), gmax)
    src = np.where(structure, "interpolated", "lidar").astype(object)
    loose = structure & (edges["u"].isin(unanchored).to_numpy() | edges["v"].isin(unanchored).to_numpy())
    src[loose] = "lidar_structure_unanchored"
    src[np.isnan(grade)] = None
    out = pd.DataFrame({"grade_pct": np.round(grade, 2), "grade_max10_pct": np.round(gmax, 2), "slope_source": src},
                       index=edges.index)
    out.attrs["unanchored_nodes"] = len(unanchored)
    return out
