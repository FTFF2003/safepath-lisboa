# Data sources

Every dataset used, or considered, by the SafePath test application. A dataset is used only after
its existence, coverage and licence have been checked.

Files, counts and dates below describe the `areeiro` profile (v0.1 pilot); its data live in `data/areeiro/`.
User-supplied CML lighting files are shared by all profiles in `data/shared/cml/`. The `lisboa` profile (v0.2)
is documented here from Phase 2 on.

## In use

### OpenStreetMap — pedestrian network and features

| Field | Value |
|---|---|
| Source | OpenStreetMap, via the Overpass API (`https://overpass-api.de/api`) and Nominatim, using OSMnx 2.1.2 |
| URL | https://www.openstreetmap.org |
| Acquired | 2026-11-17 (network and features 02:59 UTC, re-downloaded with the 300 m margin); exact timestamp in `data/areeiro/processed/network_metadata.json` |
| Coverage | Freguesia do Areeiro, Lisboa (OSM relation 6384163, 1.718 km²) plus a 300 m margin (`study_area.network_buffer_m`): 3.834 km² routing network area. Clicks are accepted inside the parish only |
| CRS | Downloaded in EPSG:4326; processed and measured in EPSG:3763 (ETRS89 / Portugal TM06) |
| Licence | Open Database License (ODbL) 1.0 — © OpenStreetMap contributors. Attribution required; derived databases shared under ODbL |
| Files | `data/areeiro/raw/pilot_walk_raw_unsimplified.graphml`, `data/areeiro/raw/osm_features_raw.gpkg` (untouched); `data/areeiro/networks/pilot_walk.graphml`; `data/areeiro/processed/{study_area,segments,features}.gpkg` |

Processing steps (`scripts/download_network.py`):

1. Geocode the study area name; use the returned administrative polygon (fallback point + radius was not needed); buffer it by 300 m (EPSG:3763) for the download, because the parish boundary cuts the Alameda garden.
2. Download the `walk` network unsimplified, all components, with the tags listed in `backend/app/network/tags.py`.
3. Remove trunk/primary/secondary/tertiary road tunnels lacking `foot=yes|designated|permissive`
   (about 2.8 km of segment in the margin area, mainly Túnel da Avenida João XXI). Configurable: `network.exclude_motor_tunnels`.
4. Simplify, without merging ways whose scored tags differ (`edge_attrs_differ`) and keeping nodes tagged
   `highway`, `crossing`, `kerb` or `barrier` (`node_attrs_include`).
5. Project to EPSG:3763, keep the largest weakly connected component, recompute every length from the projected geometry.
6. Download point and polygon features (street lamps, crossings, trees, tree rows, parks, shops, amenities) and split them into layers.

Known limitations:

- A missing tag is missing information, not a negative value (a missing `lit` does not mean unlit).
- Feature mapping completeness (lamps, trees, shops) cannot be checked from OSM itself.
- Sidewalks are often mapped as separate footways, but roads are never tagged `sidewalk=separate` in this area.
- OSMnx sets `oneway=False` on every edge of a walk network; that value is not an OSM observation.
- OSM changes continuously; results refer to the acquisition date above.
- Some mapped paths are not connected to the rest of the network (e.g. about 320 m of paths and steps in the
  Alameda garden, 6–38 m from the nearest connected way). They are dropped with the small components; no
  connections are invented.

### CML — tree inventory (Arvoredo)

