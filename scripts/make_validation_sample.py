"""Blind validation sample of the lamp-distance indicator, stratified by distance (v0.2, third check, 2026-11-26).

    python scripts/make_validation_sample.py --out validation_sample_3 [--strata ">60:15,20-60:15,<20:10" --seed 33]

Protocol fixed in documentation/methodology.md, section 14, before the sample was drawn: named street segments
(setting street, inside the municipality, at least 40 m long, lighting inventory available, not closed at night),
none of them in earlier samples (by street name), stratified by the mean distance to the nearest CML lamp, spread
over parishes and road classes, in random order. (The second sample, drawn by flag instead of distance, was made by
an earlier version of this script, at the v0.2 stage, which is not included here.)

Writes documentation/<profile>/<out>.xlsx (blind: no distance, stratum or category; clickable Street View and map
links; a drop-down for verified_lit) and documentation/<profile>/<out>_key.csv (stratum, distance, category and, as an
exploratory measure only, the longest gap between CML lamps along the segment).
"""

from __future__ import annotations

import argparse
import random

import _bootstrap  # noqa: F401
import numpy as np
import pandas as pd
import shapely
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from pyproj import Transformer

from safepath_core.scoring import longest_lamp_gap, main_class

from app import storage
from app.core.config import get_settings

OUTSIDE = "(outside municipality)"
EARLIER = ["dark_streets_sample.csv", "validation_sample_2_key.csv"]


def parse_strata(spec: str) -> list[tuple[str, float, float, int]]:
    out = []
    for part in spec.split(","):
        rng_, n = part.split(":")
        if rng_.startswith(">"):
            lo, hi = float(rng_[1:]), np.inf
        elif rng_.startswith("<"):
            lo, hi = -np.inf, float(rng_[1:])
        else:
            lo, hi = (float(x) for x in rng_.split("-"))
        out.append((rng_, lo, hi, int(n)))
    return out


