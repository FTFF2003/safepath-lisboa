# Methodology — SafePath test application v0.1

Status: v0.1 (Phase 7 complete): scoring, three routes, sensitivity analysis, survey export, tests.
All parameters named here live in `config/base.yaml` and the profile files in `profiles/` (results below: profile `areeiro`).

Scores are analytical indicators computed from the data available. They do not describe a route
as safe and do not guarantee personal safety. Recorded crime is not used, and crime risk is not
inferred from street appearance.

## 1. Areas

- **Study area**: Freguesia do Areeiro (OSM relation 6384163). Origin and destination clicks must lie inside it.
- **Routing network area**: study area + `study_area.network_buffer_m` (300 m). The network and all
  features are downloaded for this area so routes can use paths across the parish boundary. Without
  the margin, 348 of 552 path edges of the Alameda garden were outside the download and further
  pieces were dropped as disconnected components (diagnosis of 2026-11-17).

## 2. Network

OpenStreetMap `walk` network via OSMnx, downloaded once and persisted. Processing: motor-road tunnels
without pedestrian access removed; simplification that never merges ways with different scored tags
and keeps crossing/kerb/barrier nodes; projection to EPSG:3763; largest weakly connected component;
lengths recomputed from projected geometry. Details: `data_sources.md`, `data_audit.md`.

## 3. Labels

Every variable value on every segment carries one label:

| Label | Meaning |
|---|---|
| observed | read directly from a dataset (OSM tag, CML inventory) or derived from an observed tag (e.g. steps from `highway=steps`) |
| estimated | inferred by a documented rule (parallel sidewalk, road adjacency, class-median speed limit) |
| proxy | stands in for something not measured (commercial activity for presence of people; trees and parks for shade/comfort) |
| unavailable | the variable applies to the segment but no data exists |
| not_applicable | the variable does not apply (e.g. kerbs on a segment that is not a crossing) |

## 4. Indicators and normalization

Every variable is normalized to 0–100, higher = better. Piecewise-linear functions are given as
`raw → score` breakpoints, clamped outside the range. A categorical value not listed in
`scoring.normalization` is **unknown**, never 0. Search distances are measured from the segment line.

### Perceived safety (default weight 35%)

| Variable | Weight in dimension | Source / label | Raw value | Normalization |
|---|---:|---|---|---|
| lamp_distance | 0.4 | CML "Instalações de Iluminação Pública" 2020 — observed | Mean, over points sampled every 10 m along the segment, of the distance to the nearest public lamp | 5 m → 100, 30 m → 0 |
| lamp_density | 0.3 | same — observed | Lamps within 20 m of the segment per 100 m of segment (length floor 20 m) | 0 → 0, 12 → 100 |
| activity | 0.3 | OSM `shop=*` (except vacant) + `amenity` in restaurant, cafe, fast_food, bar, pub, ice_cream, food_court, pharmacy, bank — proxy | Number of POIs within 75 m of the segment (`activity_search_m`) | f(count): 0 → 0, 15 → 100; score = 30 + 0.7 × f, i.e. rescaled to [`activity_min_score` = 30, 100] |

OSM `lit` is kept on each segment as secondary information and not scored.

**Activity change (2026-11-17).** The first version counted POIs within 30 m per 100 m of segment: 48.7% of the
network length scored 0 and 35.9% scored 100, which penalized quiet residential streets. The variable now counts
POIs within 75 m and is rescaled so that no shops gives 30, not 0 (a clamp at 30 was tried first and flattened
segments with 0–4 shops, 55% of the length, to the same value). Length-weighted distribution of the activity
score — before: p10 0, p25 0, median 24.6, p75 100, p90 100; after: p10 30, p25 34.7, median 48.7, p75 86, p90 100.
Perceived safety (night) mean moved from 65.4 to 69.7.

**Day and night.** Routes take a `period` (`day` or `night`, default `scoring.default_period` = night). By day the
lighting variables (`lamp_distance`, `lamp_density`) are treated as not applicable and their weight is
redistributed over the remaining perceived-safety variables — currently only the activity proxy, so by day
perceived safety equals the activity score and rests entirely on a proxy. Night uses all three variables.
Segments store both variants (`*_day` columns for perceived safety and the overall score). Pilot means: perceived
safety 69.7 at night, 58.6 by day; overall 72.5 at night, 68.6 by day.

**Lighting calibration.** The first run used 10 m → 100 / 40 m → 0 for distance and 4 lamps per 100 m → 100
for density. In the pilot area the median mean distance is 9.0 m (p10 4.9, p90 16.5) and the median
density 13 lamps per 100 m within 20 m (p10 5, p90 25), so 61% (distance) and 90% (density) of the
network length scored 100 and lighting barely discriminated. The breakpoints above were set so the
variable spans the observed range; after recalibration 4% (distance) and 34% (density) of the length
score 100. These are starting values tied to the Lisbon inventory, to be tested in the sensitivity analysis.

### Accessibility (default weight 30%)

| Variable | Weight | Source / label | Rule |
|---|---:|---|---|
| pedestrian_infrastructure | 0.3 | OSM `highway`, `sidewalk*`, geometry | footway, path, pedestrian, steps, corridor, track, cycleway → 100 (observed); living_street → 70 (observed); road with a separately mapped sidewalk within 15 m (≥ 50% of its length) → 20 (**estimated**); road tagged `sidewalk=yes|both|left|right` → 85 (observed); `sidewalk=separate` → 20 (observed); `sidewalk=no|none` → 10 (observed); other roads → unavailable |
| surface | 0.25 | OSM `surface` — observed | asphalt, concrete 100; concrete:plates, concrete:tiles, paving_stones 95; tiles, paved 85; wood, metal 70; sett 65; compacted 60; fine_gravel 50; cobblestone 40; unhewn_cobblestone 35; gravel, pebblestone 30; unpaved 25; ground, dirt, earth 15; grass, sand 10; mud 5 |
| steps | 0.25 | OSM `highway=steps` — observed | steps 0, otherwise 100 |
| kerbs | 0.1 | OSM node `kerb` within 10 m — observed; crossings only | worst kerb found: flush 100, lowered 90, rolled 60, raised 10 |
| crossing_type | 0.1 | OSM `crossing` on the way or its end nodes — observed; crossings only | traffic_signals 100, uncontrolled/marked/zebra 80, unmarked 40, no 0 |

Smoothness, width and incline were dropped at the audit gate (coverage 4%, 14%, 1.5%).

### Road safety (default weight 20%)

| Variable | Weight | Source / label | Rule |
|---|---:|---|---|
| traffic_exposure | 0.4 | OSM `highway`; geometry | Road class score: pedestrian 100, living_street 80, service 70, residential 60, unclassified 55, road 50, busway/tertiary 40, secondary 30, primary 15, trunk 5, motorway 0 (`_link` = parent class). On a road: class score (observed). Road tagged `sidewalk=yes|both|left|right`: 60 + 0.4 × class score (observed). Road with a separately mapped sidewalk (carriageway): class score × 0.5 (**estimated**; superseded by inheritance at dimension level). Footway with ≥ 50% of its length within 15 m of a road, or a crossing way: 60 + 0.4 × class score of the nearest road (**estimated** adjacency). Footway away from roads: 100 (observed) |
| maxspeed | 0.25 | OSM `maxspeed`; road segments and footways along roads | Observed value; else median observed value of the same class in the area (living_street 20, residential 30, primary/secondary/tertiary/trunk 50, service 10), else 50 km/h — both **estimated**. Footways take the value of the adjacent road (estimated). 20 → 100, 30 → 80, 40 → 55, 50 → 35, 60 → 15, 70 → 0 |
| lanes | 0.15 | OSM `lanes` | Observed on roads (adjacent road for footways, estimated). 1 → 100, 2 → 70, 3 → 40, 4 → 15. No estimate when missing |
| crossing_type | 0.2 | OSM `crossing` — crossings only | traffic_signals 100, uncontrolled/marked/zebra 70, unmarked 30, no 0 |

**Sidewalk rule — inheritance** (decisions of 2026-11-17, replace the Phase 4 penalty). A road segment with a
separately mapped sidewalk within 15 m (≥ 50% of its length) takes the scores of that sidewalk in **all four
dimensions** (`estimation.inherited_dimensions`): accessibility and road safety first, then perceived safety and
comfort, because lamps and trees stand on the sidewalks and the road centreline scored worse only because of its
geometry. The inherited value is the length-weighted mean of the `footway=sidewalk` segments within 15 m, weighted by
their length inside the 15 m band; it is **estimated** (observed share 0) and flagged `<dimension>_inherited`. The day
variant of perceived safety inherits the same way. The carriageway's own variable values are kept for inspection but
no longer drive its dimension scores. Reason: a pedestrian walks on the sidewalk either way, so a route's score must
not change only because OSM draws the sidewalk as a separate line. 2290 directed carriageway edges (31.6 km) inherit.

**Sidewalk tagged on the road** (decision of 2026-11-17). A road segment tagged `sidewalk=yes|both|left|right` (with
no separately mapped sidewalk) represents a street whose sidewalk is part of the road line: its traffic exposure is
that of a sidewalk along that road, 60 + 0.4 × class score (observed), not the class score of walking on the
carriageway.

The Phase 4 rule (carriageway scored worse than its sidewalk) made score-based routes switch from road lines to
sidewalk lines and inflated the score gains; see section 6 for the before/after comparison.

### Environmental comfort (default weight 15%)

| Variable | Weight | Source / label | Raw value | Normalization |
|---|---:|---|---|---|
| trees | 0.7 | CML Arvoredo, `OCUPACAO = Árvore` only — proxy for shade | Live trees within 15 m per 100 m (length floor 20 m) | 0 → 0, 5 → 100 |
| parks | 0.3 | OSM `leisure=park` — proxy | Share of segment length within 10 m of a park | 0 → 0, 1 → 100 |

## 5. Aggregation

**Dimension score of a segment**: weighted mean of its variables that have a value, with the in-dimension
weights renormalized over those variables. Unavailable and not-applicable variables are left out; they
are never counted as 0 and never assumed to be good. If no variable has a value the dimension score is
empty.

**Segment completeness per dimension**: share of the *applicable* variables that have a value
(observed, estimated or proxy). A separate **observed share** counts observed values only. Both are stored.

**Overall segment score**: `S_i = Σ w_j x_ij` over the dimensions with a score on the segment, weights
renormalized to sum to 1 (a weight of 0 removes a dimension). The map uses the default weights.

**Route scores**: each dimension score is the length-weighted mean of the segment scores along the route.
The **overall route score is the length-weighted mean of the segments' overall scores** `S_i`, over the segments with
sufficient data — the same quantity the best-score cost optimizes (decision of 2026-11-17; before, it was the weighted
sum of the route's dimension scores, which could disagree with the cost when segments lack a dimension). When every
segment has all dimensions the two definitions are identical; otherwise the overall score can differ slightly from
the weighted sum of the route's dimension scores shown next to it.
Route completeness = Σ w_j × (length-weighted completeness of dimension j). Below
`scoring.completeness_threshold` (0.5) the overall score is replaced by "Insufficient data for a reliable
assessment". The route explanation is generated from these values (highest and lowest dimension, completeness,
share of estimated or proxy values).

**Unavailable dimensions**: a dimension the audit rules out is empty on every segment, reported as
unavailable and excluded from the weight renormalization. In the current data all four are available.

## 6. Routing (Phase 5)

Three routes are computed on one attachment of the snapped origin and destination (`routing/alternatives.py`):

| Route | Edge cost | Steps |
|---|---|---|
| Shortest | `L_e` (projected length) | allowed |
| Best score | `C_e = L_e × (1 + λ × (1 − S_e / 100))`, `S_e` = overall segment score for the request's weights and period | allowed |
| Most accessible | same formula with the accessibility score | excluded when step-free is on; otherwise cost × `steps_penalty_factor` (5) |

- `λ` = `routing.lambda` (1.0). With λ = 1 a segment scoring 0 costs twice its length, one scoring 100 costs its length.
- **Insufficient data**: a segment with no score, or with weighted completeness below `completeness_threshold`, uses
  `neutral_score` (50) in the cost; the route reports the share of its length treated this way.
- **Detour limit**: if a score-based route is longer than `max_detour_ratio` (1.4) × the shortest route, λ is halved
  (λ/2, λ/4, … λ/64) until it fits, and the route says so. If nothing fits, the shortest route is used and reported.
  A step-free route that cannot meet the limit because steps are excluded is kept and flagged.
- **Overlap**: share of a route's length within `overlap_buffer_m` (15 m) of another route, measured on geometry, not
  shared edges. Two routes are reported as **the same corridor** when each has more than `max_overlap_share` (80%) of
  its length within 15 m of the other. A route in the same corridor can still score differently (e.g. it crosses a
  square on a footway instead of the road line next to it); the explanation states the change in road share.
- **Edge penalties for alternatives** (`routing.alternative_edge_penalty`) are not used: the three routes are defined by
  their cost functions, and identical ones are reported as identical rather than forced apart. Forcing a different
  route would produce an alternative that is not the best-scoring one.
- **Day/night** changes the segment scores used in `S_e` (see section 4).
- **Never below the shortest route.** With one aggregation, a route chosen by the cost cannot have a lower overall
  score than the shortest route: if `L_b(1 + λ(1 − m_b)) ≤ L_s(1 + λ(1 − m_s))` and `L_b ≥ L_s`, then `m_b ≥ m_s`
  (`m` = length-weighted mean segment score). The only gap is segments costed with the neutral value, which the shown
  score leaves out; a **score guard** compares the two means on the segments with data and falls back to the shortest
  route (with a warning) if the score-based route would score lower.
- **Minimum gain for an alternative** (`routing.min_alternative_gain`, 2 points; decision of 2026-11-17). A best-score
  route in a different corridor that scores less than 2 points above the shortest route is reported as **the same as the
  shortest route** (`same_as = shortest`, `same_reason = small_gain`): the interface labels it "same as shortest (gain
  too small)", does not draw it as an alternative, and explains that differences this small are within the uncertainty
  of the proxies and estimates. Routes in the same corridor keep `same_reason = corridor`.

Pilot sample (`scripts/route_examples.py`, the same 150 random pairs ≥ 500 m apart inside Areeiro, seed 42, night,
default weights) through the three versions of the sidewalk rule:

| | Phase 4 rule (penalty) | Inheritance (accessibility, road safety) | Inheritance (all four) + sidewalk tag rule |
|---|---:|---:|---:|
| Best-score route in a different corridor | 42 (28%) | 29 (19%) | 41 (27%) |
| Overall gain, median (max), different corridor | +6.7 (+12.2) | +3.7 (+6.7) | +2.9 (+7.1) |
| Detour ratio, median (max), different corridor | 1.02 (1.08) | 1.01 (1.06) | 1.01 (1.06) |
| Extra metres, median, different corridor | 21 | 15 | 12 |
| Same corridor but gain > 0.5 | 54 (36%) | 35 (23%) | 30 (20%) |
| Overall gain, median, all pairs | +1.6 | +0.2 | +0.4 |