| Field | Value |
|---|---|
| Source | Câmara Municipal de Lisboa, Geodados (ArcGIS Hub). Item "Ambiente DMEVAE", owner `geodados_CML`, layer 0 "Arvoredo" |
| URL | Item: https://www.arcgis.com/home/item.html?id=d2eb1eb1cfae400496bec1aeec4e25b2 — layer: https://services.arcgis.com/1dSrzEWVQn5kHHyK/arcgis/rest/services/Ambiente_DMEVAE/FeatureServer/0 |
| Acquired | 2026-11-17 03:00 UTC (re-queried for the routing network area); data last edited 2026-11-13 09:26 UTC (layer `editingInfo`) |
| Coverage | Query by the bounding box of the routing network area (+100 m) in EPSG:4326, 5 pages; 8583 records in the box, 4950 inside the routing network area (2208 inside the parish itself) |
| CRS | Service native EPSG:3857; requested as EPSG:4326 (`outSR=4326`), processed in EPSG:3763 |
| Licence | Creative Commons CC0 (as stated on the item: "Aplica-se a licença Creative Commons CCZero"). The item also says: "Cartografia não homologada, não podendo ser utilizada para fins legais … devendo ser citados os créditos do autor". Credit: CM Lisboa |
| Files | `data/areeiro/raw/cml/arvoredo/page_000..002.geojson` (verbatim responses), `item.json`, `layer.json`; `data/areeiro/raw/cml/acquisition.json` (query parameters); layer `cml_tree` in `data/areeiro/processed/features.gpkg` |

Processing (`scripts/fetch_cml_data.py`): query `where=1=1`, envelope intersects, `outFields=*`, `f=geojson`,
ordered by `GESP_C_PK`, paginated with `resultOffset` (2000 per page); pages read as UTF-8; projected to
EPSG:3763; clipped to the study area + 100 m; `live_tree` = `OCUPACAO == "Árvore"` (missing occupation → unknown).

Limitations: records include empty tree pits (`Vazia`), removed trees, stumps and paved pits; 164 records inside
Areeiro have no occupation. Public trees only (maintained by CML/JF); private trees are absent. No canopy size;
trunk perimeter (`PAP`) could refine the shade proxy later. Not official (homologated) cartography.

### CML — public lighting inventory ("Instalações de Iluminação Pública")

| Field | Value |
|---|---|
| Source | Câmara Municipal de Lisboa, Lisboa Aberta, dataset "Instalações de Iluminação Pública". File downloaded manually by the user: `instalacoes-de-iluminacao-publica.zip` (three shapefiles: arm-mounted, column/suspended, special lighting) |
| URL | Lisboa Aberta dataset page (not reachable automatically: HTTP 403); download done in a browser by the user |
| Acquired | Placed in `data/shared/cml/` on 2026-11-17. **Data date: 2020-07-07** (dataset update date on the portal); files inside the zip dated 2020-01-10 |
| Coverage | 72130 points for Lisbon; 2062 inside Areeiro (columns/suspended 1781, arm-mounted 159, special 122); 4150 inside the routing network area |
| CRS | No `.prj` in the zip. EPSG:3763 assigned and verified: the 210 OSM street lamps lie a median 2.5 m from the nearest CML point (64% within 5 m) |
| Licence | **CC0-1.0**, confirmed by the user on the Lisboa Aberta dataset page on 2026-11-17 |
| Files | `data/shared/cml/instalacoes-de-iluminacao-publica.zip` (untouched); members extracted under ASCII names (`braco`, `coluna_suspensao`, `especial`; the original names are badly encoded in the zip) to `data/shared/cml/iluminacao_publica_2020/`; layer `cml_street_lamp` in `data/areeiro/processed/features.gpkg` |

Processing (`scripts/fetch_cml_data.py`): the three files are merged with a `tipo` column, EPSG:3763 assigned,
clipped to the routing network area + 100 m.

Consistency with the 2016 version (`iptotallisboaetrs89.zip`, files dated 2016-10-11, also CML): 2068 points in
Areeiro then, 2062 now; 99.2% of the 2016 points have a 2020 point within 1 m. The 2016 file is kept for reference only.

Limitations: data from 2020, so changes since then are not reflected; no power, height or working status; 7 duplicate
positions in Areeiro (kept); a lamp near a segment does not prove the segment itself is evenly lit.

### Basemap (display only, not analysed)

