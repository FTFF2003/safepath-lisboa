
# SafePath

Walking, cycling and GIRA (Lisbon's shared bikes) routes in Lisbon, with transparent scores built from open data.

(https://github.com/user-attachments/assets/0d8c638a-d461-49e9-9e82-b899acd751cb)

## What it does

SafePath compares, for a trip in Lisbon, the shortest route with the route that scores best on several criteria, and
explains the difference. Every street segment is scored from open data (OpenStreetMap, Câmara Municipal de Lisboa
inventories, DGT LiDAR terrain model); the weights are visible and can be changed. Scores are analytical indicators
based on available data. They do not describe a route as safe and do not guarantee personal safety.

- **Walking:** four dimensions — perceived safety (commercial-activity proxy), accessibility (with LiDAR slopes),
  road safety and environmental comfort; shortest, best-score and most-accessible (step-free) routes; a city view of
  the mean scores of the 24 parishes.
- **Slopes:** terrain slopes from the DGT LiDAR 2024 terrain model (MDT 2 m), by direction of travel.
- **Cycling (not validated):** its own network (OpenStreetMap and the CML "Rede Ciclável"), criteria (cycling
  infrastructure, road safety, slope by direction, surface and tram rails) and speeds; cycling cards and an elevation
  profile linked to the map.
- **GIRA (not validated):** walk to a station, ride a shared bicycle, walk from a station; stations from OpenStreetMap,
  electric or classic bicycle; "worth it" only if it saves at least 3 min and 15% of the time of walking the whole way.
- **Interface:** clicks anywhere in the municipality, adjustable weights, Normal basemap or hybrid satellite, automatic
  day / night; works on a phone.
- **Under the hood:** an independent core library (`backend/safepath_core/`: numpy, scipy, shapely, geopandas), a
  FastAPI backend and a React + MapLibre frontend; configuration profiles (`lisboa`, and `areeiro` for the v0.1 pilot).

## Main results

**Main result (v0.3, not validated).** For cycling, a score-based route makes a much larger difference than for
walking: with λ 2 it is presented for about **one local trip in two** (53% of 1,182 local trips), gains about **11
points** out of 100 when presented, for **3% more distance**, and nearly doubles the length on tracks, lanes and calm
streets (18% → 33%). From **90% of trips in the Parque das Nações** to 14–20% in Beato, Penha de França, Santa Clara and
Campo de Ourique; the differences follow the cycling network, not data completeness (ρ +0.07). **GIRA** covers 66% of
the walking network within 800 m of a station in service (from 100% in the Avenidas Novas to 7% in Santa Clara); for
trips of 1–6 km it is worth it in 55% of trips (electric; 50% classic), saving a median 28 minutes, and where it is
worth it follows the station coverage almost exactly (ρ +0.93). Details: `documentation/methodology.md`, sections
19–24; `documentation/lisboa/v03_parish_sensitivity.md`, `v03_gira_coverage.md`.

**Main result (v0.2, walking).** With the open data available today, a score-based route in Lisbon improves the overall score by
about **3–4 points out of 100** when it takes a different street, for about **one local trip in five** (19% of 2,338
local trips, λ = 1), with detours of 1–2%. The gain comes mainly from **busier streets** — the commercial-activity
proxy (OSM shops and cafés) that stands in for perceived safety, 58% of the gain — and from **trees and parks**
(comfort, CML tree inventory 2026 and OSM parks, 25%); road safety adds 13% and accessibility 4%, because the OSM tags
that would separate streets on accessibility are sparse. **Public lighting could not be validated** (three manual
checks, 90 streets: the distance to the CML lamps does not tell dark from lit sidewalks) and is **not used** in the
scores; it remains only as an experimental layer and a sensitivity analysis. Differences between parishes partly
reflect how thoroughly OSM is mapped there (completeness vs share of trips with an alternative: Spearman ρ +0.61).
Details: `documentation/methodology.md`, sections 15–17; `documentation/lisboa/parish_sensitivity_summary.md`.

Main result of v0.1 (Areeiro): the best-score route improved the overall score by about +3 to +4 points when it took
a different street (`methodology.md`, section 8); v0.2 confirms the same order of magnitude for the whole city.

## Validation

- **Slopes (LiDAR 2024, MDT 2 m):** in the same slope class as the CML altimetry on 92% of the street length, and
  consistent with Lisbon's funiculars; a field check with an inclinometer is pending (methodology, section 19).
- **Street lighting:** three manual checks in Google Street View, 90 streets (70 of them blind, with the key kept
  apart), found that the distance to the CML lamps does not tell dark from lit sidewalks, so lighting was **withdrawn
  from the scores** (methodology, sections 13–17).
- **GIRA stations:** checked against the GIRA app; the EMEL open-data file had only about 74% of the stations, so the
  stations come from OpenStreetMap, and stations out of service were checked in the app (methodology, section 23).
- **Code:** 110 automated tests, including a regression test that reproduces the v0.1 routes and scores exactly.
- **Not validated yet:** the cycling mode and GIRA trips (no perception survey with cyclists yet), and the weights,
  which are illustrative starting values.

## Status and documentation

Status: **v0.3**: slopes, a cycling mode and GIRA trips for the whole municipality of Lisbon. This repository holds the
v0.3 state only; the development history and the earlier stages, v0.1 (the Areeiro parish) and v0.2 (walking in the
whole municipality), are not included as separate releases, but the current code still reproduces them (the `areeiro`
profile and the v0.1 regression test).

v0.2 also fixes a v0.1 routing defect at points snapped onto a node, in every profile (`methodology.md`, section 11);
the regression test still checks that, with the defect reproduced (`routing.v01_endpoints: true`), the `areeiro`
profile gives the v0.1 numbers exactly.

Documentation: `documentation/methodology.md` (indicators, normalization, weights, costs, missing data, validations,
results, limitations), `documentation/data_sources.md` (sources, licences, dates), `documentation/<profile>/` (data
audits, sensitivity summaries, validation samples and results), `documentation/development_roadmap.md` (v0.4 and later).

## Profiles

A profile is a study area with its own data and reports. Choose it with the environment variable
`SAFEPATH_PROFILE` (default `lisboa`) before running any script or the backend:

| Profile | Study area | Data | Reports |
|---|---|---|---|
| `lisboa` (default) | Municipality of Lisbon (v0.2; data built in Phase 2) | `data\lisboa\` | `documentation\lisboa\` |
| `areeiro` | Freguesia do Areeiro, the v0.1 pilot | `data\areeiro\` | `documentation\areeiro\` |

Shared settings are in `config\base.yaml`; `profiles\<name>.yaml` adds the study area and may override any
value. User-supplied CML files shared by all profiles go in `data\shared\cml\`. The `areeiro` data were moved
from v0.1 unchanged (not re-downloaded), and `tests\test_regression_areeiro.py` checks that this profile still
gives the v0.1 routes and scores.

```powershell
$env:SAFEPATH_PROFILE = "areeiro"   # for this PowerShell window
```

## Quick start (data already prepared)

```powershell
# window 1 (backend; the lisboa profile is the default)
conda activate safepath
$env:SAFEPATH_PROFILE = "lisboa"    # or "areeiro" for the v0.1 pilot
uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
# window 2 (frontend)
cd frontend
npm run dev
```

Then open <http://localhost:5173>. The backend loads Lisbon in about 5 s (wait for "Application startup
complete").

**City interface (lisboa).** Clicks set origin and destination anywhere inside the municipality (a click outside
is refused with a message; routes may still use the 300 m margin). The *Map layer* selector offers:
- *Scores*: below zoom 15 a **city view** (parishes coloured by the length-weighted mean of the chosen score, with a
  table of score and completeness; ⚠ marks parishes with completeness below 65% in some dimension); from zoom 15
  the scored segments of the visible area, loaded by bounding box; *Inspect segments* shows every variable of a
  clicked segment.
- *Show experimental layers (not validated)*, off by default, adds *Iluminação (experimental)*: the indicator
  "distância à iluminação pública (inventário CML 2020)" as a description of the data only (median distance by
  parish; each segment's distance under *Inspect segments*), with the note "não validado". No street is marked: three
  manual checks found no relation between this distance and the light on the sidewalk.

Public lighting is not used in the scores. The Day/Night switch now only opens (day) or closes (night) the paths in
cemeteries.

To rebuild everything from scratch, follow steps 1–4f below.

## Requirements (Windows)

- Miniforge (conda)
- Node.js LTS (frontend only) and Git. If missing:
  ```powershell
  winget install --id OpenJS.NodeJS.LTS --source winget --accept-source-agreements --accept-package-agreements
  winget install --id Git.Git --source winget --accept-source-agreements --accept-package-agreements
  ```
  Open a new terminal afterwards and check with `node --version` and `git --version`.

All commands below are PowerShell, run from the project root (`C:\Projetos\SafePath`).

## 1. Create the Python environment

```powershell
conda env create -f backend\environment.yml
conda activate safepath
```

To update after `environment.yml` changes:

```powershell
conda env update -f backend\environment.yml --prune
```

## 2. Download the boundaries and the network

```powershell
conda activate safepath
$env:SAFEPATH_PROFILE = "lisboa"
python scripts\fetch_boundaries.py     # CAOP 2025 (DGT, CC BY 4.0) into data\shared\caop\ (112 MB zip); lisboa only
python scripts\download_network.py
```

The `lisboa` study area is the official CAOP municipality of Lisbon; its 24 parishes are saved with it.
The `areeiro` profile uses the geocoded parish polygon, as in v0.1, and needs no CAOP.

Downloads once from OpenStreetMap and persists the graph; it does nothing if the graph already
exists. Use `--force` to download again (the OSMnx cache in `data\<profile>\raw\osmnx_cache` makes a rerun fast).
For Lisbon the download and processing take about 8 minutes (public Overpass API; retry later if it answers 502).

For the street / green-area classification of the lighting view (lisboa):

```powershell
python scripts\fetch_green_areas.py   # OSM parks, gardens, woodland into features.gpkg (layer green_area)
```

## 3. Prepare the CML datasets

Download "Instalações de Iluminação Pública" from Lisboa Aberta in a browser (the portal refuses
automated requests) and put `instalacoes-de-iluminacao-publica.zip` in `data\shared\cml\`, then:

```powershell
python scripts\fetch_cml_data.py
```

Extracts the lighting inventory and downloads the tree inventory (Arvoredo) for the study area from the
CML ArcGIS FeatureServer. Raw responses are kept in `data\<profile>\raw\cml\`.

## 4. Run the data audit

```powershell
python scripts\audit_data.py
```

Writes `documentation\<profile>\data_audit.md` and `data\<profile>\processed\audit_summary.json` from the persisted files.
It prints each step with elapsed time and memory: about 10 s for Areeiro and 90 s (peak 1.7 GB) for Lisbon.

For a profile with parishes (`lisboa`), the audit by parish:

```powershell
python scripts\audit_parishes.py       # about 30 s for Lisbon; after step 4b it adds sections 6-8
```

Writes `documentation\lisboa\data_audit_freguesias.md` (tag completeness, sidewalk information, lighting, trees,
activity and indicative completeness by parish; sidewalk-inference check in narrow-street parishes, with figures in
`documentation\lisboa\figures\`) and `data\lisboa\processed\audit_parishes.csv`.

## 4b. Score the segments

For `lisboa` (v0.3), compute the slopes first (needs the DGT LiDAR MDT 2 m tiles in
`data\lisboa\raw\dgt_lidar\mdt_2m\`, see section 4h; about 30 s):

```powershell
python scripts\calculate_slopes.py     # -> data\lisboa\processed\edge_slopes.csv (signed grade per direction)
```

Then:

```powershell
python scripts\calculate_indicators.py
```

Writes `data\<profile>\processed\scored_segments.gpkg` (layers `directed`, `segments`, `nodes`) and
`scoring_summary.json`, printing each step with time and memory: about 8 s for Areeiro, 2 min (peak 2.9 GB) for
Lisbon. The scoring and routing code is the library `backend\safepath_core\` (see its README); scripts and API call it.
Restart the backend afterwards so it loads the new scores. Method: `documentation\methodology.md`.

## 4c. Route examples (optional)

```powershell
python scripts\route_examples.py --pairs 150 --seed 42
```

Compares the shortest and best-score routes for random pairs inside the study area and writes
`data\<profile>\processed\route_examples.csv` (detour, score gain per dimension, overlap). About 15 s.

## 4d. Sensitivity analysis and survey export

```powershell
python scripts\sensitivity_analysis.py          # 200 pairs x lambda x weight sets, about 30 s (Areeiro)
python scripts\export_survey_routes.py          # up to 12 pairs, shortest vs best score, labelled A/B
```

The first writes `data\<profile>\processed\sensitivity.csv` and `documentation\<profile>\sensitivity_summary.md`.
The second writes `data\<profile>\processed\survey\`: `survey_routes.geojson` and `survey_routes.csv` for participants,
`survey_key.csv` (which label is which, with per-dimension scores and gains — keep it away from participants)
and `survey_meta.json` (how many pairs were examined and why others were skipped). Pairs are kept only if the
routes overlap less than 60%, the best-score route gains at least +3, and the trip does not repeat a chosen one;
the survey selection uses λ = 2 while the app keeps λ = 1.
Use `--pairs-file pairs.csv` (columns `o_lat,o_lon,d_lat,d_lon`) to export chosen pairs instead of random ones.
Parameters: `sensitivity` and `survey` in `configbase.yaml` (or overridden in the profile).

## 4f. Per-parish sensitivity (lisboa, Phase 5)

```powershell
python scripts\parish_sensitivity.py   # 100 local pairs per parish, lambda 1 and 2, with and without lighting; ~10 min
```

Writes `data\lisboa\processed\parish_sensitivity.csv` and `documentation\lisboa\parish_sensitivity_summary.md`.

## 4g. Perception survey for Lisbon

```powershell
python scripts\export_survey_lisboa.py   # 20 A/B pairs, images, key apart -> documentation\lisboa\inquerito\
```

**Deferred to the end of v0.3** (no responses collected; the files generated on 2026-11-26 were deleted). The pairs
will be generated again with the v0.3 scoring, and the images drawn over the DGT 2025 orthophotos with
`python scripts
ender_survey_images.py`. Selection rules and analysis plan: `methodology.md`, section 18. The night
activity is an experimental variant (`nightact`), not used by the app.

## 4h. v0.3 data

```powershell
python scripts\make_lidar_areas.py    # polygons to download the DGT LiDAR MDT 2 m (manual download, free CDD account)
#   put the tiles in data\lisboa\raw\dgt_lidar\mdt_2m\ (names as delivered)
python scripts\audit_lidar.py         # coverage and grades -> documentation\lisboa\v03_lidar_audit.md
python scripts\fetch_cycling_data.py  # CML "Rede Ciclável" + OSM cycling tags -> data\lisboa\processed\cycling.gpkg
python scripts\audit_cycling.py       # -> documentation\lisboa\v03_cycling_audit.md
python scripts\validate_slopes.py --fetch --sample  # CML slopes, funiculars, blind field sample -> documentation\lisboa\v03_slope_validation.md
python scripts\compare_slope_effect.py # per-parish effect of the slope -> documentation\lisboa\v03_slope_effect.md
```

Sources and licences: `documentation/data_sources.md` (profile `lisboa`, v0.3). Slopes enter the walking
accessibility from Phase 2 (`calculate_slopes.py`, section 4b; methodology section 19); the cycling data are not used
in any score yet.

## 4i. Cycling mode (v0.3, NOT VALIDATED)

After `fetch_cycling_data.py` (section 4h) and the LiDAR tiles:

```powershell
python scripts\build_bike_network.py              # OSM cycling network + rules + contraflow (~3 min download, then ~1.5 min)
python scripts\calculate_slopes.py --mode bike    # signed grade per direction (~15 s)
python scripts\calculate_indicators.py --mode bike  # -> data\lisboa\processed\scored_segments_bike.gpkg (~15 s)
python scripts\bike_route_examples.py             # 3 example trips + PNG maps -> documentation\lisboa\v03_bike_examples.md
```

Criteria, weights (illustrative: infrastructure 30, road safety 25, slope 30, surface 15, lighting 0), speeds,
diagnostic (`python scripts\bike_diagnostic.py --tag <name>`: 200 random trips, λ 1/2/4) and limitations:
`documentation/methodology.md`, section 21. The cycling mode is in the core library and the scripts;
it joins the API and the interface in Phase 5.

## 4k. GIRA stations (v0.3, NOT VALIDATED)

```powershell
python scripts\fetch_gira_stations.py --check-emel   # OSM GIRA stations (ODbL), locations only -> data\lisboa\processed\gira_stations.gpkg
python scripts\fetch_gira_stations.py --from-raw     # reprocess the saved Overpass answer (e.g. after editing gira.disabled_stations)
python scripts\gira_coverage.py                      # share of the walking network within 800 m of a station, per parish
```

Stations checked as out of service in the GIRA app go in `gira.disabled_stations` (profile): left out of the routes.

In the interface (bicycle mode): switch **"Uso a GIRA"**, card with **Elétrica / Clássica**, optional layer "Show the
GIRA stations". Headless check (backend with `SAFEPATH_PROFILE=lisboa` and `npm run dev` running):

```powershell
node scripts\ui_check_gira.mjs out_dir 1400 900 desktop
node scripts\ui_check_gira.mjs out_dir 390 844 phone
```

Per-parish sensitivity of the cycling mode and of GIRA (about 15 min for Lisbon; methodology section 24):

```powershell
python scripts\v03_parish_sensitivity.py   # -> documentation\lisboa\v03_parish_sensitivity.md
```

Run after the cycling network is scored (section 4i). Methodology section 23.

```powershell
python scripts\gira_examples.py   # GIRA trip examples, images and timing -> documentation\lisboa\v03_gira_examples.md
```

## 4j. Cycling in the interface (v0.3, NOT VALIDATED)

With the cycling network scored (section 4i), start the backend with the `lisboa` profile and the frontend as usual
(section 3). Walking is the default; the button with the bicycle icon recalculates the routes for cycling with the
same origin and destination, and pressing it again goes back to walking. In cycling mode: cycling route cards
(distance, time, climb, km on tracks or calm streets, on main roads, on calçada / setts / tram rails, "não
validado"), the elevation profile of the selected route, the cycling network layer with its legend and the cycling
weight sliders. The elevation profile is linked to the map: move the pointer (or a finger) along it to see the
place on the route, or over the selected route to see the point on the profile. Basemap: "Normal" by default;
"Satellite" shows the DGT orthophotos with street and place names on top. Methodology section 22.

```powershell
node scripts\ui_check_bike.mjs out_dir 1400 900 desktop   # headless check of the cycling interface
node scripts\ui_check_bike.mjs out_dir 390 844 phone      # the same at phone size
# optional 6th argument: a local copy of the OpenFreeMap liberty style (fetched once by hand) to check the satellite
# labels; tiles are never fetched by the check
```

## 4e. Performance measurements (optional)

```powershell
python scripts\benchmark.py --pairs 100   # API startup, route requests, segments by bounding box
```

Writes `data\<profile>\processed\benchmark.json` (times and memory). Results: `methodology.md`, section 11.

```powershell
python scripts\check_lighting_inventory.py   # lisboa: streets without nearby lamps vs OSM lamps (--sample: new CSV)
```

### Lamp-distance indicator: corrections and validation (lisboa)

```powershell
python scripts\fetch_osm_restrictions.py      # OSM ways closed to pedestrians + areas without municipal lighting
python scripts\fetch_osm_restrictions.py --manual-only   # only rebuild the manual mask entries from config
python scripts\refine_network.py              # remove ways closed to pedestrians, then rerun step 4b and the audits
python scripts\evaluate_weak_lighting.py      # first check: compare the 2026-11-26 rules (historical)
python scripts\score_validation_sample.py     # second check: confusion matrix against the key (historical)
python scripts\make_validation_sample.py --out validation_sample_3   # blind sample stratified by distance + key
node scripts\ui_check.mjs out_dir 1400 900    # headless interface check (backend and npm run dev running)
```

Checks, corrections and the protocol of the third check: `methodology.md`, sections 13 and 14. The note
"indicador em validação" comes from `scoring.lamp_distance_indicator.status`.

## 5. Start the backend

In a first PowerShell window, from the project root:

```powershell
conda activate safepath
uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

Check: <http://localhost:8000/api/health>. API docs: <http://localhost:8000/docs>.

## 6. Start the frontend

In a second PowerShell window, from the project root:

```powershell
cd frontend
npm install      # first time only
npm run dev
```

Open <http://localhost:5173>. Click once for the origin, once for the destination.
Tick **Show segment scores** to colour every segment by score (overall or per dimension); grey dashed
segments have no score or completeness below the threshold. Tick **Inspect segments** to click a segment
and see its values and labels (observed, estimated, proxy).

The **Map** selector switches between three themes: Normal (OpenFreeMap liberty, default since v0.3), Light
(OpenFreeMap positron) and Satellite (DGT 2025 orthophotos, CC BY 4.0, with the OpenFreeMap street and place names
on top). The **Day / Night** switch is
set automatically from Lisbon's sunrise and sunset (a note says so; choosing by hand overrides it) and decides
whether public lighting counts in perceived safety.
The dev server forwards `/api` to the backend, so the browser only talks to port 5173.

## 7. Run the tests

```powershell
conda activate safepath
pytest
```

110 tests (plus 3 GIRA API tests run with SAFEPATH_PROFILE=lisboa): network (CRS, geometries, connectivity, lengths, tunnel rule, snapping, rejection outside the area),
scoring, routing (shortest, score-based, never below the shortest, steps, detour limit, overlap, disconnected
input), API (including the minimum gain for alternatives, segments by bounding box and the city endpoints), profiles, parish-name normalization, the core library
on its own (no framework imports, generic layers, inventory coverage, 30° sidewalk check, lamp-distance
category, lighting mask, pedestrian exclusions, paths closed at night), and a regression test
that the `areeiro` profile reproduces the v0.1 routes and scores (`tests\regression\`, with
`routing.v01_endpoints`) plus a check of the v0.2 endpoint fix. Tests run on the `areeiro` profile.
Unit tests use small synthetic graphs, labelled as synthetic test data; tests on real data are skipped if
the data are missing.

## 8. Open from a phone on the same network

1. Start the backend exactly as in step 5 (it stays on `127.0.0.1`; the phone never reaches it directly).
2. Start the frontend exposed on the local network:
   ```powershell
   cd frontend
   npm run dev -- --host
   ```
   Vite prints a `Network:` address such as `http://192.168.1.20:5173`.
3. Open that address on the phone (same Wi-Fi). When Windows asks, allow Node.js on **private**
   networks only.

Verified on a real phone over Wi-Fi on 2026-11-17 (see the acceptance table below).

## Acceptance criteria (v0.3)

Requirements of the v0.3 plan (2026-11-26) and of the decisions taken during it (phases 1–6 and GIRA G1–G3).

| # | Criterion | Status | How it was verified |
|---|---|---|---|
| 1 | Terrain model of 2 m or better for the whole network | Met | DGT LiDAR 2024 MDT 2 m, 140 tiles, 100% of the network covered; 50 cm tested on two parishes (92% of edges within 1 grade point) and not needed (`v03_lidar_audit.md`, methodology 19) |
| 2 | Slope per segment and direction; bridges and tunnels; thresholds with a legal source | Met | Signed grade per directed edge; bridges and tunnels interpolated; DL 163/2006 breakpoints 5/6/8/12% (methodology 19); `tests/test_slopes.py` |
| 3 | Slope validated | Partly | Against the CML altimetry (92% of the length in the same class) and the funiculars (`v03_slope_validation.md`); field check with an inclinometer pending (optional, `slope_field_sample.xlsx`) |
| 4 | Effect of the slope on walking routes, per parish | Met | `v03_slope_effect.md`; parish sensitivity repeated (methodology 19) |
| 5 | Travel modes in the core library; walking unchanged | Met | `safepath_core.modes`, `Graph(mode=)`; 300 random walking trips identical after every v0.3 change (routes, scores, times); `tests/test_modes.py` |
| 6 | Cycling network rules (no steps; sidewalks only with `bicycle=yes/designated`; one-way streets with contraflow; `bicycle=no` and motorways out) | Met | `scripts/build_bike_network.py` (2,967 km directed, 129 contraflow edges, 96 to walk the bicycle); `v03_cycling_audit.md` and `v03_bike_diagnostic.md` (no unit test of the network rules themselves) |
| 7 | Cycling criteria: infrastructure, exposure to traffic, slope by direction, surface and tram rails; lighting with a lower weight | Met | `safepath_core/cycling.py`, methodology 21; lighting weight 0 (not validated for pedestrians either) |
| 8 | Cycling mode labelled "não validado" | Met | Badge on the mode button and on every cycling and GIRA card; API notes |
| 9 | Interface: bicycle button, cycling cards, elevation profile, cycling network layer, sliders per mode, phone | Met | `scripts/ui_check_bike.mjs` (desktop and 390 px); confirmed by the user on a PC and a phone |
| 10 | Interface additions: Normal basemap by default, hybrid satellite, linked profile, automatic day / night | Met | `ui_check_bike.mjs`; methodology 22; confirmed by the user |
| 11 | GIRA: documented source and licence, locations only with the availability note, data date and hours | Met | OpenStreetMap stations (ODbL), EMEL file as a check only (methodology 23, `data_sources.md`); note, date and hours on the card and the layer |
| 12 | GIRA routing: three parts, station links as walking, walk factor 2, 1 + 1 min, "worth it" only with both conditions, electric / classic | Met | `safepath_core/gira.py`; `tests/test_gira.py` (synthetic); examples `v03_gira_examples.md` |
| 13 | GIRA interface: "Uso a GIRA", three parts, stations, optional layer off by default with stations out of service in another style, Elétrica / Clássica, "no station" message with the distance | Met | `scripts/ui_check_gira.mjs` (desktop and phone); GIRA API tests (profile lisboa); tested by the user on a PC and a phone on 2026-12-01: works well, no problems |
| 14 | Normal walking and cycling routes identical after GIRA | Met | 300 walking and 200 cycling random trips identical; same cycling cards before and after "Uso a GIRA" in the UI check |
| 15 | Per-parish sensitivity of the cycling mode and of GIRA | Met | `v03_parish_sensitivity.md` (methodology 24); GIRA coverage per parish `v03_gira_coverage.md` |
| 16 | Performance | Met | Core time per request: cycling routes median 10 ms (p95 10), GIRA trip median 64 ms (p95 73), on 1,182 and 2,354 requests |
| 17 | Tests pass | Met | 110 tests (`pytest`, profile areeiro) plus 3 GIRA API tests with `SAFEPATH_PROFILE=lisboa` |
| 18 | Documentation: methodology, data sources, README, roadmap | Met | Methodology sections 19–24; `data_sources.md` (LiDAR, CML, OSM cycling, GIRA); roadmap updated |
| 19 | Perception survey (walking) at the end of v0.3 | **Not met (deferred, no date)** | Postponed without a date on 2026-12-01; kept in the roadmap (pairs to be regenerated with the v0.3 scoring over the DGT 2025 orthophotos) |
| 20 | Moved out of v0.3 by decision | — | Population (BGRI): future version tied to the author's thesis; PT/EN selector and the GIRA station name on a tap (phone): v0.4 |

## Known limitations (v0.3)

- The cycling mode and GIRA are **not validated**: network rules, weights, speeds, the electric-bicycle variant and the
  "worth it" rule are illustrative; a perception survey with cyclists is planned for later.
- GIRA uses station **locations only**: no live bicycles or free docks (no public documented source); the user is told
  to confirm in the GIRA app. Stations out of service are known only from a manual check in the app.
- GIRA stations come from OpenStreetMap; one station has no number or name there and 13 carry an out-of-date
  `fixme`, to be checked on site. The EMEL open-data file had about 74% of the network.
- Coverage shares count the paths of Monsanto as walking network, which understates the coverage of where people live.
- Slopes: field check pending; the terrain model gives the ground under bridges and tunnels, interpolated there.
- On a phone the name of a GIRA station is not shown on a tap (v0.4).
- The API texts are in English, some interface labels in Portuguese (PT/EN selector in v0.4).

## Acceptance criteria (v0.2)

Requirements of the v0.2 plan (2026-11-18) and of the decisions taken during it.

| # | Criterion | Status | How it was verified |
|---|---|---|---|
| 1 | Municipality boundary (official) with a configurable margin; Areeiro kept as a profile | Met | CAOP 2025 municipality (100.05 km²) + `study_area.network_buffer_m` 300 m; `profiles/areeiro.yaml`; `tests/test_profiles.py` |
| 2 | City-wide data; CML coverage and dates by parish | Met, dates partly | Network, features, CML trees and lighting for the municipality; coverage by parish in `documentation/lisboa/data_audit_freguesias.md`. Neither CML dataset has dates per parish or per record (only dataset dates), recorded in `data_sources.md` |
| 3 | Data audit by parish | Met | `documentation/lisboa/data_audit_freguesias.md`, `data_audit.md`; `scripts/audit_parishes.py`, `scripts/audit_data.py` (90 s, with progress) |
| 4 | Independent core library (no FastAPI, no OSMnx) on generic layers | Met | `backend/safepath_core/`; `tests/test_core_library.py` checks the imports and runs scoring and routing on synthetic layers |
| 5 | v0.1 reproducible on the Areeiro profile | Met | `tests/test_regression_areeiro.py`: 20 pairs × 4 variants × 3 routes identical (with `routing.v01_endpoints`); scored columns equal to 1e-9 |
| 6 | Performance for the whole city; segments by bounding box and zoom | Met | `data/lisboa/processed/benchmark.json`: startup 4.5 s, 550 MB; route request median 112 ms (p95 136); segments at zoom 15 median 44 ms (p95 72), about 160 KB gzipped |
| 7 | Clicks anywhere in the municipality; parish boundaries | Met | Click outside refused in the browser and by the API; `scripts/ui_check.mjs` (desktop and 400 px) |
| 8 | City view: mean score per dimension and completeness by parish | Met | `GET /api/parishes`; city view below zoom 15 with a table; ⚠ for completeness below 65% |
| 9 | Per-parish sensitivity: where does SafePath make a difference? | Met | `documentation/lisboa/parish_sensitivity_summary.md` (main version without lighting, sensitivity with it; completeness vs gain) |
| 10 | Weak night lighting map | **Not met (withdrawn)** | Three manual checks (90 streets) did not validate the indicator; the category was withdrawn and lighting left the scores (`methodology.md`, sections 13–17). Kept only as an experimental description of the data |
| 11 | Data decisions recorded (CAOP, margin, sidewalk check, inventory coverage, mask, exclusions, cemeteries) | Met | `methodology.md` sections 11–17, `data_sources.md`, `config/base.yaml`, `profiles/lisboa.yaml` |
| 12 | Tests pass | Met | 92 tests (`pytest`) |
| 13 | DEM of 2 m or better recorded for v0.3 | Met | DGT LiDAR 2024 (50 cm and 2 m, CC BY 4.0) in `data_sources.md` and `development_roadmap.md` |

## Known limitations (v0.2)

- Public lighting not validated and not scored (see the main result above).
- Perceived safety is scored only by a proxy of commercial activity (OSM), not by data on how safe people feel.
- Differences between parishes partly reflect OSM mapping completeness (ρ +0.61 with the share of trips with an
  alternative).
- 491 roundabout segments of main roads (10.9 km) have no `foot`/`sidewalk` tags and stay in the walking network;
  pedestrians usually walk on separately mapped sidewalks there. No rule was added.
- Accessibility rests on sparse OSM tags (surface, kerbs, widths); sidewalks are often inferred (labelled estimated).
- Slopes (v0.3): from the DGT LiDAR MDT 2 m; checked against the CML street slopes and the funiculars, field check pending (methodology section 19).

## Acceptance criteria (v0.1)

| # | Criterion | Status | How it was verified |
|---|---|---|---|
| 1 | Starts locally with the documented commands | Met | `uvicorn …` and `npm run dev` as in steps 5–6; `/api/health` ok, page served |
| 2 | Real pedestrian network loaded from disk | Met | 4954 nodes, 12 422 directed edges, EPSG:3763, OSM 2026-11-17; loaded once at startup |
| 3 | `data_audit.md` reports completeness per attribute | Met | `documentation/areeiro/data_audit.md` |
| 4 | Two clicks return pedestrian routes on the map | Met | Automated headless-browser clicks; manual use on PC and phone |
| 5 | Distance, duration, detour, dimension scores, completeness, explanation | Met | API response validated against the schema (tests) |
| 6 | Weights change scores and, where possible, routes | Met | Road-safety-first weights change a test pair's route (1349 m → 1370 m) and score; sliders recalculate |
| 7 | Unavailable dimensions and missing data shown as such | Met, partly demonstrated | Missing variables carry the `unavailable` label, never 0 (e.g. 1460 segments without surface). No dimension is unavailable in Areeiro, so the dimension-level label is covered by synthetic tests only |
| 8 | Effectively identical routes reported as identical | Met | `same_as` by geometric overlap (15 m, 80%) and by minimum gain (2 points) |
| 9 | Sensitivity analysis and survey export run and write files | Met | `sensitivity.csv` (5600 rows) and summary; four survey files |
| 10 | Tests for network, scoring, routing and API pass | Met | 72 passing |
| 11 | `methodology.md` documents the method and limitations | Met | `documentation/methodology.md` |
| 12 | Usable on a phone | Met | Tested by the user on a real phone over Wi-Fi and on the PC on 2026-11-17; also checked at 400 px width in a headless browser |

**Basemap themes.** Light (OpenFreeMap positron), Normal (OpenFreeMap liberty) and Satellite (DGT 2025
orthophotos) were checked by the user on 2026-11-17 on the PC and the phone: all three render, with their
attribution. Automated tests block every basemap request, because the tile policies prohibit automated clients.

## Known dependency advisory (2026-11-17)

`npm audit` reports a high-severity ReDoS advisory in `picomatch` (GHSA-fc5q-39xc-vjpf), reached through
`vite → tinyglobby → fdir`. The advisory covers every `picomatch` version, so no patched release exists; the only
automatic "fix" is a downgrade to vite 6.2.7, which would bring back the older esbuild dev-server advisory. The
affected code runs only in the development server and the build (file-glob matching on patterns from the project's
own configuration), not in the browser bundle. Re-run `npm audit` and update vite when a fixed release is available.

## Configuration

All tunable values (study area, CRS, walking speed, weights, lambda, detour limit, completeness
threshold, overlap limit, snapping distance, basemap) are in `config/base.yaml`; each profile (`profiles/<name>.yaml`) adds its
study area and may override any value. The weights and
routing parameters are illustrative starting values, not validated constants.


## Licence

Copyright (c) 2026 Francisco Tomás Ferreira. All rights reserved. The code and documentation are public
so that they can be read; they may not be reused, copied, modified or redistributed without the author's permission.
The data keep their own licences (OpenStreetMap ODbL, Câmara Municipal de Lisboa CC0, DGT CC BY 4.0; see
`documentation/data_sources.md`) and are not included in this repository. See [LICENSE](LICENSE).

## Credits

The original concept came from a group project for a course at IGOT, Universidade de Lisboa. This implementation is by
Francisco Tomás Ferreira. The code was developed with the help of an AI coding agent (Claude Code); specification, data
decisions and validation are my own. SafePath is an independent project, with no connection to the Câmara Municipal de
Lisboa or to EMEL.

*PT:* O conceito original nasceu de um trabalho de grupo de uma cadeira do IGOT, Universidade de Lisboa. Esta
implementação é de Francisco Tomás Ferreira, com o apoio de um agente de IA (Claude Code); a especificação, as decisões
sobre os dados e a validação são minhas. O SafePath é um projeto independente, sem ligação à Câmara Municipal de Lisboa
nem à EMEL.
