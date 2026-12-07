"""Compare rules for "weakly lit" against the manual check of the street sample (v0.2, 2026-11-26).

    python scripts/evaluate_weak_lighting.py [--sample documentation/lisboa/dark_streets_sample_verificado.xlsx]

For each sampled street (midpoint coordinates), takes the nearest scored segment with the same name (within 30 m;
none = removed from the walking network) and computes: road class (for a sidewalk, the class of the road it runs
along), mean distance to the nearest CML lamp along the segment, CML lamps within R m per 100 m, and
whether the segment lies in an area without municipal lighting management (lighting mask). Each rule then says
weak / not weak / unavailable (mask or segment no longer in the walking network).

Ground truth from the manual check (verified_lit): "sim" = lit (not weak); "poucos" and "não" = weak;
"sem imagem" and cases marked to ignore are not evaluable.
Writes documentation/<profile>/weak_lighting_options.md.
"""

from __future__ import annotations

import argparse

import _bootstrap  # noqa: F401
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely import STRtree

from safepath_core import geometry as geo
from safepath_core.scoring import main_class

from app import storage
from app.core.config import get_settings

WIDE = {"trunk", "primary", "secondary"}
WIDE_T = WIDE | {"tertiary"}


def rules():
    """name -> function(row) -> True (weak) / False (lit)."""
    return {
        "A. mean distance > 20 m (current)": lambda r: r.mean_d > 20,
        "B. > 40 m on trunk/primary/secondary, > 20 m elsewhere": lambda r: r.mean_d > (40 if r.cls in WIDE else 20),
        "C. as B, tertiary also 40 m": lambda r: r.mean_d > (40 if r.cls in WIDE_T else 20),
        "D. as B with 45 m / 25 m": lambda r: r.mean_d > (45 if r.cls in WIDE else 25),
        "E. spacing: < 2 lamps per 100 m within 30 m": lambda r: r.per100_30 < 2,
        "F. spacing: < 2 lamps per 100 m within 40 m": lambda r: r.per100_40 < 2,
        "G. spacing: < 1.5 lamps per 100 m within 40 m": lambda r: r.per100_40 < 1.5,
    }