| Theme | Provider | Terms (checked 2026-11-17) |
|---|---|---|
| Light | OpenFreeMap, style `positron` | https://openfreemap.org/tos/ — free, no key or registration, no limit on map views; no SLA, may be discontinued without notice; automated data collection prohibited. Style, glyphs, sprites and vector tiles from tiles.openfreemap.org; attribution "OpenFreeMap © OpenMapTiles Data from OpenStreetMap" added by the style |
| Normal (default from 2026-11-29) | OpenFreeMap, style `liberty` | Same terms as above |
| Satellite | DGT "Ortofotos 25 cm - Portugal Continental - 2025", WMS `https://geo.dgterritorio.gov.pt/wms/ortos2025`, layer `Ortos2025-RGB` | Licence **CC BY 4.0** (dados.gov.pt dataset `ortofotos-25-cm-portugal-continental-2025`, last modified 2026-11-04; High-Value Dataset, Regulation (EU) 2023/138). WMS capabilities: "Fees: no conditions apply", "AccessConstraints: None"; EPSG:3857 supported; bounding box covers mainland Portugal; aerial photography, GSD 0.25 m. Coverage of Areeiro confirmed with one GetMap request. Attribution shown: "Ortofotos 2025 © Direção-Geral do Território (DGT), CC BY 4.0". Esri World Imagery was not needed. **Hybrid (2026-11-29):** the label layers of the OpenFreeMap `liberty` style (street, neighbourhood and place names, main points of interest, transit, water; no polygons or lines) are drawn over the orthophotos as white text with a dark halo, under the OpenFreeMap terms; attribution "Etiquetas: OpenFreeMap © OpenMapTiles Data from OpenStreetMap" next to the DGT one |
| — (config only) | OpenStreetMap standard tiles (`basemap.provider: osm`) | https://operations.osmfoundation.org/policies/tiles/ — interactive viewing by a human; attribution visible; bulk/offline download and headless bots that pan/zoom prohibited |

Automated UI tests block every basemap request (both policies prohibit automated clients); to check the hybrid
labels, `scripts/ui_check_bike.mjs` can serve a local copy of the `liberty` style (fetched once by hand), while tiles,
glyphs and sprites are still refused locally. Rendering of the three
themes, with their attribution, was confirmed manually by the user on 2026-11-17 on a PC and a phone.

## Profile `lisboa` (v0.2)

### CAOP 2025 — official administrative boundaries

| Field | Value |
|---|---|
| Source | Direção-Geral do Território (DGT), "Carta Administrativa Oficial de Portugal - CAOP2025 (Continente)" |
| URL | https://dados.gov.pt (dataset page); file https://geo2.dgterritorio.gov.pt/caop/CAOP_Continente_2025-gpkg.zip |
| Acquired | 2026-11-18 (zip last modified 2026-02-02; dataset updated on dados.gov.pt 2026-10-23) |
| Coverage | Mainland Portugal; used: municipality of Lisboa (`dtmn` 1106, 100.05 km²) and its 24 parishes (`cont_freguesias`, `municipio = 'Lisboa'`) |
| CRS | EPSG:3763 |
| Licence | CC BY 4.0 (dados.gov.pt `cc-by`). Attribution: CAOP 2025 © DGT |
| Files | `data/shared/caop/CAOP_Continente_2025-gpkg.zip` (untouched), extracted to `data/shared/caop/extracted/`; layers `study_area` and `parishes` in `data/lisboa/processed/study_area.gpkg` |

Note: the OSM relation for Lisbon (5400890) measures 86.9 km², the CAOP municipality 100.05 km²; the CAOP polygon is
the official one and is used for the study area, the 300 m margin and the parishes.

**Parish names** are normalized to the CAOP names with an accent-, case- and punctuation-insensitive key
(`app/network/parishes.py`). In CML Arvoredo, `FREG_2012` has 25 values for 24 parishes ("Alcantara" besides
"Alcântara"); both map to Alcântara, and every value matches a CAOP parish. For trees inside the municipality the
normalized `FREG_2012` equals the CAOP parish containing the tree in 99.7% of records.

