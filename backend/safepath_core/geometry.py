"""Vectorized geometric measures of lines against layers of points, lines or polygons.

All inputs are numpy arrays of shapely geometries in one projected CRS (metres). No global unions of
buffers are built: shares of length near a layer are computed exactly from per-pair intersections and
merged as intervals along each line, which scales to a whole city.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import shapely
from shapely import STRtree


def as_array(geoms) -> np.ndarray:
    return np.asarray(getattr(geoms, "values", geoms), dtype=object)


def sample_points(lines: np.ndarray, step: float):
    """Points every `step` metres along each line: n = max(ceil(L/step), 1) intervals, n + 1 points at
    distances j * (L / n), the last exactly at L (same points as numpy.linspace(0, L, n + 1)).
    Returns (points, owner index, distance along the line)."""
    lines = as_array(lines)
    L = shapely.length(lines)
    n = np.maximum(np.ceil(L / step).astype(np.int64), 1)
    counts = n + 1
    owner = np.repeat(np.arange(len(lines)), counts)
    starts = np.repeat(np.cumsum(counts) - counts, counts)
    j = np.arange(len(owner)) - starts
    d = j * (L / n)[owner]
    last = j == n[owner]
    d[last] = L[owner][last]
    return shapely.line_interpolate_point(lines[owner], d), owner, d


def mean_distance_to_nearest(lines, targets, step: float) -> np.ndarray:
    """Mean, over points every `step` m along each line, of the distance to the nearest target (NaN if no targets)."""
    lines, targets = as_array(lines), as_array(targets)
    if len(targets) == 0:
        return np.full(len(lines), np.nan)
    if len(lines) == 0:
        return np.zeros(0)
    pts, owner, _ = sample_points(lines, step)
    _, dist = STRtree(targets).query_nearest(pts, return_distance=True, all_matches=False)
    return np.bincount(owner, weights=dist, minlength=len(lines)) / np.maximum(
        np.bincount(owner, minlength=len(lines)), 1)


def count_within(geoms, targets, dist: float) -> np.ndarray:
    """Number of targets within `dist` of each geometry."""
    geoms, targets = as_array(geoms), as_array(targets)
    counts = np.zeros(len(geoms), dtype=np.int64)
    if len(targets) == 0 or len(geoms) == 0:
        return counts
    idx, _ = STRtree(targets).query(geoms, predicate="dwithin", distance=dist)
    np.add.at(counts, idx, 1)
    return counts


def share_inside(lines, zones) -> np.ndarray:
    """Share of each line's length inside the union of `zones` (polygons), computed exactly without
    building the union: each line is intersected with the zones it touches and the pieces are merged as
    intervals along the line. Closed or self-intersecting lines use a local union instead."""
    lines, zones = as_array(lines), as_array(zones)
    L = shapely.length(lines)
    covered = np.zeros(len(lines))
    if len(zones) == 0 or len(lines) == 0:
        return covered
    src, tgt = STRtree(zones).query(lines, predicate="intersects")
    if len(src) == 0:
        return covered
    simple = shapely.is_simple(lines) & ~shapely.is_closed(lines)
    # --- simple lines: intervals along the line ---
    m = simple[src]
    s1, t1 = src[m], tgt[m]
    if len(s1):
        inter = shapely.intersection(lines[s1], zones[t1])
        parts, pidx = shapely.get_parts(inter, return_index=True)
        keep = shapely.get_type_id(parts) == 1  # LineString pieces; points of contact have no length
        parts, owner = parts[keep], s1[pidx[keep]]
        if len(parts):
            a = shapely.line_locate_point(lines[owner], shapely.get_point(parts, 0))
            b = shapely.line_locate_point(lines[owner], shapely.get_point(parts, -1))
            df = pd.DataFrame({"o": owner, "lo": np.minimum(a, b), "hi": np.maximum(a, b)}).sort_values(["o", "lo"])
            prev_hi = df.groupby("o")["hi"].cummax().groupby(df["o"]).shift()
            new_block = prev_hi.isna().to_numpy() | (df["lo"].to_numpy() > prev_hi.to_numpy())
            block = np.cumsum(new_block)
            agg = df.assign(b=block).groupby("b").agg(o=("o", "first"), lo=("lo", "min"), hi=("hi", "max"))
            covered += np.bincount(agg["o"].to_numpy(), weights=(agg["hi"] - agg["lo"]).to_numpy(),
                                   minlength=len(lines))
    # --- other lines: local union of the zones they touch ---
    for i in np.unique(src[~m]):
        covered[i] = shapely.length(shapely.intersection(lines[i], shapely.union_all(zones[tgt[src == i]])))
    return np.where(L > 0, covered / np.maximum(L, 1e-9), 0.0)


BUFFER_QUAD_SEGS = 16  # same as GeoPandas' default buffer resolution (used by SafePath v0.1)


def share_near(lines, targets, dist: float) -> np.ndarray:
    """Share of each line's length within `dist` of any target geometry (exact; see share_inside)."""
    targets = as_array(targets)
    if len(targets) == 0:
        return np.zeros(len(as_array(lines)))
    return share_inside(lines, shapely.buffer(targets, dist, quad_segs=BUFFER_QUAD_SEGS))


