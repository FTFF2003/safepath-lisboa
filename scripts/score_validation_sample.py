"""Score a blind validation sample against its key (v0.2, 2026-11-26).

    python scripts/score_validation_sample.py [--sample validation_sample_2.xlsx --key validation_sample_2_key.csv]

Truth from the manual check (verified_lit): "sim" = lit; "poucos" (not enough light for someone on foot, judged on the
sidewalk) and "não" = weak; "sem imagem" not evaluable. Prediction = the indicator's flag when the sample was drawn.
Writes documentation/<profile>/validation_sample_2_result.md and prints the confusion matrix.
"""

from __future__ import annotations

import argparse

import _bootstrap  # noqa: F401
import pandas as pd

from app import storage
from app.core.config import get_settings


def truth(v) -> str | None:
    v = str(v).strip().lower()
    return {"sim": "lit", "poucos": "weak", "não": "weak", "nao": "weak"}.get(v)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default="validation_sample_2.xlsx")
    ap.add_argument("--key", default="validation_sample_2_key.csv")
    ap.add_argument("--flag-share", type=float, default=0.140,
                    help="share of street length flagged by the indicator when the sample was drawn (0.140 for sample 2)")
    args = ap.parse_args()
    s = get_settings()
    doc = s.resolve(s.audit.report_file).parent
    v = pd.read_excel(doc / args.sample, sheet_name="verificar")
    k = pd.read_csv(doc / args.key)
    m = v.merge(k[["id", "flag", "road_class_context", "mean_distance_to_cml_lamp_m"]], on="id")
    m["truth"] = m["verified_lit"].map(truth)
    ev = m[m["truth"].notna()]
    tw, tl = ev["truth"] == "weak", ev["truth"] == "lit"
    pw, pl = ev["flag"] == "weak", ev["flag"] == "lit"
    cm = {"weak_weak": int((pw & tw).sum()), "weak_lit": int((pw & tl).sum()),
          "lit_weak": int((pl & tw).sum()), "lit_lit": int((pl & tl).sum())}
    n_w, n_l = int(pw.sum()), int(pl.sum())
    acc = (cm["weak_weak"] + cm["lit_lit"]) / len(ev)
    # the sample over-represents flagged streets (20 of 30): weight by the indicator's share of street length
    p_flag = args.flag_share  # share of street length the indicator flagged when the sample was drawn
    ppv = cm["weak_weak"] / n_w if n_w else float("nan")
    npv = cm["lit_lit"] / n_l if n_l else float("nan")
    acc_w = p_flag * ppv + (1 - p_flag) * npv
    lines = [
        "# Second validation of the lighting indicator (rule of 2026-11-26, since replaced)\n",
        f"Blind sample of 2026-11-26 (`{args.sample}`, key `{args.key}`), checked by the user in Google Street View "
        "without opening the key. Criterion: *poucos* = not enough light for someone on foot, judged on the sidewalk, "
        "not the carriageway. Indicator exactly as when the sample was drawn (rule C, mask, network corrections).\n",
        f"Evaluable: {len(ev)} of {len(m)}.\n",
        "| | Checked weak (poucos / não) | Checked lit (sim) | Total |",
        "|---|---:|---:|---:|",
        f"| Indicator: weakly lit | {cm['weak_weak']} | {cm['weak_lit']} | {n_w} |",
        f"| Indicator: lit (controls) | {cm['lit_weak']} | {cm['lit_lit']} | {n_l} |",
        f"| Total | {int(tw.sum())} | {int(tl.sum())} | {len(ev)} |\n",
        f"- Of the {n_w} streets flagged weakly lit, **{cm['weak_lit']} ({cm['weak_lit'] / n_w:.0%}) are lit** "
        f"(false alarms); {cm['weak_weak']} ({ppv:.0%}) are weak.",
        f"- Of the {n_l} control streets flagged lit, **{cm['lit_weak']} ({cm['lit_weak'] / n_l:.0%}) are weak** "
        f"(missed); {cm['lit_lit']} ({npv:.0%}) are lit.",
        f"- Agreement in the sample: {cm['weak_weak'] + cm['lit_lit']}/{len(ev)} ({acc:.0%}). Weighted by the indicator's "
        f"share of street length ({p_flag:.0%} flagged), the expected agreement on a random street is about {acc_w:.0%} "
        "(rough: 20 and 10 streets give wide margins).",
        "",
        "| # | Street | Parish | Class (context) | Mean distance (m) | Indicator | Checked | Notes |",
        "|---:|---|---|---|---:|---|---|---|"]
    for r in m.itertuples():
        lines.append(f"| {r.id} | {r.name} | {r.parish} | {r.road_class_context if isinstance(r.road_class_context, str) else '—'} | "
                     f"{r.mean_distance_to_cml_lamp_m} | {r.flag} | {r.verified_lit} | {str(r.notes).replace('|', '/')} |")
    storage.write_text("\n".join(lines) + "\n", doc / "validation_sample_2_result.md")
    print(cm, f"flagged weak: {n_w}, controls: {n_l}, accuracy {acc:.2f}, weighted {acc_w:.2f}, p_flag {p_flag:.3f}")


if __name__ == "__main__":
    main()
