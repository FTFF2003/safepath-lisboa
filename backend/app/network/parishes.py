"""Official boundaries (CAOP) and parish-name normalization.

Parish names differ between datasets (e.g. CML Arvoredo has both "Alcântara" and "Alcantara"). Every
dataset is mapped to the canonical CAOP name through an accent- and case-insensitive key.
"""

from __future__ import annotations

import re
import unicodedata

import geopandas as gpd

from app.core.config import Settings


def name_key(name) -> str:
    """Accent-, case- and punctuation-insensitive key: 'Alcântara' and 'ALCANTARA ' -> 'alcantara'."""
    if name is None:
        return ""
    s = unicodedata.normalize("NFKD", str(name))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return " ".join(s.split())


def canonical_map(names, canonical) -> tuple[dict, list]:
    """Map raw names to canonical names. Returns (mapping, unmatched raw names)."""
    by_key = {name_key(c): c for c in canonical}
    mapping, unmatched = {}, []
    for n in set(names):
        c = by_key.get(name_key(n))
        if c is None:
            unmatched.append(n)
        mapping[n] = c
    return mapping, sorted(str(u) for u in unmatched)


def _caop_path(settings: Settings):
    b = settings.boundaries
    gpkg = settings.resolve(b.caop_gpkg)
    if not gpkg.exists():
        raise FileNotFoundError(f"CAOP GeoPackage not found: {gpkg}. Extract {b.caop_zip} there (see README).")
    return gpkg


def municipality(settings: Settings, name: str) -> gpd.GeoDataFrame:
    b = settings.boundaries
    g = gpd.read_file(_caop_path(settings), layer=b.municipalities_layer, where=f"municipio = '{name}'")
    if len(g) != 1:
        raise ValueError(f"CAOP: expected one municipality named {name!r}, found {len(g)}")
    return g.to_crs(settings.crs.projected)


def parishes(settings: Settings, municipality_name: str) -> gpd.GeoDataFrame:
    """Parishes of a municipality, projected, with the canonical name and its key."""
    b = settings.boundaries
    g = gpd.read_file(_caop_path(settings), layer=b.parishes_layer, where=f"municipio = '{municipality_name}'")
    g = g.to_crs(settings.crs.projected)
    out = g[["dtmnfr", "freguesia", "municipio", "area_ha", "geometry"]].copy()
    out["name_key"] = out["freguesia"].map(name_key)
    return out.reset_index(drop=True)
