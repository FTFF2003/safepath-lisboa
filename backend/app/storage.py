"""Single module for all file access (GraphML, GeoPackage, JSON, text).

Everything that reads or writes project data goes through here, so a later move to
PostGIS only has to change this file.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import geopandas as gpd
import networkx as nx
import osmnx as ox
import pandas as pd


def _ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


# --- graph -------------------------------------------------------------------

def save_graph(G: nx.MultiDiGraph, path: Path) -> None:
    _ensure_parent(path)
    ox.save_graphml(G, filepath=path)


def load_graph(path: Path) -> nx.MultiDiGraph:
    if not path.exists():
        raise FileNotFoundError(f"graph not found: {path}. Run scripts/download_network.py first.")
    return ox.load_graphml(filepath=path)


# --- GeoPackage --------------------------------------------------------------

def _is_missing(x: Any) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def flatten_value(v: Any) -> Any:
    """Lists produced by OSMnx simplification become sorted ';'-joined strings."""
    if isinstance(v, (list, tuple, set)):
        vals = sorted({str(x) for x in v if not _is_missing(x)})
        return ";".join(vals) if vals else None
    return v


def to_gpkg_safe(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Make a GeoDataFrame writable to GeoPackage: flatten lists, stringify mixed
    object columns, and resolve column names that collide case-insensitively."""
    out = gdf.copy()
    geom_col = out.geometry.name
    seen: dict[str, int] = {}
    renames = {}
    for col in out.columns:
        key = str(col).lower()
        if key in seen:
            seen[key] += 1
            renames[col] = f"{col}__{seen[key]}"
        else:
            seen[key] = 0
    out = out.rename(columns=renames)
    for col in out.columns:
        if col == geom_col or out[col].dtype != object:
            continue
        out[col] = out[col].map(flatten_value).map(lambda x: None if _is_missing(x) else str(x))
    return out


def write_layer(gdf: gpd.GeoDataFrame, path: Path, layer: str) -> None:
    _ensure_parent(path)
    to_gpkg_safe(gdf).to_file(path, layer=layer, driver="GPKG", engine="pyogrio")


def read_layer(path: Path, layer: str, **kwargs) -> gpd.GeoDataFrame:
    """Read one layer; kwargs go to pyogrio (e.g. columns=[...], ignore_geometry=True)."""
    if not path.exists():
        raise FileNotFoundError(f"GeoPackage not found: {path}")
    return gpd.read_file(path, layer=layer, engine="pyogrio", **kwargs)


def list_layers(path: Path) -> list[str]:
    import pyogrio

    if not path.exists():
        return []
    return [str(name) for name, _ in pyogrio.list_layers(path)]


# --- JSON and text -----------------------------------------------------------

def _json_default(o: Any) -> Any:
    if isinstance(o, Path):
        return str(o)
    if hasattr(o, "item"):  # numpy scalars
        return o.item()
    if isinstance(o, pd.Timestamp):
        return o.isoformat()
    raise TypeError(f"not JSON serializable: {type(o)}")


def write_json(obj: Any, path: Path) -> None:
    _ensure_parent(path)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=_json_default), encoding="utf-8")


def read_json(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"file not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def write_text(text: str, path: Path) -> None:
    _ensure_parent(path)
    path.write_text(text, encoding="utf-8")
