# Third-party code and data

This project is MIT licensed (see `LICENSE`). Where another project already solved a
problem, its code or design was adapted instead of being rewritten, and every such
piece is listed here with the place it came from. The rule that governs what may be
taken:

- MIT, BSD and Apache-2.0 sources may be adapted into this codebase with their notice.
- AGPL and GPL projects (keeptrack.space, worldmonitor, Shadowbroker) are read for
  ideas only. No code from them is in this repository.
- Projects with no license file (ThingsInSpace, OrbitVoyage, shawn14/worldview) are
  all rights reserved. They are read for comparison only.
- NASA CARA is under the NASA Open Source Agreement 1.3. Its test fixtures are vendored
  verbatim with their notice; none of its MATLAB code is translated here.

The donor checkouts live under `reference/` (not committed; `reference/README.md` has
the inventory and the commit each was read at). "Commit read" below is the donor commit
the adaptation was made from.

## Adapted code

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/templates/static/js/styles.js` | [bilawalsidhu/gods-eye-view](https://github.com/bilawalsidhu/gods-eye-view) | `src/styles/` | 65bc522 | MIT | Shaders and the stage-registry design for the CRT, night vision, FLIR, noir and snow styles, rewritten to the GLSL subset that runs under both ES 1.00 and 3.00 |
| `src/sda/templates/static/js/tactical.js` | bilawalsidhu/gods-eye-view | trail renderer, label arbiter, tracked camera | 65bc522 | MIT | The design of the fading trails, the screen-space label arbiter and the tracked-camera poses |
| `src/sda/ratelimit.py` | bilawalsidhu/gods-eye-view | server rate limiter | 65bc522 | MIT | Per-IP keying, the refusal to trust client forwarding headers by default, and the bounded key map. The token bucket and the FastAPI integration are ours |
| `src/sda/agent.py` (`_view_band`, `_region_label`, `_tool_summarize_scene`) | bilawalsidhu/gods-eye-view | agent HUD summary | 65bc522 | MIT | Camera standoff bands, coarse region names and the rolling scene summary handed to the model |
| `src/sda/templates/static/js/sgp4-worker.js` | [Flowm/satvis](https://github.com/Flowm/satvis) | `src/modules/util/sgp4Worker.ts` | 06a74fe | MIT | Worker design: a satrec cache as the only state, each request a pure function of its timestamp, one packed typed array per reply, transferable buffers handed back |
| `src/sda/templates/static/sw.js` | Flowm/satvis | PWA configuration | 06a74fe | MIT | The precache-the-shell approach for the static demo |
| `src/sda/passes.py` (`compass_point`, pass quality) | Flowm/satvis | `PassPredictor` | 06a74fe | MIT | The 16-point compass mapping and the 0 to 1 pass quality score |
| `src/sda/passes.py` (`predict_passes`) | [PremaanshVyas/satlas](https://github.com/PremaanshVyas/satlas) | `predict_passes` | f170fef | MIT | The rise, culminate, set structure of a pass. The search itself is ours |
| `src/sda/screening.py` | [cesabici-bit/satguard](https://github.com/cesabici-bit/satguard) | screening module | 07a86ce | MIT | The apogee and perigee shell prefilter and the idea of a per-step spatial index over vectorized SGP4 output, reimplemented on this project's models |
| `src/sda/conjunction.py` (`_chord_closest_approach`, `_group_encounters`) | [Salad109/SIMPLETON](https://github.com/Salad109/SIMPLETON) | `src/main/java/io/salad109/conjunctiondetector/conjunction/internal/ScanService.java` (`analyticalMin`, `groupAndReduce`) | bae7a05 | MIT | The closest approach of two straight chords over one coarse interval, and grouping passing intervals into one encounter per run. The interval gate that bounds the chord error, the interior physical check and the refinement are ours |
| `src/sda/conjunction.py` (vectorized screen) | cesabici-bit/satguard | vectorized screen | 07a86ce | MIT | The structure of the vectorized coarse screen |
| `src/sda/probability.py` (`regime_default_covariance_rtn`, realism scaling) | cesabici-bit/satguard | `covariance/realism.py` | 07a86ce | MIT | Regime default covariance structure, extended here with a HEO row |
| `src/sda/screening.py` (formations, composite score), `src/sda/conjunction.py` (regime survey) | [ncdrone/orbveil](https://github.com/ncdrone/orbveil) | screening and survey modules | 6fd454e | Apache-2.0 | The formation exclusion table and the composite risk score design, implemented here from the design |
| `src/sda/cdm.py` (`_parse_cdm_xml`) | ncdrone/orbveil | `data/cdm.py` | 6fd454e | Apache-2.0 | The structure of the CCSDS CDM XML reader |
| `src/sda/routes/worldview.py` (`_swpc_kp`) | [simplifaisoul/osiris](https://github.com/simplifaisoul/osiris) | `src/app/api/space-weather/route.ts` | 301e697 | MIT | The `Kp` / `kp_index` key fallback for NOAA's K-index rows |
| `src/sda/templates/static/js/isscam.js` | simplifaisoul/osiris | `src/components/SpaceCam.tsx` | 8edb376 | MIT | The three ISS camera feeds (YouTube video ids, labels, descriptions), the youtube-nocookie embed parameters, the nominal 408 km and 93 minute figures, and the idea of a source link and an enlarge control beside the player. The plain-script panel, the floating frame, the id validation, the Find the ISS button and the selection hook are ours. Feed ids answered HTTP 200 on YouTube's oEmbed endpoint on 2026-10-09 |
| `src/sda/templates/static/js/categories.js` | PremaanshVyas/satlas | `apps/web/src/globe/Globe.ts` (`classifySatellite`, `SatCategory`), `apps/web/src/components/MobileControlsSheet.tsx` | 410f923 | MIT | The name-prefix classifier rules for Starlink, GPS and Iridium, the debris markers, the Starlink / GPS / Iridium / Debris / Other categories with their labels, and the multi-select pill toggle. Added here: OneWeb, Kuiper, Qianfan/Guowang, GLONASS, Galileo, BeiDou, Stations, Weather and Geostationary (by regime), debris tested first and matched as a whole word, an All pill, counts, and the hide and show logic against the globe |
| `src/sda/templates/static/js/conjactions.js` | cesabici-bit/satguard | `web/src/components/ConjunctionBrowser.tsx`, `web/src/components/ObjectInspector.tsx` | 07a86ce | MIT | The Pc presentation rules only: bands at strictly above 1e-4 and above 1e-6, Pc as `toExponential` with N/A for a missing value, the truncate helper and the compact badge-plus-numbers row, restyled in this page's risk colours. The request builders, the panel, the fragment cloud and its lifecycle are ours |
| `src/sda/templates/static/js/satsearch.js` (`noradToInt`, `noradKey`) | PremaanshVyas/satlas | `apps/web/src/lib/norad.ts` | 410f923 | MIT | The alpha-5 alphabet and the decode and key functions for NORAD ids above 99,999, made stricter here (an upper-case letter and exactly four digits) |
| `src/sda/cameras.py`, `src/sda/templates/static/js/cameras.js` | [GoSlowPoke168/Argus](https://github.com/GoSlowPoke168/Argus) | `public/cameras.geojson`, the map's camera layer | 7a56f8d | MIT | The camera catalog itself, imported at run time by `python -m sda.cameras import` into `SDA_CAMERA_DIR` and never committed, and from its map the density view that hands over to single cameras, the random-camera action and the feed preference order. The SQLite store, the ethics filters (scanned devices, credential URLs, home dynamic-DNS hosts, link-only sources), the snapshot proxy and the viewer are ours |
| `src/sda/templates/static/js/aurora.js` | [Kajjan7610/Gods-view-sweden](https://github.com/Kajjan7610/Gods-view-sweden) | `src/layers/aurora/records.js` (`auroraColor`), `src/layers/aurora/index.js` | 981aef2 | MIT | The green, yellow, red colour stops, the alpha that rises with the chance, the 110 km band height and the idea of painting the oval into a texture. The per-hemisphere shell, the wrapped blur, the route and the panel are ours |
| `src/sda/templates/static/js/skyview.js` | Flowm/satvis | SkyView mode | d7fe933 | MIT | The camera handling for looking up from the ground: a level basis that stays defined at the zenith, both screen-space controller flags turned off while the view is up, the horizontal or vertical field of view by viewport shape, and refusing implausible terrain heights. Star, planet and satellite drawing, the frames and the HUD are ours |
| `src/sda/summit.py`, `src/sda/routes/summit.py`, `src/sda/templates/static/js/summit.js` | PeakWatch, in the owner's own trip-runbook repository (`trips/Sierra-Summit-2026`) | `peakwatch` scoring, `peakwatch.toml` limits, the wind and summit odds JSON | read 2026-11-19 | MIT, same owner | The GO / MARG / NO day rules (model median and single-model outliers, chill, snow, precipitation, cloud hours, CAPE, 72 h storm snow, melt-freeze, alerts, avalanche, fire, AQI), the White Mountain ensemble table and the California and Nevada odds calibrations, kept inside a CA/NV polygon. Any-height pressure-level interpolation, the worldwide source selection, batching and caching are new |
| `src/sda/templates/static/js/peaks.js` | PeakWatch, in the owner's own trip-runbook repository (`trips/Sierra-Summit-2026`) | the Sierra summit map | read 2026-11-19 | MIT, same owner | Marker shapes, the GO / MARG / NO colours and the label declutter idea, rewritten for twelve million summits served by viewport from SQLite |
| `src/sda/peaks.py` | [akirmse/mountains](https://github.com/akirmse/mountains) | the prominence and isolation output formats | read 2026-11-19 | MIT | File layouts only (column order, units, the feet-to-metres isolation file); no code copied |
| `src/sda/templates/static/js/weather.js` | [cambecc/earth](https://github.com/cambecc/earth) | `public/libs/earth/1.0.0/earth.js` `animate()` | 5f091f0c3b60 | MIT, Copyright (c) 2014 Cameron Beccario | Particle ages and re-seeding, colour buckets drawn as one path each, and the 0.97 trail fade per 40 ms (made time-based); rewritten, not pasted |
| `src/sda/templates/static/js/weather.js`, `src/sda/routes/weather.py` | [bilawalsidhu/gods-eye-view](https://github.com/bilawalsidhu/gods-eye-view) | `src/layers/wind/model.js`, `server/providers/cyclones.js` | 9423a26487de | MIT, Copyright (c) 2026 Bilawal Sidhu | Bilinear wind sampling that wraps at the antimeridian and the speed colour ramp; the NHC rules (storm id pattern, mph to knots, map layers 5/6/7, geometry matched to storms), rewritten in Python |
| `src/sda/templates/static/js/maptools.js` | [bilawalsidhu/gods-eye-view](https://github.com/bilawalsidhu/gods-eye-view) | `src/search/coordinateParser.js`, `src/search/gridReference.js`, `src/search/plusCode.js`, `src/data/geoFileImport.js`, `src/annotations/drawTool.js` | 9423a26 | MIT, Copyright (c) 2026 Bilawal Sidhu | The coordinate grammar, inverse transverse Mercator with MGRS band and Norway/Svalbard rules, the plus code decoder, GPX to GeoJSON mapping and double-click to finish. Vincenty, the forward transverse Mercator series, KML handling, the sun position and line of sight are ours, checked against GeographicLib 2.1 and PROJ 9 |
| `src/sda/satcat.py` | [ISHANTARE/ASTRA](https://github.com/ISHANTARE/ASTRA) | `astra/spacebook.py` | 74123de | MIT | The Spacebook endpoint paths, the `noradId` / `id` field names, cache age by file and the stale-cache fallback. The streaming parser, compact records, backoff and the Space-Track fallback are ours |
| `src/sda/satcat.py`, `src/sda/templates/static/js/dossier.js` | [PremaanshVyas/satlas](https://github.com/PremaanshVyas/satlas) | `apps/web/src/lib/satcat.ts` | 410f923 | MIT | The fact-card field set, the 24 h cache rule, status from the decay date, a minimum record count before a reply replaces the cache, and owner and site codes mapped to names (tables corrected and extended) |
| `src/sda/satcat.py`, `src/sda/templates/static/js/dossier.js` | keeptrack.space | `sat-info-box-object/object-summary.ts`, `app/data/catalogs/countries.ts` | db3b64e | AGPL-3.0, ideas only | The plain-words summary line and a check of our launch-site names; no code taken |
| `src/sda/templates/static/js/models.js` (`classifyAircraft`, the type-designator sets and the emitter-category table) | gev-worldcams (God's Eye View fork) | `src/data/aircraftClass.js`, itself adapted from skylight (MIT) | 5804ba8 | MIT, Copyright (c) 2026 Bilawal Sidhu | The aircraft class sets and table; the model swap radii and nose offset from `flights.js` as ideas, rewritten |

Copyright holders, from each donor's `LICENSE`: gods-eye-view, Copyright (c) 2026 Bilawal
Sidhu; Argus, Copyright (c) 2026 Jeremy Hou; Gods-view-sweden, Copyright (c) 2026 Bilawal Sidhu
and Copyright (c) 2026 Kaj Obst; satvis, Copyright (c) 2018 Florian Mauracher; satlas, Copyright (c) 2026 Premaansh
Vyas; satguard, Copyright (c) 2026 Genius Lab; osiris, Copyright (c) 2026 simplifaisoul;
orbveil, Apache License 2.0 (no separate copyright line in its `LICENSE`).

### MIT permission notice

The MIT donors above (gods-eye-view, satvis, satlas, satguard, osiris, Argus, Gods-view-sweden) each ship this
text under their own copyright line, quoted in the paragraph before this one. It is
reproduced once here and applies to the portions taken from each of them.

```text
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

