"""Validation of the LiDAR slopes (v0.3 Phase 2).

    python scripts/validate_slopes.py [--fetch] [--sample]

1. Independent source: CML "Mob_declives" (layer rede_declive, ArcGIS owner geodados_CML: slope of the road network
   from the CML altimetry, records of 2012). With --fetch, downloads it (paged, verbatim pages and licence text in
   data/<profile>/raw/cml/declives/). Each CML line is re-measured on the LiDAR MDT 2 m along its own geometry with
   the CML definition ((max − min height) / length), so the comparison isolates the altimetry from the network.
2. Published gradients of the Lisbon funiculars (Glória, Lavra, Bica), against the LiDAR grade of the street.
3. With --sample: a blind field sample of 15 streets (5 flat, 5 medium, 5 steep; one per parish) for measurement
   with a phone inclinometer: documentation/<profile>/slope_field_sample.xlsx (no computed grade) and the key
   documentation/<profile>/slope_field_sample_key.csv.
Writes documentation/<profile>/v03_slope_validation.md.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import _bootstrap  # noqa: F401
import geopandas as gpd
import numpy as np
import pandas as pd
import requests
import shapely
from shapely.ops import linemerge

from app import storage
from app.core.config import PROJECT_ROOT, get_settings
from app.scoring.slopes import TerrainModel

SERVICE = "https://services.arcgis.com/1dSrzEWVQn5kHHyK/arcgis/rest/services/Mob_declives/FeatureServer"
HEADERS = {"User-Agent": "safepath-test-app/0.3"}
SEED = 2026
CLASSES = [0, 5, 8, 12, 1000]          # DL 163/2006 bands used by the score
CLASS_LABELS = ["< 5%", "5–8%", "8–12%", "≥ 12%"]
# Published values (sources read on 2026-11-27; see methodology section 19)
FUNICULARS = [
    {"name": "Calçada da Glória", "funicular": "Ascensor da Glória", "length_m": 275, "grade_pct": 17.7,
     "source": "Carris, 'Ficha técnica: Ascensor da Glória', cited by en.wikipedia.org/wiki/Ascensor_da_Glória "
               "(17.7%, 275 m); pt.wikipedia gives 17.7% and 275 m"},
    {"name": "Calçada do Lavra", "funicular": "Ascensor do Lavra", "length_m": 188, "grade_pct": 22.9,
     "source": "SIPA (monumentos.gov.pt) cited by en.wikipedia.org/wiki/Ascensor_do_Lavra; pt.wikipedia cites "
               "Costa (2008), p. 86 (22.9% average, 188 m)"},
    {"name": "Rua da Bica de Duarte Belo", "funicular": "Ascensor da Bica", "length_m": 245, "grade_pct": 11.8,
     "source": "SIPA cited by en.wikipedia.org/wiki/Ascensor_da_Bica (11.8%, 245 m); pt.wikipedia gives 283 m and "
               "no grade: sources disagree, value uncertain"},
]


def get_json(url, params, tries=4):
    for k in range(tries):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=120)
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # noqa: BLE001
            if k == tries - 1:
                raise
            print(f"  request failed ({type(exc).__name__}); retrying in 20 s", flush=True)
            time.sleep(20)


def fetch_cml(s, raw_dir: Path) -> gpd.GeoDataFrame:
    raw_dir.mkdir(parents=True, exist_ok=True)
    meta = get_json(SERVICE, {"f": "json"})
    item_id = meta.get("serviceItemId")
    item = get_json(f"https://www.arcgis.com/sharing/rest/content/items/{item_id}", {"f": "json"})
    layer = get_json(f"{SERVICE}/0", {"f": "json"})
    size = int(layer.get("maxRecordCount") or 1000)
    frames, offset, page = [], 0, 0
    while True:
        data = get_json(f"{SERVICE}/0/query", {"where": "1=1", "outFields": "*", "outSR": 3763, "f": "geojson",
                                               "resultOffset": offset, "resultRecordCount": size,
                                               "orderByFields": "OBJECTID_1"})
        (raw_dir / f"page_{page:03d}.geojson").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        feats = data.get("features", [])
        if feats:
            frames.append(gpd.GeoDataFrame.from_features(feats, crs=3763))
        print(f"  CML page {page}: {len(feats)}", flush=True)
        if len(feats) < size and not data.get("properties", {}).get("exceededTransferLimit"):
            break
        offset += len(feats)
        page += 1
        time.sleep(1)
    g = pd.concat(frames, ignore_index=True)
    edit = layer.get("editingInfo", {}).get("dataLastEditDate")
    (raw_dir / "acquisition.json").write_text(json.dumps({
        "accessed_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "service": SERVICE,
        "item_id": item_id, "item_title": item.get("title"), "owner": item.get("owner"),
        "description": meta.get("serviceDescription"), "licenseInfo": item.get("licenseInfo"),
        "accessInformation": item.get("accessInformation"),
        "data_last_edit_utc": datetime.fromtimestamp(edit / 1000, timezone.utc).isoformat() if edit else None,
        "features": len(g)}, ensure_ascii=False, indent=2), encoding="utf-8")
    out = s.resolve(Path(f"data/{s.profile}/processed/cml_declives.gpkg"))
    storage.write_layer(g.to_crs(s.crs.projected), out, "rede_declive")
    return g


def profile(lines: np.ndarray, terrain: TerrainModel, step: float = 1.0):
    L = shapely.length(lines)
    n = np.maximum(np.floor(L / step).astype(int), 1) + 1
    idx = np.repeat(np.arange(len(lines)), n)
    start = np.concatenate([[0], np.cumsum(n)[:-1]])
    d = np.minimum((np.arange(n.sum()) - np.repeat(start, n)) * step, np.repeat(L, n))
    pts = shapely.line_interpolate_point(lines[idx], d)
    z = terrain.heights(shapely.get_x(pts), shapely.get_y(pts))
    return z, start, n, L


def pct(x) -> str:
    return f"{x:.0%}"


def main() -> None:
    s = get_settings()
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--sample", action="store_true")
    args = ap.parse_args()
    terrain = TerrainModel(str(s.resolve(s.slopes.terrain_dir)))
    bpath = s.resolve(s.network.boundary_file)
    par = storage.read_layer(bpath, "parishes").to_crs(s.crs.projected)[["freguesia", "geometry"]]
    doc = PROJECT_ROOT / f"documentation/{s.profile}"
    lines = [f"# v0.3 Phase 2: slope validation ({s.profile})", "",
             "Generated by `scripts/validate_slopes.py`. LiDAR = DGT MDT 2 m (2024), heights every 1 m, bilinear.", ""]

    # --- 1. CML Mob_declives ---
    cml_file = s.resolve(Path(f"data/{s.profile}/processed/cml_declives.gpkg"))
    if args.fetch or not cml_file.exists():
        print("fetching CML Mob_declives", flush=True)
        fetch_cml(s, s.resolve(Path(f"data/{s.profile}/raw/cml/declives")))
    cml = storage.read_layer(cml_file, "rede_declive")
    cml = cml[cml.geometry.notna() & (cml.geometry.length > 0)].copy()
    acq = json.loads((s.resolve(Path(f"data/{s.profile}/raw/cml/declives")) / "acquisition.json").read_text(encoding="utf-8"))
    geoms = np.array([linemerge(g) if g.geom_type == "MultiLineString" else g for g in cml.geometry.values])
    z, start, n, L = profile(geoms, terrain)
    zmax = np.array([np.nanmax(z[a:a + k]) if np.isfinite(z[a:a + k]).all() else np.nan for a, k in zip(start, n)])
    zmin = np.array([np.nanmin(z[a:a + k]) if np.isfinite(z[a:a + k]).all() else np.nan for a, k in zip(start, n)])
    cml["lidar_slope"] = (zmax - zmin) / L * 100
    cml["lidar_maxz"] = zmax
    cml["L"] = L
    cml["diff"] = cml["lidar_slope"] - cml["slope"]
    cml["dz_top"] = cml["lidar_maxz"] - cml["Max_Z"]
    pts = cml.set_geometry(cml.geometry.representative_point())
    cml["freguesia"] = gpd.sjoin(pts, par, predicate="within")["freguesia"].groupby(level=0).first().reindex(cml.index)
    ok = cml[cml.lidar_slope.notna() & cml.slope.notna()]
    w = ok.L
    rho = ok[["lidar_slope", "slope"]].corr(method="spearman").iloc[0, 1]
    c_l = pd.cut(ok.lidar_slope, CLASSES, right=False, labels=CLASS_LABELS)
    c_c = pd.cut(ok.slope, CLASSES, right=False, labels=CLASS_LABELS)
    same = (c_l == c_c)
    lines += ["## 1. Against the CML street slopes (\"Mob_declives\")", "",
              f"Source: {acq.get('item_title')} ({acq.get('owner')}), {acq.get('features')} lines; "
              f"\"{(acq.get('description') or '').strip()[:160]}\"; licence text: \"{(acq.get('licenseInfo') or '').strip()[:300]}\"; "
              f"records dated 2012 (DTM_ADD); data last edited {str(acq.get('data_last_edit_utc'))[:10]}.", "",
              "Both measured the same way on the CML line: (max − min height) / length. "
              f"{len(ok)} lines, {w.sum() / 1000:.0f} km.", "",
              f"- Height of the top of each line, LiDAR − CML: median {ok.dz_top.median():+.2f} m, interquartile "
              f"{ok.dz_top.quantile(.25):+.2f} to {ok.dz_top.quantile(.75):+.2f} m.",
              f"- Slope, LiDAR − CML: median {ok['diff'].median():+.2f} points; |difference| ≤ 1 point for "
              f"{pct((ok['diff'].abs() <= 1).mean())} of lines ({pct(w[ok['diff'].abs() <= 1].sum() / w.sum())} of "
              f"length), ≤ 2 points for {pct((ok['diff'].abs() <= 2).mean())} ({pct(w[ok['diff'].abs() <= 2].sum() / w.sum())}); "
              f"Spearman ρ {rho:.3f}.",
              f"- Same DL band (< 5 / 5–8 / 8–12 / ≥ 12 %): {pct(same.mean())} of lines, {pct(w[same].sum() / w.sum())} of length.",
              "", "By line length:", "", "| length | lines | median difference | within 1 point | within 2 points | same band |",
              "|---|---:|---:|---:|---:|---:|"]
    lc = pd.cut(ok.L, [0, 20, 50, 100, 1e9], labels=["< 20 m", "20–50 m", "50–100 m", "≥ 100 m"], right=False)
    for k, x in ok.groupby(lc, observed=True):
        lines.append(f"| {k} | {len(x)} | {x['diff'].median():+.2f} | {pct((x['diff'].abs() <= 1).mean())} | "
                     f"{pct((x['diff'].abs() <= 2).mean())} | {pct(same[x.index].mean())} |")
    lines += ["", "Band cross-table (length, km; rows LiDAR, columns CML):", "",
              "| LiDAR \\ CML | " + " | ".join(CLASS_LABELS) + " |", "|---|" + "---:|" * len(CLASS_LABELS)]
    ct = pd.crosstab(c_l, c_c, values=w / 1000, aggfunc="sum").reindex(index=CLASS_LABELS, columns=CLASS_LABELS).fillna(0)
    for r_, row in ct.iterrows():
        lines.append(f"| {r_} | " + " | ".join(f"{v:.1f}" for v in row.values) + " |")
    lines += ["", "By parish (lines ≥ 20 m):", "", "| parish | km | median difference | within 2 points | same band |",
              "|---|---:|---:|---:|---:|"]
    ok20 = ok[ok.L >= 20]
    for f, x in ok20.groupby("freguesia"):
        lines.append(f"| {f} | {x.L.sum() / 1000:.0f} | {x['diff'].median():+.2f} | {pct((x['diff'].abs() <= 2).mean())} | "
                     f"{pct(same[x.index].mean())} |")
    big = ok20[ok20['diff'].abs() >= 4].assign(absd=lambda x: x['diff'].abs())
    lines += ["", f"Where the two disagree by 4 points or more (lines ≥ 20 m): {len(big)} lines "
              f"({big.L.sum() / 1000:.1f} km, {pct(big.L.sum() / ok20.L.sum())} of the length). Largest:", "",
              "| street | parish | length m | CML | LiDAR | top height LiDAR − CML (m) |", "|---|---|---:|---:|---:|---:|"]
    for _, r in big.sort_values("absd", ascending=False).head(20).iterrows():
        lines.append(f"| {r['DESIGNACAO']} | {r['freguesia']} | {r.L:.0f} | {r['slope']:.1f}% | {r.lidar_slope:.1f}% | "
                     f"{r.dz_top:+.1f} |")
    cml[["COD_SIG", "DESIGNACAO", "freguesia", "L", "slope", "lidar_slope", "diff", "Max_Z", "lidar_maxz", "dz_top"]].round(3).to_csv(
        s.resolve(Path(f"data/{s.profile}/processed/slope_validation_cml.csv")), index=False)

    # --- 2. funiculars ---
    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "segments", columns=["name", "highway"])
    lines += ["", "## 2. Funiculars (published gradients)", "",
              "LiDAR: the named street merged into one line; grade = (height at the top − height at the bottom) / "
              "length. The funicular track is not exactly the street's length, so small differences are expected.", "",
              "| street (funicular) | published | LiDAR street | CML lines (length-weighted) | source |",
              "|---|---|---|---|---|"]
    for f in FUNICULARS:
        x = seg[seg["name"].astype(str) == f["name"]]
        x = x[~x["highway"].astype(str).str.contains("footway|steps")]
        if x.empty:
            lines.append(f"| {f['name']} | {f['grade_pct']}% over {f['length_m']} m | not found | | {f['source']} |")
            continue
        m = linemerge(shapely.union_all(x.geometry.values))
        m = max(getattr(m, "geoms", [m]), key=lambda q: q.length)
        zz = terrain.heights(np.array([m.coords[0][0], m.coords[-1][0]]), np.array([m.coords[0][1], m.coords[-1][1]]))
        gl = abs(zz[1] - zz[0]) / m.length * 100
        c = ok[ok["DESIGNACAO"].astype(str) == f["name"]]
        cg = f"{np.average(c.slope, weights=c.L):.1f}% over {c.L.sum():.0f} m" if len(c) else "—"
        lines.append(f"| {f['name']} ({f['funicular']}) | {f['grade_pct']}% over {f['length_m']} m | {gl:.1f}% over "
                     f"{m.length:.0f} m (Δh {abs(zz[1] - zz[0]):.1f} m) | {cg} | {f['source']} |")

    # --- 3. field sample ---
    if args.sample:
        lines += field_sample(s, par, doc, ok)
    (doc / "v03_slope_validation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


def field_sample(s, par, doc: Path, cml_ok) -> list[str]:
    """15 named road segments with a uniform grade (steepest 10 m within 2 points of the mean), at least 40 m, on the
    ground, one per parish: 5 flat (< 2%), 5 medium (4–8%), 5 steep (≥ 10%)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    rng = np.random.default_rng(SEED)
    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "directed",
                             columns=["u", "v", "key", "name", "highway", "is_road", "slope_raw", "slope_label", "parish"])
    sl = pd.read_csv(s.resolve(s.slopes.output_file))
    seg = seg.merge(sl, on=["u", "v", "key"], how="left")
    seg["L"] = seg.geometry.length
    c = seg[(seg["is_road"] == True) & seg["name"].notna() & (seg["slope_label"] == "observed")  # noqa: E712
            & (seg.L >= 40) & (seg.grade_pct.notna()) & (seg.grade_max10_pct - seg.grade_pct.abs() <= 2)
            & seg["parish"].isin(par["freguesia"])].copy()
    c = c[c.grade_pct >= 0]  # one direction per segment: uphill from A to B (or flat)
    c["g"] = c.grade_pct.abs()
    strata = [("flat", c.g < 2), ("medium", (c.g >= 4) & (c.g < 8)), ("steep", c.g >= 10)]
    used, rows = set(), []
    for label, m in strata:
        pool = c[m].sample(frac=1, random_state=int(rng.integers(1e9)))
        k = 0
        for _, r in pool.iterrows():
            if r["parish"] in used or k == 5:
                continue
            used.add(r["parish"])
            rows.append((label, r))
            k += 1
    order = rng.permutation(len(rows))
    rows = [rows[i] for i in order]
    to_ll = lambda p: gpd.GeoSeries([p], crs=s.crs.projected).to_crs(4326).iloc[0]  # noqa: E731
    wb = Workbook()
    ws = wb.active
    ws.title = "ruas"
    head = ["id", "rua", "freguesia", "comprimento_m", "ponto_A (lat, lon)", "ponto_B (lat, lon)", "mapa_A", "mapa_B",
            "P1_A→B_graus", "P1_B→A_graus", "P2_A→B_graus", "P2_B→A_graus", "P3_A→B_graus", "P3_B→A_graus",
            "B_mais_alto_que_A (sim/não)", "notas"]
    ws.append(head)
    key = []
    for i, (label, r) in enumerate(rows, 1):
        a, b = to_ll(shapely.get_point(r.geometry, 0)), to_ll(shapely.get_point(r.geometry, -1))
        la = f"https://www.google.com/maps/search/?api=1&query={a.y:.6f},{a.x:.6f}"
        lb = f"https://www.google.com/maps/search/?api=1&query={b.y:.6f},{b.x:.6f}"
        ws.append([i, r["name"], r["parish"], round(r.L), f"{a.y:.6f}, {a.x:.6f}", f"{b.y:.6f}, {b.x:.6f}", la, lb])
        ws.cell(row=i + 1, column=7).hyperlink = la
        ws.cell(row=i + 1, column=8).hyperlink = lb
        cm = cml_ok[cml_ok.geometry.intersects(r.geometry.buffer(8))]
        cm = cm[cm.geometry.intersection(r.geometry.buffer(8)).length > 0.5 * cm.geometry.length]
        key.append({"id": i, "rua": r["name"], "freguesia": r["parish"], "estrato": label,
                    "lidar_grade_A_to_B_pct": round(r.grade_pct, 2), "lidar_grade_max10_pct": round(r.grade_max10_pct, 2),
                    "cml_slope_pct": round(float(np.average(cm.slope, weights=cm.L)), 2) if len(cm) else None,
                    "u": r.u, "v": r.v, "key": r.key, "comprimento_m": round(r.L, 1)})
    for col, wdt in zip("ABCDEFGHIJKLMNOP", [4, 34, 22, 8, 22, 22, 12, 12, 10, 10, 10, 10, 10, 10, 12, 30]):
        ws.column_dimensions[col].width = wdt
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ins = wb.create_sheet("instrucoes")
    text = [
        "Medição do declive com o inclinómetro do telemóvel (cerca de 10 min por rua)",
        "",
        "Material: telemóvel com uma app de nível/inclinómetro que mostre graus (iPhone: app Medida → Nível; Android: "
        "por exemplo 'Bubble Level' ou 'Clinometer'); uma régua, tábua ou livro de capa dura com 30 cm ou mais.",
        "",
        "Antes de sair: pouse a régua numa mesa plana, ponha o telemóvel em cima, de lado (apoiado na aresta comprida), "
        "e confirme que marca 0,0°. Se não marcar, calibre a app.",
        "",
        "Em cada rua:",
        "1. Vá ao ponto A (link mapa_A) e caminhe até ao ponto B (link mapa_B), pelo passeio. Anote se B está mais alto "
        "do que A.",
        "2. Escolha 3 pontos no passeio: a cerca de 1/4 (P1), 1/2 (P2) e 3/4 (P3) do caminho entre A e B.",
        "3. Em cada ponto, pouse a régua no chão do passeio, paralela ao lancil (na direção da rua), longe de rampas de "
        "garagem, rebaixamentos de lancil, tampas, degraus ou buracos. A régua faz a média das pedras da calçada.",
        "4. Ponha o telemóvel de lado em cima da régua, com o topo do telemóvel virado para B. Espere 2–3 s e anote os "
        "graus em 'Pn_A→B_graus'.",
        "5. Sem mexer na régua, rode o telemóvel 180° (topo virado para A) e anote em 'Pn_B→A_graus'. A média das duas "
        "leituras (em valor absoluto) anula o erro do sensor.",
        "6. Anote em 'notas' tudo o que possa afetar a medição (calçada muito irregular, obras, passeio inclinado para "
        "o lado, rua com troço plano e troço íngreme).",
        "",
        "Não precisa de converter: eu converto os graus para percentagem (declive % = 100 × tan(graus)). Para "
        "referência: 1° ≈ 1,7%; 3° ≈ 5,2%; 5° ≈ 8,7%; 7° ≈ 12,3%.",
        "Se o passeio estiver em obras ou não der para medir, escreva 'sem medição' em notas.",
        "",
        "Os declives calculados estão num ficheiro à parte (chave) e só são comparados depois das medições.",
    ]
    for t in text:
        ins.append([t])
    ins.column_dimensions["A"].width = 120
    for row in ins.iter_rows():
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    ins["A1"].font = Font(bold=True)
    out = doc / "slope_field_sample.xlsx"
    wb.save(out)
    kd = pd.DataFrame(key)
    kd.to_csv(doc / "slope_field_sample_key.csv", index=False, encoding="utf-8")
    return ["", "## 3. Field sample (blind)", "",
            f"`slope_field_sample.xlsx`: 15 named road segments ≥ 40 m with a uniform grade (steepest 10 m within 2 points "
            f"of the mean), one per parish ({kd['freguesia'].nunique()} parishes), strata {kd['estrato'].value_counts().to_dict()} "
            "(flat < 2%, medium 4–8%, steep ≥ 10%), in random order; the computed grades are only in "
            "`slope_field_sample_key.csv`. Protocol in the sheet 'instrucoes': three points per street, two readings per "
            "point (phone turned 180°), on a ruler ≥ 30 cm laid on the sidewalk parallel to the kerb.",
            "", "Acceptance proposed before the measurements: |LiDAR − field| ≤ 2 points in at least 80% of the evaluable "
            "streets, and no steep street measured below 8% or flat street above 5%."]


if __name__ == "__main__":
    main()