### OpenStreetMap — Lisbon

Same source, licence and processing as for Areeiro (section above), for the municipality + 300 m (114.8 km²).
Acquired 2026-11-18 00:56 UTC through the public Overpass API at the first attempt (no fallback to a Geofabrik
extract was needed). Raw: 177,727 nodes, 397,940 directed edges. Motor-road tunnels removed: 366 directed edges
(10.3 km directed). Largest component kept: 709 components before, 2,717 nodes and 4,648 directed edges dropped.
Result: 68,197 nodes, 179,588 directed edges, 89,794 segments, 2,904 km (2,731 km inside the municipality). Features:
68,345 (2,639 street lamps, 8,620 crossings, 16,715 trees, 959 tree rows, 390 parks, 6,112 shops, 32,988 amenities).

### CML datasets — whole municipality

- **Lighting** (same file as for Areeiro, `data/shared/cml/`): all 72,130 points lie inside the municipality
  (columns/suspended 50,664, arm-mounted 15,629, special 5,837). CRS check against the 2,639 OSM lamps of the city:
  median 2.1 m to the nearest CML point, 70% within 5 m. **Dates per parish are not available**: the points carry no
  date; the only date is the dataset's (2020-07-07).
- **Trees** (Arvoredo, ArcGIS FeatureServer): 82,059 records in the network-area bounding box, 42 pages, accessed
  2026-11-18 00:56 UTC; layer last edited 2026-11-13. All records lie in the municipality and **all 24 parishes are
  covered** (counts by parish in `documentation/lisboa/data_audit_freguesias.md`). **Dates per parish are not
  available**: the layer has no date field and no editor tracking; only the layer-level last edit date exists.
- Outside the municipality (300 m margin, 6% of segments, 173 km) the CML datasets have no data: their variables are
  **unavailable** there, never scored as absent (decision of 2026-11-18).

### OpenStreetMap green areas — Lisbon (v0.2 Phase 3)

`scripts/fetch_green_areas.py`, public Overpass API through OSMnx, 2026-11-18, ODbL. Polygons in the network area
tagged `leisure` = park, garden, nature_reserve, dog_park; `landuse` = forest, grass, recreation_ground,
village_green, meadow; `natural` = wood, scrub, grassland, heath: 4,934 polygons (1,050 leisure, 3,030 landuse,
910 natural; 38.9 km² before overlaps). Layer `green_area` in `data/lisboa/processed/features.gpkg`. Used only to
separate paths inside parks, gardens and woodland (e.g. Monsanto) from streets in the weak-lighting view
(decision of 2026-11-18); not used in any score (the comfort variable `parks` keeps `leisure=park`).

## Profile `lisboa`, v0.3 (Phase 1 audit, 2026-11-26)

### DGT — LiDAR 2024 terrain model (MDT 2 m)

