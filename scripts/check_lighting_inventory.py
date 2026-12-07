"""Do streets without nearby public lamps come from gaps in the CML lighting inventory? (v0.2, 2026-11-18)

    python scripts/check_lighting_inventory.py

Per parish:
  - OSM street lamps (highway=street_lamp) with no CML lamp within 15 m (lamps OSM knows and the CML file lacks);
  - street length without nearby CML lamps (category of the lamp-distance indicator) with an OSM lamp within 15 m
    (the street is dark only according to the CML file).
A parish is *to be confirmed* (suspect) if its share of street length without nearby lamps is above 25%: OSM maps too few lamps to rule a
gap out, so these parishes keep the note until the sample is checked manually. `osm_evidence` says whether OSM
points to a gap there. The median distance of those streets separates near-threshold cases (wide streets,
lamps on one side) from streets far from any CML lamp.
Writes documentation/<profile>/lighting_inventory_check.md, data/<profile>/processed/lighting_check.json (read by the
API: the lighting view shows "a confirmar: possível falha no inventário" for suspect parishes) and, with --sample,
documentation/<profile>/dark_streets_sample.csv (20 streets with a Google Street View link, for manual checks).
"""

from __future__ import annotations

import random
import sys

import _bootstrap  # noqa: F401
import numpy as np
import pandas as pd
import shapely
from _progress import Progress
from pyproj import Transformer
from shapely import STRtree

from app import storage
from app.core.config import get_settings

OUTSIDE = "(outside municipality)"
NEAR_M = 15
SHARE_LIMIT = 0.25
OSM_ONLY_LIMIT = 0.25      # suspect if >= 25% of OSM lamps have no CML lamp within 15 m
DARK_WITH_OSM_LIMIT = 0.10  # or if >= 10% of that street length has an OSM lamp within 15 m
SAMPLE = 20


