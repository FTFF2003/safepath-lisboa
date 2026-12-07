# SafePath — development roadmap

Planned work beyond the current version. Nothing here is implemented yet; each item needs its own plan, data audit
and approval before work starts.

## v0.2 — second stage (done)

Whole municipality of Lisbon: profiles, CAOP boundaries, independent core library (`backend/safepath_core/`), city
interface, lamp-distance indicator (not validated; methodology sections 11–15), per-parish sensitivity (Phase 5),
tests and documentation (Phase 6).

## v0.3 — third stage (done on 2026-12-01; the state published here)

Slopes from the DGT LiDAR 2024 (MDT 2 m) in the walking accessibility score and by direction in the cycling mode
(methodology 19); travel modes in the core library (20); cycling mode, not validated (21); interface additions:
bicycle button, linked elevation profile, Normal basemap by default, hybrid satellite, automatic day / night (22);
GIRA trips, walk + shared bicycle + walk, with stations from OpenStreetMap (23); per-parish sensitivity of the
cycling mode and of GIRA (24). Acceptance criteria with their status in the README ("Acceptance criteria (v0.3)").
The plan written on 2026-11-26 is kept below for the record; what changed against it is recorded in the methodology
(e.g. GIRA stations from OSM instead of the EMEL file, lighting weight 0 in the cycling mode).

### Still open from v0.3

- **Perception survey (walking): deferred without a date (decision 2026-12-01).** When it is resumed: pairs generated
  again with the v0.3 scoring and images over the DGT 2025 orthophotos ("Percurso N", route ends on the markers, thick
  lines with a white outline); selection rules and analysis plan in `methodology.md`, section 18.
- **Field check of the slopes** (inclinometer sample `slope_field_sample.xlsx`, hidden key): optional, not blocking.

<details><summary>Plan of v0.3 as written on 2026-11-26</summary>


### 1. Slopes from the DGT LiDAR 2024

- Source: DGT, "Dados LiDAR de Portugal continental" (2024 flight), terrain model (MDT) at 50 cm and 2 m, CC BY 4.0
  (see `data_sources.md`, "Candidates for v0.3"). Download mechanics for lot 3 (Lisbon) still to be checked.
- Use: slope of each segment (accessibility; a slope variable in the cycling mode), from heights sampled along the
  segment; steps and bridges need care (heights of the terrain, not of the structure).

### 2. Cycling mode

**Interface.** The walking mode stays active by default. A button with a bicycle icon recalculates the safest
cycling route between the same origin and destination; the walking routes stay available.

**Core (`safepath_core`).** Modes (walking, cycling) each get their own network and their own criteria, with the same
routing engine (CSR graph, cost = length × (1 + λ(1 − S/100)), detour limit, overlap check).

**Cycling network.**
- No steps.
- Sidewalks and footways only with `bicycle=yes` or `bicycle=designated`.
- One-way streets respected (`oneway`), except contraflow allowed for bicycles (`oneway:bicycle=no`,
  `cycleway=opposite*`, `cycleway:*=opposite_lane`).
- Motorways and roads with `bicycle=no` excluded.

**Criteria.**
- Cycling infrastructure: segregated (`highway=cycleway`, `cycleway=track`), painted lane (`cycleway=lane`), shared
  (`cycleway=shared_lane`, bus lanes open to bicycles), none.
- Exposure to motor traffic (road class, speed limit, lanes), as in the walking road-safety dimension.
- Slope (from item 1).
- Surface: calçada (Portuguese pavement), cobblestones (`sett`, `cobblestone`), tram rails (`railway=tram` on or along
  the segment).
- Lighting with a lower weight (the lamp-distance measure was not validated for pedestrians; any use for cyclists
  needs its own check).

**Data to verify (checked 2026-11-26 by web search, not downloaded):**

| Dataset | Publisher | Licence | Date | Notes |
|---|---|---|---|---|
| OSM cycleways and cycling tags (`highway=cycleway`, `cycleway*`, `bicycle`, `oneway:bicycle`) | OpenStreetMap contributors | ODbL 1.0 | current (downloaded when used) | Completeness to audit against the CML network, as for the walking tags |
| "Rede Ciclável" | Câmara Municipal de Lisboa (Lisboa Aberta) | CC BY on dados.cm-lisboa.pt and CC BY 4.0 on dados.gov.pt; the ArcGIS layer states CC0 | last update 2025-11-04 (portal) | GeoJSON via the CML ArcGIS hub; "cartografia não homologada". The licences listed differ: attribute the CML |
| "Ciclovias da Cidade de Lisboa" (older) | CML, on dados.gov.pt | CC0 | 2019-03-07 | Superseded by "Rede Ciclável" |
| "Estações GIRA" (bike-share stations) | EMEL | CC BY-SA on dados.emel.pt; CC BY 4.0 on dados.gov.pt and dados.cm-lisboa.pt | updated within 24 h (portal) | CSV, JSON, DATEX II; location, opening hours, prices. A historical series (bicycles and empty docks) also exists. No documented public API |
| "Estacionamento para velocípedes" | CML, on dados.gov.pt | to check | to check | Bicycle parking |

The licences differ between portals for the same datasets; each must be checked on the publisher's own page before
use, as was done for the CML lighting.

### 3. Perception survey (end of v0.3)

Deferred from v0.2 (decision 2026-11-26): pairs generated again with the v0.3 scoring and images over the DGT 2025
orthophotos; selection rules and analysis plan in `methodology.md`, section 18.

</details>

## v0.4 (planned; added 2026-11-30)

### Language selector PT/EN

A PT/EN selector in the interface, Portuguese by default. It needs the texts generated by the API (route
explanations, warnings, notes, labels of dimensions and variables) in both languages as well as the interface
strings: translating only the interface would mix the two languages on screen (decision 2026-11-30).

### GIRA station name on a phone (added 2026-12-01)

On a computer the pointer over a GIRA station shows its number and name (and "Fora de serviço" when checked out of
service); on a phone a tap on the map sets the origin or the destination, so the name is not shown. v0.4: show the
station name on a tap on a phone (e.g. a tap on a station opens a small label with a button to use it as the origin
or the destination), without breaking the two-tap route.

## Later: cycling perception survey (decision 2026-11-26)

The v0.3 cycling mode is labelled "não validado". A perception survey of the cycling routes, answered by cyclists,
is planned for a later version (the v0.3 survey covers walking only).

## Future version: population (moved out of v0.3 on 2026-11-26)

Linked to the population estimate of the author's thesis; to be planned together with it.

### Population (Census 2021, BGRI)

- Source: INE, BGRI 2021 (Base Geográfica de Referenciação de Informação), statistical sections and subsections with
  Census 2021 counts, GeoPackage at mapas.ine.pt/download/index2021.phtml. Part of the high-value datasets under EU
  Regulation 2023/138 (INSPIRE metadata); the licence text of the 2021 files is still to be checked.
- Use: how many residents live near segments in each category (e.g. without pedestrian infrastructure, without
  lamp data, far from crossings), by parish; areal weighting from subsections to nearby segments.
- Licence of the BGRI 2021 not confirmed (checked 2026-11-26: mapas.ine.pt unreachable; the BGRI 2011 is CC BY 4.0).