| Field | Value |
|---|---|
| Source | Direção-Geral do Território (DGT), "Dados LiDAR de Portugal continental", collection **MDT-2m** (digital terrain model; the MDS surface model and the LAZ point cloud were not used) |
| Catalogue | Centro de Dados da DGT, STAC listing `https://cdd.dgterritorio.gov.pt/dgt-be/v1/collections` (public); download requires a free CDD account (done by the user; no credentials stored or used by the scripts). About 200 km² per download |
| Metadata | SNIG record 077a8c94-8b46-4a8a-8796-0d7fc4662f0c ("Dados LiDAR de Portugal continental") |
| Licence | **CC BY 4.0** (SNIG metadata: "Licença de utilização - CC-BY-4.0"). Attribution: "MDT LiDAR 2024 © DGT, CC BY 4.0" |
| Acquired | 2026-11-26, manual download by the user over two polygons drawn by hand (approximately `data/lisboa/raw/dgt_lidar/areas/city_mdt2m.*`, made by `scripts/make_lidar_areas.py`: network area + 100 m, 119.7 km²); tiles outside the area deleted |
| Files | `data/lisboa/raw/dgt_lidar/mdt_2m/`: 140 tiles of 1 km × 1 km, names as delivered (`MDT-2m-XXXYYY-MM-YYYY_v01.tif`; square left = 1000·XXX − 200 000 m, top = 1000·YYY − 300 000 m), 135 MB |
| Format | GeoTIFF, Float32, metres, nodata −999, EPSG:3763 (ETRS89 / Portugal TM06, same as the network) |
| Flight dates | from the file names: July 2024 (137 tiles), June 2024 (3) |
| Coverage | 100% of the 2894 km of the walking network area has a complete height profile; no nodata pixels. Twelve squares of the area were not downloaded: they hold no network edge (river or margin) |
| Accuracy | Vertical accuracy not found in the pages read (the DGT technical presentation could not be opened); point density 10 pts/m² (DGT) |
| Audit | `scripts/audit_lidar.py` → `documentation/lisboa/v03_lidar_audit.md`. Grades by parish, steps (median 16.7%: the relief is captured), bridges and tunnels (the MDT is the ground, not the deck: to be interpolated between the ends in Phase 2). OSM `incline`: only 20 edges with a numeric value, too few to validate against |

**MDT 50 cm: tested, not used (decision 2026-11-26).** Nine 50 cm tiles (`MDT-50cm`, July 2024) were downloaded for a
test zone with the steepest and narrowest streets — the parishes of Misericórdia and Santa Maria Maior + 100 m
(Santa Maria Maior has the largest share of steps in the network, 6.7%; the Baixa and the riverfront are flat
controls). Comparison on 5346 ground edges (129 km), heights every 1 m, bilinear:

| Measure | 2 m − 50 cm |
|---|---|
| Height at the start node | median +0.00 m; 95% of edges within 0.15 m |
| Mean grade of an edge | median +0.00 points; within 1 point for 92% of edges, within 2 points for 97%; Spearman ρ 0.981 |
| Steepest 10 m window | median −0.12 points; within 2 points for 94% of edges |
| Same grade class (0/2/5/8/12/20 %) | 93% of edges, 96% of length |
| Within 1 point, by type | footways/pedestrian 90%; road edges ≥ 15 m 98%; short road edges < 15 m 95% |

The large differences are on edges shorter than 20 m. The 2 m model is enough for v0.3; the 50 cm tiles were deleted
after this comparison to free space (one 50 cm tile is ~19 MB against ~1 MB at 2 m).

Other elevation sources checked on 2026-11-18 (not used): CML "Modelo Digital de Terreno" (2012 altimetric model,
CC0, resolution not stated; manual download only) and DGT coastal MDT 1–2 m (2008–2015; coastal strip only, licence
not specified).

### CML — street slopes ("Mob_declives"), used only to validate the LiDAR slopes

| Field | Value |
|---|---|
| Source | Câmara Municipal de Lisboa, ArcGIS item a557c10e19a44f0e9592c7b63bae8d3b "Mob_declives" (owner geodados_CML), layer `rede_declive`, FeatureServer `https://services.arcgis.com/1dSrzEWVQn5kHHyK/arcgis/rest/services/Mob_declives/FeatureServer/0`. Description: "Dados sobre o declive da rede viária, calculado a partir da inclinação longitudinal nas vias de Lisboa" |
| Licence | "Cartografia não homologada, não podendo ser utilizada para fins legais. Aplica-se a licença Creative Commons CCZero … devendo ser citados os créditos do autor" ("CMLISBOA 2022") |
| Acquired | 2026-11-26 23:58 UTC by `scripts/validate_slopes.py --fetch`; raw pages and licence in `data/lisboa/raw/cml/declives/` |
| Content | 22 098 road-centreline lines (1642 km): Max_Z, Min_Z, slope (% = (Max_Z − Min_Z) / length), up/down lengths and slopes; records dated 2012 (DTM_ADD), so from the CML 2012 altimetry (the same origin as the CML "Modelo Digital de Terreno", whose download is refused to automated requests); last data edit 2024-08-22 |
| Use | Independent check of the LiDAR slopes only (methodology, section 19; `documentation/lisboa/v03_slope_validation.md`). Not used in the score |

