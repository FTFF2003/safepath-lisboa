"""Survey images over the DGT 2025 orthophotos (v0.2, 2026-11-26).

    python scripts/render_survey_images.py [--pairs 1,7,13] [--out documentation/lisboa/inquerito/imagens]

Redraws the images of the existing survey from documentation/lisboa/inquerito/rotas.geojson (same pairs, same routes,
same A/B labels; pares.csv, rotas.geojson and chave.csv are not touched). Background: one WMS GetMap request per image
to the DGT service "Ortofotos 25 cm - Portugal Continental - 2025" (layer Ortos2025-RGB, EPSG:3763; capabilities:
"Fees: no conditions apply", "AccessConstraints: None"; licence CC BY 4.0), with a pause between requests. On top:
names of the main roads with a white halo, the two routes (same width, white outline; A blue, B orange, alternating
where they coincide), start and end markers, a scale bar and the attribution "Ortofotos 2025 © DGT, CC BY 4.0".
"""

from __future__ import annotations

import argparse
import io
import json
import time

import _bootstrap  # noqa: F401
import geopandas as gpd
import matplotlib
import numpy as np
import requests
import shapely
from shapely.geometry import shape

matplotlib.use("Agg")
import matplotlib.patheffects as pe  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

from app import storage  # noqa: E402
from app.core.config import PROJECT_ROOT, get_settings  # noqa: E402

WMS = "https://geo.dgterritorio.gov.pt/wms/ortos2025"
LAYER = "Ortos2025-RGB"
ATTRIBUTION = "Ortofotos 2025 © DGT, CC BY 4.0"
BLUE, ORANGE = "#0072B2", "#E69F00"
PX = 1600          # image requested from the WMS (pixels, square)
PAUSE_S = 2.0      # between requests
HALO = [pe.withStroke(linewidth=3, foreground="white")]


def get_ortho(bbox, session) -> np.ndarray:
    minx, miny, maxx, maxy = bbox
    # WMS 1.3.0 with EPSG:3763 (projected): axis order easting, northing
    params = {"service": "WMS", "version": "1.3.0", "request": "GetMap", "layers": LAYER, "styles": "",
              "crs": "EPSG:3763", "bbox": f"{minx},{miny},{maxx},{maxy}", "width": PX, "height": PX,
              "format": "image/jpeg"}
    r = session.get(WMS, params=params, timeout=120)
    r.raise_for_status()
    if not r.headers.get("Content-Type", "").startswith("image/"):
        raise RuntimeError(f"WMS did not return an image: {r.text[:300]}")
    return plt.imread(io.BytesIO(r.content), format="jpeg")