def nearest_within(geoms, targets, max_dist: float) -> tuple[np.ndarray, np.ndarray]:
    """Index of the target nearest to each geometry's midpoint (lines) or the geometry itself (-1 if none
    within max_dist), and that distance."""
    geoms, targets = as_array(geoms), as_array(targets)
    out = np.full(len(geoms), -1)
    dist = np.full(len(geoms), np.nan)
    if len(targets) == 0 or len(geoms) == 0:
        return out, dist
    mids = shapely.line_interpolate_point(geoms, 0.5, normalized=True)
    (src, tgt), d = STRtree(targets).query_nearest(mids, max_distance=max_dist, return_distance=True,
                                                    all_matches=False)
    out[src] = tgt
    dist[src] = d
    return out, dist


def direction_deg(lines, at, half_window: float = 2.0) -> np.ndarray:
    """Undirected direction (0-180 degrees) of each line around distance `at` along it."""
    lines = as_array(lines)
    L = shapely.length(lines)
    a = shapely.get_coordinates(shapely.line_interpolate_point(lines, np.clip(at - half_window, 0, L)))
    b = shapely.get_coordinates(shapely.line_interpolate_point(lines, np.clip(at + half_window, 0, L)))
    return np.degrees(np.arctan2(b[:, 1] - a[:, 1], b[:, 0] - a[:, 0])) % 180


def angle_between(d1: np.ndarray, d2: np.ndarray) -> np.ndarray:
    ang = np.abs(d1 - d2) % 180
    return np.minimum(ang, 180 - ang)


def parallel_points_share(lines, others, dist: float, max_angle: float, step: float) -> np.ndarray:
    """For points every `step` m along each line that have some `others` line within `dist`: share of those
    points where at least one such line runs within `max_angle` degrees of the line's direction.
    NaN for lines with no point near any other line."""
    lines, others = as_array(lines), as_array(others)
    out = np.full(len(lines), np.nan)
    if len(lines) == 0 or len(others) == 0:
        return out
    pts, owner, pos = sample_points(lines, step)
    p, o = STRtree(others).query(pts, predicate="dwithin", distance=dist)
    if len(p) == 0:
        return out
    d_line = direction_deg(lines[owner[p]], pos[p])
    d_other = direction_deg(others[o], shapely.line_locate_point(others[o], pts[p]))
    ok = angle_between(d_line, d_other) <= max_angle
    near_any = np.bincount(p, minlength=len(pts)) > 0
    par_any = np.bincount(p, weights=ok, minlength=len(pts)) > 0
    n_near = np.bincount(owner, weights=near_any, minlength=len(lines))
    n_par = np.bincount(owner, weights=par_any, minlength=len(lines))
    has = n_near > 0
    out[has] = n_par[has] / n_near[has]
    return out
