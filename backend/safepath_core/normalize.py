"""Normalization of raw values to 0-100 (higher = better) and weight handling.

Missing or unrecognized raw values give NaN / None (unknown); they are never turned into 0.
"""

from __future__ import annotations

import math
from typing import Iterable, Mapping

import numpy as np


def is_missing(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v)) or (
        isinstance(v, str) and v.strip() in ("", "None", "nan"))


def piecewise(values, breakpoints) -> np.ndarray:
    """Linear interpolation between [raw, score] breakpoints, clamped at both ends; NaN stays NaN."""
    x = np.asarray(values, dtype=float)
    xs = np.array([float(a) for a, _ in breakpoints])
    ys = np.array([float(b) for _, b in breakpoints])
    out = np.interp(x, xs, ys)
    return np.where(np.isnan(x), np.nan, out)


def piecewise_one(value, breakpoints) -> float | None:
    if is_missing(value):
        return None
    return float(piecewise([float(value)], breakpoints)[0])


def categorical(value, mapping: Mapping[str, float], combine: str = "min") -> float | None:
    """Score an OSM value (possibly 'a;b'). Unlisted values are unknown (None).
    combine: how to merge several recognized values ('min' = worst, 'max' = best)."""
    if is_missing(value):
        return None
    scores = [mapping[p.strip()] for p in str(value).split(";") if p.strip() in mapping]
    if not scores:
        return None
    return float(min(scores) if combine == "min" else max(scores))


def categorical_array(values, mapping: Mapping[str, float], combine: str = "min") -> np.ndarray:
    """categorical() over an array, evaluated once per distinct value."""
    vals = list(values)
    cache: dict = {}
    out = np.empty(len(vals))
    for i, v in enumerate(vals):
        key = None if is_missing(v) else str(v)
        if key not in cache:
            r = categorical(v, mapping, combine)
            cache[key] = np.nan if r is None else r
        out[i] = cache[key]
    return out


def renormalize_weights(weights: Mapping[str, float], available: Iterable[str] | None = None) -> dict[str, float]:
    """Weights restricted to `available` keys (all if None), zero weights dropped, summing to 1.
    Raises ValueError if nothing positive remains."""
    keys = set(weights) if available is None else set(available) & set(weights)
    pos = {k: float(weights[k]) for k in keys if float(weights[k]) > 0}
    total = sum(pos.values())
    if total <= 0:
        raise ValueError("no positive weight among the available items")
    return {k: v / total for k, v in pos.items()}


def weighted_mean(values: Mapping[str, float | None], weights: Mapping[str, float]) -> float | None:
    """Weighted mean over the keys that have a value; weights renormalized over those keys."""
    present = [k for k, v in values.items() if v is not None and k in weights and weights[k] > 0]
    if not present:
        return None
    w = renormalize_weights(weights, present)
    return sum(w[k] * float(values[k]) for k in present)


def weighted_rows(X: np.ndarray, has: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Row-wise weighted mean of X over the columns where `has` is True and the weight is positive,
    weights renormalized per row; NaN where no such column."""
    wp = np.where(has & (w > 0), w, 0.0)
    den = wp.sum(axis=1)
    num = (wp * np.where(has, X, 0.0)).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, num / den, np.nan)