def pick(df: pd.DataFrame, n: int, rng: random.Random, used_names: set) -> list:
    """Up to n rows, round-robin over parishes, preferring road classes not yet drawn in this stratum; one segment
    per street name."""
    by = {p: list(g.index) for p, g in df.groupby("parish")}
    for v in by.values():
        rng.shuffle(v)
    parishes = sorted(by)
    rng.shuffle(parishes)
    out, classes = [], set()
    while len(out) < n and any(by.values()):
        for p in parishes:
            cand = [i for i in by[p] if df.at[i, "name"] not in used_names]
            if not cand:
                by[p] = []
                continue
            fresh = [i for i in cand if df.at[i, "cls"] not in classes]
            i = (fresh or cand)[0]
            by[p].remove(i)
            out.append(i)
            used_names.add(df.at[i, "name"])
            classes.add(df.at[i, "cls"])
            if len(out) >= n:
                break
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="validation_sample_3")
    ap.add_argument("--strata", default=">60:15,20-60:15,<20:10")
    ap.add_argument("--seed", type=int, default=33)
    args = ap.parse_args()
    s = get_settings()
    rng = random.Random(args.seed)
    doc = s.resolve(s.audit.report_file).parent
    ind = s.scoring.lamp_distance_indicator
    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "segments",
                             columns=["name", "highway", "parish", "setting", "length_m", "lamp_distance_raw",
                                      "no_lamps_nearby", "closed_at_night", "road_class_context"])
    seg["cls"] = [main_class(h) for h in seg["highway"]]
    seg["name"] = [str(x) for x in seg["name"]]
    earlier = set()
    for f in EARLIER:
        if (doc / f).exists():
            earlier |= set(pd.read_csv(doc / f)["name"].astype(str))
    d = pd.to_numeric(seg["lamp_distance_raw"], errors="coerce")
    closed = seg["closed_at_night"].astype(str).isin(["True", "1"])
    ok = ((seg["setting"] == "street") & (seg["parish"] != OUTSIDE) & (seg["name"] != "None") & (seg["name"] != "nan")
          & (seg["length_m"] >= 40) & d.notna() & ~closed & ~seg["name"].isin(earlier))
    used: set = set()
    rows = []
    for label, lo, hi, n in parse_strata(args.strata):
        sel = seg[ok & (d > lo) & (d <= hi)] if np.isfinite(hi) else seg[ok & (d > lo)]
        if not np.isfinite(lo):
            sel = seg[ok & (d < hi)]
        idx = pick(sel, n, rng, used)
        if len(idx) < n:
            print(f"WARNING: stratum {label}: only {len(idx)} of {n} streets available")
        rows += [(i, label) for i in idx]
    rng.shuffle(rows)

    feat = s.resolve(s.network.features_file)
    lamps = storage.read_layer(feat, "cml_street_lamp").to_crs(s.crs.projected).geometry.values
    gaps = longest_lamp_gap(np.array([seg.geometry.values[i] for i, _ in rows], dtype=object), lamps, 20.0)
    to_geo = Transformer.from_crs(s.crs.projected, s.crs.geographic, always_xy=True)
    recs, key = [], []
    for k, ((i, label), gap) in enumerate(zip(rows, gaps), 1):
        r = seg.loc[i]
        mid = shapely.line_interpolate_point(r.geometry, 0.5, normalized=True)
        lon, lat = to_geo.transform(mid.x, mid.y)
        recs.append({"id": k, "name": r["name"], "parish": r["parish"], "highway": r["highway"],
                     "lat": round(lat, 6), "lon": round(lon, 6),
                     "street_view": f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={lat:.6f},{lon:.6f}",
                     "map": f"https://www.openstreetmap.org/?mlat={lat:.6f}&mlon={lon:.6f}#map=18/{lat:.6f}/{lon:.6f}"})
        key.append({"id": k, "name": r["name"], "parish": r["parish"], "stratum": label, "class": r["cls"],
                    "road_class_context": r["road_class_context"], "length_m": round(float(r["length_m"])),
                    "mean_distance_to_cml_lamp_m": float(r["lamp_distance_raw"]),
                    "category": ind.category if r["no_lamps_nearby"] == 1 else "",
                    "longest_gap_between_lamps_m_exploratory": round(float(gap), 1),
                    "lat": round(lat, 6), "lon": round(lon, 6)})

    wb = Workbook()
    ws = wb.active
    ws.title = "verificar"
    ws.append(["id", "name", "parish", "highway", "lat", "lon", "street_view", "map", "verified_lit", "notes"])
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDDDDD")
    for r in recs:
        ws.append([r["id"], r["name"], r["parish"], r["highway"], r["lat"], r["lon"], "Street View", "Mapa", "", ""])
        row = ws.max_row
        for col, url in ((7, r["street_view"]), (8, r["map"])):
            cell = ws.cell(row=row, column=col)
            cell.hyperlink = url
            cell.font = Font(color="0563C1", underline="single")
    dv = DataValidation(type="list", formula1='"sim,poucos,não,sem imagem"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"I2:I{ws.max_row}")
    for col, width in zip("ABCDEFGHIJ", (5, 38, 22, 13, 11, 11, 13, 8, 13, 60)):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    info = wb.create_sheet("instrucoes")
    for line in ["Verificação da distância à iluminação pública (terceira amostra, 2026-11-26).",
                 "Abra o link Street View de cada rua (ponto a meio do segmento) e preencha verified_lit:",
                 "  sim = candeeiros regulares;",
                 "  poucos = iluminação insuficiente para quem anda a pé (avaliar o passeio, não a faixa de rodagem);",
                 "  não = sem candeeiros; sem imagem = sem Street View.",
                 "Em notes, indique o contexto (avenida larga, separador central, túnel, zona privada, etc.).",
                 "A amostra é cega: não indica a distância aos candeeiros nem a categoria (a chave está noutro ficheiro).",
                 "Critério de aceitação fixado antes da amostra: metodologia, secção 14.",
                 "As imagens do Street View podem ser mais antigas ou mais recentes que o inventário da CML (2020)."]:
        info.append([line])
    info.column_dimensions["A"].width = 120
    out = doc / f"{args.out}.xlsx"
    wb.save(out)
    kd = pd.DataFrame(key).sort_values("id")
    kd.to_csv(doc / f"{args.out}_key.csv", index=False, encoding="utf-8")
    print(f"wrote {out} ({len(recs)} streets; by stratum {kd['stratum'].value_counts().to_dict()}; "
          f"{kd['parish'].nunique()} parishes; classes {kd['class'].value_counts().to_dict()}) and the key CSV")


if __name__ == "__main__":
    main()