### CML — "Rede Ciclável" (cycling network)

| Field | Value |
|---|---|
| Source | Câmara Municipal de Lisboa, ArcGIS item 440b7424a6284e0b9bf11179b95bf8d1 "Ciclovias" (owner geodados_CML), FeatureServer `https://services.arcgis.com/1dSrzEWVQn5kHHyK/arcgis/rest/services/Ciclovias/FeatureServer/0`; also listed on dados.gov.pt ("Rede Ciclável", Município de Lisboa) |
| Licence | The ArcGIS item: "Cartografia não homologada, não podendo ser utilizada para fins legais. Aplica-se a licença Creative Commons CCZero … devendo ser citados os créditos do autor" ("CM Lisboa 2026"); dados.gov.pt lists it as CC BY 4.0. Attributed to the CML in any case |
| Acquired | 2026-11-26 22:26 UTC by `scripts/fetch_cycling_data.py`; raw pages and licence text in `data/lisboa/raw/cml/rede_ciclavel/` |
| Data date | last data edit 2026-11-20 (not the 2025 edition: the service holds the current network) |
| Content | 1087 lines (1084 inside the municipality, 296 km), all "Executado"; fields TIPOLOGIA, NIVEL_SEGREGACAO, HIERARQUIA, ANO (2001–2026, filled for 82%), FREGUESIA, COMP_M |
| Audit | `scripts/audit_cycling.py` → `documentation/lisboa/v03_cycling_audit.md`: physical separation 119 km, visual (painted lane) 8 km, shared/coexistence 169 km (30+Bici 86 km, trails 59 km) |

### OpenStreetMap — cycling network (v0.3 Phase 4)

| Field | Value |
|---|---|
| Source | OpenStreetMap via Overpass (OSMnx 2.1.2, network type `bike` with a custom filter; `scripts/build_bike_network.py`); ODbL 1.0 |
| Acquired | 2026-11-27, network area (municipality + 300 m); raw unsimplified graph kept in `data/lisboa/raw/bike_raw_unsimplified.graphml` (189 422 nodes, 370 767 directed edges) |
| Result | `data/lisboa/networks/bike.graphml`: 50 801 directed edges, 2967 km after the rules of methodology section 21; summary in `data/lisboa/processed/bike_network_summary.json` |
| Use | Cycling mode (not validated), with the CML "Rede Ciclável" (classes, contraflow, shared paths) and the tram rails below |

### OpenStreetMap — GIRA stations (v0.3, GIRA; source since 2026-12-01)

