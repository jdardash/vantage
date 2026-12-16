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
| `src/sda/data/city_names.tsv.gz` | [GeoNames](https://download.geonames.org/export/dump/) `cities15000.zip`, `admin1CodesASCII.txt` and `countryInfo.txt`, downloaded 2026-11-30 | CC BY 4.0, credited on the "did you mean" row | The 6,287 populated places of 100,000 people or more as name, region, country, position and population, cut and re-packed by `scripts/build_city_names.py`. Read by `sda.citynames` for misspelled searches. The matching is ours (40 lines); `rapidfuzz` and `geonamescache` were considered and left out, since one would add a compiled dependency for 6,287 names and the other bundles every city of 15,000 |
| `src/sda/data/spelled_as_meant.txt.gz` | The same three GeoNames files, the en_US Hunspell dictionary made from [SCOWL](http://wordlist.sourceforge.net) (`index.dic`, version 2020.12.07, sha256 `f0b1a234...b3647`, fetched 2026-11-30 from the `wooorm/dictionaries` mirror), and OurAirports `airports.csv` (`https://davidmegginson.github.io/ourairports-data/airports.csv`, sha256 `50cce690...c025d`, fetched 2026-11-30; the file the airports import already reads) | GeoNames: CC BY 4.0. OurAirports: Public domain. SCOWL: its own permissive terms (use, copy, modify, distribute and sell, with the notice kept), Copyright 2000-2018 Kevin Atkinson and the sources he lists; the full notice ships beside the file as `src/sda/data/english_words.LICENSE.txt` | The 5,539 names and words that are one slip from a big city and still spelled as meant ("Kenya", "Maine", "Praha", "Haneda", "parks", "warning"), so `sda.citynames` does not correct them. Built by `scripts/build_city_names.py`, which keeps only the entries the matcher would otherwise act on: about one in fifty of the 36,562 place names, the 127,805 other names GeoNames lists for the big cities, the 14,948 names, name words and towns of OurAirports' large and medium airports and 81,176 word forms, with "St" and "Saint" each written the other way. No word list is copied whole |
| `src/sda/data/ca_peaks.tsv.gz` | [GeoNames](https://download.geonames.org/export/dump/) `US.zip`, downloaded 2026-12-16 (records from USGS GNIS) | CC BY 4.0, credited in the California snow panel | The 5,640 named summits in California (feature codes MT, PK, PKS, HLL, HLLS, VLC; ranges left out) as id, name, position and elevation, cut by `scripts/build_ca_peaks.py`. Read by `sda.snowdepth` |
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
| Building footprints, heights and levels for the PHOTOREAL 3D basemap | OpenStreetMap through the Overpass API (`overpass-api.de`, else the public mirror `overpass.private.coffee`, or others the owner names in `SDA_OVERPASS_MIRRORS`, see `src/sda/overpass.py`), through `GET /api/buildings`, one request a second at most and each box cached 24 h | ODbL data, credited on screen; Overpass usage policy |
| The same buildings while every Overpass server is failing or busy, `src/sda/buildingtiles.py` | OpenFreeMap vector tiles (`tiles.openfreemap.org/planet`, zoom 14, the `building` layer of the OpenMapTiles schema), fetched by the server, no key, at most 16 tiles a box and each box cached 10 minutes. The tile reader is our own, written after the JavaScript one in `static/js/placelabels.js`; the `mapbox-vector-tile` package (MIT) was considered and left out because it brings in protobuf and shapely for one layer of polygons | OpenStreetMap data (ODbL), OpenMapTiles design (CC BY 4.0); credited on screen while those buildings are drawn |
| Google Photorealistic 3D Tiles for the PHOTOREAL 3D basemap | Google Map Tiles API, directly with a Google key or through Cesium ion asset 2275207 with an ion token, both handed over by `scripts/launch.ps1 -UseMapKeys`; loaded only while that basemap is on, turned on by hand in that tab, never in a browser under automation. While it is drawn no OpenStreetMap or Esri content is, and no picture, print, file or measurement takes its content | Google Map Tiles API terms; Google and data-provider credits shown on screen by Cesium |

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
| Explore nearby places (food, fuel, health, hotels, groceries, ATMs, transit, sights, parks) with hours, phone, website, cuisine and address | OpenStreetMap through the Overpass API (`overpass-api.de`, else the public mirror `overpass.private.coffee`, or others the owner names in `SDA_OVERPASS_MIRRORS`, see `src/sda/overpass.py`), through `GET /api/places`, one request a second at most and each category and box cached an hour | ODbL data, credited on screen; Overpass usage policy |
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
| Live traffic flow tiles (relative0 style) | TomTom Traffic Raster Flow tiles v4, proxied by `GET /api/tiles/traffic/{z}/{x}/{y}.png` with the user's own free `TOMTOM_API_KEY` (no card), never cached (terms 11.4); credited "Traffic: TomTom" on the globe | TomTom developer terms (free tier) |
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

## California peak snow depth

| What | Source | Terms |
| --- | --- | --- |
| Snow depth and snow water equivalent (`src/sda/snowdepth.py`, `GET /api/snow/california`, `static/js/casnow.js`) | NOAA NOHRSC SNODAS, masked daily archive from NSIDC G02158 (`noaadata.apps.nsidc.org/NOAA/G02158/masked/`), one 16 MB tar a day fetched by the server; only the values at the peaks are kept (`SDA_SNOW_DIR`), the answer is cached an hour | US Government work, no restrictions; NSIDC asks for the citation, which the panel shows |
| Donor search | GitHub search for `snodas` on 2026-12-16: eaburakowski/NOHRSC_SNODAS (no licence, 2018), OpenWaterFoundation/cdss-app-snodas-tools (no licence, GDAL), marinosr/SNODASR and dfosterhill/SNODAS (GPL-3.0, R and MATLAB), PSU-CSAR/django-snodas (no licence). None fits a no-GDAL reader of two products, so the tar reader (header parse plus `numpy.frombuffer`) is ours, written from the NSIDC G02158 user guide | Ours |

## 16-day weather overlay (task P6)

| What | Source | Terms |
| --- | --- | --- |
| Temperature and rain forecast grid (`src/sda/forecastgrid.py`, `GET /api/weather/forecast`, `static/js/forecast.js`) | Open-Meteo forecast API (`api.open-meteo.com/v1/forecast`), keyless, one request per grid of at most 96 points, cached an hour, one call a second through `hostthrottle`, at most 30 uncached grids a UTC day; the test fixture `tests/data/open_meteo_forecast_grid.json` is one live answer for three points captured 2026-11-23 | CC BY 4.0, free for non-commercial use; credited on screen ("Weather data by Open-Meteo.com") |
| Temperature colour scale in `static/js/forecast.js` | Turbo colormap, Anton Mikhailov (Google LLC), the published polynomial approximation sampled at eleven stops between 0.1 and 0.95 | Apache-2.0; credited in the panel |
| Donor search | gods-eye-view `server/providers/regional/weather.js` at fca2c81 reads Open-Meteo current conditions for one point; no reference project draws a forecast grid with a time slider, so the grid, steps and drawing are ours, following this repo's `routes/weather.py` wind grid (multi-point Open-Meteo request) | Ours |

## Movie maker and high-resolution capture (task P4)

| Our file | Donor | License | What was taken |
| --- | --- | --- | --- |
| `static/js/capture.js` `webmWithDuration` | keeptrack.space `src/plugins/screen-recorder/webm-duration.ts` at 575a8da | AGPL-3.0; idea only, rewritten in ES5, no code copied | Writing the missing Segment Info Duration into the head of a MediaRecorder WebM so players can seek it, and refusing when a SeekHead, Cues or Cluster comes before Info |
| `static/js/capture.js` postRender read, credit strip | Our own `static/js/maptools.js` `screenshot()` and `static/js/presentation.js` `shareParts()` | Ours | The canvas copy inside `scene.postRender` (the WebGL buffer is not preserved), and the share card's attribution line for the credits along the bottom edge |

## Data layer catalog (task P1)

`static/js/datalayers.js` draws these layers straight from their public tile, WMS or ArcGIS
export services in the browser; nothing is copied into the repo and no code was taken. Each
layer's credit is shown on its panel row, on the click card and in Cesium's credit line.
`src/sda/datalayers.py` reads the same catalog for the assistant. The search fold is this
project's own, shared with `static/js/omnisearch.js`.

| Layers | Source | Terms |
| --- | --- | --- |
| Population density, night lights, human footprint, urban expansion, anthropogenic biomes, low coastal zone, MODIS land cover, canopy height (GEDI), mangroves, croplands, flood history, floods in the last two days, land surface temperature, urban heat islands, SRTM elevation colours | NASA GIBS WMTS (`gibs.earthdata.nasa.gov`), with NASA SEDAC / CIESIN Columbia University, NASA Black Marble, MODIS, LANCE and GEDI products; DescribeDomains read for the latest date of timed layers | NASA open data, credit to NASA and each dataset's authors |
| Land cover, 10 m (2025) | Impact Observatory, Microsoft and Esri, Sentinel-2 10 m Land Use/Land Cover ImageServer (`ic.imagery1.arcgis.com`) | CC BY 4.0 |
| Land cover, US (NLCD 2021) | USGS MRLC GeoServer WMS (`mrlc.gov`) | US Government work, public |
| Forest loss since 2001 | Hansen et al. 2013, University of Maryland and Google, Global Forest Change v1.13 tiles (`earthenginepartners-hansen`) | CC BY 4.0 |
| Surface water occurrence, seasonality, change | EC JRC and Google, Global Surface Water 1984-2021 tiles (Pekel et al. 2016) | Free with credit to EC JRC and Google |
| Hillshade | Esri World Hillshade tiles (`server.arcgisonline.com`) | Esri terms of use, credit line as the service reports it |
| Flood zones, US | FEMA National Flood Hazard Layer, MapServer export and query | US Government work, public |
| Census tracts, counties, ZIP code areas, congressional districts | US Census Bureau TIGERweb MapServer export and query | US Government work, public |
| Imagery capture date readout (status bar, "Imagery 2026-01-12, 0.34 m, Vantor") | Esri World Imagery MapServer Citations layer (`services.arcgisonline.com/.../World_Imagery/MapServer/4/query`) and each Wayback release's own metadata service (`metadata.maptiles.arcgis.com`), keyless, through `GET /api/imagery/date`, cached 7 days per 0.01 degree cell | Esri World Imagery terms of use; Esri credited on screen and in the info card |
| Wayback metadata sublayer per zoom (layer = 23 - zoom, zoom 10 to 23) and the metadata field names | Esri/wayback-core `src/metadata/index.ts` and `src/metadata/config.ts` at 9a47694 | Apache-2.0; rewritten in Python, no code copied |
| Street View back in time (capture date windows, "Also seen" months within 15 m) | Panoramax STAC `datetime` interval and Mapillary Graph API `start_captured_at` / `end_captured_at`, through `GET /api/streetlevel?after=&before=` and `GET /api/streetlevel/captures`; Google Street View's "see more dates", idea only | As the street-level rows above |
## Street infrastructure from imagery (Google parity G10b)

| What | Source | Licence | Notes |
| --- | --- | --- | --- |
| Hydrants, street lights, manholes, catch basins, traffic lights, stop, give way and speed signs detected in street photos | Mapillary Graph API v4 `GET /map_features` (bbox, `object_values` filter, fields `id,object_value,object_type,geometry,first_seen_at,last_seen_at,aligned_direction`), only when the user sets the free `MAPILLARY_TOKEN`; fetched by `src/sda/mapillary_features.py` through the G5 client in `src/sda/streetlevel.py` (token in a header, one request a second, boxes cached 1 h), merged into `GET /api/places` | CC BY-SA 4.0, credited on the panel, the card and the attribution field |
| The map feature field list and their meaning | mapillary/mapillary-python-sdk `src/mapillary/config/api/entities.py` (`get_map_feature_fields`) at 1b6c3c2 | MIT; field names read, no code copied. The SDK has no bbox `map_features` parser (it walks vector tiles), so the parser, the shared-vocabulary mapping and the 10 m same-kind dedupe are ours |
| Searched with nothing to take | `reference/` (no Mapillary map feature code; `gods-view-sweden` `get_map_features` is an OSM tool), GitHub code and repo search (one unlicensed, abandoned repo, sagun-karki/MapillaryMapFeatures, 2024) | n/a | n/a |
## Estimated front lines (close-the-gaps task 6)

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/conflict.py` (`chaikin`) | simplifaisoul/osiris | `src/lib/lidar/drainage.ts` (`chaikin`) | 231881e | MIT, Copyright (c) 2026 simplifaisoul | The 0.75 / 0.25 corner cut, two passes, open-line ends kept. Rewritten in Python; closed loops kept closed is ours |
| `src/sda/conflict.py` (`estimated_front`, `theatre_land`, `front_for`) | none: `reference/` has no estimator (osiris `api/frontlines` only relays DeepStateMap); ARGOS ATLAS drawn fronts were the idea only | n/a | n/a | Ours | Nearest-town grid with a 40 km reach, Natural Earth land mask (public domain, via `sda.intel`), edges between differently held cells chained and smoothed. The towns held come from the Wikipedia detailed-map modules (CC BY-SA 4.0), credited on every line's card |
## Cel-shaded style (close-the-gaps task 13)

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/templates/static/js/styles.js` (`CEL_SHADER`, the `cel` style) | [bilawalsidhu/gods-eye-view](https://github.com/bilawalsidhu/gods-eye-view) | `src/styles/anime.js:7-72` (`animeShader`) | fca2c81d86747c17a211c7f7a009af387633d229 | MIT, Copyright (c) 2026 Bilawal Sidhu | The luma banding `bands = mix(256.0, 4.0, intensity)` (five levels at full strength), the `rgb2hsv` / `hsv2rgb` pair, the saturation boost and its `saturation` uniform, the warm shift `vec3(1.02, 1.0, 0.95)`, the `edgeThick` uniform and the 4-tap colour-difference outline. Ours: the Sobel pass over log2 distance read from `depthTexture` (raw log depth under `LOG_DEPTH`, else `czm_readDepth`), so buildings and the Earth's limb ink at any scale; the cap on the luma scale; the saturation boost faded out in the shadows; the CSS fallback filter |
| Relative-motion view and a proximity (neighbours) list | keeptrack.space (AGPL-3.0), idea only; CW equations from Clohessy and Wiltshire (1960) and Vallado, Fundamentals of Astrodynamics and Applications (2013) eq. 6-66 | Ours, no code copied; the neighbours search reuses this repo's own conjunction gate |
## Keyless road cameras and live video (close-the-gaps task 11)

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/camera_sources.py` | simplifaisoul/osiris | `src/app/api/cctv/scotland.ts` (`mapScotlandSite`), `mississippi.ts`, `stream/route.ts` (`locateMississippi`, the 30 min found and 1 min failed cache), `tools/generate-mississippi-catalogue.mjs` (the `LoadCameraData` page method), `idaho.ts` and `ibi511.ts` (`buildQuery`, `parseWkt`, `cameraLabel`, the agency exclusions and the 95 percent short-read guard) | 231881e | MIT, Copyright (c) 2026 simplifaisoul | The three source endpoints, their field names, the Scotland and Idaho bounding boxes, the MDOT stream-server pattern and the redirect-on-open design, the IBI 511 paging and labelling rules. Rewritten in Python. Ours: every row goes through `cameras.normalize_feature` (the same ethics filters as the Argus rows), Traffic Scotland kept link-only, one MDOT pin per site located at open time, the HLS CORS probe (playlist plus first child, every redirect hop re-checked) and the `live_video` count |

| Data | Source | Terms |
| --- | --- | --- |
| Traffic Scotland trunk road cameras (names, positions, region) | Transport Scotland, `https://www.traffic.gov.scot/tsis/cameras`, keyless, read at import only | Camera images are Crown copyright (Scottish Government) and its copyright page forbids linking to them, so the cameras are links to traffic.gov.scot and the images are never fetched or shown |
| Mississippi DOT camera sites and live HLS | MDOTtraffic, `https://www.mdottraffic.com/default.aspx/LoadCameraData` at import; the site page `mapbubbles/camerasite.aspx?site=N` when a camera is opened (`GET /api/cameras/{rid}/stream`); streams play from MDOT's Wowza servers, which send `Access-Control-Allow-Origin: *` | Public agency feed, keyless, no licence stated; credited as Mississippi Department of Transportation |
| Idaho 511 cameras | Idaho Transportation Department, `https://511.idaho.gov/List/GetData/Cameras` (IBI 511), keyless, at import; stills load from 511.idaho.gov | Public agency feed, keyless, no licence stated; credited as Idaho Transportation Department |
| Hosts whose HLS streams send CORS headers (`CORS_HLS_HOSTS`) | Our own probe of the Argus catalog's HLS hosts on 2026-11-23 (93 of 127 hosts) | Measurement, ours |
## Camera viewshed (close-the-gaps task 7)

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/templates/static/js/camview.js` | [bilawalsidhu/gods-eye-view](https://github.com/bilawalsidhu/gods-eye-view) | `src/data/cctvViewshed.js` (`cameraHue`, `viewshedColors`), `src/data/cctvFootprint.js` (`planeDimensions`), `src/data/directionText.js` (`directionToHeading`) | fca2c81d86747c17a211c7f7a009af387633d229 | MIT, Copyright (c) 2026 Bilawal Sidhu | The golden-angle camera hue (137.50776405003785 deg) copied as `hue()`; the fill and line alpha levels (0.12 / 0.22, 0.85 / 1.0) and saturation and lightness; the pose limits (pitch -89 to 89) and the pitched far plane with its vertical field of view from a 16:9 aspect, whose top tilts forward on a downward pitch; the travel-direction tier ("NB", "Northbound", ...) of the name parser, offered as a one-click guess only. Ported to ES5. Ours: the terrain-clipped ground footprint (24 samples per ray, line-of-sight walk with refraction, rays every 2 degrees, the full circle while the heading is unknown), the per-camera pose store, the card control and the clickable cone entities. Not taken: `fallbackHeadingFromId` (it invents a heading from an id hash) and the bare-cardinal and intercardinal tiers of the name parser (street names such as "NE 45th St") |
## Movement where trips are not free (task P9)

| What | Source | Terms |
| --- | --- | --- |
| Public GPS traces overlay in `static/js/mapsoverlays.js` (Movement group) | OpenStreetMap public GPS traces tiles, `https://gps-tile.openstreetmap.org/lines/{z}/{x}/{y}.png`, keyless, loaded by the browser (the server answers `Access-Control-Allow-Origin: *`; confirmed 200 image/png on 2026-11-24). Zoom 20 at most, as openstreetmap/leaflet-osm `leaflet-osm.js` sets `maxNativeZoom: 20` for its GPS layer; only that fact was taken, no code. No tile policy names this server, so the standard OSMF tile usage policy is followed: normal browser requests with the page's own User-Agent and cache, no bulk download or prefetch | OpenStreetMap contributors, credited on screen ("GPS traces: OpenStreetMap contributors (public GPS uploads, openstreetmap.org/traces)") |
| Traffic counts (`src/sda/trafficcounts.py`, `GET /api/traffic-counts`, `GET /api/traffic-counts/sources`) | Seven keyless ArcGIS REST layers confirmed live on 2026-11-24: Caltrans `CHhighway/Traffic_AADT` (year from ArcGIS item d8833219913c44358f2a9a71bda57f76, "2024 Traffic Volumes"), TxDOT `TxDOT_AADT_Annuals_(Public_View)`, WSDOT `Shared/TrafficData/MapServer/0`, NCDOT `NCDOT__2024_AADT_Stations_published_September_2025`, FDOT `Annual_Average_Daily_Traffic_TDA`, UDOT `AADT2024_Rounded`, WVDOT `AADT_Traffic_Count`. Fixtures under `tests/data/trafficcounts/` are trimmed live answers from the same day | Public government data offered for information without warranty, each publisher's ArcGIS item terms quoted in its registry entry; each card names the agency, the licence line and the dataset page |
| Dropped | TxDOT `TxDOT_AADT_Annuals` (answers "Token Required"; the `(Public_View)` layer is used instead), FDOT `gis.fdot.gov` (Azure WAF page to scripted clients; the FDOT ArcGIS Online layer is used instead), Colorado `AADT_All_Years_Data` (two-digit year columns, left for later). Signal level of service: no free live source | |
| Donor search | `reference/` has no AADT or GPS-trace code (ripgrep over js, ts, py, json and md for `gps-tile`, `AADT`, "annual average daily traffic"). The registry, parser and Movement group are ours, following this repo's `airquality.py` and `mapsoverlays.js` patterns | Ours |
## Classify land from your own examples (task P10)

| What | Source | Terms |
| --- | --- | --- |
| Sentinel-2 L2A bands B02, B03, B04, B08, B11, B12 (`src/sda/landclassify.py`, `POST /api/classify`, `static/js/landclassify.js`) | Element 84 Earth Search STAC API v1 (`earth-search.aws.element84.com/v1`, collection `sentinel-2-l2a`, keyless, one search a second through `hostthrottle`, cached a day) and the cloud-optimised GeoTIFFs it lists on the AWS Open Data bucket `sentinel-cogs` (range requests, a fifth of a second apart per host); the fixtures `tests/data/earthsearch_s2_l2a_kano.json` (trimmed item search) and `tests/data/s2_l2a_b02_cog_head.bin` (first IFD of one B02 file) were captured 2026-11-23 | Copernicus Sentinel data, free and open (Copernicus licence); credited on screen ("Contains modified Copernicus Sentinel data YEAR (ESA)") |
| GeoTIFF range reader in `landclassify.py` (tiled, deflate, horizontal predictor) | Written from the TIFF 6.0 specification; the COG read pattern (header range, then coalesced tile ranges) follows geospatial-jeff/aiocogeo at its last push 2021-07-02 and cgohlke/tifffile; neither is installed or copied | aiocogeo MIT, tifffile BSD-3-Clause; ideas only, no code copied |
| Lat/lon to UTM in `landclassify.py` | Krueger series to third order in n as given by C. F. F. Karney, "Transverse Mercator with an accuracy of a few nanometers", J. Geodesy 85 (2011) | Published formulas |
| Random forest | scikit-learn `RandomForestClassifier` when the optional extra `[classify]` is installed; otherwise the NumPy forest in `landclassify.py` (bootstrap, Gini, sqrt(features) per split), ours | scikit-learn BSD-3-Clause (optional dependency, not vendored) |
| Donor search | No project in `reference/` classifies imagery; Google Earth Engine's Classify and the AlphaEarth embeddings need an Earth Engine registration, so they are named in the panel as off | Ours |
## Roof shading from free lidar (task P5b)

| What | Source | License |
| --- | --- | --- |
| Roof surface in `src/sda/lidar_roof.py` (`GET /api/lidar/roof`): every non-noise lidar return, so roofs, trees and walls are kept | "USGS 3DEP Lidar Digital Surface Model" (`3dep-lidar-dsm`, 2 m cells made with PDAL from the 3DEP COPC point clouds) on Microsoft Planetary Computer, keyless STAC search and data API crop (`/api/data/v1/item/bbox/...npy`), read at 1 m with bilinear resampling | USGS 3DEP data is public domain; credited on the card as "Lidar: USGS 3D Elevation Program (public domain), surface model via Microsoft Planetary Computer" |
| Ground under the roof (roof cells versus ground cells, building height) | USGS 3DEP bare-earth DEM ImageServer `elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage`, keyless, raw float32 (`format=bsq`). It has buildings and trees removed, so it never gives a pitch; the service offers no surface model | Public domain (USGS), credited on the card |
| `tests/data/lidar_roof/` | A live capture on 2026-11-23 of the two crops above and the trimmed STAC answer, for a house in Old Town Fort Collins, Colorado (OpenStreetMap way 340511878, outline ODbL) with 20 m around it | As above |
| Horizon shading method (direct light lost when the sun is below the horizon in its direction, diffuse kept) | pvlib-python `docs/examples/shading/plot_simple_irradiance_adjustment_for_horizon_shading.py` at 91a21d9 | BSD-3-Clause; method only, rewritten with our own horizon tracer, plane fit and roof-face grouping |
| Sun position | The project's own `sda.passes.solar_position_eci_km` and `gmst_rad`, checked against NREL SPA's published worked example (Reda and Andreas 2004) to 0.01 degree | Ours |
| Clear-sky direct light | Meinel and Meinel (1976) direct-beam model with the Kasten and Young (1989) air mass, textbook formulas | Published formulas |
| Donor search | GitHub "rooftop solar lidar" and "horizon DEM solar shading" (top hits: one-star or zero-star student projects, 2017 to 2026); pvlib has no surface-model horizon tracer. Nothing copied | n/a |
## Import anything (task P2)

| What | Source | License |
| --- | --- | --- |
| Zipped shapefile reader, `static/js/vendor/shp.min.js` | shpjs 6.2.0 (`shpjs` on npm, `dist/shp.min.js`), fetched 2026-11-23; bundles proj4 for the `.prj` reprojection and its own unzip | MIT, Copyright (c) 2014 Calvin Metcalf; full text in `static/js/vendor/NOTICE.txt` |
| GeoTIFF reader, `static/js/vendor/geotiff.min.js` | geotiff.js 3.0.5 (`geotiff` on npm, `dist-browser/geotiff.js`), fetched 2026-11-23, the `sourceMappingURL` line removed | MIT, Copyright (c) 2015 EOX IT Services GmbH; full text in `NOTICE.txt` |
| KMZ unzip, `static/js/vendor/jszip.min.js` | JSZip 3.10.2 (`jszip` on npm, `dist/jszip.min.js`), fetched 2026-11-23 | Dual MIT or GPLv3, used under MIT, Copyright (c) 2009-2016 Stuart Knightley, David Duponchel, Franz Buchinger, Antonio Afonso; full text in `NOTICE.txt` |
| KML parsing in `static/js/importer.js` | This repo's `static/js/maptools.js` (`SDAMapTools.parseXml`, `descriptionFromHtml`); GPX files are handed to `SDAMapTools.importText` | Ours |
| Numeric colour ramp | Viridis (matplotlib, Stefan van der Walt and Nathaniel Smith), ten stops | CC0 |
| Categorical colour ramp | Tableau 10 colours (the matplotlib `tab10` list) | Colour values only |
| Address geocoding, `src/sda/geocode_batch.py` and `POST /api/geocode/batch` | OpenStreetMap Nominatim (`nominatim.openstreetmap.org/search`), one request a second through `hostthrottle`, a generic `vantage/` User-Agent, answers cached 30 days, at most 500 addresses a batch | OpenStreetMap data (ODbL), credited in the import panel; Nominatim usage policy |
| `tests/data/nominatim_search_white_house.json` | One live Nominatim search answer captured 2026-11-23 | ODbL |
| Place names while typing, `src/sda/photon.py` and `GET /api/suggest` | Photon by komoot (`photon.komoot.io/api`), asked after a pause in typing, half a second apart through `hostthrottle`, a generic `vantage/` User-Agent, answers cached a day; also the fallback when Nominatim does not answer | OpenStreetMap data (ODbL), credited on the globe; Photon's public server asks for fair use |
| Standing place names in a tilted view, `static/js/placelabels.js` | OpenFreeMap vector tiles (`tiles.openfreemap.org/planet`, OpenMapTiles schema), fetched by the browser, no key; the tile reader is our own | OpenStreetMap data (ODbL), OpenMapTiles design (CC BY 4.0); credited in the map's corner while the names are shown |
| Test fixtures in `tests/data/importer/` | Written by `tests/data/importer/make_fixtures.py` (stdlib only); city coordinates and populations rounded from public figures | Ours |
## Area search with Claude (task A5)

| What | Source | Terms |
| --- | --- | --- |
| Imagery searched by `src/sda/areasearch.py` (`POST /api/assistant/area-search`, `static/js/areasearch.js`) | Esri World Imagery tiles (`services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}`), keyless, fetched server-side through `hostthrottle` a quarter second apart, at most 25 per search, cached in memory | Esri terms of use for ArcGIS Online basemaps; credited in the panel ("Esri, Maxar, Earthstar Geographics"), as the globe's own Esri layer already is |
| Tile and pixel to latitude and longitude conversion | The standard slippy-map tile formulas (OpenStreetMap wiki "Slippy map tilenames"), written out from the formulas, nothing copied | Public formulas |
| Claude call, quota guard, owner gate | This repo's own `sda.claudecode` and `sda.owner_gate` (task A1, adapted from the owner's diakrisis project), reused unchanged | Ours |
| Donor search | No project in `reference/` searches aerial imagery with a model (satlas has an AI agent over the orbital catalog, not over imagery), so the batching, prompt and parser are ours | Ours |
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
## Ship particulars, destination, ETA and port calls (beat-paid-products task B3)

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/vesselinfo.py` (`searoute_router`) | [genthalili/searoute-py](https://github.com/genthalili/searoute-py) | the `searoute` package, version 1.6.0 from PyPI, called as a library (optional extra `[marine]`) | PyPI 1.6.0 (repo pushed 2026-05-17) | Apache-2.0 | Nothing copied: the package and its bundled marine network are a dependency. Sea-route length in nautical miles and the route line feed the ETA estimate |
| `src/sda/vesselinfo.py` (`merge_static`), `tests/data/ais/*.json` | [aisstream/ais-message-models](https://github.com/aisstream/ais-message-models) | `type-definition.yaml` (`ShipStaticData`, `StaticDataReport`) | read 2026-11-23 | none stated; field names only | The field names of the two static message types; the fixtures follow that shape and were written by hand, not captured |
| `src/sda/vesselinfo.py` (`type_name`) | ITU-R M.1371-5, table 53 | n/a | n/a | Standard, facts only | The ship and cargo type names and the hazardous category digit |

| Data | Source | Terms |
| --- | --- | --- |
| Ship particulars, destination and ETA | AIS messages 5 and 24 over the existing AISStream subscription (`AISSTREAM_API_KEY`, free) | AISStream terms; values are what the crew entered and are shown as such |
| Ports (positions, UN/LOCODE, harbour size) | NGA World Port Index (Pub 150), already imported by `python -m sda.infra import --only port` | Public domain (US Government) |
| Owner and manager link | Equasis, `https://www.equasis.org` (free registration) | A plain link built from the IMO number; Equasis is never fetched or scraped |
## Aviation weather and airspace (beat-paid-products task B5)

| Data | Source | Terms |
| --- | --- | --- |
| METARs, TAFs, SIGMETs, AIRMETs, international SIGMETs, G-AIRMETs | NOAA/NWS Aviation Weather Center, `https://aviationweather.gov/data/cache/metars.cache.csv.gz`, `tafs.cache.xml.gz` and `https://aviationweather.gov/api/data/{airsigmet,isigmet,gairmet}?format=json`, keyless, each product asked at most once a minute and cached 5 to 10 minutes (`sda/avwx.py`) | US Government work, public domain; credited as NOAA/NWS Aviation Weather Center. Not for flight planning |
| Temporary flight restrictions | FAA, `https://tfr.faa.gov/tfrapi/exportTfrList`, the geoserver WFS layer `TFR:V_TFR_LOC` (shapes) and `https://tfr.faa.gov/download/detail_{year}_{seq}.xml` (altitudes and times), keyless | US Government work, public domain; credited as FAA |
| North Atlantic tracks | FAA NOTAM Management System, `https://nms.aim.faa.gov/datanat/nat.json`, keyless, cached 30 minutes | US Government work, public domain. flightplandatabase.com was tried first and dropped: it returned an empty list under a 100-requests-a-day limit |
| US Class B, C, D and E2 airspace | FAA Aeronautical Information Services, ArcGIS `Class_Airspace` FeatureServer query, keyless, 2 degree tiles cached 24 hours | US Government work, public domain |
| Lightning flashes | NOAA GOES-19 and GOES-18 GLM L2 LCFA files from the NOAA Open Data Dissemination buckets on AWS (`noaa-goes19`, `noaa-goes18`), read with h5py (optional extra `.[avwx]`, BSD-3-Clause) | NOAA data, public domain, no restrictions on use |
| FIR outlines and names | VATSpy Data Project, release v2611.2 (`Boundaries.geojson`, `VATSpy.dat`), [vatsimnetwork/vatspy-data-project](https://github.com/vatsimnetwork/vatspy-data-project), downloaded by `python -m sda.airspace import` into `SDA_AIRSPACE_DIR`, never into the repo; trimmed samples in `tests/data/airspace` | CC BY-SA 4.0. Attributed on every FIR card and in the panel, with the caveat that it is a flight-simulation dataset and not an official source |
| Runways and navaids | OurAirports `runways.csv` and `navaids.csv` (`https://davidmegginson.github.io/ourairports-data/`), downloaded by the same import into SQLite with an R*Tree | Public domain (OurAirports dedicates its data to the public domain) |

No code was copied for this task. Flight category bands follow the FAA definitions (AIM 7-1-7); the category colours are the common FAA chart convention.
## Trails, public land, fire history, avalanche regions and national topo maps (task B10)

| What | Source | Terms |
| --- | --- | --- |
| Hiking, cycling, mountain bike and ski piste tiles (`trails_hiking`, `trails_cycling`, `trails_mtb`, `ski_slopes` in `static/js/datalayers.js`) | Waymarked Trails, `https://tile.waymarkedtrails.org/{hiking,cycling,mtb,slopes}/{z}/{x}/{y}.png`, keyless, loaded by the browser (CORS `*`, confirmed 200 on 2026-11-23). The legend colours were read from the tiles and, for pistes, from `maps/styles/slopesmap.xml` in waymarkedtrails/waymarked-trails-site (colours only, no code) | Map data OpenStreetMap contributors (ODbL), tiles CC BY-SA 3.0; credited on screen |
| Route names at a clicked point (`GET /api/backcountry/trails`) | Waymarked Trails' own `api/v1/list/by_area` (bbox in Web Mercator metres), one request a second per host through `hostthrottle`, cached a day per rounded point; fixture `tests/data/waymarked_zermatt.json` | As above |
| OpenTopoMap (`topo_opentopomap`) | `https://a.tile.opentopomap.org/{z}/{x}/{y}.png`, browser requests only, no prefetch | CC BY-SA 3.0, OpenStreetMap contributors, SRTM |
| Swiss national map (`topo_swisstopo`) | swisstopo WMTS `ch.swisstopo.pixelkarte-farbe`, Web Mercator tiles, keyless since 2021 | swisstopo free geodata (OGD) terms, credited |
| IGN Plan v2 (`topo_ign_france`) | Geoplateforme WMTS `GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2`, keyless. SCAN 25 was checked and answers 400 without a key, so it is not used | Etalab Open Licence 2.0 |
| USGS Topo (`topo_usgs`) | The National Map `USGSTopo/MapServer/tile` | Public domain |
| MVUM roads and trails, Forest Service roads, wilderness (`mvum_roads`, `mvum_trails`, `usfs_roads`, `wilderness_us`) | USDA Forest Service EDW MapServers `EDW_MVUM_01`, `EDW_RoadBasic_01`, `EDW_Wilderness_01`: `export` images as tiles and point `query` (with a 60 m buffer for lines) on click, from the browser (the server echoes the page origin in CORS) | Public domain (US government) |
| PLSS township and section grid (`plss_us`) | BLM `Cadastral/BLM_Natl_PLSS_CadNSDI/MapServer` export and query | Public domain |
| US public land (`public_land_us`, `GET /api/backcountry/land`) | USGS PAD-US 4.1, `Manager_Name_PADUS/FeatureServer/0` on ArcGIS Online, fee lands and easements by view box (2 by 2 degrees at most), cached a day; fixture `tests/data/arcgis_padus_leadville.json`. The manager and designation code lists follow the PAD-US 4 data standard | Public domain (USGS) |
| Fire history and current perimeters (`fire_history_us`, `fires_current_us`) | NIFC `InterAgencyFirePerimeterHistory_All_Years_View` (year filter on `FIRE_YEAR_INT`) and `WFIGS_Interagency_Perimeters_Current`, cached a day and 15 minutes; fixture `tests/data/arcgis_fire_history_malibu.json` | Public domain (US government) |
| Avalanche danger zones (`avalanche_us`) | avalanche.org `v2/public/products/map-layer` (the product `summit.py` already reads), cached 30 minutes; fixture `tests/data/avalanche_map_layer.json`. Colours are the North American Public Avalanche Danger Scale | avalanche.org public API, credited to the American Avalanche Association and the forecast centres |
| Donor search | `reference/` has no trails, PAD-US, fire perimeter or avalanche code (ripgrep for `waymarkedtrails`, `padus`, `avalanche.org`, `opentopomap`, `swisstopo`, `InterAgencyFirePerimeter`, `mvum`; the only hit is a swisstopo aerial entry in gods-eye-view's library, not the national map). `query_arcgis` paging, the vector driver and the coverage boxes are ours, following this repo's `buildings.py` and `datalayers.js` patterns | Ours |
| Dropped | Trailforks (no free API), Gaia Topo (proprietary), IGN SCAN 25 (needs a key), Kartverket topo (500 for the tiles tried, see the plan's dead ends) | |
## Every aircraft, with the Gold-tier card (beat-paid-products task B1)

| Data | Source | Terms |
| --- | --- | --- |
| Aircraft registry (registration, serial, build date, maker, model, type code, operator) | OpenSky Network aircraft database, the newest `metadata/aircraft-database-complete-YYYY-MM.csv` in the `opensky-network.org/datasets` bucket (2025-08 on 2026-11-23), imported by `python -m sda.aircraftdb import` into a local SQLite file; trimmed rows in `tests/data/aircraftdb/opensky_trimmed.csv` | Crowdsourced and offered as is. The licence page returned 403 to every fetch on 2026-11-23, so the terms are unconfirmed; credited as OpenSky Network on every card that uses it. Owner names that look like people are never stored |
| US registry (N-number, serial, year built, maker and model, organisation owner) | FAA releasable aircraft database, `registry.faa.gov/database/ReleasableAircraft.zip` (MASTER and ACFTREF), imported the same way; trimmed rows in `tests/data/aircraftdb/` | US government work, public domain. Individual and co-owner registrants (types 1 and 4) are dropped at import |
| Country of registration from the ICAO address | ICAO Annex 10 Volume III, Part I, Chapter 9, the national 24-bit address blocks, typed into `src/sda/aircraftdb.py` (`ICAO_BLOCKS`) | Facts. Cross-checked against the tar1090 country table in `reference/` (GPL), from which no code or text was taken |
| Aircraft photos and their credits | planespotters.net public photo API, `api.planespotters.net/pub/photos/hex/{hex}`, only when `SDA_CONTACT_URL` is set (its terms ask servers to name a contact in the User-Agent); answers cached 24 hours | Shown as the thumbnail with the photographer's name and a link back to the photo page, as the API terms require; images are never stored |
| Air data on the card (vertical speed, IAS, TAS, Mach, OAT, wind, selected altitude, QNH, autopilot modes) and the PIA and LADD privacy flags | adsb.lol `/v2` through `src/sda/aviation.py`, under the same shared daily budget; one live `/v2/hex` answer in `tests/data/aviation/adsblol_hex_airdata.json` | ODbL |
| Every aircraft position, category and position source | OpenSky Network `/api/states/all?extended=1`, through `GET /api/flights` | OpenSky terms of use for non-commercial use, credited on the layer |

## Track archive and playback (beat-paid-products task B2)

| Data | Source | Terms |
| --- | --- | --- |
| Recorded aircraft and ship positions | Whatever the running app already receives: OpenSky `/api/states/all` through `GET /api/flights`, adsb.lol `/v2` through `src/sda/aviation.py` (no extra requests, the shared daily budget is untouched), AISStream through the AIS socket. Kept only when `SDA_TRACK_DIR` is set, in a local SQLite file (`src/sda/trackstore.py`) | As for each feed above; credited on the playback panel and every archived card |
| Past days of aircraft traces | adsb.lol daily dumps, GitHub releases `adsblol/globe_history_<year>` tag `v<YYYY.MM.DD>-planes-readsb-prod-0`, streamed by `scripts/fetch_adsb_day.py`, which stops reading at the asked aircraft and refuses PIA and LADD aircraft | ODbL 1.0 |
| PIA and LADD addresses that are never archived | tar1090-db `aircraft.csv.gz` (csv branch of `wiedehopf/tar1090-db`), flags column only, loaded by `python -m sda.trackstore import-private`; only the hex addresses are kept, to exclude them | The repository states no licence (checked 2026-11-24), so nothing from it is shown or redistributed; it is used only to leave aircraft out |
| Donor search | `reference/` holds no on-disk track store or playback; the nearest is the in-memory trail and coasting in `reference/gev-worldcams/src/data/flights.js`, from which nothing was copied. The store, the playback clock and the colour ramp are ours | Ours |
## Radio satellites: frequencies and Doppler (beat-paid-products task B14)

| Our file | Donor | Donor path | Commit read | License | What was taken |
| --- | --- | --- | --- | --- | --- |
| `src/sda/radiosat.py`, `src/sda/passes.py` (`range_rate_eci_km_s`, `range_rate_track`), `src/sda/templates/static/js/passpanel.js` (radio table, Doppler curve) | sgoudelis/ground-station (`reference/ground-station`), idea only; Look4Sat and ISS Detector, idea only | `backend/tlesync/logic.py` (reads the same SatNOGS DB transmitters endpoint) | 22b218c939da0193241d611f312eb74ff9c677ba | GPL-3.0, read only, no code copied | That SatNOGS DB `/api/transmitters/` serves every transmitter keyless as one JSON list. Ours: the alive filter, the per-satellite and daily bulk caches with last-good fallback, the range rate computed in ECI from the SGP4 state and the site's GMST-rotated position with an omega x r velocity, `f * (1 - rate / c)`, the 10 s Doppler track, the pass-card table and curve, and the Radio filter in `categories.js` |

| Data | Source | Terms |
| --- | --- | --- |
| Transmitter descriptions, modes, uplink and downlink frequencies, baud | SatNOGS DB (Libre Space Foundation), `https://db.satnogs.org/api/transmitters/`, keyless; per satellite on demand, the whole list at most once a day | CC BY-SA 4.0; credited with a link under the pass card's radio table, in the Radio filter's note and in every `/api/radiosat` answer (`source`, `license`). `tests/data/satnogs_transmitters_25544.json` is eight unmodified ISS rows fetched 2026-11-23 under the same licence |
## Observing conditions and light pollution (task B17)

| What | Source | License |
| --- | --- | --- |
| Seeing, transparency and total cloud in `src/sda/observing.py` (`GET /api/observing`) | 7Timer! ASTRO (`www.7timer.info/bin/astro.php`, keyless), value tables from `www.7timer.info/doc.php`; method Ye (2011), PASP 123, 113. One call per 0.1 degree place, cached 3 h, at most 300 a day, through `hostthrottle`. `tests/data/observing/7timer_astro_boulder.json` is a live capture of 2026-11-24 | "Entirely free ... as long as you are not using them for commercial purpose"; developers are asked to tell the author, which is the owner's call (nothing is sent). Credited on screen |
| Cloud layers (low, mid, high, total) | Open-Meteo forecast API, one call per 0.1 degree place, cached 1 h, at most 150 a day (its own share, apart from the forecast layers); `tests/data/observing/openmeteo_clouds_boulder.json` captured 2026-11-24 | CC BY 4.0, free for non-commercial use; credited on screen |
| Moon position and phase | Main terms of Meeus, Astronomical Algorithms (2nd ed.), chapter 47 tables 47.A and 47.B, and chapter 48 for the illuminated fraction; checked against Meeus example 47.a | Published formulas, ours |
| Sun altitude | The project's own `sda.passes.sun_elevation_deg` | Ours |
| Light pollution grid and tiles (`scripts/build_lightpollution.py`, `GET /api/observing/light/...`, `/api/observing/sky`) | World Atlas of Artificial Night Sky Brightness, Falchi et al. 2016, Science Advances 2:e1600377; data doi:10.5880/GFZ.1.4.2016.001, `World_Atlas_2015.zip` from `datapub.gfz-potsdam.de` (653 MB, open access). Built locally under `SDA_LIGHT_DIR`, never committed | CC BY-NC 4.0 (DataCite record; licence changed from the 2016 no-redistribution terms on 2019-11-13). Both references credited on screen as the README in the zip asks |
| Natural sky and level bands | Falchi et al. 2016 Table 1 (ratio of artificial to natural brightness, natural 174 ucd/m2 = 22.0 mag/arcsec2) | Published values |
| Bortle classes from SQM | The approximate SQM column of the Bortle scale (darkskiesawareness.org nomogram, as tabled on Wikipedia's "Bortle scale", read 2026-11-24) | Published values |
| Fallback layer when the atlas is not built | NASA Black Marble (`VIIRS_Black_Marble`) via NASA GIBS, labelled as emitted light, not sky brightness | NASA imagery, no restriction; credited |
| Dark-sky finder road times | OSRM table service on the FOSSGIS servers (`routing.openstreetmap.de/routed-car/table/v1`), one call per search through `sda.directions.fetch_json`; route line from `sda.directions.route` | OpenStreetMap data ODbL; credited on screen |
| Dropped | lightpollutionmap.info overlays (its help page, read 2026-11-24, publishes no licence for third-party tile use); NOAA EOG VIIRS annual composites (a free account is needed, and they show emitted light, which the atlas already turns into sky glow). NASA's VNP46A4 yearly night lights (CC0, named on that help page) could replace Black Marble as the fallback later | n/a |
| Donor search | No project in `reference/` reads the atlas or 7Timer; the TIFF reader is written from the TIFF 6.0 specification for the atlas's own layout (uncompressed float32 tiles in order) | Ours |

## Comets, asteroids, deep sky and more stars (task B16)

| What | Source | Terms |
| --- | --- | --- |
| `src/sda/templates/static/data/sky8.json` (38,560 stars between magnitude 5.5 and 8, 621 KB, loaded only when the sky view is zoomed under 30 deg) | [ofrohn/d3-celestial](https://github.com/ofrohn/d3-celestial) `data/stars.8.json` at 7e720a3, packed to integers by `scripts/build_sky_data.py`; the positions are ESA's Hipparcos and Tycho catalogues, which ESA publishes for free use with credit | BSD-3-Clause (the d3-celestial notice above); Hipparcos and Tycho credited in the file's license field |
| `src/sda/templates/static/data/dso.json` (608 deep-sky objects: all 110 Messier objects, NGC and IC to magnitude 10, named objects to 12; 41 KB) | [mattiaverga/OpenNGC](https://github.com/mattiaverga/OpenNGC) `database_files/NGC.csv` and `addendum.csv` at be3cd6c (pushed 2026-10-18), rows and fields selected by `scripts/build_sky_data.py`. M102 is taken to be NGC 5866 (OpenNGC files M102 as a duplicate of M101) and the card says so | CC BY-SA 4.0 (Mattia Verga). The extract is an adaptation and is shared under CC BY-SA 4.0: the file's own license field says so, and every deep-sky card shows "OpenNGC (CC BY-SA 4.0)" |
| Comet elements (`src/sda/smallbodies.py`, `GET /api/smallbodies/comets`) | IAU Minor Planet Center `iau/MPCORB/CometEls.txt`, fetched at most every 12 h and cached on disk. The plan's `Extended_Files/CometEls.json` was not used: it answers 200 but was last modified 2016-05-06 (epochs of 2016) | MPC orbit files are published for free use; credited on every comet card and in the API answer |
| Comet magnitudes | COBS Comet Observation Database (`cobs.si/api/comet_list.api`), fetched at most every 6 h, cached on disk, not bundled | CC BY-NC-SA 4.0 per cobs.si/help/data_policy: free, non-commercial, credited on the card. `SDA_COBS=0` drops it, and the magnitude is then predicted from the MPC's H and n. Vantage is free and non-commercial; if that ever changes, set `SDA_COBS=0` |
| Asteroid and comet lookups (`GET /api/smallbodies/lookup`) | NASA/JPL Small-Body Database API (`ssd-api.jpl.nasa.gov/sbdb.api`) and Horizons API (`ssd.jpl.nasa.gov/api/horizons.api`): one SBDB and one Horizons request per lookup, on the user's request only, one at a time a second apart, cached an hour. Nothing walks JPL's catalogue | NASA/JPL public services, no key; credited on the card |
| Two-body motion (Python and `skyview.js`) | The universal-variable Kepler equation and Lagrange f and g coefficients as given in Vallado, "Fundamentals of Astrodynamics and Applications", and Curtis, "Orbital Mechanics for Engineering Students"; the Earth from E. M. Standish, "Keplerian Elements for Approximate Positions of the Major Planets" (JPL), table 1. Written from the published formulas, nothing copied | Public formulas |
| Test fixtures `tests/data/smallbodies/` | Live answers captured 2026-11-24 from the MPC, COBS, SBDB and Horizons, trimmed; Horizons reference positions are in the test files | As the services above |
| Donor search | `reference/` holds no comet, asteroid or deep-sky code (satvis, keeptrack.space and the others track Earth satellites only). d3-celestial also ships deep-sky files, but OpenNGC is the maintained, sourced catalogue the plan names | As above |

## Hiking routes on trails (task B11)

| What | Source | Terms |
| --- | --- | --- |
| Hiking routes (`src/sda/directions.py` mode `hike`, `POST /api/directions`) | The public BRouter server `brouter.de/brouter` (abrensch/brouter, pushed 2026-11-23), profiles `hiking-mountain` and `trekking`, GeoJSON with heights; keyless, called two seconds apart per process through `hostthrottle` and cached for an hour. No BRouter client existed in `reference/`; the request and the parser are ours | BRouter is MIT; routes run on OpenStreetMap data (ODbL) with BRouter's SRTM-based heights; credited on screen |
| Test fixture `tests/data/brouter_hike_bernese.json` | One live BRouter answer captured 2026-11-23 (8.0,46.5 to 8.05,46.55, hiking-mountain), untrimmed | As above |
| Walking time | Naismith's rule (1892) and Tranter's corrections table as given on Wikipedia's "Naismith's rule" article (read 2026-11-23); the panel names both | Published rules, no code taken |
| GPX writer (`trackToGPX` in `static/js/maptools.js`) | Written for this project against the GPX 1.1 schema (topografix.com) | Ours |
## Sky events and transits (task B15)

| What | Source | Terms |
| --- | --- | --- |
| Events calendar in `static/js/skyevents.js` (eclipses, Moon phases, oppositions, elongations, close pairings, meteor peak times) | astronomy-engine 2.1.19 by Don Cross (`SearchLocalSolarEclipse`, `SearchGlobalSolarEclipse`, `SearchLunarEclipse`, `SearchMoonQuarter`, `SearchRelativeLongitude`, `SearchMaxElongation`, `SearchSunLongitude`, `Equator`, `Horizon`, `Illumination`), loaded by the browser from the jsDelivr URL and SRI hash `skyview.js` already pins; not copied into `src/` | MIT, Copyright (c) 2019-2023 Don Cross |
| Test fixture `tests/data/astronomy-engine/astronomy.browser.min.js` | The same file, unmodified, fetched 2026-11-23; its SHA-384 equals the pinned SRI (checked by `tests/test_globe_skyevents.py`), licence text in the file header and `NOTICE.md` alongside | MIT, Copyright (c) 2019-2023 Don Cross |
| Meteor shower facts in `skyevents.js` (`METEOR_SHOWERS`: solar longitude of maximum, ZHR, radiant, speed, activity) | International Meteor Organization, 2026 Meteor Shower Calendar, Table 5 "Working List of Visual Meteor Showers", J. Rendtel (ed.), IMO_INFO(3-25), `https://www.imo.net/files/meteor-shower/cal2026.pdf`, read 2026-11-23; showers with ZHR 5 or more or a variable rate | Facts, credited on screen ("Meteor showers: IMO 2026 Meteor Shower Calendar, Table 5 (J. Rendtel, ed.)") |
| Moon position in `src/sda/transits.py` (`moon_ecliptic_of_date`, `mean_obliquity_deg`) | J. Meeus, *Astronomical Algorithms*, 2nd ed. (1998), chapter 47 (tables 47.A and 47.B, truncated ELP-2000/82) and equation 22.2; checked against Meeus example 47.a in `tests/test_transits.py` | Published formulas |
| Sun position, observer and GMST in `src/sda/transits.py` | This repo's `sda.passes` (Vallado algorithm 29, WGS72 observer, IAU-82 GMST); the GMST series is repeated in vectorised form | Ours |
| Donor search | `reference/` has no transit finder; transit-finder.com and SkySafari's ISS transit search are closed services, so the search, centre line and path width are ours | Ours |

## Weather warnings beyond the US, and pollen (task B22)

| What | Source | Terms |
| --- | --- | --- |
| European and Israeli warnings (`src/sda/warnings.py`, merged into `GET /api/weather-alerts`) | MeteoAlarm (EUMETNET) CAP feeds, `feeds.meteoalarm.org/api/v1/warnings/feeds-<country>`, 39 feeds read one at a time through `hostthrottle`, a full sweep every 20 minutes, the last good copy kept per country; every row carries `source: MeteoAlarm` | CC BY 4.0 per the feeds' own rights line ("terms equivalent to CC BY 4.0, with additional requirements for redistributing outlined in our Terms and Conditions"); the Terms and Conditions page is a script-only page that could not be read on 2026-11-24; credited on screen |
| Outlines for code-only warnings (`src/sda/data/warning_areas.json.gz`, built by `scripts/build_warning_areas.py`) | MeteoAlarm geocode file `MeteoAlarm_Geocodes_2026_11_13.json` and its aliases CSV from `gitlab.com/meteoalarm-pm-group/documents` (2,019 EMMA_ID areas, NUTS2, NUTS3 and DWD warn-cell aliases); JMA class10 areas `bosai/common/const/geojson/class10s.json`; simplified at 0.02 degree | MeteoAlarm CC BY 4.0; JMA under the Government of Japan Standard Terms of Use 2.0 |
| Canadian warnings | Environment and Climate Change Canada, `api.weather.gc.ca/collections/weather-alerts/items` (GeoJSON), cached 5 minutes; text shown unchanged | ECCC Data Server End-use Licence; credited "Contains information licenced under the Data Server End-use Licence of Environment and Climate Change Canada" |
| Japanese warnings | Japan Meteorological Agency `www.jma.go.jp/bosai/warning/data/r8/map.json` (the older `warning/map.json` has not changed since 2026-05-28), cached 5 minutes; the code-to-hazard table is read from JMA's own warning page script | Government of Japan Standard Terms of Use 2.0; source credited on every item |
| Pollen choice on the air-quality layer (`src/sda/airquality.py`, `static/js/mapsoverlays.js`) | Open-Meteo air-quality API, the CAMS European pollen fields (alder, birch, grass, mugwort, olive, ragweed) in the same request as the AQI; values exist over Europe only | CC BY 4.0 data, non-commercial use; credited on screen |
| Fixtures `tests/data/meteoalarm_feed.json`, `eccc_alerts.json`, `jma_warning_map.json`, `openmeteo_pollen.json` | Live answers captured 2026-11-24, thinned to a few messages or points | As the source above |
| Dropped | Bureau of Meteorology warnings: the keyless RSS carries titles without areas, and its terms allow personal, non-commercial use only, with data feeds a registered paid service. MeteoAlarm's EDR API at `api.meteoalarm.org` asks for a token | Not used |
| Donor search | The NWS path in `routes/worldview.py` and the layer mapper in `layers.js` were reused; nothing in `reference/` reads MeteoAlarm, ECCC or JMA warnings, so the parsers are ours | Ours |
## Marine weather, tides, charts and traffic density (beat-paid-products task B8)

| What | Source | Terms |
| --- | --- | --- |
| Waves, wind waves, swell, sea surface temperature, ocean currents and modelled sea level (`/api/marine/point`, `/along`, `/grid`) | Open-Meteo Marine API `marine-api.open-meteo.com/v1/marine` (MFWAM, ECMWF WAM, NOAA GFS Wave, DWD, Copernicus Marine currents and SMOC sea level), keyless, `cell_selection=sea`, cached and held under a daily place budget; trimmed answers in `tests/data/marine/` | CC BY 4.0, credited on the panel and every card. Open-Meteo states the marine data is not for coastal navigation; every answer and the panel carry that sentence |
| 10 m wind in knots for the same places | Open-Meteo forecast API `api.open-meteo.com/v1/forecast` | CC BY 4.0 |
| US tide stations and high and low tides (`/api/tides/stations`, `/api/tides/{id}`) | NOAA CO-OPS metadata API (`mdapi/prod/webapi/stations.json?type=tidepredictions`) and data getter (`product=predictions&interval=hilo&datum=MLLW`), keyless | Public domain (US government) |
| Canadian tide stations and high and low tides (`chs-` ids) | Canadian Hydrographic Service IWLS API `api-iwls.dfo-mpo.gc.ca/api/v1` (`stations?time-series-code=wlp-hilo`, `stations/{id}/data`), keyless | Open Government Licence, Canada |
| Sea marks overlay | OpenSeaMap seamark tiles `tiles.openseamap.org/seamark/{z}/{x}/{y}.png`, browser requests only. The tile address was found in `reference/gods-eye-view` (MIT) `osmOverlays.js`; no code was copied | CC BY-SA 2.0 (OpenSeaMap), map data ODbL (OpenStreetMap contributors) |
| Nautical charts in US waters | NOAA Office of Coast Survey ENC display service, WMS `gis.charttools.noaa.gov/arcgis/rest/services/MCS/NOAAChartDisplay/MapServer/exts/MaritimeChartService/WMSServer`, layers 0 to 12; drawn only where the view meets US waters, else its outline is drawn | Public domain (US government); not an official chart |
| Vessel density in Europe | EMODnet Human Activities vessel density, WMS `ows.emodnet-humanactivities.eu/wms` layer `vesseldensity_allavg`, the 2023 annual average (EMODnet notes satellite AIS was missing from June 2024) | CC BY 4.0, Cogea for EMODnet; AIS from CLS, ORBCOMM and vesseltracker.com, credited on the panel |
| Vantage's own sample (`/api/marine/density/sample`) | Ship reports this server has heard on its AIS feed over the last 12 hours, from `vesselinfo`; labelled on screen as Vantage's own sample, not global density | Ours |
| Donor search | `reference/` has no tide, wave or chart code beyond the OpenSeaMap tile address above. The view grid reuses `forecastgrid.grid_for_view` and the ship card section plugs in through `SDAVesselCard.addSection` | Ours |
| Dropped | MarineTraffic and VesselFinder density (paid, no reuse licence), Global Fishing Watch (needs a token and is fishing only), UKHO Admiralty tides (needs a key) | |
## Offline areas (task B19)

| What | Source | Terms |
| --- | --- | --- |
| Tiles saved by `static/js/offline.js` | NASA GIBS (Blue Marble, Black Marble), AWS Terrain Tiles (Mapzen Terrarium), USGS The National Map US Topo, IGN Plan IGN v2. Each one was offered only after its terms were read on 2026-11-24: GIBS is NASA open data and asks for the credit line shown on the panel; Terrain Tiles sit on the AWS Open Data registry for anyone to download; US Topo is public domain and its own service sets `exportTilesAllowed: true` (up to 100,000); Plan IGN v2 is under the Etalab Open Licence 2.0 (IGN's usage-limit page could not be reached that day, so downloads stay at four at a time and 20,000 tiles) | As listed; every source is credited on the panel |
| Sources refused for offline use | OpenStreetMap tile servers (tile usage policy forbids bulk and offline download), OpenTopoMap and Waymarked Trails (volunteer servers), Esri (Product-Specific Terms E300, 2026-11-10, footnote 10: "Programmatic use of session tokens (e.g., exporting volumes of basemap tiles) is not permitted"; World_Imagery reports `exportTilesAllowed: false`), swisstopo (FSDI terms 2.3 send offline systems to the download service and ask bots not to mine the services), Cesium ion and Google 3D tiles | Not downloaded; the panel says why |
| Terrarium decode in `offline.js` (`terrariumHeights`) | The formula `R * 256 + G + B / 256 - 32768` as in gods-eye-view `src/library/relief.js` (MIT, Bilawal Sidhu), already credited above for `terrainviz.js`; the bilinear sampler, the ancestor fallback and the `CustomHeightmapTerrainProvider` wiring are ours | MIT |
| Donor search | `reference/` holds no offline tile downloader (keeptrack.space has an offline banner only; osiris has a MapLibre Terrarium loader, not usable with Cesium), so the planner, the downloader and the service worker part are ours | Ours |

## Export tracks and layers (beat-paid-products task B13)

| What | Source | Terms, and what the export does |
| --- | --- | --- |
| File writers in `src/sda/exporter.py` (CSV, KML 2.2 with `gx:Track`, GeoJSON RFC 7946 with `coordTimes`, GPX 1.1) | Ours. The GPX shape follows our own `trackToGPX` in `static/js/maptools.js` (B11); the KML `gx:Track` and GeoJSON `coordTimes` read back through our own importer (`static/js/importer.js`, `maptools.js`). `reference/` was searched for a KML track writer to take; none was found | Ours |
| Aircraft positions and archived aircraft tracks | adsb.lol `/v2`, held in `aviation.py` and the B2 track archive | ODbL 1.0; exported with source and licence on every feature |
| OpenSky Network positions | `/api/flights` and the OpenSky fixes in the track archive | Left out of every export: the terms of use (opensky-network.org/about/terms-of-use, read 2026-11-23 for the data licence study) say the user "will not distribute, disclose, transfer" the data. The archive now keeps each fix's feed in `pos.src` so these fixes can be told apart; rows written before that column existed have no feed and are left out too |
| Ship positions and tracks | AISStream, the B2 archive and `vesselinfo` | No published terms (aisstream.io/terms is 404, checked 2026-11-23); exported with that sentence as the licence field |
| Earthquakes | USGS Earthquake Hazards Program | Public domain |
| Active fires | NASA FIRMS (needs the free `FIRMS_MAP_KEY`) | NASA open data, credit NASA FIRMS |
| Verified conflict events | GeoConfirmed | No written licence; the API documentation calls it free to use. Every exported event keeps its link and its evidence links |
| Control of settlements | Wikipedia detailed-map modules | CC BY-SA 4.0; the licence field states the share-alike condition and the revision is linked |
| Conflict history | UCDP GED | CC BY 4.0, with the citation |
| DeepStateMap front line and areas | DeepStateMap | Left out: its licence (deepstatemap.live/license-en.html, updated 2025-09-03) prohibits "proxying, or other methods of transferring the API to third parties" |
| ACLED events | ACLED | Left out: the EULA (acleddata.com/eula) forbids providing "direct access to any of the Licensed Content" |
| Satellite paths | The loaded element set (CelesTrak or Space-Track) propagated with SGP4 (WGS72) here | Computed by Vantage; the element set's epoch and source are in the file |

## Radar and satellite loops, and a radar nowcast (task B7)

| What | Source | Terms |
| --- | --- | --- |
| US radar loop and archive in `static/js/loops.js` (source `iem`, and the NEXRAD choice in `weather.js`) | Iowa Environmental Mesonet tile cache, `mesonet.agron.iastate.edu/cache/tile.py/1.0.0/ridge::USCOMP-N0Q-YYYYMMDDHHMM/{z}/{x}/{y}.png` (from 14 Nov 2010) and `USCOMP-N0R` (1 Jan 1995 to 13 Nov 2010), both probed 2026-11-24; tiles read by the browser, two frames ahead at most, over the lower 48 only | Keyless public service; IEM asks for light use; credited on screen ("NEXRAD via Iowa Environmental Mesonet") |
| Satellite loops (sources `goes_east`, `goes_west`, `himawari`, `geocolor`) | NASA GIBS WMTS (`epsg3857/best`) with the time in the tile path; `clouds.js` gains `timeUrl()` for it. GetCapabilities read 2026-11-24 lists the last 100 intervals of each layer, and tiles answer for about 90 days (GOES-East band 13 from 2026-08-25), so the picker reaches 90 days back | NASA EOSDIS open data; NOAA GOES and JMA Himawari credited on screen |
| Global radar loop and the nowcast's input | RainViewer Weather Maps API (`api.rainviewer.com/public/weather-maps.json`, `tilecache.rainviewer.com`), 2 hours, zoom 0 to 7, no nowcast frames | "Personal and educational use only", attribution asked; credited "Weather data by RainViewer" |
| Point rain beside the nowcast | Open-Meteo forecast API, `minutely_15=precipitation`, read by the browser | CC BY 4.0 data, non-commercial use; credited on screen |
| Nowcast method in `loops.js` (`blockMotion`, `extrapolate`) | The extrapolation baseline of pysteps (`pysteps.motion` block and Lucas-Kanade motion fields, `pysteps.extrapolation.semilagrangian`), https://github.com/pySTEPS/pysteps; method only, written here, no code copied | BSD-3-Clause, Copyright (c) 2019, PySteps developers |
| Donor search | `reference/satvis` shows live IEM N0R through WMS only; nothing in `reference/` loops archived radar or nowcasts, so the loop player follows this repo's `weather.js` and the rest is ours | Ours |

## Star map (round 1 of the Google Earth look)

| What | Source | Terms |
| --- | --- | --- |
| Ground beyond 85.05 degrees in `static/data/polar/*.jpg` (`scripts/build_polar_caps.py`) | Blue Marble: Next Generation, NASA Earth Observatory, by way of NASA EOSDIS GIBS | Public domain (NASA) |
| Milky Way in `static/data/starmap/*.jpg` (the sky box of the globe) | Deep Star Maps 2020, `milkyway_2020_4k.exr`, NASA/Goddard Space Flight Center Scientific Visualization Studio, https://svs.gsfc.nasa.gov/4851 (fetched 2026-11-28); Gaia DR2: ESA/Gaia/DPAC. Cut into six faces and tone-mapped by `scripts/build_starmap.py` | Public domain (NASA SVS); credit asked and given here |
| Stars drawn on the faces | The Hipparcos and Tycho stars already in `static/data/sky.json` and `sky8.json` (d3-celestial) | BSD-3-Clause, see the sky data row above |
| Orientation | Checked against Cesium's own `tycho2t3_80` faces by correlation; no Cesium image is shipped | Ours |