λ was never lowered and no pair had a lower overall score on the best-score route. With the final rules the gains
shrink further, while the share of different corridors rises again: the 13 pairs that newly differ gain a median
+1.1 for 12 extra metres. Once the geometric artefacts are removed, many streets score almost the same and the cost
function picks between near-ties; a different corridor no longer implies a material score difference. In the
remaining same-corridor pairs with a gain, the best-score route uses other footways and paths within the 15 m
corridor (e.g. across a square) instead of roads without sidewalk information.

## 6b. Validation tools (Phase 6)

**Sensitivity analysis** (`scripts/sensitivity_analysis.py`, config `sensitivity`): 200 random pairs (seed 42,
≥ 500 m apart, network nodes ≥ 30 m inside the study area) × λ ∈ {0.5, 1, 2, 4} × six weight sets (default, equal,
safety_first, access_first, road_first, no_comfort) at night, plus λ × default weights by day: 5600 rows in
`data/areeiro/processed/sensitivity.csv`; summary in `documentation/areeiro/sensitivity_summary.md`. Per row: detour ratio, score gain
over the shortest route (same weights and period), share of the best-score route within 15 m of the shortest, mutual
overlap, completeness, λ used.

Main results (default weights, night), with the final sidewalk rules (before → after the extension of the
inheritance to all four dimensions and the sidewalk-tag rule, same 200 pairs):

| λ | Different corridor | Gain, median when different | Detour, median (p90) when different | Extra m, median |
|---:|---:|---:|---:|---:|
| 0.5 | 14% → 15% | +3.7 → +4.0 | 1.01 (1.02) | 6 → 6 |
| 1 | 30% → 33% | +3.6 → +3.1 | 1.01 (1.02) | 14 → 12 |
| 2 | 46% → 44% | +3.8 → +3.7 | 1.02 → 1.01 (1.05) | 21 → 20 |
| 4 | 56% → 60% | +4.0 → +4.2 | 1.03 (1.09) | 31 → 42 |

Raising λ makes the best-score route leave the shortest corridor more often but barely raises the gain; the
detour limit never binds (maximum ratio 1.28 over all rows). Road-safety-first weights give the largest gains
(median +4 to +7, p90 up to +15); accessibility-first the smallest (+2.4 to +2.9). Day routes differ from the
shortest slightly more often than night routes.

With the unified aggregation no row has a lower overall score on the best-score route (before: 1 of 5600, pair 192,
λ 2, access_first, −2.2; now the best-score route of that pair is the shortest route, gain 0, via the score guard).
Only 1 of 5600 rows changed route and 3 changed their shown overall score by more than 0.05; the other figures are
unchanged. With the 2-point minimum, the share of pairs where the best-score route is **presented as an alternative**
is lower than the share with a different corridor (default weights, night): λ 0.5: 14% (of 15%); λ 1: 26% (of 33%);
λ 2: 37% (of 44%); λ 4: 49% (of 60%). See `sensitivity_summary.md` for all weight sets.

The share of pairs with a different corridor at λ = 1 is 30% here and 19% in `route_examples.py`; the two
scripts draw different random pairs (the sensitivity sampling orders nodes by coordinates for reproducibility),
which shows the sampling variability of such shares at n = 150–200.

**Survey export** (`scripts/export_survey_routes.py`, config `survey`): shortest and best-score route (default
weights, night) labelled A/B. Selection criteria (decisions of 2026-11-17), all configurable:

- mutual geometric overlap below 60% (`max_mutual_overlap`) — clearly different streets;
- overall gain of the best-score route of at least +3 (`min_overall_gain`);
- best-score route built with λ = 2 (`selection_lambda`) for the survey only; the application keeps λ = 1, so a
  survey route can differ from what the app shows for the same pair;
- no pair whose best-score route overlaps more than 80% with an already chosen one (`max_overlap_between_pairs`;
  the first run returned the same trip in both directions);
- target 12 pairs (`pairs`), at most 1000 examined.

Result: 12 pairs found among 73 examined (59 skipped for overlap ≥ 60%, 2 as duplicates, none for a gain below +3).
A/B order is balanced and random: the shortest route is A in exactly half of the pairs (seed 7). In the exported
pairs the best-score route scores a median +5.1 higher (+3.9 to +8.6), is a median 48 m longer (detour ratio median
1.05) and shares a median 44% of its length with the other route. Outputs in `data/areeiro/processed/survey/`:
`survey_routes.geojson` and `survey_routes.csv` (what participants may see: label, distance, duration — no route
type, no scores; rows ordered by label), `survey_key.csv` (keep apart: route type, overall and per-dimension scores and
completeness of each route, and per pair the gain in each dimension, extra metres and overlap — for analysing which
dimension explains the choices) and `survey_meta.json` (parameters, counts of examined and skipped pairs).

## 7. Weights

Default dimension weights 35 / 30 / 20 / 15 and all in-dimension weights are **illustrative starting values,
not validated constants**. The interface says so. They are tested in the sensitivity analysis (Phase 6).

## 8. Current results (pilot, 2026-11-17)

6232 segments, 159 km in the routing network area (final rules: activity within 75 m, four-dimension sidewalk
inheritance, sidewalk-tag exposure). Length-weighted means at night: perceived safety 70, accessibility 92, road safety
83, comfort 43; overall (default weights) 75 with completeness 94%. By day: perceived safety 59, overall 71.
Length-weighted completeness: perceived safety 100% (observed share 53%), accessibility 88% (69%), road safety 88%
(42%), comfort 100% (0%, proxies only). The observed shares fell because inherited carriageway values are estimated.
Source: `data/areeiro/processed/scoring_summary.json`.

### Main result: score gains in Areeiro are small

Across all analyses, the best-score route improves the overall score by about **+3 to +4 points on a 0–100 scale**
when it takes a different street (median; rarely above +8), at a cost of a few dozen metres. This is a result of the
test, not only a limitation. Two explanations are compatible with the data, and the test cannot separate them:

1. **Homogeneity of the parish.** Areeiro is a dense, regular, almost entirely lit grid with sidewalks on most streets
   and few major roads inside it; the parallel streets a walker can choose between really are similar on the
   variables measured. Near-equal alternatives are common, which is why a different corridor often brings only +1–2.
2. **Uncertainty of the indicators.** Most of the variation that remains comes from proxies (commercial activity,
   trees, parks) and estimates (adjacent-road speed, inherited sidewalk values, road-class exposure). A difference of
   +4 is probably within the uncertainty of these inputs, so a single route comparison should not be read as one
   route being better in any absolute sense.

The analyses that remove artefacts all reduced the gains (Phase 4 penalty +6.7 → inheritance +3.7 → final rules +2.9
in the 150-pair sample), which supports reading the remaining differences cautiously. Whether +4 is perceptible to
people is what the perception survey is for; a parish with more contrast (major roads, parks, unlit areas) would be
the natural next pilot.

## 9. Known limitations

- Lighting is the municipal **public** inventory dated 2020-07-07: private lighting (campuses such as IST,
  condominiums), later changes and lamp failures are not reflected; lamp position does not prove even light.
- Commercial activity is a daytime proxy for presence of people, with unknown POI completeness and no opening hours.
- Trees and parks are proxies for shade and comfort; private trees are absent; canopy size is not used.
- Road adjacency and parallel sidewalks are inferred from geometry (15 m); wide avenues or service roads may be
  misassigned.
- Speed limits are 71% estimated on road length; lanes 55% unavailable on road length.
- Some garden paths (about 320 m at the Alameda) are not connected to the rest of the network in OSM and are
  dropped with the small components; no connections are invented.
- Normalization breakpoints are judgement-based starting values; lighting breakpoints were calibrated on the pilot distribution.
- **No slope.** OSM `incline` covers 1.5% of the length and no elevation model is used, although Lisbon is hilly;
  accessibility therefore ignores gradients. A DEM (e.g. Copernicus GLO-30, ~30 m) would only give an estimate.
- **No wheelchair claim.** The most-accessible route avoids or penalizes steps and prefers good surfaces and lowered
  kerbs, but kerb data cover 64% of crossings and width is unknown; it is not a wheelchair-accessible route.
- **Recorded crime is not used** and is not inferred from street appearance; perceived safety rests on lighting and a
  commercial-activity proxy only. By day it rests on the activity proxy alone.
- **Roads without sidewalk information** (no tag, no parallel sidewalk within 15 m) are scored as walking on the
  carriageway for traffic exposure; some of them have sidewalks in reality.
- **Overall vs dimension scores.** The overall route score is the mean of segment overall scores (what the cost
  optimizes); when segments lack a dimension it can differ slightly from the weighted sum of the route's dimension
  scores shown beside it. (Before the 2026-11-17 change the two aggregations made one sensitivity row show a lower score
  on the best-score route; that is no longer possible.)
- **Minimum gain of 2 points** for presenting an alternative is a convention, not a measured perception threshold;
  the perception survey can test it.
- **Neutral score.** Segments with completeness below 0.5 use a neutral 50 in the cost; this is a convention, not data.
- **Small gains, single parish.** Score gains are about +3 to +4 (section 8) and come from one homogeneous parish;
  they may not transfer to other areas, and shares such as "different corridor" vary between random samples of
  150–200 pairs (19–33% at λ = 1 across runs).
- **Survey routes use λ = 2**, the application λ = 1; a survey route may not be what the app shows for the same pair.
- **Weights are not validated**; the default 35/30/20/15 and the in-dimension weights are starting values.
- **Data dates differ**: OSM 2026-11-17, CML trees 2026-11-13, CML lighting 2020-07-07; the network is a snapshot.
- **External services**: OpenFreeMap and the DGT WMS have no availability guarantee; the analysis does not depend on
  them, only the basemap does. All three basemap themes were confirmed to render, with their attribution, by the user
  on 2026-11-17 (PC and phone); automated tests block basemap requests and cannot check rendering.
- **Snapping** accepts clicks within 50 m of the network and inside the parish only; routes may use the 300 m margin.

## 10. Verification of v0.1

The twelve acceptance criteria of the specification are listed with their status and evidence in the README
("Acceptance criteria (v0.1)"). Usability on a phone (criterion 12) was confirmed by the user on a real phone over
Wi-Fi and on the PC on 2026-11-17, in addition to automated checks at 400 px width. The same manual check confirmed
that the three basemap themes render with their attribution. Criterion 7 is met but only partly demonstrated on real
data: no dimension is unavailable in Areeiro, so the dimension-level "unavailable" path is covered by synthetic tests.

## 11. v0.2 Phase 3: library, whole-city scoring and routing (2026-11-18)

**Independent core.** Scoring and routing now live in `backend/safepath_core/` (numpy, scipy, shapely, geopandas
only; no FastAPI, OSMnx or NetworkX; `tests/test_core_library.py` checks the imports). It takes generic layers
(network, nodes, lamps, trees, activity points, parks, green areas, inventory coverage) and plain parameter
dataclasses, so a QGIS plugin can call it. The FastAPI application and the scripts are adapters around it.

