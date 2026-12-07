"""Score the third (blind, distance-stratified) validation sample against its key (v0.2, 2026-11-26).

    python scripts/score_stratified_sample.py [--sample validation_sample_3.xlsx --key validation_sample_3_key.csv]

Applies the acceptance criterion fixed in documentation/methodology.md, section 14, before the sample was drawn:
the category "sem candeeiros públicos próximos" (> 60 m) passes if, among the evaluable streets of the > 60 m stratum,
at least 80% were checked "poucos" or "não"; with fewer than 12 evaluable streets in that stratum the result is
inconclusive. "sem imagem" (and blanks) are not evaluable. The longest gap between lamps is described only.
Writes documentation/<profile>/validation_sample_3_result.md.
"""

from __future__ import annotations

import argparse
import json

import _bootstrap  # noqa: F401
import numpy as np
import pandas as pd

from app import storage
from app.core.config import get_settings

ACCEPT_SHARE = 0.80
MIN_EVALUABLE = 12
STRATA = [">60", "20-60", "<20"]


def truth(v) -> str | None:
    v = str(v).strip().lower()
    return {"sim": "lit", "poucos": "weak", "não": "weak", "nao": "weak"}.get(v)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default="validation_sample_3.xlsx")
    ap.add_argument("--key", default="validation_sample_3_key.csv")
    args = ap.parse_args()
    s = get_settings()
    doc = s.resolve(s.audit.report_file).parent
    v = pd.read_excel(doc / args.sample, sheet_name="verificar")
    k = pd.read_csv(doc / args.key)
    m = v[["id", "verified_lit", "notes"]].merge(k, on="id")
    m["truth"] = m["verified_lit"].map(truth)
    ev = m[m["truth"].notna()]

    rows = []
    for st in STRATA:
        a, e = m[m["stratum"] == st], ev[ev["stratum"] == st]
        nw = int((e["truth"] == "weak").sum())
        rows.append({"stratum": st, "drawn": len(a), "evaluable": len(e), "checked_weak": nw,
                     "checked_lit": int((e["truth"] == "lit").sum()),
                     "share_weak": None if len(e) == 0 else nw / len(e),
                     "no": int((e["verified_lit"].astype(str).str.lower() == "não").sum()),
                     "few": int((e["verified_lit"].astype(str).str.lower() == "poucos").sum())})
    top = rows[0]
    if top["evaluable"] < MIN_EVALUABLE:
        verdict = "inconclusive"
    else:
        verdict = "pass" if top["share_weak"] >= ACCEPT_SHARE else "fail"
    # Wilson 95% interval for the > 60 m share
    n, x = top["evaluable"], top["checked_weak"]
    if n:
        p, z = x / n, 1.96
        c = (p + z * z / (2 * n)) / (1 + z * z / n)
        h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
        ci = (max(0.0, c - h), min(1.0, c + h))
    else:
        ci = (np.nan, np.nan)

    # category vs check (2 x 2): category = stratum > 60 m
    cat = ev["stratum"] == ">60"
    cm = {"cat_weak": int((cat & (ev["truth"] == "weak")).sum()), "cat_lit": int((cat & (ev["truth"] == "lit")).sum()),
          "nocat_weak": int((~cat & (ev["truth"] == "weak")).sum()), "nocat_lit": int((~cat & (ev["truth"] == "lit")).sum())}

    # exploratory: longest gap between lamps
    g = ev.groupby(["stratum", "truth"])["longest_gap_between_lamps_m_exploratory"].median().unstack()
    gap_all = ev.groupby("truth")["longest_gap_between_lamps_m_exploratory"].describe()[["count", "25%", "50%", "75%"]]
    from scipy.stats import spearmanr, mannwhitneyu
    y = (ev["truth"] == "weak").astype(int)
    rho_gap = spearmanr(ev["longest_gap_between_lamps_m_exploratory"], y).correlation if len(ev) > 2 else np.nan
    rho_d = spearmanr(ev["mean_distance_to_cml_lamp_m"], y).correlation if len(ev) > 2 else np.nan
    mid = ev[ev["stratum"].isin(["20-60", "<20"])]
    try:
        mw = mannwhitneyu(mid.loc[mid["truth"] == "weak", "longest_gap_between_lamps_m_exploratory"],
                          mid.loc[mid["truth"] == "lit", "longest_gap_between_lamps_m_exploratory"]).pvalue
    except ValueError:
        mw = np.nan

    pct = lambda x: "—" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:.0%}"  # noqa: E731
    w = ["# Third validation of the lamp-distance indicator\n",
         f"Blind sample `{args.sample}` (key `{args.key}`), checked by the user in Google Street View without opening "
         "the key. *poucos* = not enough light for someone on foot, judged on the sidewalk; *sem imagem* = not "
         "evaluable. Acceptance criterion fixed before the sample was drawn (methodology, section 14): in the > 60 m "
         f"stratum at least {ACCEPT_SHARE:.0%} *poucos* or *não*, with at least {MIN_EVALUABLE} evaluable streets.\n",
         "| Stratum (mean distance to the nearest CML lamp) | Drawn | Evaluable | Checked weak (poucos / não) | Checked lit (sim) | Share weak |",
         "|---|---:|---:|---:|---:|---:|"]
    for r in rows:
        w.append(f"| {r['stratum']} m | {r['drawn']} | {r['evaluable']} | {r['checked_weak']} ({r['few']} / {r['no']}) | "
                 f"{r['checked_lit']} | {pct(r['share_weak'])} |")
    w += ["", f"**Result: {verdict.upper()}** — > 60 m stratum: {top['checked_weak']} of {top['evaluable']} evaluable "
          f"checked weak ({pct(top['share_weak'])}; 95% interval {pct(ci[0])}–{pct(ci[1])}), criterion "
          f"{ACCEPT_SHARE:.0%}.\n",
          "Category vs check (all evaluable streets; category = > 60 m):\n",
          "| | Checked weak | Checked lit |", "|---|---:|---:|",
          f"| Category \"sem candeeiros públicos próximos\" | {cm['cat_weak']} | {cm['cat_lit']} |",
          f"| No mark (≤ 60 m) | {cm['nocat_weak']} | {cm['nocat_lit']} |", "",
          "### Exploratory: longest gap between CML lamps along the segment (no decision taken)\n",
          "Median longest gap (m) by stratum and check:\n",
          "| Stratum | Checked weak | Checked lit |", "|---|---:|---:|"]
    for st in STRATA:
        if st in g.index:
            gw = g.loc[st].get("weak", np.nan)
            gl = g.loc[st].get("lit", np.nan)
            w.append(f"| {st} m | {'—' if pd.isna(gw) else f'{gw:.0f}'} | {'—' if pd.isna(gl) else f'{gl:.0f}'} |")
    w += ["", "All evaluable streets (m):\n", "| Check | n | 25% | median | 75% |", "|---|---:|---:|---:|---:|"]
    for t_, r in gap_all.iterrows():
        w.append(f"| {t_} | {int(r['count'])} | {r['25%']:.0f} | {r['50%']:.0f} | {r['75%']:.0f} |")
    w += ["", f"Rank correlation with being checked weak: longest gap ρ = {rho_gap:.2f}, mean distance ρ = {rho_d:.2f} "
          f"(n = {len(ev)}). Within the ≤ 60 m strata, longest gap weak vs lit: Mann–Whitney p = {mw:.2f}. "
          "Descriptive only; the sample was not designed to test this measure.\n",
          "| # | Street | Parish | Class | Stratum | Mean distance (m) | Longest gap (m) | Checked | Notes |",
          "|---:|---|---|---|---|---:|---:|---|---|"]
    for r in m.rename(columns={"class": "cls"}).sort_values(["stratum", "id"]).itertuples():
        w.append(f"| {r.id} | {r.name} | {r.parish} | {r.cls} | {r.stratum} | "
                 f"{r.mean_distance_to_cml_lamp_m} | {r.longest_gap_between_lamps_m_exploratory} | {r.verified_lit} | "
                 f"{str(r.notes).replace('|', '/') if pd.notna(r.notes) else ''} |")
    storage.write_text("\n".join(w) + "\n", doc / "validation_sample_3_result.md")
    print(json.dumps({"verdict": verdict, "strata": rows, "ci_top": ci, "category_matrix": cm,
                      "rho_gap": rho_gap, "rho_distance": rho_d, "mw_p_mid": mw}, indent=1, default=float))


if __name__ == "__main__":
    main()