def truth(v: str, note: str) -> str | None:
    v = str(v).strip().lower()
    if "ignorar" in str(note).lower() or v in ("sem imagem", "nan", ""):
        return None
    if v == "sim":
        return "lit"
    if v in ("poucos", "não", "nao"):
        return "weak"
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default=None)
    args = ap.parse_args()
    s = get_settings()
    doc = s.resolve(s.audit.report_file).parent
    path = args.sample or str(doc / "dark_streets_sample_verificado.xlsx")
    sm = pd.read_excel(path, sheet_name=0)
    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "segments",
                             columns=["name", "highway", "lamp_distance_raw", "road_class_context", "lighting_masked"])
    feat = s.resolve(s.network.features_file)
    lamps = storage.read_layer(feat, "cml_street_lamp").to_crs(s.crs.projected).geometry.values
    pts = gpd.GeoSeries(gpd.points_from_xy(sm["lon"], sm["lat"]), crs=s.crs.geographic).to_crs(s.crs.projected).values
    # match each sampled street to the nearest scored segment with the same name (within 30 m); none = removed
    tree = STRtree(seg.geometry.values)
    names = np.array([str(x) for x in seg["name"].tolist()], dtype=object)
    match, dist = [], []
    for p, nm in zip(pts, sm["name"].astype(str)):
        cand = tree.query(p, predicate="dwithin", distance=30)
        cand = [c for c in cand if nm in names[c].split(";")]
        if cand:
            d = shapely.distance(seg.geometry.values[cand], p)
            match.append(cand[int(np.argmin(d))]); dist.append(float(np.min(d)))
        else:
            match.append(-1); dist.append(np.nan)
    match = np.array(match)
    ok = match >= 0
    g = np.array([seg.geometry.values[m] if m >= 0 else shapely.LineString([(0, 0), (1, 0)]) for m in match], dtype=object)
    L = shapely.length(g)
    pick = lambda col, default: np.array([seg[col].to_numpy()[m] if m >= 0 else default for m in match], dtype=object)  # noqa: E731
    ctx = pick("road_class_context", "")
    own = np.array([main_class(h) for h in pick("highway", "")])
    rows = pd.DataFrame({
        "name": sm["name"], "parish": sm["parish"], "verified": sm["verified_lit"],
        "truth": [truth(v, n) for v, n in zip(sm["verified_lit"], sm["notes"])],
        "match_m": np.round(dist, 1),
        "cls": np.where(ctx == "", own, ctx),
        "mean_d": np.round(geo.mean_distance_to_nearest(g, lamps, s.scoring.normalization.sample_step_m), 1),
        "per100_30": np.round(geo.count_within(g, lamps, 30) / np.maximum(L, 20) * 100, 2),
        "per100_40": np.round(geo.count_within(g, lamps, 40) / np.maximum(L, 20) * 100, 2),
        "masked": np.isin(pick("lighting_masked", False).astype(str), ["True", "1", "1.0"]),
    })
    rows["in_network"] = ok
    R = rules()
    for name, f in R.items():
        out = []
        for r in rows.itertuples():
            if not r.in_network:
                out.append("removed")
            elif r.masked:
                out.append("unavailable")
            else:
                out.append("weak" if f(r) else "lit")
        rows[name[:1]] = out
    ev = rows[rows["truth"].notna()]
    summary = []
    for name in R:
        k = name[:1]
        pred = ev[k]
        fp = int(((pred == "weak") & (ev["truth"] == "lit")).sum())
        fn = int(((pred == "lit") & (ev["truth"] == "weak")).sum())
        ok = int(((pred == ev["truth"])).sum())
        na = int(pred.isin(["unavailable", "removed"]).sum())
        summary.append({"rule": name, "correct": ok, "lit_called_weak": fp, "weak_called_lit": fn,
                        "unavailable_or_removed": na, "errors": fp + fn})
    sdf = pd.DataFrame(summary)
    # the same rules without the mask and network corrections, to show what each part contributes
    base = []
    for name, f in R.items():
        pred = ["weak" if f(r) else "lit" for r in ev.itertuples()]
        base.append(sum((p == "weak") != (t == "weak") for p, t in zip(pred, ev["truth"])))
    sdf["errors_without_mask_and_network_fix"] = base

    w = ["# Weak-lighting rules compared with the manual check\n",
         f"Sample: `{path.split('/')[-1].split(chr(92))[-1]}` (20 streets flagged weakly lit by rule A, checked in Google "
         f"Street View on 2026-11-26). Evaluable: {len(ev)} (lit {int((ev['truth'] == 'lit').sum())}, weak "
         f"{int((ev['truth'] == 'weak').sum())}: \"poucos\" and \"não\" count as weak). *Unavailable*: inside an area "
         "without municipal lighting (mask); *removed*: no longer in the walking network (pedestrian exclusions). "
         "Neither counts as an error.\n",
         "**Caution.** The sample contains only streets rule A flagged, so it measures false alarms well and missed dark "
         "streets not at all; 14 cases decide nothing on their own. The second sample (with lit controls) checks both.\n",
         "| Rule | Correct | Lit called weak | Weak called lit | Unavailable or removed | Errors | Errors without mask and network fix |",
         "|---|---:|---:|---:|---:|---:|---:|"]
    for r in summary:
        w.append(f"| {r['rule']} | {r['correct']} | {r['lit_called_weak']} | {r['weak_called_lit']} | "
                 f"{r['unavailable_or_removed']} | **{r['errors']}** | "
                 f"{sdf.loc[sdf['rule'] == r['rule'], 'errors_without_mask_and_network_fix'].iat[0]} |")
    w += ["", "Per street (evaluable and not evaluable):\n",
          "| Street | Parish | Checked | Class | Mean distance (m) | Lamps/100 m ≤ 30 m | ≤ 40 m | Mask | In network | "
          + " | ".join(n[:1] for n in R) + " |",
          "|---|---|---|---|---:|---:|---:|---|---|" + "---|" * len(R)]
    for r in rows.itertuples():
        w.append(f"| {r.name} | {r.parish} | {r.verified} | {r.cls} | {r.mean_d} | {r.per100_30} | {r.per100_40} | "
                 f"{'yes' if r.masked else ''} | {'yes' if r.in_network else 'no'} | "
                 + " | ".join(str(getattr(r, n[:1])) for n in R) + " |")
    storage.write_text("\n".join(w) + "\n", doc / "weak_lighting_options.md")
    print(sdf.to_string(index=False))
    print(rows[["name", "verified", "cls", "mean_d", "per100_30", "per100_40", "masked", "in_network"]].to_string())


if __name__ == "__main__":
    main()