| Field | Value |
|---|---|
| Source | OpenStreetMap, `amenity=bicycle_rental` + `network=Gira` (operator EMEL, brand Gira) inside the study area + 500 m, one Overpass API request |
| Licence | **ODbL 1.0**. Attribution "Estações GIRA: © contribuidores do OpenStreetMap (ODbL)"; the derived station layer is shared under the ODbL |
| Acquired | 2026-12-01 (OSM data of 17:53 UTC, after the user's corrections of stations 448 and 219 in OSM) by `scripts/fetch_gira_stations.py`; raw answer `gira_osm.json` and `acquisition.json` (query, data timestamp, number fixes, disabled stations, EMEL check counts) in `data/lisboa/raw/osm_gira/` |
| Content | 197 stations, all inside the municipality: `ref`, `official_name`, capacity (docks; not live), opening_hours ("24/7" in OSM; the operator's hours 06:00–02:00 are in the `gira` settings), last edit date (2022–2026). Station number by majority of ref / official_name / name (448 and 219 were wrong in OSM until the user corrected them on 2026-12-01); one station without number or name kept under its OSM id (needs a survey on site) |
| Out of service | `gira.disabled_stations` (profile): 565, 573, 580 (Ameixoeira / Alta de Lisboa), checked by the user in the GIRA app on 2026-12-01; left out of the routes, shown on the layer as out of service. 564 checked active the same day |
| Official count | EMEL Relatório e Contas 2025 (pp. 13, 38): 195 stations in service at the end of 2025 plus seven installed; "36 em 203 estações" partly or fully deactivated (EMEL president, RTP, Sept.–Oct. 2026); target 265 in 2029 (EMEL Plano de Atividades e Orçamento 2026–2029) |
| Not available | Live availability (bikes, free docks): no public documented source. Decision 2026-11-30: locations only, with the note "Confirma na app GIRA se há bicicletas e lugares livres" |
| Use | GIRA trips in the cycling mode (methodology, section 23); `data/lisboa/processed/gira_stations.gpkg`; coverage per parish |

### EMEL — "Estações GIRA" open data (check only since 2026-12-01)

| Field | Value |
|---|---|
| Source | EMEL, E.M., "Estações GIRA" (dados.emel.pt dataset `girastations`, JSON; also on dados.gov.pt) |
| Licence | CC BY-SA 4.0 (EMEL documentation and dados.emel.pt; one dados.gov.pt entry says CC BY) |
| Content | 150 stations (records of 2026-09-11 to 2026-09-14), about 74% of the network: 48 stations of OSM are missing (the Rossio, Praça da Figueira, Martim Moniz, Baixa among them); one station (467) is not in OSM. No capacity, no live availability (the documented field `dispbicicleta` is absent) |
| Use | Used for the stations in G1 and G2 (2026-11-30). Since 2026-12-01 only a check: `fetch_gira_stations.py --check-emel` downloads it into memory and records counts and the station numbers that differ; nothing is copied, the local copy was deleted. Not combined with OSM (two conflicting share-alike licences) |

### OpenStreetMap — cycling tags and tram rails

| Field | Value |
|---|---|
| Source | OpenStreetMap via Overpass (OSMnx 2.1.2), one query per key: `highway=cycleway`, `cycleway`, `cycleway:left/right/both`, `bicycle`, `oneway:bicycle`, `railway=tram`; ODbL 1.0 |
| Acquired | 2026-11-26, network area; `data/lisboa/processed/cycling.gpkg`, layer `osm_cycling` (4391 ways) |
| Audit | Inside the municipality: segregated 131 km, shared with pedestrians 105 km, shared with traffic 78 km, painted lanes 7.5 km, closed to bicycles 111 km, tram rails 55.5 km. CML tracks found in OSM within 15 m: 98–99%; CML trails 53% (Monsanto: Alcântara, Benfica, Ajuda, Belém 61–71%); OSM paths shared with pedestrians found in the CML data: 45%. Road `surface` tagged on 70% of road length (sett 79 km) |

## Considered, not used (yet)

| Dataset | Status | Finding (checked 2026-11-17) |
|---|---|---|
| Lisboa Aberta CKAN portal (dados.cm-lisboa.pt) | Not reachable automatically | HTTP 403 to automated requests; datasets must be downloaded manually. |
| Copernicus DEM GLO-30 | Verified, not acquired | Free licence; public redistribution requires the notice "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved". 1 arc-second (≈30 m) grid, absolute vertical accuracy < 4 m (LE90). Source: https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM. Resolution is coarse for short urban segments; any slope from it would be *estimated*. |
| ANSR road accident data | Not available at segment level | No openly downloadable point-level accident data found on ansr.pt or dados.gov.pt (search "acidentes ansr": 0 results). |
| INE "Acidentes de viação com vítimas" (dados.gov.pt) | Not suitable | CC BY 4.0, but aggregate counts at municipality or NUTS level; cannot be attached to segments. |
