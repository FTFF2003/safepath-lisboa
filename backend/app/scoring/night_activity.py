"""Night commercial activity (experimental, decision 2026-11-26): points likely open at night.

By type, corrected by opening_hours where OSM has them:
  - included by default: the configured night categories (bars, pubs, restaurants, fast food, food courts), unless
    their opening_hours say they are closed at the cutoff time on weekdays;
  - other shops and amenities of the activity proxy count only if their opening_hours say they are open then.
OSM opening_hours cover about a third of the points (2026-11-18), unevenly by parish; see methodology, section 18.
"""

from __future__ import annotations

import re

import geopandas as gpd
import numpy as np
import pandas as pd

from app import storage
from app.core.config import Settings

DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
WEEKDAYS = {"Mo", "Tu", "We", "Th", "Fr"}


def _expand_days(spec: str) -> set[str]:
    out: set[str] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if a in DAYS and b in DAYS:
                i, k = DAYS.index(a), DAYS.index(b)
                out |= set(DAYS[i:k + 1] if i <= k else DAYS[i:] + DAYS[:k + 1])
        elif part in DAYS:
            out.add(part)
    return out


def open_at(value, minute: int) -> bool | None:
    """Open at `minute` (minutes after midnight; values >= 1440 mean after midnight) on some weekday, from an OSM
    opening_hours string. None when missing or not understood (only the common forms are parsed)."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    v = str(value).strip()
    if not v:
        return None
    if v == "24/7":
        return True
    found = weekday_open = False
    for rule in v.split(";"):
        rule = rule.strip()
        if not rule or rule.startswith("PH"):
            continue
        m = re.match(r"^((?:[A-Z][a-z](?:-[A-Z][a-z])?,?\s*)+)?\s*(.*)$", rule)
        days = _expand_days(m.group(1).replace(" ", "")) if m.group(1) else set(DAYS)
        times = m.group(2).strip()
        if times in ("off", "closed"):
            found = True
            continue
        ranges = re.findall(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\+?", times)
        if not ranges:
            return None
        found = True
        for h1, m1, h2, m2 in ranges:
            a, b = int(h1) * 60 + int(m1), int(h2) * 60 + int(m2)
            if b <= a:
                b += 24 * 60
            if days & WEEKDAYS and (a <= minute < b or a <= minute + 1440 < b):
                weekday_open = True
    return weekday_open if found else None


def night_activity_points(settings: Settings) -> gpd.GeoDataFrame | None:
    """Points of the night activity proxy, or None if the raw OSM features with opening_hours are not available."""
    na = settings.proxies.night_activity
    raw_path = settings.resolve(settings.network.raw_features_file)
    if not na.enabled or not raw_path.exists():
        return None
    import pyogrio
    fields = set(pyogrio.read_info(raw_path)["fields"])
    cols = [c for c in ("shop", "amenity", "opening_hours") if c in fields]
    if "opening_hours" not in cols:
        return None
    raw = storage.read_layer(raw_path, pyogrio.list_layers(raw_path)[0][0], columns=cols).to_crs(settings.crs.projected)
    p = settings.proxies
    shop = raw["shop"].notna() & ~raw["shop"].astype(str).isin(p.activity_exclude_shops) if "shop" in raw else False
    amen = raw["amenity"].astype(str).isin(p.activity_amenities) if "amenity" in raw else False
    act = raw[shop | amen].copy()
    h, m = (int(x) for x in na.cutoff.split(":"))
    is_open = act["opening_hours"].map(lambda x: open_at(x, h * 60 + m))
    night_type = act["amenity"].astype(str).isin(na.categories)
    keep = (night_type & (is_open != False)) | (~night_type & (is_open == True))  # noqa: E712
    out = act[keep]
    return gpd.GeoDataFrame(geometry=out.geometry.representative_point().values, crs=settings.crs.projected)