def main() -> None:
    s = get_settings()
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", default=None, help="comma-separated pair numbers (default: all)")
    ap.add_argument("--survey", default="documentation/lisboa/inquerito")
    ap.add_argument("--out", default=None, help="output folder (default: <survey>/imagens)")
    args = ap.parse_args()
    survey = PROJECT_ROOT / args.survey
    out = PROJECT_ROOT / args.out if args.out else survey / "imagens"
    out.mkdir(parents=True, exist_ok=True)
    fc = json.loads((survey / "rotas.geojson").read_text(encoding="utf-8"))
    g = gpd.GeoDataFrame([f["properties"] for f in fc["features"]],
                         geometry=[shape(f["geometry"]) for f in fc["features"]], crs=s.crs.geographic).to_crs(s.crs.projected)
    pairs = sorted(g["par"].unique()) if not args.pairs else [int(x) for x in args.pairs.split(",")]

    seg = storage.read_layer(s.resolve(s.scoring.scored_file), "segments", columns=["highway", "name", "is_road"])
    cls = seg["highway"].astype(str).str.split(";").str[0].str.replace("_link", "")
    seg = seg.assign(rank=np.where(cls.isin(["trunk", "primary", "secondary", "tertiary"]), 0,
                                   np.where(cls.isin(["residential", "living_street", "pedestrian", "unclassified"]), 1, 9)))
    main_roads = seg[seg["name"].notna() & (seg["rank"] <= 1)]

    session = requests.Session()
    session.headers["User-Agent"] = "safepath-test-app/0.2 (perception survey images; one request per image)"
    for n, pid in enumerate(pairs):
        if n:
            time.sleep(PAUSE_S)
        x = g[g["par"] == pid]
        lines = {r: x[(x["rota"] == r)].geometry.iloc[0] for r in ("A", "B")}
        o = x[x["ponto"] == "partida"].geometry.iloc[0]
        d = x[x["ponto"] == "chegada"].geometry.iloc[0]
        minx, miny, maxx, maxy = shapely.union_all([lines["A"], lines["B"], o, d]).bounds
        side = max(maxx - minx, maxy - miny) * 1.25 + 150
        cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
        bbox = (cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
        img = get_ortho(bbox, session)

        fig, ax = plt.subplots(figsize=(8, 8), dpi=150)
        ax.imshow(img, extent=(bbox[0], bbox[2], bbox[1], bbox[3]), origin="upper", zorder=0)
        # main road names, with a white halo, at the middle of the longest piece of each name in view
        box = shapely.box(*bbox)
        inner = box.buffer(-side * 0.06)
        lab = main_roads[main_roads.intersects(inner)]
        # keep names off the routes and the start/end markers, and away from each other (no overlaps)
        avoid = shapely.union_all([lines["A"].buffer(side * 0.03), lines["B"].buffer(side * 0.03),
                                   o.buffer(side * 0.08), d.buffer(side * 0.08)])
        placed: list = []
        if len(lab):
            lab = lab.assign(name1=lab["name"].astype(str).str.split(";").str[0])
            lab = lab.assign(L=lab.geometry.length).sort_values(["rank", "L"], ascending=[True, False]).drop_duplicates("name1")
            for _, r in lab.iterrows():
                if len(placed) >= 6 or (r["rank"] == 1 and len(placed) >= 3):
                    break  # minor streets only to reach three names (e.g. in the historic centre)
                part = r.geometry.intersection(inner).difference(avoid)
                if part.is_empty or part.length < side * 0.08:
                    continue
                parts = list(getattr(part, "geoms", [part]))
                p = max(parts, key=lambda q: q.length).interpolate(0.5, normalized=True)
                name = r["name1"]
                half_w, half_h = len(name) * side * 0.0085, side * 0.018  # rough text extent at fontsize 8
                tb = shapely.box(p.x - half_w, p.y - half_h, p.x + half_w, p.y + half_h)
                if (not shapely.box(*bbox).buffer(-side * 0.01).contains(tb) or any(tb.intersects(q) for q in placed)
                        or tb.intersects(avoid)):
                    continue
                placed.append(tb)
                ax.text(p.x, p.y, name, fontsize=8, fontweight="bold", color="#222", ha="center",
                        va="center", zorder=4, path_effects=HALO, clip_on=True)
        # routes: same width, white outline; A under B, A dashed over B where they coincide
        width = 7.0
        for r in ("A", "B"):
            gpd.GeoSeries([lines[r]]).plot(ax=ax, color="white", linewidth=width + 4, zorder=5, capstyle="round")
        gpd.GeoSeries([lines["A"]]).plot(ax=ax, color=BLUE, linewidth=width, zorder=6, capstyle="round")
        gpd.GeoSeries([lines["B"]]).plot(ax=ax, color=ORANGE, linewidth=width, zorder=6.5, capstyle="round")
        shared = shapely.intersection(lines["A"], lines["B"].buffer(4))
        if not shared.is_empty and shared.length > 0:
            gpd.GeoSeries([shared]).plot(ax=ax, color=BLUE, linewidth=width, zorder=7, linestyle=(0, (2, 2)))
        # start and end
        for pt, txt in ((o, "Partida"), (d, "Chegada")):
            ax.scatter([pt.x], [pt.y], s=320, c="#111", edgecolors="white", linewidths=3, zorder=8)
            ax.scatter([pt.x], [pt.y], s=50, c="white", zorder=9)
            ax.annotate(txt, (pt.x, pt.y), xytext=(10, 10), textcoords="offset points", fontsize=10, fontweight="bold",
                        color="#111", zorder=10, bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#111", lw=1))
        # scale bar on a white plate
        bar = 200 if side < 1800 else 500
        x0, y0 = bbox[0] + side * 0.04, bbox[1] + side * 0.04
        ax.add_patch(Rectangle((x0 - side * 0.012, y0 - side * 0.012), bar + side * 0.024, side * 0.055,
                               facecolor="white", edgecolor="none", alpha=0.85, zorder=9))
        ax.add_patch(Rectangle((x0, y0), bar, side * 0.009, color="#111", zorder=10))
        ax.text(x0 + bar / 2, y0 + side * 0.016, f"{bar} m", ha="center", va="bottom", fontsize=9, zorder=10)
        # legend and attribution
        handles = [plt.Line2D([], [], color=BLUE, lw=6, label="Rota A"), plt.Line2D([], [], color=ORANGE, lw=6, label="Rota B")]
        ax.legend(handles=handles, loc="upper right", fontsize=10, frameon=True, framealpha=0.95)
        ax.text(0.99, 0.01, ATTRIBUTION, transform=ax.transAxes, fontsize=7.5, ha="right", va="bottom", color="#111",
                zorder=11, bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.85))
        ax.set_xlim(bbox[0], bbox[2])
        ax.set_ylim(bbox[1], bbox[3])
        ax.set_aspect("equal")
        ax.set_xticks([])
        ax.set_yticks([])
        ax.set_xlabel("")
        ax.set_ylabel("")
        for sp in ax.spines.values():
            sp.set_visible(False)
        ax.set_title(f"Par {pid}", fontsize=12, loc="left")
        fig.savefig(out / f"par_{pid:02d}.png", bbox_inches="tight", facecolor="white")
        plt.close(fig)
        print(f"par {pid}: {out / f'par_{pid:02d}.png'}", flush=True)


if __name__ == "__main__":
    main()