**Same method, vectorized.** Variables, dimensions, inheritance and overall scores are computed with array operations.
Shares of length near a layer (road adjacency, separate sidewalks, parks) are exact: each segment is intersected with
the buffers it touches and the pieces are merged as intervals along the segment, instead of building one union of
buffers for the whole city (the cause of the v0.1 audit's slowness). Buffers use 16 segments per quarter circle,
as GeoPandas did in v0.1. On Areeiro every column of the scored network equals v0.1 to 1e-9.

**Routing on a CSR graph.** The walking graph is a sparse matrix; each query adds the snapped origin and destination as
two extra nodes in its own matrix and runs `scipy.sparse.csgraph.dijkstra`. Parallel edges keep the cheapest one, as
in v0.1. The graph is immutable, so queries need no lock.

**Defect fixed: points snapped onto a node.** In v0.1 a point snapped within 1 cm of the end of an edge was joined only
to the edge's other end, so the route went along that edge and back. Random pairs start at nodes, and clicks near an
intersection project onto an edge end, so this was common. On 200 Areeiro pairs (seed 42) the fix shortens the
shortest route in 160 pairs, by 48 m on average (max 370 m; median length 1,094 → 1,038 m). The main v0.1 result does
not change: best-score route in a different corridor in 66 → 68 of 200 pairs, median gain there +3.18 → +3.23,
presented as an alternative in 51 → 50 pairs. The fix is the default in every profile, Areeiro included
(`routing.v01_endpoints: false`). Only the regression test sets `v01_endpoints = true`, which reproduces the defect,
and then matches v0.1 exactly (20 pairs × 4 variants × 3 routes); other tests check that the fix never lengthens a
shortest route and that no route walks a piece back and forth.

The Areeiro outputs were regenerated with the fix on 2026-11-18:
- *Survey* (`data/areeiro/processed/survey/`): 12 pairs again (69 pairs examined instead of 73); 15 of the 48 v0.1
  survey routes walked a piece back and forth at a start or end, none do now.
- *Sensitivity* (`documentation/areeiro/sensitivity_summary.md`), λ = 1, default weights, night: different corridor
  66 → 68 of 200, presented as an alternative 51 → 50, median gain in a different corridor +3.1 → +3.2 (max
  +5.0 → +5.6), median gain over all pairs +0.6 → +0.8. The conclusion of section 8 is unchanged.
- *Route examples* (`route_examples.csv`, 150 pairs) regenerated likewise.

**Decisions of 2026-11-18 applied in the `lisboa` profile:**

- *Separate sidewalks must run parallel.* A road gets an inferred separate sidewalk only if, besides ≥ 50% of its
  length within 15 m of a `footway=sidewalk`, at least 50% of its sample points (every 10 m) that have a sidewalk
  within 15 m have one running within 30° of the road. Inheritance of the sidewalk's scores uses only sidewalk pieces
  within 30°. Inferred length in Lisbon: 305.0 → 277.8 km (−9%; −4% Arroios to −19% Santa Clara; table by parish in
  `documentation/lisboa/data_audit_freguesias.md`, section 6). The `areeiro` profile keeps the v0.1 rule.
- *CML inventories only inside the municipality.* Lighting and tree variables are *unavailable* (not zero) on segments
  whose midpoint lies outside the CAOP municipality (`scoring.inventory_coverage: study_area`). In the 300 m margin
  (173 km) 45% of the length falls below the 50% completeness threshold and is costed with the neutral score.
- *Weak night lighting* = mean distance to the nearest public lamp > 20 m (`scoring.weak_lighting_threshold_m`).
- *Streets vs green-area paths.* A pedestrian way that is not a road, not along a road, not a sidewalk or crossing, and
  has ≥ 50% of its length inside an OSM green area (park, garden, woodland, grass) is a green-area path; everything else
  is a street. This only classifies segments for the lighting view; it changes no score. Lisbon: 2,441 km of streets
  (469 km weakly lit, 19%) and 310 km of green-area paths (194 km weakly lit, 62%).
- *Missing maxspeed* stays estimated from the median of the same road class (label `estimated`).

**Measured performance (2026-11-18, Windows 11, 16 CPUs, 25 GB RAM, one process):**

| Step | Areeiro | Lisbon |
|---|---:|---:|
| Scoring (`calculate_indicators.py`) | 8 s (v0.1: about 40 s), peak 416 MB | 118 s, peak 2.9 GB |
| General audit (`audit_data.py`) | 10 s, peak 340 MB | 90 s, peak 1.7 GB (v0.1 code: stopped after more than one hour) |
| Sensitivity analysis, 200 pairs × 28 runs | 27 s (v0.1: about 3 min) | — |
| API startup (network, scores, map segments) | 0.7 s, 269 MB | 4.4 s, 552 MB |
| Route request, three routes, median / p95 | 26 ms | 119 / 155 ms |
| Segments by bounding box at zoom 15 (about 1.4 × 2 km), median / p95 | 57 ms | 55 / 80 ms; median 3,858 segments, 2.4 MB, 159 KB gzipped |

Memory figures are the process working set (Windows), measured inside the scripts (`scripts/_progress.py`,
`scripts/benchmark.py`; results in `data/<profile>/processed/benchmark.json` and in the `run` block of the summaries).
The first click on a segment's details reads every column once (1.3 s in Lisbon); later clicks are immediate.

**Check of the weakly lit streets against OSM (2026-11-18, `scripts/check_lighting_inventory.py`,
`documentation/lisboa/lighting_inventory_check.md`).** OSM street lamps with no CML lamp within 15 m are 13% of the
2,639 OSM lamps of the city, but in the four parishes with more than 25% of weakly lit street length (Alcântara 31%,
Carnide 26%, Estrela 37%, Olivais 36%) only 0–2% of that length has an OSM lamp within 15 m. OSM maps too few lamps
there (21–31, except Olivais with 259) to rule out a gap, so these parishes stay *to be confirmed*: the weak-lighting
view marks them "a confirmar: possível falha no inventário" until the 20 streets of
`documentation/lisboa/dark_streets_sample.csv` (with Google Street View links) are checked. The sample points to a
different cause in part: many weakly lit "streets" are in areas the city does not light — the port (Rua da Cintura
do Porto, numbered port streets in Estrela), the airport (Olivais) and the Tapada da Ajuda — where the median
distance of the weakly lit streets is 60–98 m, against 26–48 m elsewhere.

## 12. v0.2 Phase 4: city-wide interface (2026-11-18)

- **Clicks** are accepted only inside the study area (the CAOP municipality for `lisboa`), checked in the browser and
  again by the API; routes may use the 300 m margin.
- **City view** (below zoom 15): each parish shows the length-weighted mean of the chosen score (night or day) and of
  its completeness (`GET /api/parishes`). Parish means differ little (overall 62–77 at night with the default weights),
  so the colour ramp is stretched to the observed range and the legend says so. Parishes with mean completeness
  below 65% in any dimension (Benfica, Carnide, Lumiar, Marvila, Santa Clara, São Domingos de Benfica: accessibility)
  are shown with a warning, not hidden.
- **Street level** (zoom 15 and above): segments of the visible area with a 30% margin (`GET /api/segments?bbox=…&zoom=…`,
  slim properties); details on click (`GET /api/segments/{id}`).
- **Weak night lighting**: every weakly lit segment of the city (`GET /api/lighting/weak`, 16,661 segments, 356 KB
  gzipped), streets highlighted, green-area paths secondary; parish fill = share of weakly lit street length; the four
  parishes to be confirmed (section 11) are outlined and carry the note "a confirmar: possível falha no inventário"
  (from `data/lisboa/processed/lighting_check.json`, until `verified` is set after the manual check).
- Checked with a headless browser at 1400 × 900 and 400 × 820 (phone), basemap hosts never contacted (the style
  request is answered locally with an empty style): city view, weak-lighting view, refused click outside the
  municipality, a route Rossio → Graça (1.10 km), 1,684 segments rendered at zoom 16, segment details; no console errors.

## 13. Validation of the weak-lighting indicator (2026-11-26)

### First manual check

On 2026-11-26 the user checked in Google Street View the 20 weakly lit streets of
`documentation/lisboa/dark_streets_sample.csv` (result: `dark_streets_sample_verificado.xlsx`). Answers: *sim*
(regular lamps), *poucos* (few, widely spaced), *não* (no lamps), *sem imagem* (no Street View).

- 6 not evaluable: 5 without Street View imagery (Tapada da Ajuda ×2; Rua 13, Rua 4A and Rua F in Estrela) and
  Avenida de Brasília in Alcântara (image not loading).
- 14 evaluable: **9 lit**, **4 with few lamps**, **1 dark** (dirt track in scrubland, Ajuda).
- By parish: Ajuda 1 dark; Arroios 1 lit; Avenidas Novas 1 few (street next to a tunnel); Belém 1 lit; Estrela 4 lit
  (Avenida de Brasília ×2, church grounds, port); Marvila 1 few (Avenida Infante Dom Henrique); Olivais 3 lit, 2 few
  (airport access road, square near the cemetery); Alcântara none evaluable.

Conclusion: the indicator (mean distance to the nearest CML lamp > 20 m) **overstates weakly lit streets a lot**:
9 of the 14 evaluable flagged streets are lit. Likely causes: (1) on wide avenues the lamps stand in the median or on
the far side, 22–45 m from the sidewalk side; (2) areas whose lighting the municipality does not manage (port,
airport, church grounds, campuses) are missing from the CML inventory; (3) roads without pedestrian use (airport
ramps) were in the walking network.

### Limitations recorded from the check

- The CML inventory does not distinguish **carriageway lighting from pedestrian lighting**: on Avenida Infante Dom
  Henrique the lamps stand in the middle of the road and the bus stop on the sidewalk is dark. A lamp near a segment
  does not mean the sidewalk is lit.
- There is no information on **dark underpasses** (example: under the bridge on Avenida de Berlim). Lighting inside
  tunnels and under bridges is not in the inventory and not modelled.
- Shop windows, private and building-mounted lighting are not included; Street View images may be older or newer than
  the 2020 inventory and are daytime images (lamps are judged by their presence, not their light).

### Pedestrian network corrections

`scripts/fetch_osm_restrictions.py` and `scripts/refine_network.py` (profile `lisboa`) remove the ways OSM marks as
closed to pedestrians: `motorroad=yes`, `foot=no|use_sidepath`, and `access=no|private` on fast roads and links
(trunk, `*_link`, motorway), each unless `foot=yes|designated|permissive`; plus a manual rule for the airport access
ramps named "Aeroporto da Portela" (checked on 2026-11-26). `access=no` elsewhere is not trusted: in Lisbon it is often
used for "no motor vehicles" on squares and streets where people walk (Largo dos Jerónimos, Rua de Belém, Pátio da
Matinha). The OSMnx walk filter only excludes `access=private` and `foot=no`. Removed: 230 directed edges (about
5.7 km of physical segments: `foot=use_sidepath` 4.6 km directed, e.g. Avenida Rainha Dona Amélia with separately
mapped sidewalks; `motorroad=yes` 1.9; airport ramps 1.9; `access=no` 1.0) and 36 more left outside the largest
component. Of the 637 trunk segments, only 3 carry a `foot` tag; untagged trunks stay in the network (many have
sidewalks and bus stops, e.g. Avenida Infante Dom Henrique).

### Lighting mask (areas without municipal lighting)

`lighting_mask` (profile `lisboa`): OSM polygons with `landuse=port|military|religious`, `military=*`,
`aeroway=aerodrome`, `amenity=university|college|hospital|monastery`, the Tapada da Ajuda (by name), plus two manual
entries from the check, because no OSM polygon covers them: the church grounds in Estrela around Rua 7A (circle of
150 m) and Rua da Cintura do Porto de Lisboa (port road, segments buffered 15 m). 124 polygons in all. Inside the mask
a segment's lighting variables are **unavailable, not weak**, unless a CML lamp is near it (mean distance ≤ 20 m):
then the inventory clearly covers that street (e.g. public streets inside a university campus) and the value stays
observed. Result: 124 km of segments (118 km of streets) become unavailable. The airport side streets of the check
(Alameda das Comunidades Portuguesas, Rua C in Olivais) are not masked: nothing shows the lighting there is not
municipal, so they may be real gaps of the 2020 inventory.

### Rule for "weakly lit" (chosen 2026-11-26)

Options compared on the 14 evaluable streets of the check, after the mask and the network corrections
(`scripts/evaluate_weak_lighting.py`, full table in `documentation/lisboa/weak_lighting_options.md`):

| Rule | Errors | Lit called weak | Weak called lit | Errors without mask and network fix |
|---|---:|---:|---:|---:|
| A. mean distance > 20 m (v0.2 Phase 3) | 7 | 7 | 0 | 9 |
| B. > 40 m on trunk/primary/secondary, > 20 m elsewhere | 6 | 5 | 1 | 8 |
| **C. as B, tertiary also 40 m** | **5** | 4 | 1 | 7 |
| D. as B with 45 m / 25 m | 6 | 5 | 1 | 8 |
| E. < 2 lamps per 100 m within 30 m | 7 | 5 | 2 | 9 |
| F. < 2 lamps per 100 m within 40 m | 5 | 3 | 2 | 7 |
| G. < 1.5 lamps per 100 m within 40 m | 6 | 3 | 3 | 8 |

C and F tie; **C is used** (`scoring.weak_lighting`): it misses fewer weak streets (1 against 2) — for this indicator
calling a dark street lit is worse than the reverse — and it is a plain distance. Sidewalks and footways along a road
take that road's class. Its one miss is Avenida Infante Dom Henrique (lamps in the middle of the road, sidewalk dark:
the carriageway/sidewalk limitation above). Its remaining false alarms: Avenida de Brasília in Estrela (44.5 m, just
over 40), Rua de Moçambique (40.6 m, residential), and the two airport-side streets with no CML lamp. **Caution:** the
rule was chosen on the same 14 streets that judge it, and the sample held only flagged streets, so it cannot show
missed dark streets; the second sample tests both.

Effect in Lisbon (streets inside the municipality): weakly lit 469 km (19%) → 349 km after the mask and the network
corrections → **325 km (13%)** with rule C. No parish stays above 25% (Estrela 37% → 25%, Olivais 36% → 17%,
Alcântara 31% → 14%, Carnide 26% → 20%), so no parish carries the "a confirmar" note any more. Green-area paths:
194 → 188 km weakly lit (60%). Until the second check the weak-lighting view shows the general note
**"indicador em validação"** (`scoring.weak_lighting.status`).

### Second validation sample

`scripts/make_validation_sample.py` → `documentation/lisboa/validation_sample_2.xlsx`: 30 named street segments not in
the first sample, 20 flagged weakly lit by rule C and 10 flagged lit (controls), spread over 21 parishes, in random
order, with clickable Street View and map links and a drop-down for `verified_lit`. The sheet is **blind** (it does not
say which streets were flagged); the key is `validation_sample_2_key.csv`. Once filled in,
`python scripts/evaluate_weak_lighting.py --sample documentation/lisboa/validation_sample_2.xlsx` scores the rules on
it.

### Second manual check (blind, 2026-11-26): the indicator does not pass

The user checked the 30 streets of `validation_sample_2.xlsx` in Google Street View without opening the key. Criterion:
*poucos* = not enough light for someone on foot, judged on the sidewalk, not the carriageway. All 30 were evaluable.
Indicator exactly as when the sample was drawn (rule C, lighting mask, network corrections); scored with
`scripts/score_validation_sample.py`, details per street in `documentation/lisboa/validation_sample_2_result.md`.

| | Checked weak (poucos / não) | Checked lit (sim) | Total |
|---|---:|---:|---:|
| Indicator: weakly lit | 11 | 9 | 20 |
| Indicator: lit (controls) | 4 | 6 | 10 |
| Total | 15 | 15 | 30 |

- Flagged weakly lit: **9 of 20 (45%) are lit** (false alarms).
- Flagged lit (controls): **4 of 10 (40%) are weak** (missed).
- Agreement 17/30 (57%); weighted by the share of street length the indicator flags (14%), about 59% on a random
  street. With 20 and 10 streets the margins are wide (±20 points), but the result is clearly too weak for the
  indicator to be presented as validated: the "indicador em validação" note stays.
- Pattern: the missed weak streets have CML lamps 7–12 m away on average (Rua Cidade de Porto Alexandre, Praça da
  Armada, Rua Luís Pastor de Macedo, Rua Clube Atlético e Recreativo do Caramão): the user judged the lamps too
  sparse, on one side only, or lighting another level. Distance to the nearest lamp does not capture spacing, the
  side of the street or the light reaching the sidewalk. Most false alarms are squares and pedestrian streets
  (Praça do Império, Rua Mário de Azevedo Gomes, Rua Doutor Estêvão de Vasconcelos, Pátio do Ferreira) or newer
  areas with lamps 22–42 m from the sampled segment's line.
- Three model problems found in the notes (cemeteries, a way inside the A5 motorway, a lit street without sidewalk)
  are handled after this record (next subsection); they do not change the figures above.

### Model problems found in the second check, fixed after recording the result

- **Cemeteries** (Rua 9 in Penha de França, Rua 47 in Estrela: closed at night, unlit). `night_closure` (profile
  `lisboa`): OSM `landuse=cemetery` (and `amenity=grave_yard`, none in Lisbon), 11 polygons, 0.84 km²; 1,328
  segments (40.7 km) whose midpoint lies inside. Their lighting variables are *not applicable* (not weak, not
  unavailable); at night routes leave them out (cost factor NaN) and origins/destinations snap to the nearest path
  open at night. By day nothing changes.
- **Pista Pedreira Preta** (Alcântara): a track running alongside the A5 motorway (Autoestrada do Estoril), 18–23 m
  from it, tagged `highway=unclassified` with no `foot`, `access` or `motorroad` tag, so no OSM rule could remove it;
  now excluded by a manual rule (2.1 km directed). Searching the network for minor ways (unclassified, service, track,
  path) with at least 60% of their length within 35 m of a motorway found three more of the same kind, next to it in
  Monsanto along the A5, **not excluded until checked**: Pista do Penedo (track, 290 m, 38.72342, -9.19526), Pista Alto
  da Vinha (service, 190 m, 38.72363, -9.19821), Estrada do Outeiro-Sul (unclassified, 70 m, 38.72301, -9.19921). The
  other matches were urban streets near motorway ends.