def main() -> None:
    s = get_settings()
    p = Progress("lighting check")
    thr = s.scoring.lamp_distance_indicator.far_threshold_m
    feat = s.resolve(s.network.features_file)
    cml = storage.read_layer(feat, "cml_street_lamp").to_crs(s.crs.projected)
    osm = storage.read_layer(feat, "street_lamp").to_crs(s.crs.projected)
    osm = osm[osm.geom_type == "Point"]
    par = storage.read_layer(s.resolve(s.network.boundary_file), "parishes").to_crs(s.crs.projected)
    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "segments",
                             columns=["name", "highway", "parish", "setting", "length_m", "lamp_distance_raw", "no_lamps_nearby"])
    p(f"{len(cml)} CML lamps, {len(osm)} OSM lamps, {len(seg)} segments")

    # OSM lamps without a CML lamp within 15 m, by parish of the lamp
    _, d = STRtree(cml.geometry.values).query_nearest(osm.geometry.values, return_distance=True, all_matches=False)
    osm = osm.assign(cml_dist=d)
    pj = osm.sjoin(par[["freguesia", "geometry"]], how="left", predicate="within")
    pj = pj[~pj.index.duplicated()]
    osm["parish"] = pj["freguesia"].fillna(OUTSIDE)

    # streets without nearby CML lamps and whether an OSM lamp is within 15 m
    ld = pd.to_numeric(seg["lamp_distance_raw"], errors="coerce")
    street = seg["setting"] == "street"
    dark = street & (pd.to_numeric(seg["no_lamps_nearby"], errors="coerce") == 1) & (seg["parish"] != OUTSIDE)
    osm_near = np.zeros(len(seg), bool)
    di = np.flatnonzero(dark.to_numpy())
    if len(di):
        src, _ = STRtree(osm.geometry.values).query(seg.geometry.values[di], predicate="dwithin", distance=NEAR_M)
        osm_near[di[np.unique(src)]] = True
    seg["osm_lamp_near"] = osm_near
    L = seg["length_m"].astype(float)
    p("per-parish indicators")

    rows = []
    for name in sorted(par["freguesia"]):
        m = seg["parish"] == name
        st_km = L[m & street].sum() / 1000
        dk_km = L[m & dark].sum() / 1000
        o = osm[osm["parish"] == name]
        n_osm = len(o)
        n_only = int((o["cml_dist"] > NEAR_M).sum())
        dark_osm_km = L[m & dark & seg["osm_lamp_near"]].sum() / 1000
        share = dk_km / st_km if st_km else 0.0
        only_share = n_only / n_osm if n_osm else None
        dark_osm_share = dark_osm_km / dk_km if dk_km else 0.0
        osm_evidence = (only_share or 0) >= OSM_ONLY_LIMIT or dark_osm_share >= DARK_WITH_OSM_LIMIT
        suspect = share > SHARE_LIMIT
        dl = ld[m & dark]
        med = float(np.median(dl)) if len(dl) else None
        far = float(L[m & dark & (ld > 50)].sum() / 1000 / dk_km) if dk_km else 0.0
        rows.append({"parish": name, "street_km": round(st_km, 1), "weak_street_km": round(dk_km, 1),
                     "weak_street_share": round(share, 3), "osm_lamps": n_osm, "osm_lamps_without_cml_15m": n_only,
                     "osm_without_cml_share": None if only_share is None else round(only_share, 3),
                     "weak_street_km_with_osm_lamp_15m": round(dark_osm_km, 2),
                     "weak_street_share_with_osm_lamp": round(dark_osm_share, 3),
                     "weak_street_median_distance_m": None if med is None else round(med, 1),
                     "weak_street_share_beyond_50m": round(far, 3),
                     "high_share": share > SHARE_LIMIT, "osm_evidence": bool(osm_evidence), "suspect": bool(suspect)})
    df = pd.DataFrame(rows)

    # sample of streets without nearby lamps for manual checks: named streets, half from the high-share parishes
    rng = random.Random(7)
    named = seg[dark & seg["name"].notna() & (seg["name"].astype(str) != "None") & (L >= 40)].copy()
    high = set(df.loc[df["high_share"], "parish"])
    pick_high = named[named["parish"].isin(high)]
    pick_rest = named[~named["parish"].isin(high)]
    idx = rng.sample(list(pick_high.index), min(SAMPLE // 2 + SAMPLE // 4, len(pick_high)))
    idx += rng.sample(list(pick_rest.index), min(SAMPLE - len(idx), len(pick_rest)))
    to_geo = Transformer.from_crs(s.crs.projected, s.crs.geographic, always_xy=True)
    sample = []
    for i in idx:
        r = seg.loc[i]
        mid = shapely.line_interpolate_point(r.geometry, 0.5, normalized=True)
        lon, lat = to_geo.transform(mid.x, mid.y)
        sample.append({"name": r["name"], "parish": r["parish"], "highway": r["highway"],
                       "length_m": round(float(r["length_m"])), "mean_distance_to_cml_lamp_m": float(r["lamp_distance_raw"]),
                       "osm_lamp_within_15m": bool(r["osm_lamp_near"]), "lat": round(lat, 6), "lon": round(lon, 6),
                       "street_view": f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat:.6f},{lon:.6f}",
                       "verified_lit": "", "notes": ""})
    sample_df = pd.DataFrame(sample).sort_values(["parish", "name"])
    doc_dir = s.resolve(s.audit.report_file).parent
    if "--sample" in sys.argv:  # the first sample (2026-11-18) was checked by hand: do not overwrite it by default
        sample_df.to_csv(doc_dir / "dark_streets_sample.csv", index=False, encoding="utf-8")

    note = "a confirmar: possível falha no inventário"
    storage.write_json({"far_threshold_m": thr, "near_m": NEAR_M, "suspect_note": note,
                        "suspect_parishes": df.loc[df["suspect"], "parish"].tolist(), "parishes": rows,
                        "verified": False}, s.resolve(s.scoring.scored_file).with_name("lighting_check.json"))

    tot_osm, tot_only = int(df["osm_lamps"].sum()), int(df["osm_lamps_without_cml_15m"].sum())
    w = ["# Lighting inventory check — streets without nearby public lamps\n",
         f"Generated by `scripts/check_lighting_inventory.py`. Street without nearby public lamps: street segment (not a green-area "
         f"path) with mean distance to the nearest CML public lamp > {thr:g} m. The CML inventory (2020) is compared "
         f"with OSM `highway=street_lamp` points: an OSM lamp with no CML lamp within {NEAR_M} m suggests a lamp missing "
         "from the CML file (or one removed since, or misplaced in OSM). OSM maps few lamps, so the absence of OSM lamps "
         "proves nothing.\n",
         f"A parish is **to be confirmed** when more than {SHARE_LIMIT:.0%} of its street length has no nearby lamp: OSM maps "
         f"too few lamps to rule out a gap, so until checked the lighting view marks it \"{note}\". "
         f"*OSM evidence* = ≥ {OSM_ONLY_LIMIT:.0%} of its OSM lamps have no CML lamp within {NEAR_M} m, or "
         f"≥ {DARK_WITH_OSM_LIMIT:.0%} of that street length has an OSM lamp within {NEAR_M} m. The median "
         "distance of those streets separates near-threshold cases (wide streets, lamps on one side) from "
         "streets far from any CML lamp.\n",
         f"Whole municipality: {tot_osm} OSM lamps, {tot_only} ({tot_only / tot_osm:.0%}) without a CML lamp within "
         f"{NEAR_M} m.\n",
         "| Parish | Street km | Streets without nearby lamps | Median distance of those (m) | Of those beyond 50 m | OSM lamps | OSM lamps without CML ≤ 15 m | Of those, km with an OSM lamp ≤ 15 m | OSM evidence | To be confirmed |",
         "|---|---:|---:|---:|---:|---:|---:|---:|---|---|"]
    for r in rows:
        os_ = "—" if r["osm_without_cml_share"] is None else f"{r['osm_lamps_without_cml_15m']} ({r['osm_without_cml_share']:.0%})"
        md = "—" if r["weak_street_median_distance_m"] is None else f"{r['weak_street_median_distance_m']:.0f}"
        w.append(f"| {r['parish']} | {r['street_km']:.1f} | {r['weak_street_km']:.1f} ({r['weak_street_share']:.0%}) | "
                 f"{md} | {r['weak_street_share_beyond_50m']:.0%} | {r['osm_lamps']} | {os_} | "
                 f"{r['weak_street_km_with_osm_lamp_15m']:.1f} ({r['weak_street_share_with_osm_lamp']:.0%}) | "
                 f"{'yes' if r['osm_evidence'] else ''} | {'**yes**' if r['suspect'] else ''} |")
    w.append(f"\nSample for manual checks: `dark_streets_sample.csv` ({len(sample_df)} named streets without nearby lamps, "
             f"{sum(sample_df['parish'].isin(high))} in parishes above {SHARE_LIMIT:.0%}; columns `verified_lit` and "
             "`notes` to fill in; Street View images may be older or newer than the 2020 inventory).\n")
    storage.write_text("\n".join(w), doc_dir / "lighting_inventory_check.md")
    p(f"suspect parishes: {df.loc[df['suspect'], 'parish'].tolist()}; wrote report, JSON and sample CSV")


if __name__ == "__main__":
    main()