orbveil is under the Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>).
What was taken from it was a design, implemented here in new code, and its repository
carries no `NOTICE` file.

d3-celestial (the star and constellation data in `static/data/sky.json`) is under the BSD
3-Clause license; its notice, as the license requires:

```text
Copyright (c) 2015, Olaf Frohn
All rights reserved.

Redistribution and use in source and binary forms, with or without modification, are
permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this list of
   conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice, this list of
   conditions and the following disclaimer in the documentation and/or other materials
   provided with the distribution.

3. Neither the name of the copyright holder nor the names of its contributors may be used
   to endorse or promote products derived from this software without specific prior
   written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS
OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE
COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION)
HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR
TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## Vendored data

| Path | Source | License | Notes |
| --- | --- | --- | --- |
| `tests/data/cara/` | [nasa/CARA_Analysis_Tools](https://github.com/nasa/CARA_Analysis_Tools) | NASA Open Source Agreement 1.3 | 53 reference CDMs, the `PcMethodTestConjunctions` values and the Alfano 2009 cases, verbatim, with `NOTICE.md` and one agreement PDF alongside. Imported by `scripts/import_cara_fixtures.py` |
| `src/sda/templates/static/data/sky.json` | [ofrohn/d3-celestial](https://github.com/ofrohn/d3-celestial) `data/` at 7e720a3 | BSD-3-Clause (notice above) | Hipparcos stars to magnitude 5.5 (2,851), proper names to magnitude 3 (156), the IAU constellation lines (150 strips) and label positions (89), rounded and re-packed by `scripts/build_sky_data.py`; the file carries its source and license fields |
| `src/sda/templates/static/models/airplane.glb`, `jet.glb`, `atr72.glb`, `c172.glb`, `bell206.glb`, `mq9.glb` | gev-worldcams `public/models` at 5804ba8; originals on Sketchfab by zairiq-123 (boeing 747), Nick the Name (Private Jet), Oyan3D (ATR 72 - 600), e737 (Cessna 172), terran4627 (Bell 206 JetRanger) and IProZenoN (MQ-9) | CC BY 4.0 | Copied unchanged; `static/models/NOTICE.txt` carries the links. The ISS, Hubble, satellite and ship models are our own, built by `scripts/build_globe_models.py` |
| `tests/data/overpass_buildings_kano.json` | OpenStreetMap, through the Overpass API on 2026-11-20 (`osm3s` timestamp 2026-11-20T18:32:05Z) | ODbL 1.0, notice kept in the file | 40 building ways in Kano, Nigeria, trimmed from one live answer for the offline building tests |

## Runtime services and libraries loaded by the page

These are fetched by the browser or proxied by the server at run time; none is bundled.

| What | Where from | Terms |
| --- | --- | --- |
| CesiumJS 1.119 | jsDelivr | Apache-2.0 |
| satellite.js 5.0.0 | jsDelivr | MIT |
| Blue Marble and Black Marble imagery | NASA GIBS | Public, credit to NASA |
| World Imagery, World Street Map, World Topographic Map, Dark Gray Canvas, and the Boundaries and Places and Transportation reference overlays | Esri ArcGIS Online, keyless tile services | Esri terms, attribution shown under the basemap buttons |
| Dated satellite imagery (MODIS Terra and Aqua, VIIRS NOAA-20 and SNPP, Day/Night Band) | NASA GIBS WMTS | Public, credit to NASA |
| Natural events (wildfires, storms, volcanoes, ice) | NASA EONET v3, through `GET /api/eonet` | Public domain |
| Summit forecasts: pressure-level wind and temperature, ECMWF ensemble, air quality, elevation | Open-Meteo (forecast, ensemble, air-quality and elevation APIs), through `/api/summit/*` | Free for non-commercial use, CC BY 4.0 data; requests batched 20 points at a time and cached per model run |
| Weather radar (past two hours, 13 frames) | RainViewer, read by the browser directly | Free API for personal and educational use; the client stays under 100 requests per IP per minute and stops at zoom 7 |
| Global 10 m wind grid | Open-Meteo forecast API, through `GET /api/weather/wind` | Free for non-commercial use, 10,000 calls a day; a 5-degree grid costs 2,232 calls and is rebuilt at most every 12 h, only while the layer is on |
| Tropical cyclones | NOAA NHC CurrentStorms and map layers, GDACS for the other basins, through `GET /api/weather/cyclones` | NHC is public domain; GDACS is a joint UN and European Commission service, free to use with credit; cached 15 minutes |
| Terrain without a key | Esri World Elevation 3D (`elevation3d.arcgis.com` Terrain3D ImageServer), used by the map tools when no Cesium ion token is set | Esri terms of use, credit shown on screen |
| Reverse geocoding for the map tools popup | OpenStreetMap Nominatim, through `GET /api/geocode/reverse` (cached, at most one request a second); the browser asks Nominatim directly only if that route is missing | ODbL data; Nominatim usage policy |
| US alerts, avalanche danger and active fires for summits in the US | NWS api.weather.gov, avalanche.org, NIFC | Public domain (NWS, NIFC); avalanche.org public map layer |
| Element sets | CelesTrak (OMM JSON), optionally Space-Track; SatNOGS DB and COMSPOC Spacebook as keyless fallbacks when CelesTrak delivers nothing for two hours | CelesTrak asks for no more than one download of a group per two-hour update window; the server enforces that when `SDA_TLE_CACHE_DIR` is set; SatNOGS DB data is CC BY-SA 4.0; Spacebook is COMSPOC's free public service, each fallback asked at most once per two hours |
| Object dossier SATCAT | COMSPOC Spacebook (satcat and details), Space-Track satcat as a fallback when credentials are set, GCAT by Jonathan McDowell for manufacturer, bus and operator | Downloaded at most once a day and cached under `SDA_SATCAT_DIR`; Space-Track asks for one satcat query a day after 1700 UTC; GCAT is CC BY 4.0; the card credits "COMSPOC Spacebook; Space-Track; GCAT (J. McDowell)" |
| Space weather (45-day Ap and F10.7 forecast, planetary Kp, NOAA G/S/R scales, F10.7 flux) | NOAA SWPC, through `GET /api/space-weather/summary` and `/api/space-weather/conjunction`, plus the top-bar Kp strip | Public domain |
| World summits | Andrew Kirmse and Jonathan de Ferranti, 2023 prominence list from Copernicus GLO-30 (11,866,713 summits at 100 m prominence or more), and Kirmse's 2017 isolation list; downloaded by `python -m sda.peaks import` onto the server, never bundled | No data licence stated by the authors, credited in the panel and never redistributed; the Copernicus GLO-30 credit (DLR e.V. 2010-2014, Airbus Defence and Space GmbH 2014-2018, provided under COPERNICUS by the European Union and ESA) is shown with it, from `sda.peaks.ATTRIBUTION` |
| Summit names, surveyed heights and regions | GeoNames `allCountries` and `admin1CodesASCII`, downloaded by the same import | CC BY 4.0, credited in the panel |
| Aurora oval (OVATION Prime) | NOAA SWPC, through `GET /api/aurora` | Public domain |
| astronomy-engine 2.1.19 | jsDelivr, pinned with SRI, loaded only when the sky view opens | MIT, Copyright (c) 2019-2023 Don Cross |
| hls.js 1.7.4 | jsDelivr, loaded only when an HLS camera plays | Apache-2.0 |
| Traffic and weather camera feeds | the operating agencies, through the Argus catalog | Each agency's terms. Sources whose terms forbid reuse open as a link to the agency page and are never played or proxied here |
| OFAC Specially Designated Nationals list (vessels and aircraft) | US Treasury `sdn.csv` and `sdn_comments.csv`, downloaded at most daily by `src/sda/sanctions.py`; sample rows in `tests/data/sanctions/` | Public domain (US Government) |
| UK Sanctions List (ships) | FCDO `UK-Sanctions-List.csv`, same cadence; sample rows in `tests/data/sanctions/` | Open Government Licence v3.0. Contains public sector information licensed under the Open Government Licence v3.0 |
| Maritime chokepoint monitors | The idea of a chokepoint list with sanctioned-vessel flags comes from worldmonitor (AGPL-3.0, ideas only); the nine polygons in `src/sda/maritime.py` are our own approximations | Ours |
| Country borders for the country card and choropleth | Natural Earth admin-0 1:50m from the nvkelso/natural-earth-vector mirror, downloaded once to `SDA_INTEL_DIR`; 14 countries in `tests/data/intel/` | Public domain |
| Country indicators, capitals and regions | World Bank Indicators API v2 | CC BY 4.0, credited in the card |
| Disease outbreaks | WHO Disease Outbreak News (titles and links only) | WHO terms |
| Botnet command-and-control counts per country | abuse.ch Feodo Tracker; counts only, no IP addresses passed on | CC0 |
| Internet outages per country | IODA, Georgia Tech | Attribution |
| News events (the News mentions layer and the country card) | The GDELT Project 2.0 event export, 15-minute files read by `src/sda/intel.py`; actor names are dropped; a 60-row sample in `tests/data/intel/` | Free use with attribution to the GDELT Project |
| Exchange local time | IANA tz database through `tzdata` | Public domain |
| Geographic convergence and the WHO title split into disease and place | worldmonitor (AGPL-3.0), ideas only; `src/sda/intel.py` is written fresh | Ours |
| Military aircraft, emergency squawks and the aircraft card | adsb.lol `/v2`, through `src/sda/aviation.py` with a shared daily budget; trimmed samples in `tests/data/aviation/` | ODbL |
| Callsign routes (scheduled, not reported by the aircraft) | Virtual Radar Server standing data | CC0 |
| Route plausibility tolerance, max(50 NM, 20% of the leg) | adsblol/api (BSD-3-Clause), idea rewritten in `src/sda/aviation.py` | BSD-3-Clause, no code copied |
| GPS interference hexes | GPSJam's method (100 x (bad - 1) / total, 2% and 10% breaks, NIC below 7 or NACp below 8), applied to adsb.lol reports; hex math after the Red Blob Games hexagon guide | Ideas only |
| Emergency squawk handling and retention | worldmonitor (AGPL-3.0), ideas only | Ours |
| Power plants | WRI Global Power Plant Database v1.3, imported by `python -m sda.infra import` into `SDA_INFRA_DIR` | CC BY 4.0 |
| Airports | OurAirports `airports.csv`, same import | Public domain |
| Seaports | NGA World Port Index (Pub 150), through its ArcGIS copy, same import | Public domain |
| Dams | Wikidata SPARQL (dam and barrage classes), same import | CC0 |
| Data centres | PeeringDB `/api/fac`, same import | PeeringDB acceptable use policy |
| Radiation monitoring stations | BfS ODL-Info (Germany) and the Safecast device list; no contact fields read, positions rounded to 0.01 degree | dl-de/by-2-0 (BfS); CC0 (Safecast) |
| Submarine cables and landing points | TeleGeography Submarine Cable Map api/v3, fetched at run time into the user's own cache only and never committed (the test samples are made up) | CC BY-NC-SA 3.0: non-commercial use, credited in the card |
| The cable endpoint pair, the WRI source with plants ranked by capacity, rhumb-line cable edges | gods-eye-view (MIT), ideas only; `src/sda/infra.py` is ours | Ours |
| Orbit visuals: colour modes, watchlist, naked-eye passes, constellation planes, debris clouds, catalog history | keeptrack.space (AGPL-3.0), Heavens-Above and Stuff in Space, ideas only; `static/js/orbitviz.js` and `routes/orbitviz.py` are ours | Ours |
| Aircraft match order in universal search (`routes/search.py` `aircraft_tier`, `static/js/omnisearch.js` `aircraftTier`) | bilawalsidhu/gods-eye-view `src/data/contactMatch.js` at 9423a26 | MIT; ranking order rewritten |
| Camera wall grid of live feeds | godseye `WebcamDock.jsx` at eb4b8db | Apache-2.0; layout idea, no code |
| Touch long press for What's here (600 ms, 10 px drift, a second finger cancels) | worldmonitor `long-press.ts` at c19b0256 (AGPL-3.0) | Idea only, rewritten |
| What's here current conditions | Open-Meteo, called from the browser, cached 10 minutes per point; normalisation idea from gev-worldcams `regionalBrief.js` at 5804ba8 (MIT) | CC BY 4.0, non-commercial use |
| Live infrared clouds | NASA GIBS (GOES-East, GOES-West, Himawari infrared, GOES GeoColor) and the NOAA nowCOAST global infrared mosaic (GMGSI), loaded by `static/js/clouds.js` | Public, credit to NASA and NOAA |
| Ukraine front line and occupied areas | DeepStateMap public map API, fetched by `src/sda/conflict.py` (30 minute cache, past maps kept on disk) and credited on the globe; the three test samples in `tests/data/conflict/` are synthetic | No published terms; fetched at run time only, nothing of DeepState's committed |
| Ukraine land outline that keeps the derived line on land | geoBoundaries gbHumanitarian UKR ADM0 (OCHA COD-AB), cached 180 days | CC BY 3.0 IGO |
| Who holds each town in 13 other theatres | Wikipedia detailed-map modules (Syria, Sudan, Myanmar, Yemen and others), cached 6 hours, the revision linked from each place | CC BY-SA 4.0 |
| Verified conflict events | GeoConfirmed public API, 90 day window, every event links to its own source | Credited, links back |
| Armed conflict history since 1989 | UCDP Georeferenced Event Dataset 26.1 and the Candidate dataset, imported offline by `python -m sda.conflict import`; cite Davies, Pettersson and Oberg | CC BY 4.0 |
| Political violence and protest events (optional) | ACLED, only when the user sets `ACLED_EMAIL` and `ACLED_PASSWORD` | The user's own ACLED account terms |
| A front-lines route beside a conflict feed | simplifaisoul/osiris (MIT), idea only | Ours, no code copied |
| What a planet or the Moon is (diameter, length of year) on the sky view card | NASA planetary and lunar fact sheets | Public, credit to NASA |
| Building footprints, heights and levels for the PHOTOREAL 3D basemap | OpenStreetMap through the Overpass API (`overpass-api.de`), through `GET /api/buildings`, one request a second at most and each box cached 24 h | ODbL data, credited on screen; Overpass usage policy |
| Google Photorealistic 3D Tiles for the PHOTOREAL 3D basemap | Google Map Tiles API, directly with `GOOGLE_MAPS_API_KEY` or through Cesium ion asset 2275207 with `CESIUM_ION_TOKEN`; loaded only while that basemap is chosen | Google Map Tiles API terms; Google and data-provider credits shown on screen by Cesium |

## Claude on the owner's own plan (task A1)

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/claudecode.py` | diakrisis (the owner's own project, `C:/Dev/diakrisis`) | `core/claudecode.py` (`child_env`, `build_argv`, `_check_quota`, `iter_text`, `terminate`, `no_window_kwargs`) | 7a262e8 | Owner's own code | Running `claude -p` on the owner's subscription: paid-key variables stripped from the child, never `--bare`, the overage guard on every `rate_limit_event`, no built-in tools, strict MCP config, no settings sources, thinking off and dropped, a hidden console on Windows. Rewritten as a one-shot turn with typed results |
| `src/sda/claudecode.py`, `src/sda/owner_gate.py` | diakrisis | `docs/superpowers/specs/2026-07-31-subscription-billed-provider-design.md` | 0443eb4 | Owner's own code | The billing design: subscription auth only, quota statuses that still serve, and the reasons for each argv flag |
| `tests/data/claudecode_turn.jsonl` | One live turn of Claude Code 2.1.328 on the owner's plan, 2026-11-23, against this app's own MCP tools | | | Ours | Trimmed stream-json: init, a `fly_to` tool_use, the rate_limit_event, the tool_result, the answer and the result. The thinking block is added by hand (the live turn ran with thinking off) so the decoder's drop is tested |
| Slope shading and the click's height and slope | AWS Terrain Tiles (Registry of Open Data on AWS, Mapzen Terrarium PNG, `s3.amazonaws.com/elevation-tiles-prod/terrarium`), read in the browser by `static/js/terrainviz.js`, keyless; the tile's `x-amz-meta-x-imagery-sources` header names the elevation model on the click card | Per the Terrain Tiles attribution list (3DEP, SRTM, GMTED2010 and ETOPO1 public; EU-DEM, ArcticDEM, CDEM, LINZ, Kartverket, Geoscience Australia, INEGI, data.gv.at and the Environment Agency credited), credited on screen |
| Terrarium decode and Web Mercator metres per pixel in `static/js/terrainviz.js` (`terrariumHeight`, `metresPerPixel`, edge-clamped neighbours) | bilawalsidhu/gods-eye-view `src/library/relief.js` at fca2c81 | MIT; adapted to ES5, slope by central differences instead of Horn's hillshade |
| Contour lines with index contours | Cesium `ElevationContour` globe material, two layered as in the Cesium Sandcastle "Globe Materials" example | Apache-2.0 |
| Moon and Mars globe imagery (`/bodies`, `static/js/bodies.js`) | NASA Solar System Treks WMTS: Moon Trek `LRO_WAC_Mosaic_Global_303ppd_v02` and Mars Trek `Mars_Viking_MDIM21_ClrMosaic_global_232m`, tiles fetched by the browser from trek.nasa.gov | US Government work, public; credited on screen to NASA, GSFC, Arizona State University, JPL and USGS |
| Landing site coordinates on the Moon and Mars | NASA NSSDCA, NASA JPL, HiRISE image centres (University of Arizona), Golombek et al. 2020 (InSight), CNSA, ISRO, JAXA; each value and its check is listed in `tests/test_globe_bodies.py` | Facts, credited on screen |
| Named craters, maria and volcanoes on the Moon and Mars | IAU Gazetteer of Planetary Nomenclature (USGS Astrogeology), centres rounded | Public, credited on screen |
| Pass alerts (`static/js/passnotify.js`): the service worker `getRegistration().showNotification` route with a plain `Notification` fallback, and one alert per pass | Flowm/satvis `src/modules/util/PushManager.ts` and `passNotifications.ts` at a6dff83 | MIT; rewritten in ES5, no code copied verbatim |
| Site watch imager list and swath widths (Landsat 8 and 9 OLI 185 km, Sentinel-2 MSI 290 km, MODIS 2330 km, VIIRS 3060 km) | The instrument teams' published figures (USGS, ESA, NASA, NOAA), cross checked against bilawalsidhu/gods-eye-view `src/data/local_data/imaging_sensors/imaging_sensors.json` at fca2c81; `src/sda/sitewatch.py` is ours | MIT; facts only, no code copied |
| Site watch, alerts for passes over a watched site | worldmonitor `scripts/lib/orbital-site-alerts.cjs` at c19b0256 (AGPL-3.0) | Idea only, rewritten |
| Explore nearby places (food, fuel, health, hotels, groceries, ATMs, transit, sights, parks) with hours, phone, website, cuisine and address | OpenStreetMap through the Overpass API (`overpass-api.de`), through `GET /api/places`, one request a second at most and each category and box cached an hour | ODbL data, credited on screen; Overpass usage policy |
| Reading OSM `opening_hours` into "open now" (`src/sda/places.py` `week_intervals`, `open_now`) | Kajjan7610/Gods-view-sweden `src/layers/companyStores/openingHours.js` at 981aef2 (MIT, Bilawal Sidhu and Kaj Obst) | MIT; ported to Python |
| Place card description and photo | Wikidata `wbgetentities` (CC0) and Wikimedia Commons `Special:FilePath`, both called from the browser for places tagged with a Wikidata id; the card links each photo's own file page for its author and licence | CC0 (Wikidata); each Commons file's own licence |
| Local time zone for "open now" | Open-Meteo `utc_offset_seconds` with `timezone=auto`, called from the browser and cached per half degree | CC BY 4.0, non-commercial use |
## Flight simulator (Google parity G11)

| What | Source | Commit | License | How |
|---|---|---|---|---|
| `src/sda/templates/static/js/flightsim.js`: the damped chase camera, `scene.sampleHeight` with the aircraft excluded and throttled, the edges-only HUD written at about 12 Hz | gev-worldcams (God's Eye View fork) `src/flightSim/simCamera.js`, `simGround.js`, `simHud.js` | 5804ba8 | MIT, Copyright (c) 2026 Bilawal Sidhu | Ideas and structure rewritten as an ES5 module; the flight model is the plan's own (coordinated turn, climb, 2% speed easing, sphere of R = 6371008.8 m) |
| The Cessna 172 and private jet the simulator flies | `static/models/c172.glb` and `jet.glb`, already in the repo (see the aircraft row above and `static/models/NOTICE.txt`) | 5804ba8 | CC BY 4.0 | Credited on the HUD and on the aircraft's card |
| Crash place names | OpenStreetMap Nominatim through the existing `GET /api/geocode/reverse` (one request per crash, cached and throttled server-side) | n/a | ODbL data, Nominatim usage policy | Coordinates stay when it does not answer |
| Terrain under the flight when the globe is flat | Esri World Elevation 3D through map tools' TERRAIN switch (`SDAMapTools.setTerrain`), or Cesium World Terrain with an ion token | n/a | Esri terms of use; credits drawn by Cesium | Switched on at take-off, said on the panel |
| Historical imagery releases and the date slider's local changes | Esri World Imagery Wayback (release list `waybackconfig.json`, tiles and `tilemap` endpoints), keyless; walked by `src/sda/wayback.py` behind `GET /api/wayback/releases` and `GET /api/wayback/changes`, tiles loaded by the browser | Esri World Imagery terms of use; "Esri, Maxar, Earthstar Geographics, and the GIS User Community" credited on screen |
| The Wayback tilemap walk (newest release, follow `select`, continue from the next older release; equal tile sizes folded to the oldest) | Esri/wayback-core `src/change-detector/changeDetector.ts` and `changeDetectorHelpers.ts` at 9a47694 | Apache-2.0; algorithm rewritten in Python, no code copied |
| Yearly cloudless mosaics for the timelapse, swipe and change detection | Sentinel-2 cloudless 2016 to 2025 by EOX IT Services GmbH (s2maps.eu), `tiles.maps.eox.at` WMTS, keyless, loaded by `static/js/imagehistory.js` | 2016 and 2017 CC BY 4.0; 2018 onwards CC BY-NC-SA 4.0 (non-commercial use); contains modified Copernicus Sentinel data, credited on screen |
| Live traffic flow tiles (relative0 style) | TomTom Traffic Raster Flow tiles v4, proxied by `GET /api/tiles/traffic/{z}/{x}/{y}.png` with the user's own free `TOMTOM_API_KEY` (no card), cached two minutes; credited "Traffic: TomTom" on the globe | TomTom developer terms (free tier) |
| Transit lines (rail, metro, light rail, tram) | OpenRailwayMap standard raster tiles, loaded straight from `{a,b,c}.tiles.openrailwaymap.org` by `static/js/mapsoverlays.js` | Tiles CC BY-SA 2.0, data OpenStreetMap contributors (ODbL), credited on screen |
| Air quality grid (US AQI, PM2.5, PM10, ozone) | Open-Meteo air-quality API (CAMS, Copernicus Atmosphere Monitoring Service), one request of 96 points per view through `GET /api/airquality`, cached 30 minutes per box; US EPA AQI band names and colours | CC BY 4.0 data, non-commercial use; credited on screen |
| Wikipedia articles near the view, article cards and I'm Feeling Lucky | English Wikipedia (`list=geosearch`, REST page summaries, `generator=random`), through `GET /api/wiki/nearby`, `/api/wiki/summary` and `/api/lucky`, one request a second at most and answers cached 24 h | CC BY-SA 4.0, credited on the panel and every card |
| Photos near the view | Wikimedia Commons file geosearch with `imageinfo`, through `GET /api/wiki/photos`; each card names the photo's author and licence and links its file page | Each file's own licence (CC BY-SA, CC BY, CC0, public domain) |
| Area and event coordinate types labelled after landmarks, the event-title pattern (`static/js/knowledge.js` `AREA_KINDS`, `EVENT_TITLE`) | bilawalsidhu/gods-eye-view-free `server/providers/places/keyless.js` at 60a89fb | MIT; list and pattern adapted, the rest ours |
| Drive, walk and cycle directions | OSRM on the FOSSGIS servers (`routing.openstreetmap.de`, routed-car, routed-foot and routed-bike), through `POST /api/directions`, one request a second at most and each route cached an hour | OpenStreetMap data (ODbL), credited on screen; FOSSGIS fair-use terms |
| Transit directions | Transitous (`api.transitous.org`, MOTIS `/api/v5/plan`), the same route, plans cached five minutes | Credited on screen; timetables are each operator's published GTFS under its own terms |
| Turn-by-turn wording for OSRM maneuvers (`osrm_instruction` in `src/sda/directions.py`) | bilawalsidhu/gods-eye-view `src/data/routeSteps.js` at fca2c81, vocabulary after Project-OSRM/osrm-text-instructions | MIT; rewritten in Python, compass heading on depart and "Continue for 400 m" added |
| Street-level pictures (the Street-level imagery panel) | Panoramax public API (`api.panoramax.xyz`), keyless, fetched by `src/sda/streetlevel.py` through `GET /api/streetlevel`, one request a second at most and each box cached 1 h; author, capture date and licence shown with every picture | Per picture, mostly CC BY-SA 4.0 or Etalab 2.0 (Licence Ouverte), credited on screen |
| Street-level pictures with a token (optional) | Mapillary Graph API v4, only when the user sets `MAPILLARY_TOKEN`; the token goes in a request header and never reaches the browser | CC BY-SA 4.0, credited on screen |
| 360 panorama viewer | Photo Sphere Viewer 5.15.1 (`@photo-sphere-viewer/core`), loaded at run time from jsDelivr when a 360 picture opens; nothing copied into the repo | MIT |
| Street View style coverage lines, arrow stepping along a sequence | Google Street View, idea only; no donor code found in `reference/`; `static/js/streetlevel.js` and `src/sda/streetlevel.py` are ours | Ours |

## Conjunction heatmap (close-the-gaps task 2)

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/templates/static/js/conjheat.js` | cesabici-bit/satguard | `web/src/utils/heatmap.ts` (`makeKernel`, `heatColor`, `renderHeatmapCanvas`) | 07a86ce | MIT, Copyright (c) 2026 Genius Lab | The Gaussian kernel (radius 40 px, sigma radius / 2.5), the five-stop colour ramp, the 1024x512 equirectangular accumulator wrapped across the antimeridian, normalisation to the hottest texel with a 0.05 transparency floor, and the Pc weight max(0.3, min(1, (log10 Pc + 8) / 5)). Ported to ES5. Ours: the risk-class weight for events with no Pc, the 1 / cos(latitude) east-west widening that keeps each splat round on the globe, the clickable Rectangle entity and its 500 km card, and the redraw on a new event signature |

## Solar site check (task P5)

| What | Source | License |
| --- | --- | --- |
| Roof yield in `src/sda/solar.py` (`GET /api/solar`): monthly and yearly energy of a fixed crystalline-silicon array | PVGIS 5.3 `PVcalc` (`re.jrc.ec.europa.eu/api/v5_3/PVcalc`), European Commission Joint Research Centre, keyless, asked server-side at 1 kWp and scaled; radiation from PVGIS-SARAH3, NSRDB or ERA5 as PVGIS chooses | Free reuse with acknowledgement of the source; credited on the card as "Solar estimate: PVGIS 5.3, (c) European Union, Joint Research Centre" |
| `tests/data/pvgis_pvcalc_kano.json`, `tests/data/pvgis_pvcalc_sea.json` | Two live PVGIS 5.3 answers captured 2026-11-24 (Kano at 12.0 N 8.52 E with its `meta` block removed; a Pacific point PVGIS calls sea) | As above |
| Donor search | pvlib-python (BSD-3) wraps PVGIS `seriescalc`, `tmy` and `printhorizon` but not `PVcalc`; nothing was copied. Its `get_pvgis_horizon` is the donor to read for task P5b's horizon profile | BSD-3-Clause |

## 16-day weather overlay (task P6)

| What | Source | Terms |
| --- | --- | --- |
| Temperature and rain forecast grid (`src/sda/forecastgrid.py`, `GET /api/weather/forecast`, `static/js/forecast.js`) | Open-Meteo forecast API (`api.open-meteo.com/v1/forecast`), keyless, one request per grid of at most 96 points, cached an hour, one call a second through `hostthrottle`, at most 30 uncached grids a UTC day; the test fixture `tests/data/open_meteo_forecast_grid.json` is one live answer for three points captured 2026-11-23 | CC BY 4.0, free for non-commercial use; credited on screen ("Weather data by Open-Meteo.com") |
| Temperature colour scale in `static/js/forecast.js` | Turbo colormap, Anton Mikhailov (Google LLC), the published polynomial approximation sampled at eleven stops between 0.1 and 0.95 | Apache-2.0; credited in the panel |
| Donor search | gods-eye-view `server/providers/regional/weather.js` at fca2c81 reads Open-Meteo current conditions for one point; no reference project draws a forecast grid with a time slider, so the grid, steps and drawing are ours, following this repo's `routes/weather.py` wind grid (multi-point Open-Meteo request) | Ours |

## Open parcels and zoning (task P8)

| What | Source | Terms |
| --- | --- | --- |
| Service registry (`src/sda/cadastre.py`, `GET /api/cadastre/sources`, `/api/cadastre/at`, `/api/cadastre/view`, `static/js/cadastre.js`) | Endpoints for the US statewide layers were found through urbankitstudio/atlas (npm `@urbankitstudio/atlas` 0.9.15, used by urbankitstudio/mcp-atlas), then each was queried live on 2026-11-23 and recorded only when it answered; the Australian, NZ, Canadian, French and Dutch services and the city zoning layers come from each publisher's own catalogue and ArcGIS Online search. No code was copied; the registry, queries and parsing are ours | atlas is MIT |
| Test fixtures `tests/data/cadastre/*.json` | One live answer per protocol, captured 2026-11-23 from the services named in the file names, trimmed to a few features | As the service below |
| LINZ NZ Primary Parcels (`nz-linz-parcels`) | Sourced from the LINZ Data Service and licensed for reuse under CC BY 4.0; `data.linz.govt.nz`; needs the free key in `LINZ_API_KEY`, read server-side only; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| NSW Cadastre lots (`au-nsw-lots`) | Spatial Services NSW, Department of Customer Service; `maps.six.nsw.gov.au`; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| NSW Land Zoning (LEP) (`au-nsw-zoning`) | NSW Department of Planning, Housing and Infrastructure; `mapprod3.environment.nsw.gov.au`; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| Queensland cadastral parcels (`au-qld-parcels`) | State of Queensland (Department of Natural Resources and Mines, Manufacturing and Regional and Rural Development); `spatial-gis.information.qld.gov.au`; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| Vicmap Property parcels (`au-vic-parcels`) | State of Victoria (Department of Transport and Planning), Vicmap Property; `opendata.maps.vic.gov.au`; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| Vicmap Planning zones (`au-vic-zoning`) | State of Victoria (Department of Transport and Planning), Vicmap Planning; `opendata.maps.vic.gov.au`; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| Tasmania cadastral parcels (the LIST) (`au-tas-parcels`) | the LIST, State of Tasmania; `services.thelist.tas.gov.au`; owner names and mailing addresses are withheld on the card | CC BY 3.0 AU; credited on screen |
| ParcelMap BC parcel fabric (`ca-bc-parcels`) | ParcelMap BC, Land Title and Survey Authority of British Columbia; `openmaps.gov.bc.ca`; owner names and mailing addresses are withheld on the card | Open Government Licence - British Columbia; credited on screen |
| Cadastre (DGFiP, IGN API Carto) (`fr-cadastre`) | DGFiP cadastre via IGN API Carto; `apicarto.ign.fr`; owner names and mailing addresses are withheld on the card | Licence Ouverte 2.0 (Etalab); credited on screen |
| Geoportail de l'Urbanisme zones (PLU) (`fr-gpu-zoning`) | Geoportail de l'Urbanisme via IGN API Carto; `apicarto.ign.fr`; owner names and mailing addresses are withheld on the card | Licence Ouverte 2.0 (Etalab); credited on screen |
| Kadaster BRK Kadastrale Kaart (PDOK) (`nl-brk-parcels`) | Kadaster, BRK Kadastrale Kaart via PDOK; `api.pdok.nl`; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| Arkansas statewide parcels (`us-ar-parcels`) | Arkansas GIS Office and county assessors; `gis.arkansas.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Colorado public parcels (`us-co-parcels`) | Colorado Governor's Office of Information Technology and county governments; `gis.colorado.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Connecticut CAMA and parcels (`us-ct-parcels`) | Connecticut Office of Policy and Management, CT GIS Office; `services3.arcgis.com`; owner names and mailing addresses are withheld on the card | CC0; credited on screen |
| DC owner polygons (common ownership lots) (`us-dc-parcels`) | District of Columbia, Office of the Chief Technology Officer; `maps2.dcgis.dc.gov`; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| Delaware state parcels (FirstMap) (`us-de-parcels`) | Delaware FirstMap, county governments; `enterprise.firstmap.delaware.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Florida statewide cadastral (`us-fl-parcels`) | Florida Department of Revenue and county property appraisers, via FDEP; `services9.arcgis.com`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Oahu parcels (TMK) (`us-hi-oahu-parcels`) | City and County of Honolulu, Hawaii Statewide GIS Program; `geodata.hawaii.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Parcel Boundaries of Indiana (`us-in-parcels`) | Indiana Geographic Information Office and county governments; `gisdata.in.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| MassGIS property tax parcels (`us-ma-parcels`) | Commonwealth of Massachusetts, MassGIS (Bureau of Geographic Information); `arcgisserver.digital.mass.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Montana cadastral parcels (`us-mt-parcels`) | Montana State Library and Department of Revenue; `gisservice.mt.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| NC OneMap parcels (`us-nc-parcels`) | NC OneMap, North Carolina counties and the Eastern Band of Cherokee Indians; `services.nconemap.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| New Jersey parcels and MOD-IV (`us-nj-parcels`) | NJ Office of GIS (NJOGIS) and the Division of Taxation; `maps.nj.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| NYS tax parcels (public) (`us-ny-parcels`) | NYS Office of Information Technology Services, ORPTS and contributing counties; `nysgeohub.ny.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| NYC MapPLUTO tax lots (`us-nyc-pluto`) | NYC Department of City Planning, MapPLUTO; `services5.arcgis.com`; owner names and mailing addresses are withheld on the card | NYC Open Data terms of use (free); credited on screen |
| Utah County parcels (UGRC LIR) (`us-ut-utah-county`) | Utah Geospatial Resource Center (UGRC) and Utah County; `services1.arcgis.com`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Vermont parcels (VCGI) (`us-vt-parcels`) | Vermont Center for Geographic Information (VCGI) and Vermont towns; `services1.arcgis.com`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Washington State parcels (`us-wa-parcels`) | Washington Technology Solutions (WaTech) and Washington counties; `services.arcgis.com`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| West Virginia parcels (`us-wv-parcels`) | WV GIS Technical Center and the WV Property Tax Division; `services.wvgis.wvu.edu`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| NYC zoning districts (`us-nyc-zoning`) | NYC Department of City Planning; `services5.arcgis.com`; owner names and mailing addresses are withheld on the card | NYC Open Data terms of use (free); credited on screen |
| Seattle land use zoning (`us-sea-zoning`) | City of Seattle, Office of Planning and Community Development; `services.arcgis.com`; owner names and mailing addresses are withheld on the card | Open Data Commons (City of Seattle); credited on screen |
| Denver zoning (`us-den-zoning`) | City and County of Denver; `services1.arcgis.com`; owner names and mailing addresses are withheld on the card | CC BY 3.0 (Denver Open Data); credited on screen |
| Portland metro zoning (RLIS) (`us-pdx-zoning`) | Oregon Metro RLIS and member cities and counties; `services2.arcgis.com`; owner names and mailing addresses are withheld on the card | RLIS Open Database licence (ODbL); credited on screen |
| DC zoning (ZR16) (`us-dc-zoning`) | District of Columbia, Office of Zoning and OCTO; `maps2.dcgis.dc.gov`; owner names and mailing addresses are withheld on the card | CC BY 4.0; credited on screen |
| Honolulu zoning (`us-hnl-zoning`) | City and County of Honolulu, Hawaii Statewide GIS Program; `geodata.hawaii.gov`; owner names and mailing addresses are withheld on the card | Public record, free to use (no licence restriction stated); credited on screen |
| Dropped | Tennessee statewide parcels (tnmap.tn.gov) (the service asks for a token); Texas StratMap land parcels (the feature service was not found at its address); Wisconsin statewide parcels (published as a download only, no live service found); Nebraska statewide parcels (terms say official, internal use by the State only); Mississippi MDEQ parcels (no licence or terms stated); Maryland property data (published as parcel points, not parcel shapes) | Not used |
| Donor search | Nothing in `reference/` reads parcels or zoning; on GitHub, urbankitstudio/atlas is the only maintained registry of open US parcel services found, and it was used as a lead list, not as code | MIT |