- **Travessa do Maldonado** (Arroios, lit, no sidewalk): already handled. OSM tags it `sidewalk=no`; its pedestrian
  infrastructure variable is 10/100 (*road; no sidewalk*, observed) and its accessibility score 66, against about 95
  for a street with sidewalks.

Effect: weakly lit streets in the municipality 325 → 292 km (11%), mostly cemetery paths no longer counted. On the
second sample, these fixes take 3 of the 30 streets out of the evaluation (the two cemeteries become not applicable,
Pista Pedreira Preta leaves the network), all three correctly flagged; the agreement on the remaining 27 would be
14/27 (52%). The figures recorded above are those of the indicator as it was.

### Proposals for the lighting rule (not applied)

Applying any of them now would mean tuning the rule on the second sample, which would then stop being an independent
test; each would need a third blind sample.

1. **Show only the strong signal.** In the second sample, of the streets flagged with mean distance above about 60 m,
   6 of 7 are weak (the exception: Estrada da Circunvalação, 69 m, lit); between 20 and 60 m only 5 of 13 are weak, and
   below 20 m 4 of 10 controls are weak. The distance carries information only when it is large. The map could show
   "sem candeeiros públicos próximos" (> 60 m) as a reliable category, and leave the rest unmarked or as "a verificar".
2. **Squares and pedestrian streets at 40 m**, like wide roads: four false alarms (Praça do Império, Rua Mário de
   Azevedo Gomes, Rua Doutor Estêvão de Vasconcelos, Pátio do Ferreira) are open pedestrian areas 22–37 m from lamps.
3. **A spacing measure along the street** to catch the misses at 7–12 m: project the CML lamps within 20 m onto the
   segment and take the longest gap between consecutive lamps (and to the ends); flag gaps over about 40 m, and
   streets lit on one side only when wide. This needs testing; it may still not see lamps that light another level.
4. **Rename the indicator** to what the data measure — "distância à iluminação pública (inventário CML 2020)" — rather
   than "iluminação fraca", since the inventory has no lamp power, height or orientation and no sidewalk lighting.

Recommendation: 1 and 4 together (a reliable "no public lamp nearby" category, honestly named), then a third blind
sample of about 40 streets, stratified by distance band, before showing anything as validated. The note
"indicador em validação" stays.

## 14. Indicator renamed; third validation fixed in advance (2026-11-26)

### Decisions (user, 2026-11-26)

- Proposals 1 and 4 applied: the indicator is called **"distância à iluminação pública (inventário CML 2020)"**
  everywhere. The only category marked on the map is **"sem candeeiros públicos próximos"**: mean distance from the
  segment to the nearest CML public lamp above **60 m** (configurable). Everything else is left unmarked. The words
  "dark streets" / "ruas escuras" / "weakly lit" are no longer used in the interface or the demonstration view.
- Proposal 2 (squares and pedestrian streets at 40 m) is **not** applied: it was derived from the second sample.
- Proposal 3 (longest gap between lamps along the street) is computed for the third sample as an exploratory analysis
  only; no decision is taken with it.

### Third validation: protocol and acceptance criterion (written before the sample was drawn)

- **Sample**: 40 new named street segments (setting *street*, inside the municipality, at least 40 m long, lighting
  inventory available, not closed at night), none of them in the first or second sample (by street name), stratified by
  the mean distance to the nearest CML lamp: **15 above 60 m, 15 between 20 and 60 m, 10 below 20 m**, spread over
  parishes and road classes, in random order. Drawn by `scripts/make_validation_sample.py` with a fixed seed.
- **Blind**: the sheet (`validation_sample_3.xlsx`) shows name, parish, road class, coordinates, Street View and map
  links, and a drop-down for `verified_lit`; it does not show the distance, the stratum or the category. The key
  (`validation_sample_3_key.csv`) is a separate file, not to be opened before the check is finished.
- **Answers** as in the second check: *sim* = regular lamps; *poucos* = not enough light for someone on foot, judged on
  the sidewalk, not the carriageway; *não* = no lamps; *sem imagem* = no Street View (not evaluable).
- **Acceptance criterion** for the category "sem candeeiros públicos próximos": among the evaluable streets of the
  stratum above 60 m, **at least 80%** checked *poucos* or *não*. If fewer than 12 of the 15 are evaluable, the result is
  reported as inconclusive rather than accepted. The other two strata are reported (share *poucos*/*não* in each) but
  do not decide the acceptance.
- **Exploratory only**: for each street, the longest gap between consecutive CML lamps within 20 m of the segment,
  projected onto it (including the gaps to both ends), stored in the key file; its relation to the answers is
  described, nothing is decided with it.
- If accepted, the note "indicador em validação" is replaced by the measured share; if not, the note stays and the
  category is not presented as validated.

### Indicator as applied (2026-11-26) and the third sample

- Category "sem candeeiros públicos próximos" (> 60 m) in Lisbon: **103.8 km of streets (4% of 2,602 km)** and 96.0 km
  of paths in parks, gardens and woodland; 118 km of streets unavailable (lighting mask) and 40.7 km not applicable
  (cemeteries). Column `no_lamps_nearby` of the scored segments; API `GET /api/lighting/far`; config
  `scoring.lamp_distance_indicator`. The earlier column `weak_lighting`, its class rule and the term "weakly lit" are
  gone from the code, the interface and the generated reports (sections 11–13 keep the history).
- Third sample drawn after this protocol was committed: `validation_sample_3.xlsx` (seed 33), 40 streets — 15 above
  60 m (61–266 m), 15 between 20 and 60 m (20–55 m), 10 below 20 m (5–19 m) — from 23 parishes and 12 road classes
  (residential 9, service 6, footway 4, primary, secondary, tertiary, pedestrian and living street 3 each, path and
  unclassified 2 each, steps and trunk 1 each); no street name from the first two samples. Key:
  `validation_sample_3_key.csv` (stratum, distance, category, and the exploratory longest gap between lamps).
- Monsanto ways alongside the A5 (Pista do Penedo, Pista Alto da Vinha, Estrada do Outeiro-Sul): kept in the network
  pending the user's decision.

### Phase 5 prepared (runs after the third check)

`parish_sensitivity` (config): 100 local pairs (500–2000 m) per parish, default weights, λ 1 and 2, in two versions of
perceived safety — **com iluminação** (night scoring, with the CML lighting variables) and **sem iluminação** (day
scoring, which leaves them out) — plus the correlation between data completeness and score gain by parish (decision of
2026-11-18). Outputs: `data/lisboa/processed/parish_sensitivity.csv`, `documentation/lisboa/parish_sensitivity_summary.md`.

## 15. Third validation (blind, stratified): inconclusive — the category is withdrawn (2026-11-26)

The user checked the 40 streets of `validation_sample_3.xlsx` without opening the key; *sem imagem* = not evaluable.
Scored with `scripts/score_stratified_sample.py` against the criterion of section 14, written before the sample was
drawn (details per street in `documentation/lisboa/validation_sample_3_result.md`):

| Stratum (mean distance to the nearest CML lamp) | Drawn | Evaluable | Checked weak (poucos / não) | Checked lit (sim) | Share weak |
|---|---:|---:|---:|---:|---:|
| > 60 m (the category) | 15 | 11 | 5 (3 / 2) | 6 | 45% |
| 20–60 m | 15 | 15 | 8 (5 / 3) | 7 | 53% |
| < 20 m | 10 | 10 | 5 (4 / 1) | 5 | 50% |

**Result: inconclusive** under the criterion: only 11 of the 15 streets above 60 m were evaluable (minimum 12). It
could not have passed in any case: even if the 4 streets without imagery were all weak, the share would be 9/15 (60%),
below the 80% required. 95% interval for the evaluable share: 21–72%.

The checked share of weak streets is about the same in every stratum (45–53%): in this sample the mean distance to
the nearest CML lamp carries no information on whether the sidewalk is lit (rank correlation 0.07, n = 36). The notes
point to the causes already seen: docks, marinas and the airport with non-municipal lighting (Doca de Alcântara, Cais
do Gás, Rua B in Olivais), new streets missing from the 2020 inventory (Rua Maria José Nogueira Pinto), and wide roads
whose lamps in the median light the carriageway but not the sidewalk (Avenida de Ceuta 11 m, Rua do Brasil 39 m, Eixo
Central 69 m).

**Exploratory, no decision taken (proposal 3).** Median longest gap between CML lamps along the segment: checked weak
88 m, checked lit 50 m (n = 18 each); by stratum, weak vs lit: > 60 m 118 vs 52 m, 20–60 m 91 vs 56 m, < 20 m 34 vs
33 m. Rank correlation with being checked weak 0.15; within the ≤ 60 m strata the difference is not distinguishable
from chance (Mann–Whitney p = 0.61). Any use of this measure would need its own protocol and sample.

**Consequence (decision of 2026-11-26, set before the result):** the category "sem candeeiros públicos próximos"
leaves the map. The indicator "distância à iluminação pública (inventário CML 2020)" stays only as a description of
the data (distance values per segment and per parish), with the note **"não validado"**. The lighting variables keep
their place in the perceived-safety score; Phase 5 reports the results with and without them.

Summary of the three checks: first (20 flagged streets, 14 evaluable) 9 lit; second (blind, 30) agreement 57%;
third (blind, 40, stratified) no difference between distance strata.

### Interface after the withdrawal

The lighting view no longer draws any street. It shows the indicator's name, the note "não validado", a short
explanation and, by parish, the length-weighted median distance of the streets to the nearest CML lamp and the share
of street length with lamp data (description only). `scoring.lamp_distance_indicator.show_category: false`; the API
answers 404 on `/api/lighting/far`. Each segment's distance stays visible with *Inspect segments*.

### Network decisions of 2026-11-26 (after the third check)

- Excluded by manual rules: **Estrada do Outeiro-Sul** (Monsanto, a motorway road; 1.7 km directed) and **Rotunda
  República da Colômbia** (Parque das Nações; roundabout carriageway with no pedestrian access, sidewalks mapped
  separately; 0.45 km directed). Kept after checking: Pista do Penedo (dirt track, `foot=yes`) and Pista Alto da Vinha
  (paved, walkable).
- The roundabout case is common: 491 roundabout segments of primary, secondary, tertiary or trunk roads (10.9 km) have
  no `foot` or `sidewalk` tag. They are **not** excluded automatically, because some are squares where people walk (e.g.
  Praça Baden Powell); a rule would need a check like the ones above.
- Network now 68,114 nodes and 179,246 directed edges (276 directed edges removed by the pedestrian exclusions, 66
  more outside the largest component).

## 16. v0.2 Phase 5: where does SafePath make a difference? (2026-11-26)

`scripts/parish_sensitivity.py`, full table in `documentation/lisboa/parish_sensitivity_summary.md`, data in
`data/lisboa/processed/parish_sensitivity.csv`. 100 local pairs per parish (network nodes ≥ 30 m inside the parish,
500–2000 m apart), default weights, λ 1 and 2, two versions of perceived safety: **com iluminação** (night scoring,
with the CML lighting variables) and **sem iluminação** (day scoring, without them). 9,476 route pairs, 9.4 min, peak
647 MB. At night a few pairs fall away where an end lies in a cemetery or reaches the network only through one
(Penha de França 72, Estrela 83, Carnide 86, Benfica 98, Olivais 99 pairs).

**Whole city (λ = 1):** the best-score route follows a different corridor in 24% (com) / 26% (sem) of the pairs and is
presented as an alternative (gain ≥ 2) in 18% / 19%; the median gain there is +3.1 / +3.5 points, 90th percentile of
all gains +3.8 / +4.5, median detour 1.01. With λ = 2: presented 28% / 28%, median gain +3.4 / +3.8, detour 1.02. The
v0.1 result for Areeiro (gains of about +3 to +4) holds for the city.

**By parish (λ = 1, com iluminação), share of pairs with an alternative presented:** most in Parque das Nações and
Santo António (32%), Ajuda and Areeiro (29%), Belém (27%); least in Alcântara (5%), São Vicente (7%), Misericórdia,
São Domingos de Benfica and Lumiar (8%), Olivais (9%). In the presented alternatives the gain comes mostly from
comfort (median +10 points: trees and parks) and perceived safety (+4), then road safety (+3); accessibility hardly
changes (+0.3).

**With and without lighting.** For the city the two versions give almost the same shares, but by parish they diverge:
without the lighting variables fewer alternatives appear in Ajuda (29% → 16%), Santa Clara (17% → 7%), Marvila
(18% → 9%) and Beato (11% → 5%), and more in Avenidas Novas (18% → 31%), Alvalade (18% → 30%) and Alcântara (5% → 16%).
Since the lamp-distance measure was not validated (section 15), parish results that change this much between the two
versions rest on unvalidated data and should be read with the "sem iluminação" version alongside.

**Completeness and gain.** Across the 24 parishes the share of presented alternatives rises with data completeness:
Spearman ρ +0.39 (p 0.06) com / +0.62 (p < 0.01) sem at λ = 1, +0.53 / +0.72 at λ = 2; with accessibility completeness
+0.30 / +0.58. Across route pairs the relation is weak (ρ +0.07 to +0.13). So part of the low gains in the parishes
with less complete data (Carnide, Santa Clara, Olivais, Alcântara, São Domingos de Benfica, 82–84%) plausibly comes
from missing data (unscored variables flatten the differences between streets), not only from homogeneous streets.
Caveats: completeness varies little between parishes (82–94%), the central parishes are also the most varied in
street form, and a correlation across 24 parishes cannot separate the two explanations.

## 17. Lighting out of the default score; main result of v0.2 (2026-11-26)

### Decision

Three manual checks (90 streets, sections 13–15) found that the distance to the CML lamps does not distinguish dark
from lit sidewalks (about 50% weak in every distance stratum of the third check). From v0.2 the **lighting variables
have weight 0 in perceived safety, day and night** (`scoring.variable_weights`); a variable with weight 0 is not used
and does not count in completeness. Perceived safety is now the commercial-activity proxy only (shops, cafés and
similar within 75 m, OSM). The v0.1 lighting weights survive only as an **experimental variant** (columns `*_lit`,
`scoring.experimental_variable_weights`), used in the sensitivity analysis below; in the interface the lighting layer
is experimental, hidden unless "Show experimental layers" is ticked, and carries the note "não validado". The
`areeiro` profile keeps the v0.1 weights so that the v0.1 regression still holds.

Lisbon with the default scoring: overall 64.6 (length-weighted mean, default dimension weights), completeness 87%;
perceived safety 46.9 (completeness 100%), accessibility 94.7 (71%), road safety 75.9 (83%), comfort 30.7 (97%).

### Per-parish sensitivity, main result (default scoring, no lighting)

`documentation/lisboa/parish_sensitivity_summary.md` (rerun 2026-11-26, 9,352 route pairs, 9.5 min). Main version:
default scoring at night (no lighting); sensitivity version: the experimental variant with lighting.

- **Whole city, λ = 1:** best-score route in a different corridor in 26% of the local pairs, presented as an
  alternative (gain ≥ 2) in **19%**, median gain there **+3.5** points (0–100), 90th percentile of all gains +4.4,
  median detour 1.01. λ = 2: presented 28%, median gain +3.9, detour 1.02. With lighting (sensitivity): 18% / +3.1
  (λ = 1), 28% / +3.4 (λ = 2).
- **By parish (λ = 1):** most alternatives in Parque das Nações (35%), Santo António (33%), Areeiro and Avenidas Novas
  (31%), Alvalade (30%); fewest in Beato (5%), Santa Clara (7%), Marvila and Olivais (9%), São Domingos de Benfica
  (11%). Several parishes change a lot when lighting is added (Avenidas Novas 31% → 18%, Alvalade 30% → 18%, Ajuda
  16% → 29%, Santa Clara 7% → 17%): those differences rest on the unvalidated lighting data.
- **Where the gain comes from (λ = 1, presented alternatives, n = 438):** share of the overall gain (dimension
  weight × mean dimension gain): **perceived safety, i.e. the commercial-activity proxy, 58%**; **comfort (trees and
  parks) 25%**; road safety 13%; accessibility 4%. Median gains by dimension: perceived safety +7.2, comfort +7.3,
  road safety +2.4, accessibility +0.3. Comfort and perceived safety gain about the same points, but perceived safety
  weighs more (35% against 15%).

### Main result (stated plainly)

With the open data available today, a score-based route in Lisbon improves the overall score by **about 3–4 points out
of 100** when it takes a different street, and does so for about **one local trip in five**, with detours of 1–2%.
The gain comes mainly from **busier streets** (the commercial-activity proxy, OSM, standing in for perceived safety)
and from **trees and parks** (comfort: CML tree inventory, accessed 2026-11-18, layer edited 2026-11-13; OSM parks).
Accessibility contributes little, because the OSM tags that would separate streets (surface, kerbs, widths, sidewalk
presence) are sparse. **Public lighting could not be validated** and is not used: the 2020 CML inventory does not tell
how much light reaches the sidewalk. Perceived safety as scored here is therefore a proxy of street activity, not a
measure of how safe people feel.

### Limitations added in v0.2

- **Completeness and gain (OSM mapping).** Across the 24 parishes, the share of trips with an alternative rises with
  data completeness (Spearman ρ +0.61 at λ = 1 and +0.70 at λ = 2, p < 0.01; with accessibility completeness +0.57 /
  +0.68). Part of the differences between parishes therefore reflects how thoroughly OSM is mapped there, not only how
  different the streets are. Completeness varies little (82–94%) and the most complete parishes are also central and
  varied, so the two causes cannot be separated with these data.
- **Roundabouts without tags.** 491 roundabout segments of primary, secondary, tertiary or trunk roads (10.9 km) carry
  no `foot` or `sidewalk` tag and stay in the walking network, although at many of them pedestrians use separately
  mapped sidewalks; one (Rotunda República da Colômbia) was excluded after a manual check. No general rule was added.
- **Lighting**: not validated (sections 13–15); kept only as an experimental layer and a sensitivity variant.
- Areas closed at night (cemeteries), the lighting mask and the pedestrian exclusions depend on OSM tags and on manual
  entries checked in Street View; other such places may remain.

## 18. Night activity (experimental) and the Lisbon perception survey (2026-11-26)

### Night activity — experimental variant, not in the default score

OSM `opening_hours` (extract of 2026-11-18) cover 31.8% of the 10,983 commercial-activity points in the municipality
(shops 29%, restaurants 33%, bars 31%, banks 66%), unevenly by parish (Benfica 15% to Arroios 52%); only 615 carry a
check date. Where parsed, the share open at 22:00 on a weekday is set mainly by the type: bars 90%, fast food 82%,
pubs 79%, restaurants 74%, cafés 21%, shops 9%, banks 1%. Decision (user, 2026-11-26): a **night activity by type,
corrected by the opening hours where they exist** — bars, pubs, restaurants, fast food and food courts count unless
their hours say closed at 22:00 on weekdays; other activity points count only if their hours say open then
(`proxies.night_activity`, `backend/app/scoring/night_activity.py`). Measured like the current activity (points within
75 m). It is the experimental variant `nightact` (`scoring.experimental_variants`; columns `*_nightact`): weight 0 by
default, **not used by the app's scores or routes**, only for sensitivity analyses and the survey key. Mean count near
a segment: 1.7 points at night against 5.7 for the current activity.

### Survey: deferred to the end of v0.3 (decision of 2026-11-26)

**Status: adiado para o fim da v0.3.** No response was collected. The generated files (20 pairs, images, key) were
deleted; when the survey resumes, the pairs are generated again with the v0.3 scoring (`scripts/export_survey_lisboa.py`)
and the images drawn over the DGT 2025 orthophotos (`scripts/render_survey_images.py`; one WMS request per image),
with these adjustments: title "Percurso N", route ends exactly on the start and end markers, thick lines with a white
outline (equal width for A and B, alternating colours where they coincide), street names with a white halo kept off
the routes, scale bar and the attribution "Ortofotos 2025 © DGT, CC BY 4.0". The selection rules and the analysis plan
below stay as written and apply to the regenerated pairs.

A check before deleting: the sharp turn of route B in pair 1 (down through the park towards the motorway overpass and
back up) is not an out-and-back. It is a switchback mapped in OSM: the node at the bottom of a 35 m flight of steps
connects only those steps and a 45 m path climbing back; the route stretch (121.0 m) equals the shortest path between
its two ends. No routing defect, no routes affected. (Two zero-length pieces at the route ends are the joins of the
start and end points to their nodes.)

### Survey as generated on 2026-11-26 (files deleted; kept for the record)

`scripts/export_survey_lisboa.py` (seed 2026) → `documentation/lisboa/inquerito/`. Local trips in 20 parishes (one pair
per parish; 500–2000 m between network nodes inside the parish), v0.2 configuration (default weights, night, lighting
weight 0, λ = `survey.selection_lambda` 2): shortest route vs best-score route, kept only with mutual overlap below 60%
(median 12%, max 59%) and a gain of at least +3 (median +5.7, range +3.4 to +16.4); detour median 3% (max 10%),
shortest route median 1.2 km. **8 of the 20 pairs are discordant**: the current activity and the night activity disagree
on which route is better (route means, each difference ≥ 0.5 points); the best-score route has more current activity in
19 pairs and more night activity in 12. A/B order random and balanced (shortest = A in 10 pairs). Examined 1,440
candidate trips: 1,102 rejected for overlap, 55 for gain, 32 without route; 251 qualified, 23 of them discordant.
Images: the two routes with equal width (A blue, B orange; where they coincide, alternating colours), start and end,
a 200/500 m scale, over a light basemap drawn from OSM data (the app's OpenFreeMap tiles may not be fetched by
scripts). The key (`chave.csv`) is kept apart from what participants see.

### Analysis plan (written before any response is collected; applies when the survey resumes)

- **Question** (one per pair, with the image and each route's distance and walking time): "Imagine que faz este
  percurso a pé, sozinho(a), às 22h de um dia útil. Qual das rotas escolheria?" — *Rota A* / *Rota B* / *Indiferente*.
  Optional per respondent: age band, gender, how often they walk at night in Lisbon, and whether they know each area.
- **Exclusions:** respondents who answer fewer than 10 pairs. *Indiferente* answers are reported (share) and left out
  of the choice analyses.
- **Primary outcome:** share of choices for the best-score route. Test: mixed-effects logistic regression of choosing
  the best-score route, intercept only, random intercepts for respondent and pair; two-sided, α = 0.05. Reported with
  the raw share and a 95% interval from a bootstrap over respondents. H0: 50%.
- **Current vs night activity as predictors:** (a) in the 8 discordant pairs, share of choices for the route the night
  activity favours, tested against 50% with the same model; (b) on all 20 pairs, two logistic mixed models of choosing
  route A, one with the difference in current activity (A − B) and one with the difference in night activity, each with
  the difference in length as covariate and the same random effects; compared by AIC (difference ≥ 2 taken as support),
  odds ratios per 10 points with 95% intervals. Secondary: the same model with the differences in each scored dimension.
- **Sample:** target at least 40 respondents. With 8 discordant pairs the activity comparison has limited power; a
  null result there will be reported as inconclusive, not as evidence that the two proxies are equivalent.
- **No changes in between:** routes, weights and variants stay as exported until the analysis is done; all results are
  reported, whatever their direction. Any analysis not listed here will be labelled exploratory.

## 19. Slope (v0.3 Phase 2, 2026-11-27)

### Data and computation

Terrain heights from the DGT LiDAR 2024 terrain model, MDT 2 m (CC BY 4.0; 140 tiles of 1 km covering 100% of the
walking network area; `data_sources.md`). The 50 cm model was tested in the steepest parishes and differs from the 2 m
one by at most 1 grade point on 92% of the edges, so it is not used (Phase 1).

`scripts/calculate_slopes.py` (`backend/app/scoring/slopes.py`), for every **directed** edge u → v:

- **grade_pct, signed, in the direction of travel** (positive = uphill): (height(v) − height(u)) / length, heights
  bilinear on the MDT at the nodes. The reverse edge of a two-way segment has the opposite sign. Edges shorter than
  10 m use a 10 m baseline centred on the edge midpoint along its direction (over a few metres a 2 m model is noise:
  the large 2 m vs 50 cm differences of Phase 1 were all on edges under 20 m).
- **Bridges and tunnels** (`bridge=*`, `tunnel=*` except `building_passage`; 2280 directed edges): the MDT gives the
  ground, not the deck or the tunnel floor. Node heights along a structure are interpolated from the nodes where it
  meets ground edges (inverse network distance to the two nearest), and the grade follows from them; labelled
  *estimated*. No structure lacked a ground node.
- **grade_max10_pct**: the steepest 10 m window along the edge (shown in the segment panel, not scored).

Result: 179 230 of 179 246 directed edges have a grade (16 without: zero-length or degenerate edges); 24% of the
network length has a grade of 5% or more; about 30 s for Lisbon.

### Score: limits of DL 163/2006

Decreto-Lei n.º 163/2006 (8 August), Anexo, read in the official text (Diário da República, 1.ª série, n.º 152,
pp. 5670–5689):

- 1.1.4: accessible pedestrian paths in the public way must meet chapter 4.
- **4.7.5**: "A inclinação dos pisos e dos seus revestimentos deve ser: 1) Inferior a 5% na direcção do percurso, com
  excepção das rampas; 2) Não superior a 2% na direcção transversal ao percurso."
- **4.7.6**: "Os troços de percursos pedonais com inclinação igual ou superior a 5% devem ser considerados rampas e
  satisfazer o especificado na secção 2.5."
- **2.5.1** (ramps): "1) Ter uma inclinação não superior a 6%, vencer um desnível não superior a 0,6 m e ter uma
  projecção horizontal não superior a 10 m; 2) Ter uma inclinação não superior a 8%, vencer um desnível não superior a
  0,4 m e ter uma projecção horizontal não superior a 5 m" (or interpolated values).
- **2.5.2**: in alterations of existing buildings only, 10% (≤ 0.2 m, ≤ 2 m) or 12% (≤ 0.1 m, ≤ 0.83 m).

**Amendments (checked 2026-11-27).** The decree was amended five times; none of the texts read touches sections 1.1,
1.5, 2.5 or 4.7 of the Anexo, so the limits above are those in force:

| Act | What it changes in DL 163/2006 | Read in |
|---|---|---|
| DL 136/2014, 9 Sept. (1st) | article 3.º | text of its article 5.º (informador.pt copy of the act) |
| DL 125/2017, 4 Oct. (2nd) | articles 4.º, 10.º, 12.º, 21.º, 22.º | text of its article 2.º (informador.pt copy) |
| DL 95/2019, 18 July (3rd) | article 2.º; adds article 9.º-A (existing housing) | LNEC summaries of the act (secondary) |
| DL 10/2024, 8 Jan. (4th, "Simplex urbanístico") | Anexo point 3.3.4 (housing buildings, chapter 3), per secondary sources | secondary sources only |
| Lei 44/2026, 10 Aug. (5th) | articles 12.º and 21.º | official text (Diário da República, 1.ª série, n.º 153) |

The consolidated text on diariodarepublica.pt (`legislacao-consolidada/decreto-lei/2006-108253479`) could not be read
by script (the page needs JavaScript), and the original texts of DL 95/2019 and DL 10/2024 were not read: their
effect on the Anexo comes from secondary sources. A revision of the decree and its technical norms was under
preparation (working group created in October 2023); if it is published, these limits must be checked again.

A street segment is much longer than the ramps of 2.5, so the variable **slope** (accessibility) scores the unsigned
mean grade with `normalization.slope_grade_pct`: below 5% → 100 (4.7.5); 6% → 70; 8% → 40; 12% and steeper → 0
(linear in between). 5, 6, 8 and 12% come from the decree; the scores at those points are a choice. Steps are *not
applicable* (the steps variable scores them). The weight is configurable (`variable_weights.accessibility.slope`,
default 0.25, the same as surface and steps; `areeiro` keeps 0 so the v0.1 regression holds). The walking score is
symmetric (uphill and downhill count the same, as for a wheelchair or a pram both are hard); the signed grade per
direction is stored in the `directed` layer (`grade_pct`) for the cycling mode.

### Validation

No blind Street View sample (360° images do not show inclination). Three checks
(`documentation/lisboa/v03_slope_validation.md`, `scripts/validate_slopes.py`):

1. **Independent source: CML street slopes ("Mob_declives")**, from the CML 2012 altimetry (22 098 road lines,
   1642 km; CC0 per the item). Each CML line was re-measured on the MDT along its own geometry with the CML definition
   ((max − min height) / length). Top heights: LiDAR − CML median −0.05 m. Slopes: median difference −0.06 points;
   within 2 points for 87% of the lines and 92% of the length; same DL band (< 5 / 5–8 / 8–12 / ≥ 12 %) for 92% of the
   length (Spearman ρ 0.85). Agreement grows with length (same band: 79% under 20 m, 94% from 100 m). Lowest in Santa
   Maria Maior and Santa Clara (same band 80% and 79%). The 905 lines ≥ 20 m that differ by 4 points or more (3% of
   the length) were not inspected one by one; the largest are short lines (21–72 m) whose names suggest a level change
   next to them: stairs and passages (Travessa das Fontaínhas, Escadinhas da Oliveira) and streets beside viaducts or
   ramps (Avenida General Norton de Matos, Calçada de Carriche); works since 2012 are another possible cause. Neither
   source is ground truth; the field sample decides.
2. **Funiculars** (published values): Calçada da Glória 17.9% by LiDAR (CML 18.0%) against 17.7% published (Carris
   technical sheet cited by Wikipedia; 275 m). Calçada do Lavra 21.0% on the 83 m mapped as a road (CML 22.2% over
   198 m) against 22.9% (SIPA; Costa 2008). Rua da Bica de Duarte Belo 13.6% against 11.8% (SIPA via Wikipedia, whose
   length, 245 m, disagrees with pt.wikipedia's 283 m: an uncertain reference).
3. **Field sample (pending)**: 15 streets (5 flat < 2%, 5 medium 4–8%, 5 steep ≥ 10%; one per parish; uniform
   grade; ≥ 40 m), blind (`slope_field_sample.xlsx`, key `slope_field_sample_key.csv`), measured by the user with a
   phone inclinometer: three points per street, two readings per point with the phone turned 180° (cancels the
   sensor offset), on a ruler ≥ 30 cm along the kerb. Acceptance, fixed before measuring: |LiDAR − field| ≤ 2 points
   on at least 80% of the evaluable streets, no steep street measured under 8% and no flat street over 5%. The field
   check is optional and does not block the project (decision 2026-11-27): the user measures the streets when passing
   by.

**Status of the slope variable: validated against the CML altimetry (92% of the length in the same class) and the
funiculars; field validation pending.**

### Effect (before / after, same pairs)

`scripts/compare_slope_effect.py` → `documentation/lisboa/v03_slope_effect.md`. Same 100 local pairs per parish as
the v0.2 main result (seed 42), night, default weights, slope weight 0.25:

- λ = 1: alternatives presented 18.7% → 19.4% of the trips; median gain of the presented alternatives +4.7 → +4.7;
  median detour 1.01 → 1.02. The best-score route changes in 8% of the pairs (13% at λ = 2).
- Share of the gain by dimension (presented pairs, λ = 1): accessibility 4% → 9%; perceived safety 58% → 55%; comfort
  25% → 24%; road safety 13% → 12%. Perceived safety (the commercial-activity proxy) still dominates.
- By parish the largest increases are in the hilly ones: São Vicente 12% → 18% presented, Santa Clara 7% → 10%,
  Misericórdia, Belém and Penha de França +3 points (at λ = 2: Ajuda 24% → 35%, Penha de França and Santa Maria
  Maior +5). Some fall (Estrela 29% → 25%, Carnide 21% → 17%, Beato 5% → 2%), probably where the slope is the same on both
  routes or the shortest route was already the flatter one, so the alternative loses its margin (not checked pair by pair).
- Segment scores: accessibility falls by 10 points or more on 14% of the network length; mean accessibility falls
  most in São Vicente (91.1 → 84.6), Ajuda, Alcântara and Campolide (about −5), and hardly changes in Alvalade, Areeiro
  and Parque das Nações. Overall score: −1 to −2 points in the hilly parishes.

## 20. Travel modes in the core (v0.3 Phase 3, 2026-11-27)

Preparation for the cycling mode, with no change in behaviour. `safepath_core.modes` defines a **mode** as its
dimensions and their variables, the column holding each normalized variable, and the routes it offers besides the
shortest one. Each mode has its **own network**: a `Graph` is built for one mode and carries it; scoring
(`score_network`, `aggregate`) and routing (`compute_routes`, `route_scores`) read the mode's dimensions from the
parameters or the graph instead of a fixed list. The routing engine is shared (cost = length × (1 + λ(1 − S/100)),
detour limit, score guard, overlap). Configuration: `modes` in `config/base.yaml` (`default: walk`, `enabled: [walk]`,
`overrides`); the existing sections stay the walking mode's, and another mode's `overrides` are deep-merged over
them. The API takes an optional `mode` (default `walk`; a mode that is not enabled or not loaded is refused with
400) and returns it; `/api/config` lists the available modes.

Check that nothing changed (Lisbon, real data): 300 random trips (day and night, with and without step-free) computed
with the Phase 2 code and with the new code gave identical routes (edges, lengths, λ used), scores and warnings, and
rescoring the whole network gave identical values in all 112 columns of the `directed` layer.

## 21. Cycling mode (v0.3 Phase 4, 2026-11-29) — NÃO VALIDADO

Every result of the cycling mode is labelled *não validado*: the network rules, the classes, the scores, the weights
and the speeds are illustrative starting values (decisions of the user, 2026-11-27 and 2026-11-29). A perception
survey with cyclists is planned for a later version (roadmap).

### Network (`scripts/build_bike_network.py`)

From OSM (Overpass via OSMnx, network area, downloaded 2026-11-27), unsimplified, one-way streets respected
(OSMnx `bike`: `oneway`, `oneway=-1`, roundabouts). The query leaves out steps, motorways, platforms, corridors and
`bicycle=no|use_sidepath`. Then, on each OSM way:

- excluded: "vias rápidas" (`trunk`, `motorway` and their links, `motorroad=yes`); road tunnels of motor-traffic
  classes without explicit bicycle access (as in the walking network); `access=no|private` without bicycle access;
- pedestrian and off-road ways (`footway`, `pedestrian`, `path`, `track`) only with `bicycle=yes|designated|
  permissive|dismount`, or when they lie on a shared line of the CML cycling network ("Percurso Ciclopedonal",
  "Trilho", "Zona de Coexistência": ≥ 50% of the edge within 8 m and parallel within 30°) and are not a sidewalk or a
  crossing (`footway=sidewalk|crossing`): a sidewalk beside a CML track runs parallel to it but is not open to
  bicycles. Monsanto trails therefore enter only with bicycle access in OSM or on a CML "Trilho";
- `bicycle=dismount`: kept and flagged (walking with the bicycle, below).

After simplification and the largest component, one-way edges get the reverse edge where contraflow is allowed:
`oneway:bicycle=no` or `cycleway*=opposite*` in OSM (66 edges), or a CML "Contrassentido" line along it (63).

Result (Lisbon): 50 801 directed edges, 2967 km (both directions counted): residential 1196 km, service 621,
tertiary 255, cycleway 234, footway with bicycle access 153, primary 149, secondary 129, track 54, path 50.
Removed by the rules: 201 543 directed edges of the raw download, mostly footways without bicycle access.
Slopes: the same method as walking (section 19), per directed edge (`scripts/calculate_slopes.py --mode bike`).

### Criteria (`safepath_core/cycling.py`, mode `BIKE`)

| Dimension (weight) | Variables | Rule |
|---|---|---|
| Cycling infrastructure (30) | cycle_infrastructure | Best class found on the edge, OSM and CML combined: segregated 100 (OSM `highway=cycleway`, `cycleway*=track`, designated path with `segregated=yes`; CML "Pista Ciclável") > shared path 85 (path or footway with bicycle access; CML "Percurso Ciclopedonal", "Trilho") > painted lane 75 (`cycleway*=lane`; CML "Faixa Ciclável", "Contrassentido") > calm shared street 55 (CML "30+Bici", "Zona de Coexistência"; `living_street`; `shared_lane`; **observed** `maxspeed` ≤ 30) > bus lane open to bicycles 45 > road with traffic and nothing 20; walking with the bicycle 30. **Minor street with nothing for bicycles and no tagged speed limit**
(`residential`, `service`; added 2026-11-29) → "rua residencial (estimada)" 40, labelled *estimated*; main roads
(`primary`, `secondary`, `tertiary`…) without infrastructure stay "road with traffic" 20; `living_street` stays calm
(the tag itself means a 20 km/h coexistence zone; confirmed by the user on 2026-11-29). CML tracks and shared paths are credited only to non-road edges (a road beside a separate track does not get the track's class). An edge with no infrastructure is *observed* inside the municipality (the CML inventory covers it) and *estimated* outside |
| Road safety (25) | traffic_exposure 0.5, maxspeed 0.35, lanes 0.15 | As in the walking mode for roads (class, speed limit observed or class median, lanes); off-road ways 100 / not applicable. Higher dimension weight than walking (25 against 20) |
| Slope (30) | directional_slope | Signed grade in the direction of travel. Uphill: 0% → 100, 3% → 85, 6% → 45, 8% → 20, 12% → 0 (little up to 3%, a lot from 6–8%). Downhill: 100 up to 6%, 8% → 80, 12% → 40, 20% → 0 (risk only on steep descents) |
| Surface (15) | riding_surface | OSM `surface`: asphalt/concrete 100, paving stones 70, compacted 65, fine gravel 60, dirt/earth/ground/gravel/unpaved 45 (medium), grass 30, sett/cobblestone ("paralelepípedo", calçada) 20, unhewn cobblestone 15. Tram rails (OSM `railway=tram`) within 3 m along ≥ 30% of the edge cap the score at 15 |
| Perceived safety (0) | lamp_distance, lamp_density (weight 0) | Lighting not validated (sections 15–17), as in the walking mode |

No sidewalk inheritance (a walking rule). Detour limit 1.3 (walking 1.4). **λ = 2 by default for cycling**
(walking keeps 1; decision of 2026-11-29, an illustrative value): in the diagnostic below the best-score route takes
another corridor in 72% of the trips at λ 2 against 46% at λ 1, with a median detour of 1.08 (1.04 at λ 1) and the
detour limit binding in 1% of the trips. The routing engine is the walking one
(cost = length × (1 + λ(1 − S/100)), detour limit by halving λ, score guard). The cycling mode offers the shortest
and the best-score routes (no "most accessible").

**Travel time and walking with the bicycle.** Speed per edge: 15 km/h on the flat, × (1 − 0.08 × uphill grade %)
(3% → 11.4 km/h, 6% → 7.8, 8% → 5.4), never below 4 km/h; × 0.75 on setts/cobblestones/calçada and × 0.8 on
unpaved surfaces; descents are not faster. `bicycle=dismount`: 5 km/h and the edge's cost in the best-score route
× 2 (`route_penalty`); the shortest route stays the shortest by length. Route time = Σ length / speed
(`safepath_core.routing.travel_time_min`).

### Network scored (Lisbon)

Infrastructure by length (directed, both directions counted): segregated 242 km, shared path 273, painted lane 24,
calm shared street 177, bus lane 0.1, minor street (estimated) 1645, road with traffic 602, walking with the
bicycle 4. A first version took the class-median speed limit to call a
street calm and labelled 1864 km "calm": calm streets now need an observed limit or a calm-street sign/tag. The CML
inventory adds a class OSM lacks on 15.6 km. Tram rails along 51.5 km. Surface known on 61% of the length.

### Diagnostic and tuning (2026-11-29)

The three named examples (below) kept the corridor of the shortest route, so a diagnostic was run before tuning
(`scripts/bike_diagnostic.py` → `documentation/lisboa/v03_bike_diagnostic.md`): 200 random pairs inside the
municipality, 1–6 km apart in a straight line (193 with a route), λ 1, 2, 4, detour limit 1.3. *Different corridor*:
mutual overlap ≤ 80% within 15 m (as in the walking mode).

| Version | λ | Different corridor | Median detour (different) | Median gain (different) | λ reduced |
|---|---:|---:|---:|---:|---:|
| Phase 4 classes, weights 30/30/20/20 | 1 / 2 / 4 | 50% / 71% / 81% | 1.04 / 1.09 / 1.12 | +20.5 / +22.3 / +22.3 | 0% / 2% / 9% |
| Phase 4 classes, weights 30/25/30/15 | 1 / 2 / 4 | 47% / 69% / 80% | 1.04 / 1.09 / 1.11 | +18.6 / +20.7 / +20.9 | 0% / 1% / 8% |
| + minor street (estimated), weights 30/30/20/20 | 1 / 2 / 4 | 48% / 71% / 81% | 1.04 / 1.08 / 1.12 | +19.8 / +21.5 / +21.8 | 0% / 2% / 8% |
| **+ minor street (estimated), weights 30/25/30/15 (adopted)** | 1 / 2 / 4 | **46% / 72% / 81%** | **1.04 / 1.08 / 1.11** | **+18.3 / +19.4 / +20.2** | 0% / 1% / 7% |

Weights: infrastructure / road safety / slope / surface (lighting 0). The diagnostic contradicts the impression
left by the three examples: already in Phase 4 the best-score route took another corridor in half of the random
trips at λ 1, with a small median detour (4%). The examples were trips along axes that already have cycle tracks.
The two changes move the aggregate little; they change *which* streets are preferred. In the adopted version, on
the trips with a different corridor (λ 1, 89 trips): the share of the route on main roads without infrastructure
falls from a median 62% to 18%, the share on protected or calm ways rises from 19% to 62%, and the climb is lower in
60% of them (median 68 → 63 m); λ 2 and 4 give more alternatives at slightly longer detours (median 1.08 and 1.11;
the detour limit binds in 1% and 7% of the trips). Median edge overall score by class (adopted weights): segregated
99, shared path 87, painted lane 78, calm street 76, minor street (estimated) 70, road with traffic 57.

### Examples (`scripts/bike_route_examples.py`, `documentation/lisboa/v03_bike_examples.md`, figures `bike_example_*.png`)

Best-score km and gain: before (Phase 4: weights 30/30/20/20, no minor-street class) → after (adopted). The other
columns are the adopted version, shortest → best score; "main road" = road with traffic and no infrastructure.

| Trip | λ | Best-score km (detour) | Gain | Climb shortest → best | Segregated + shared path km | Main road km | Setts km |
|---|---:|---|---|---|---|---|---|
| Baixa (Rossio) → Campo Grande | 1, 2 | 6.08 (1.00) → 6.08 (1.00) | +5.6 → +5.1 | 83 → 83 m | 3.6 → 4.3 (both) | 1.1 → 0.4 | 0.7 → 0.7 |
| Alcântara → Estrela | 1 | 2.69 (1.01) → 2.69 (1.01) | +3.7 → +3.4 | 73 → 77 m | 0 → 0.02 | 2.0 → 1.6 | 0.5 → 0.3 |
| Alcântara → Estrela | 2 | 2.69 (1.01) → **2.78 (1.04)** | +3.7 → **+7.1** | 73 → 86 m | 0 → 0 | 2.0 → **0.9** (1.7 km on minor streets) | 0.5 → 0.3 |
| Parque das Nações → Areeiro | 1 | 5.61 (1.03) → 5.59 (1.02) | +14.7 → +13.2 | 112 → 112 m | 1.2 → 3.0 | 4.1 → 2.4 | 0.2 → 0.2 |
| Parque das Nações → Areeiro | 2 | 5.61 (1.03) → 5.61 (1.03) | +14.7 → +13.6 | 112 → 113 m | 1.2 → 3.1 | 4.1 → 2.3 | 0.2 → 0.2 |
| Typical trip of the diagnostic (pair 193; after only) | 1 | 6.86 (1.03) | +18.7 | 102 → 115 m | 0.3 → 3.5 | 4.9 → 1.7 | 0.1 → 0.2 |
| Typical trip of the diagnostic (pair 193; after only) | 2 | 7.44 (1.12) | +26.1 | 102 → 75 m | 0.3 → 5.1 | 4.9 → 1.8 | 0.1 → 0.3 |

Baixa → Campo Grande and Parque das Nações → Areeiro keep their corridors: they already follow cycle tracks
(Avenida da República, Campo Grande; the track along Avenida de Berlim, Avenida Almirante Gago Coutinho), and the
best-score route only moves to the parallel track where the shortest uses the carriageway (Avenida Fontes Pereira de
Melo; Avenida de Berlim). Alcântara → Estrela at λ 2 now leaves Avenida Infante Santo for minor streets (main road
2.0 → 0.9 km) for 110 m more, at the cost of 13 m more climb. The typical trip of the diagnostic shows a real
alternative: at λ 1 it trades 3.1 km of main road for segregated track for 3% more distance; at λ 2 it takes a
longer (+12%) but flatter (−27 m) route. All values are those of an unvalidated model.

### Limitations

- Not validated: no survey with cyclists, no check of the classes on the ground.
- `cycleway:left|right` counts for both directions of a two-way street (the side is not matched to the direction).
- The calm-street class misses streets that are calm but have no tagged limit; 73% of the road length has an
  estimated speed limit (road-safety dimension).
- Bus lanes (`busway=lane`, 0.1 km found) are almost never tagged for bicycles in OSM Lisbon.
- The cycling mode is not in the API or the interface yet (Phase 5).

## 22. Cycling interface (v0.3 Phase 5, 2026-11-29) — NÃO VALIDADO

- **Mode switch.** Walking is always the default. A button with a bicycle icon, next to the walking one, recalculates
  the routes for cycling with the same origin and destination; pressing it again goes back to walking. The cycling
  mode shows the label "não validado" next to the switch and on every cycling route card. The walking score and
  lighting layers are hidden in cycling mode (they describe the walking network).
- **API.** `POST /api/routes/calculate` with `mode: "bike"` (default `walk`); the weights must be the mode's
  dimensions (walking weights in a cycling request, or the reverse, are refused with 400). Cycling defaults: weights
  30/25/30/15/0, λ 2, detour 1.3. `GET /api/bike/network`: the cycling infrastructure (segregated, shared path,
  painted lane, calm street), one feature per street piece with the best class of its two directions, simplified to
  1 m (6790 features, about 1.1 MB, built once). `/api/config` lists the modes with their dimensions, default weights,
  λ, detour limit and speed; the profile `lisboa` enables `walk` and `bike`, `areeiro` only `walk`.
- **Cycling route cards:** distance, time (speeds of section 21), climb, detour, km on a track, lane or calm street,
  km on main roads without infrastructure, km on calçada / setts or along tram rails, metres walking the bicycle (when
  any), overall score and the four scored dimensions. Lighting (weight 0) gets no slider and no "unavailable"
  warning. A best-score cycling route in the same corridor as the shortest one (within 15 m, e.g. the track beside
  the carriageway) is still shown as an alternative when it gains at least the minimum (2 points): for a cyclist the
  track and the carriageway are different ways; the walking rule is unchanged.
- **Elevation profile** of the selected route, in both modes: the terrain height at the start (DGT LiDAR MDT 2 m),
  then the signed grade of each edge integrated over its length (so bridges and tunnels follow the interpolated
  deck, section 19); at most 400 points; the vertical axis spans at least 20 m so that flat routes look flat.
- **Cycling network layer** (cycling mode, on by default, can be hidden): four classes with distinct colours
  (ColorBrewer Dark2, chosen not to clash with the blue and vermillion routes) and distinct line styles (solid, dashed,
  dotted), with a legend. Other streets are not drawn: they are not cycling infrastructure.
- **Weights.** The sliders show the dimensions of the active mode; each mode keeps its own weights while switching.
- **Phone.** Map on top, panel below (as before); the mode buttons are at least 44 px high.

Checks (`scripts/ui_check_bike.mjs`, headless Edge, no basemap tiles fetched), at 1400 × 900 and at 390 × 844
(phone): walking route Oriente → Areeiro, bicycle button, two cycling cards with the badge, cycling sliders (no
step-free option), 1342 / 1255 cycling-network lines drawn, the profile of the selected route, back to walking with
the same three walking cards; no console errors. The walking interface check (`scripts/ui_check.mjs`) gives the
same results as before. Walking routes identical on 300 Lisbon trips.

### Interface additions (2026-11-29)

- **Basemap.** The default theme is "Normal" (OpenFreeMap `liberty`); "Light" stays in the selector. **Satellite**
  is a hybrid map: the DGT 2025 orthophotos with only the label layers of the `liberty` style on top (street names,
  neighbourhoods and places, main points of interest and transit, water names, airport; no road shields, one-way
  arrows, polygons or lines), restyled as white text with a dark halo (`basemap.providers.satellite.labels_*`). The
  attribution lists both sources. If the label style cannot be read, the orthophotos are shown alone.
- **Linked elevation profile** (both modes): moving the pointer along the profile, or dragging a finger on a phone,
  shows a point on the selected route with the distance and altitude; moving the pointer over the selected route on
  the map shows the same point on the profile. Both labels use the distances of the profile (route length on the
  projected network).
- **Language selector (PT/EN): not done.** The route explanations, warnings and notes are generated in English by the
  API; translating only the interface would mix the two languages. Planned for v0.4 with the translation of the API
  texts (roadmap; decision 2026-11-30).
- **Cycling network layer off by default** (2026-11-30): the user turns it on in cycling mode.
- **Automatic day / night** (2026-11-30): the interface starts with "Night" between sunset and sunrise and "Day" in
  between, computed in the browser for the current date in Lisbon (Europe/Lisbon) and the centre of the study area
  (Almanac for Computers algorithm, official zenith 90.833°, about 1–2 min of error; Lisbon times computed: 30 Nov
  2026 sunrise 07:34, sunset 17:15; 21 Jun 06:11 / 21:04; 29 Mar, the day the clocks change, 07:26 / 19:56), re-evaluated
  every minute. A discreet note says it was chosen automatically, with the sunrise and sunset times; choosing Day or
  Night by hand stops the automatic choice until "Back to automatic". The API default (`scoring.default_period`,
  night) is unchanged for requests without a period.

Checks (`scripts/ui_check_bike.mjs` with a local copy of the `liberty` style; tiles never fetched), 1400 × 900 and
390 × 844: default theme Normal; profile hover → point and label on the map; finger drag on the profile → point on the
map, cleared when the finger lifts; pointer over the route → point on the profile; satellite: 15 label layers, no
non-label vector layer, white text with a dark halo, routes kept, attributions "Ortofotos 2025 © DGT…" and
"Etiquetas: OpenFreeMap…"; no console errors. Routes and scores unchanged (walking interface check identical; tests).

## 23. GIRA in the cycling mode (v0.3, decisions of 2026-11-30) — NÃO VALIDADO

A GIRA trip has three parts: walking from the origin to a station, riding a GIRA bicycle to another station, and
walking to the destination. Everything is illustrative and not validated.

### G1 — data and the electric variant

- **Stations** (`scripts/fetch_gira_stations.py`; data sources): 150 EMEL stations, locations only (**replaced on 2026-12-01 by the OpenStreetMap stations: see "Station source" below**). No capacity and
  no live availability exist in the open data, so every GIRA result carries "Confirma na app GIRA se há bicicletas e
  lugares livres", the date of the station data (records of 2026-09-11 to 2026-09-14) and the opening-hours note
  (stations closed from 02:00 to 06:00).
- **Connection to the networks.** Each station is attached to the nearest node of the largest strongly connected
  part of each network (95.9% of the cycling network's nodes are in that part; one-way streets create small parts that
  cannot be left or entered). Snapping to the nearest edge first left 3 stations (Rua de Cascais / Alcântara
  Mar, Av. Duque de Ávila / Av. Conde Valbom, Praça do Município) on a one-way dead end, unreachable by bicycle from
  or to the others. Attached to the main part: every station reaches the 149 others by bicycle and is reached by
  them; distance station → node median 11 m walking, 19 m cycling (maximum 52 m and 115 m).
- **Electric bicycle (variant `ebike`)**, used only by GIRA trips with "Elétrica" on (the default; "Clássica" uses
  the conventional values). A second slope variable `directional_slope_ebike` (weight 0 in the normal cycling score)
  scores the uphill grade with uphill_pct_ebike: 4% → 95, 8% → 75, 12% → 45, 16% → 15, 20% → 0 (conventional: 3% →
  85, 6% → 45, 8% → 20, 12% → 0); downhill unchanged. Columns `*_ebike` (slope dimension and overall) come from an
  experimental-variant mechanism (as the night activity of section 18). Speed `speed_kmh_ebike`: 18 km/h on the flat,
  × (1 − 0.02 × uphill grade %), at least 10 km/h, the same factors for rough surfaces, 5 km/h walking the bicycle.
  Median uphill score gain on grades ≥ 6%: +48 points; median speed 17.9 km/h (conventional 14.7).
- **Unchanged.** Rescoring the cycling network left all 75 existing columns identical (9 columns added); 200 random
  cycling trips and 300 walking trips give identical routes, scores and times.

### G2 — routing engine (2026-11-30)

`safepath_core/gira.py` (`plan_gira`; app wrapper `app/routing/gira.py`):

1. **Walking costs** from the origin to every node and from every node to the destination: two searches on the
   walking network (shortest by length; `Searcher.node_costs`, the same cost matrix as the normal path search). The
   shortest walking route origin → destination comes from the same search (the "walking only" time).
2. **Candidate stations:** the `candidates` (4) nearest to the origin and to the destination by walking, each within
   `max_walk_m` (800 m). **The station ↔ node distances count as walking** (decision 2026-11-30): at the start
   station the walking-network link and the cycling-network link (pushing the bicycle), the same at the end station,
   so a station 115 m from its cycling node costs those 115 m on foot in the time and in the "worth it" rule.
3. **Cycling costs:** one search per candidate start station on the cycling network, edge cost = minutes ×
   (1 + λ(1 − S/100)) × route_penalty, with λ = 2 (cycling), S the segment overall score with the cycling weights
   (the electric variant's slope when "Elétrica") and minutes from `speed_kmh_ebike` or `speed_kmh`.
4. **Choice:** the lowest `walk_factor` (2) × walking minutes + pickup (1 min) + cycling cost + return (1 min) among
   the k × k combinations (the same station at both ends excluded); the three parts are then rebuilt with the same
   costs. No detour limit on the cycling part: its cost is already in minutes.
5. **Times reported:** walking (both parts with the links, at the walking speed), cycling (Σ length / speed), docking
   2 min, total. **Worth it** only if total ≤ walking-only time − 3 min **and** the saving is ≥ 15% of the walking-only
   time (both configurable). Otherwise the result says "Not worth using GIRA: walking the whole way takes … min; with
   GIRA … min (… of it walking to and from the stations)". Other states: no station within the walking limit of
   the origin or destination; the only station near both ends is the same one (walk).

**Examples** (`scripts/gira_examples.py`, `documentation/lisboa/v03_gira_examples.md`, figures
`gira_example_*.png`; electric / classic):

| Trip | Stations | Walking | Cycling | Total | Walking only | Worth it |
|---|---|---|---|---|---|---|
| Praça do Comércio → Campo Grande | Praça do Município → Rua Francisco Stromp | 834 m (52 m of links), 10.4 min | 7.4 km, 25.9 / 34.2 min | 38.4 / 46.6 min | 81.6 min | yes: −43 / −35 min (53% / 43%) |
| Alcântara (Largo do Calvário) → Estrela | Rua de Cascais / Alcântara Mar → Calçada da Estrela / Assembleia da República | 1092 m (73 m), 13.6 min | 2.9 km, 10.5 / 13.5 min | 26.2 / 29.2 min | 29.0 min | no: saves 2.8 min (10%) electric, nothing classic |
| Praça do Comércio → Cais do Sodré (short) | Praça do Município → Cais do Sodré | 542 m (50 m), 6.8 min | 0.6 km, 2.1 / 2.5 min | 10.9 / 11.3 min | 11.1 min | no |
| Rossio → Campo Grande | — | — | — | — | 73 min | no station: the nearest, Praça do Município, is 787 m + 28 m of links away (> 800 m) |

The Baixa example starts at Praça do Comércio because the Rossio has no station within the 800 m limit. (With the EMEL stations of G1; superseded by "Station source" below.)

**Coverage and timing.** On 200 random trips inside the municipality (1–6 km apart): no station within 800 m of the
origin or the destination in 105 (the stations do not cover the whole city within 800 m of walking; which areas
are uncovered was not analysed, apart from the Rossio above); a GIRA trip in 95, worth it in 88. Time of `plan_gira` per request:
median 30 ms, 95th percentile 76 ms, maximum 89 ms (2 walking + 4 cycling searches, 3 parts rebuilt).

**Unchanged.** The path search now builds its cost matrix in a separate function (same code); 300 walking and 200
cycling random trips give identical routes, scores and times. Tests: `tests/test_gira.py` (synthetic street 4 km
long: the three parts, times, links counted in the total, both conditions of the rule, short trip, same station, no
station).

### Station source: OpenStreetMap instead of the EMEL file (2026-12-01)

**What was wrong.** The EMEL open-data file "Estações GIRA" used in G1 and G2 has 150 stations, about **74% of the real
network**. The EMEL Relatório e Contas 2025 (pp. 13 and 38) gives 195 stations in service at the end of 2025 plus
seven installed awaiting activation; the EMEL president quoted "36 em 203 estações" partly or fully deactivated (RTP,
September–October 2026). The gap was **found only by comparing with the GIRA app**: the user saw at least two
stations within 200 m of the Rossio and the Praça da Figueira, two at Martim Moniz and others in the Baixa (Rua da
Madalena / Fanqueiros, Rua do Arsenal), while in the file the nearest station to the Rossio was 815 m away on foot.
Nothing in the file itself (record dates of September 2026, a documented daily update) signalled that it was
incomplete.

**Comparison** (OSM via Overpass, data of 2026-12-01 16:27 UTC; EMEL records of 2026-09-11 to 14; matched within
50 m; figure `gira_sources_osm_vs_emel.png`):

| | stations |
|---|---:|
| EMEL file | 150 |
| OpenStreetMap (`amenity=bicycle_rental` + `network=Gira`, operator EMEL, brand Gira) | 197 |
| in both (median distance 6 m) | 149 |
| only in OSM (among them 222 Praça da Figueira, 223 Praça do Rossio, 224 and 225 Martim Moniz, 226 Rua dos Fanqueiros, 220 Rua do Comércio, 221 Rua do Crucifixo, 301 Restauradores, 309–312 Rua da Palma / Almirante Reis / Intendente, 104 Gare do Oriente) | 48 |
| only in the EMEL file (467, Av. Prof. Egas Moniz / Hospital de Santa Maria) | 1 |

**Decision (2026-12-01): OpenStreetMap only**, ODbL, attribution "Estações GIRA: © contribuidores do OpenStreetMap
(ODbL)": the most complete and the newest source, under the same licence as the street network. Not the union of
the two: combining the ODbL and CC BY-SA 4.0 databases into one would put the derived database under two conflicting
share-alike conditions, for one extra station. The EMEL file stays a **check only**
(`fetch_gira_stations.py --check-emel`: counts and station numbers of the differences, nothing copied); its local copy
was deleted.

**OSM slips handled** (station number = the one most of `ref`, `official_name` and `name` agree on): ref 435 on station
448 (official_name and name say 448); official_name "Gira 208" on station 219 (ref and name say 219); one station
without ref or name (at Praça Afonso do Paço), kept under its OSM id. 14 stations carry `fixme=Work in progress`,
among them 224 and 225 at Martim Moniz which the user saw working in the app: the tag is out of date and is not used.
**Corrected in OpenStreetMap (2026-12-01).** The user fixed stations 448 (`ref=448`, node 12755630522 version 4) and
219 (`official_name=Gira 219 - Praça do Município`, node 6355620878 version 7) in OSM itself, from the tags OSM already
had. Downloaded again the same day (OSM data of 17:53 UTC): all stations now agree on their number in ref,
official_name and name, and the script's only remaining fix is the station without number or name, which needs a
survey on site. The EMEL check gives the same counts (149 in both, 48 only in OSM, 1 only in the EMEL file).

**Stations out of service** (`gira.disabled_stations`, profile lisboa): 565, 573 and 580, at Ameixoeira and the
Alta de Lisboa (Santa Clara), **checked by the user in the GIRA app on 2026-12-01** ("verificado na app GIRA"); EMEL
closed that group in October 2025 after vandalism, with no reopening date (RTP, 2026). They are left out of the
routes and shown on the stations layer as hollow grey circles. Station 564 (Rua Prof. Manuel Valadares / Azinhaga da
Cidade, Lumiar), first listed with them by inference, was **checked active** in the app the same day and removed
from the list. 194 stations in service.

**Result: GIRA coverage per parish** (`scripts/gira_coverage.py`, `documentation/lisboa/v03_gira_coverage.md`,
figure `gira_coverage.png`). Share of the walking network (length, each street once) within 800 m of walking of a
station in service, the distance counted as in the GIRA routes (network walking plus the station ↔ street links).
OpenStreetMap stations, 194 in service; the EMEL file of G1 (150 stations) measured the same way for comparison.

| Parish | Network km | Stations in service | Within 800 m (OSM) | Within 800 m (EMEL file, G1) |
|---|---:|---:|---:|---:|
| Avenidas Novas | 134 | 28 | 100% | 100% |
| Arroios | 104 | 10 | 99% | 75% |
| Areeiro | 80 | 9 | 96% | 92% |
| Santa Maria Maior | 72 | 12 | 96% | 67% |
| Alvalade | 169 | 24 | 96% | 96% |
| Misericórdia | 49 | 4 | 94% | 83% |
| Parque das Nações | 152 | 14 | 92% | 92% |
| Santo António | 69 | 7 | 91% | 91% |
| Penha de França | 86 | 4 | 80% | 67% |
| Campo de Ourique | 50 | 3 | 77% | 77% |
| São Vicente | 40 | 1 | 76% | 26% |
| São Domingos de Benfica | 125 | 9 | 75% | 73% |
| Lumiar | 191 | 17 | 73% | 71% |
| Carnide | 108 | 7 | 68% | 65% |
| Olivais | 229 | 14 | 61% | 60% |
| Campolide | 87 | 4 | 61% | 60% |
| Estrela | 109 | 3 | 54% | 55% |
| Belém | 170 | 9 | 50% | 48% |
| Ajuda | 94 | 3 | 50% | 45% |
| Alcântara | 113 | 2 | 41% | 41% |
| Beato | 46 | 2 | 39% | 26% |
| Benfica | 183 | 6 | 35% | 18% |
| Marvila | 175 | 2 | 25% | 22% |
| Santa Clara | 88 | 0 | 7% | 1% |
| **Lisboa** | **2722** | **194** | **66%** | **61%** |

Coverage goes from **100% in the Avenidas Novas to 7% in Santa Clara**, where the three stations are out of service
(the 7% is street within reach of station 564, across the parish line in Lumiar). The central and northern
"avenidas" parishes are almost fully covered; the east (Marvila, Beato), the west (Benfica, Alcântara, Ajuda, Belém)
and Santa Clara are not. **Caveat on Monsanto:** the walking network includes the paths of the Monsanto forest park
(Benfica, São Domingos de Benfica, Campolide, Alcântara, Ajuda, Belém), counted like streets. Few people start or end a
trip there, so the shares of those parishes understate the coverage of where people live; a measure weighted by
population (BGRI, a future version) would differ. The EMEL file understated the coverage most in the historic centre
(Santa Maria Maior 67% instead of 96%, São Vicente 26% instead of 76%) and in Arroios and Benfica.

**G2 examples again** (OSM stations; electric / classic; `v03_gira_examples.md`):

| Trip | Stations | Walking | Cycling | Total | Walking only | Worth it |
|---|---|---|---|---|---|---|
| Praça do Comércio → Campo Grande | Rua do Comércio → Campo Grande / Museu da Cidade | 572 m (123 m of links), 7.1 min | 6.7 km, 23.5 / 31.3 min | 32.7 / 40.4 min | 81.6 min | yes: −49 / −41 min (60% / 50%) |
| Alcântara (Largo do Calvário) → Estrela | Rua de Cascais / Alcântara-Mar → Calçada da Estrela / Assembleia da República | 1114 m (80 m), 13.9 min | 3.0 / 2.9 km, 10.9 / 14.6 min | 26.9 / 30.5 min | 29.0 min | no: saves 2.1 min (7%) electric, loses 1.5 min classic |
| Praça do Comércio → Cais do Sodré (short) | Rua do Comércio → Cais do Sodré | 345 m (104 m), 4.3 min | 0.8 km, 2.8 / 3.3 min | 9.1 / 9.6 min | 11.1 min | no: saves 2.1 min (18%) electric, below the 3 min |
| **Rossio → Campo Grande** | **Praça da Figueira → Campo Grande / Museu da Cidade** | 504 m (85 m), 6.3 min | 5.8 km, 20.3 / 27.1 min | **28.6 / 35.4 min** | 73.0 min | **yes: −44 / −38 min (61% / 51%)** |

Rossio → Campo Grande, "no station within 800 m" with the EMEL file, is now a GIRA trip that saves 44 minutes.
On the 200 random trips: no station within 800 m of the origin or the destination in 91 (105 with the EMEL file);
a GIRA trip in 109, worth it in 102. Time of `plan_gira` per request: median 75 ms, 95th percentile 101 ms, maximum
124 ms on this run (a first run under heavier machine load gave a median of 129 ms). On the same 60 trips in one
session the EMEL and OSM station sets took 53 and 57 ms median: the rise against G2 (30 ms) comes mostly from the
machine load at measurement time, with a small part from the extra stations.

**Unchanged.** 300 walking and 200 cycling random trips give identical routes, scores and times. Test added: stations
in `gira.disabled_stations` are left out of the routes and listed in the metadata.

**Station tags.** Where a station has no `official_name` in OSM (251, 252, 254) the app shows "Estação <n>" (or the
street in `addr:street`); the station without number or name keeps its OSM id and is shown as "Estação sem número nem
nome no OSM". The OSM tags are to be corrected by the user in OpenStreetMap itself, only from what OSM already says
(ref, official_name, name) or from a survey on site, never from the GIRA app.

### G3 — API and interface (2026-12-01)

- **API** (`app/api/gira.py`), separate from `/routes/calculate` so the walking and cycling routes are untouched:
  `POST /api/gira/trip` (origin, destination, `electric` — default "Elétrica" —, cycling weights, period) returns the
  status, the verdict and its reason, the three parts (geometry, metres, minutes), the start and end stations, the
  times (walking with the links, ride, docking, total, walking the whole way, saving), the nearest station to each
  end with its walking distance (also when it is beyond 800 m), the data date, the attribution, the opening hours and
  the availability note. `GET /api/gira/stations`: all stations, in service or not, with the note of the check.
  `/api/config` gains a `gira` block (available, defaults, data date, counts, hours, note).
- **No station within 800 m:** the message names the nearest station and how far it is on foot, e.g. "No GIRA station
  within 800 m of walking of the origin (the nearest, Estação 252, is 2099 m away on foot)."
- **Interface** (cycling mode): the switch **"Uso a GIRA"** (off by default) replaces the cycling routes by the GIRA
  trip; the walking parts are drawn dashed dark grey and the ride solid vermillion, both with a white casing; the
  start and end stations are blue "G" squares. The GIRA card has the **Elétrica / Clássica** switch (Elétrica by
  default), the verdict ("Worth it: saves …" or "Not worth using GIRA for this trip: walk." with the reason), the
  stations, the times of each part, the time of walking the whole way, and the warnings: "Confirma na app GIRA se há
  bicicletas e lugares livres", the hours (closed 02:00–06:00, with a highlighted line when the stations are closed
  now, Lisbon time), the date of the station data, "não validado" and the attribution. The optional layer **"Show the
  GIRA stations"** (off by default) draws stations in service as filled blue circles and the stations out of service
  as hollow grey circles (fill and colour differ), with a legend giving the counts, the data date, the hours, the
  availability note and the attribution; on a computer, the pointer over a station shows its number, name and, if
  out of service, "Fora de serviço: verificado na app GIRA (date)". Switching GIRA off brings back the same cycling
  routes.
- **Checks:** `scripts/ui_check_gira.mjs` (Edge headless, desktop 1400 × 900 and phone 390 × 844; basemap servers never
  contacted): switch and layer off by default, Rossio → Campo Grande with three parts and two station markers, the
  cycling cards hidden, Elétrica → Clássica (ride 21 → 27 min), stations layer with the three out of service and the
  pop-up, the Monsanto "no station" message with the distance, and the same cycling cards before and after GIRA.
  API tests (profile lisboa): stations layer, a trip with its three parts and the classic bicycle slower, the "no
  station" message. 300 walking and 200 cycling random trips: identical routes, scores and times.

## 24. Per-parish sensitivity of the cycling mode and of GIRA; closing v0.3 (v0.3 Phase 6, 2026-12-01) — NÃO VALIDADO

`scripts/v03_parish_sensitivity.py` (seed 2026; `documentation/lisboa/v03_parish_sensitivity.md`; rows in
`data/lisboa/processed/v03_sensitivity_bike.csv` and `v03_sensitivity_gira.csv`). Night, default cycling weights
(infrastructure 30, road safety 25, slope 30, surface 15, lighting 0).

**Cycling: shortest vs best-score route.** Up to 50 local pairs per parish (500–3000 m apart on the cycling network;
1182 pairs). "Presented" = the best-score route gains at least 2 points, so the interface shows it (for cycling also
inside the same corridor, section 21). "Calm" = length on a track, a painted lane or a calm street.

| λ | presented | median gain, all pairs | median gain, presented | median detour, presented | calm share, shortest → best |
|---|---:|---:|---:|---:|---:|
| 1 | 46% | +1.1 | +10.0 | ×1.02 | 18% → 31% |
| **2 (default)** | **53%** | **+2.9** | **+11.2** | **×1.03** | **18% → 33%** |
| 4 | 59% | +4.4 | +11.5 | ×1.05 | 18% → 35% |

With λ 2 the best-score route is presented for about **one local cycling trip in two**, gains about **11 points**
when presented and costs **3% more distance** (median extra time 0.1–0.5 min in most parishes); it nearly doubles the
length on tracks, lanes and calm streets (18% → 33%) and roughly halves the length on main roads without
infrastructure. This is a much larger effect than walking (3–4 points for one trip in five, section 17), because the
cycling criteria separate streets strongly (a segregated track against a main road is 100 against 20 in the
infrastructure dimension) and the data on them (CML cycling network, OSM cycling tags, LiDAR slopes) are complete.
By parish (λ 2): from **90% presented in the Parque das Nações** and 88% in the Avenidas Novas (dense cycling network:
+19 and +16 points) to **14–20% in Beato, Penha de França, Santa Clara and Campo de Ourique** (few alternatives: either
no cycling infrastructure nearby, or, in Campo de Ourique, the shortest route is already calm). Data completeness of
the routes does not explain the differences (Spearman ρ +0.07 between the parish's completeness and the share
presented; completeness 85–98% everywhere), unlike the walking mode (ρ +0.61, section 16): for cycling the
differences reflect the network, not the data.

**GIRA: trips from each parish.** Up to 50 trips per parish from a point in the parish to a point anywhere in the
municipality 1–6 km away (1177 trips, electric and classic). In Lisbon as a whole: a station in service within 800 m
of the origin in **74%**, a GIRA trip possible (stations at both ends) in **58%**, GIRA worth it in **55%** (electric)
and **50%** (classic), with a median saving of **28 min** when it is worth it. When a GIRA trip is possible it is
almost always worth it on these 1–6 km trips (55 of 58). By parish the share worth it goes from **79% in the Areeiro**
(Arroios 78%, Parque das Nações 76%) to **4% in Santa Clara** (stations out of service), 18% in Belém and 20% in
Marvila. It follows the coverage of section 23 almost exactly (Spearman ρ +0.93 between the parish's share of walking
network within 800 m of a station and the share of trips worth it): where GIRA helps is decided by where the stations
are, not by the routing parameters. The classic bicycle is worth it less often than the electric one where trips climb
(São Vicente 62% → 48%, Arroios 78% → 66%, Estrela 44% → 35%).

**Time per request** (core, without HTTP): cycling routes (shortest + best score) median 10 ms, 95th percentile 10 ms;
GIRA trip median 64 ms, 95th percentile 73 ms.

**Closing v0.3.** The acceptance criteria of v0.3 with their status are in the README ("Acceptance criteria
(v0.3)"); what is still open (the walking perception survey, deferred without a date on 2026-12-01; the field check of
the slopes) is in
`development_roadmap.md`. Nothing in the cycling mode or in GIRA is validated: weights, speeds, the cycling network
rules and the "worth it" rule are illustrative.

