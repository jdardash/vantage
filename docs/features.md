# Features

[Back to the README](../README.md)

## What It Does

Ingests **Two-Line Element sets (TLEs)** from CelesTrak, propagates orbits with **SGP4**, screens all satellite pairs for close approaches, computes collision probability with TLE-age-scaled covariance, and generates avoidance maneuver options, all served over a FastAPI REST/WebSocket API with a built-in 3D dashboard.

| Feature | Description |
| ------- | ----------- |
| **SGP4 Propagation** | WGS72 gravity model, ECI (TEME) frame, vectorized NumPy batch mode |
| **Two-Phase Conjunction Detection** | Coarse screen (60 s steps) then fine refinement (1 s steps) around candidate TCAs |
| **Full-Catalog Screening** | Apogee/perigee shell prefilter, per-step spatial index (scipy KD-tree or a numpy grid hash), vectorized `SatrecArray` propagation; identical candidate set to all-pairs on the 5,000-object benchmark (`scripts/bench_screening.py`) |
| **Regime Survey and Exclusions** | LEO / MEO / GEO / HEO surveys with per-regime thresholds, formation-flying exclusion table (ISS, CSS, TanDEM-X, Starlink and OneWeb same-launch), composite 0-100 risk score |
| **Collision Probability (Pc)** | Foster 2D quadrature, Chan series, Alfano erf-strip series and Monte Carlo over real 3x3 covariances; TLE-age-scaled sigma when no covariance exists |
| **Pc Usage Checks** | Returned by `POST /pc/compare` and the Compare panel, not by screening or CDM ingest: eight coded warnings (slow encounters, extended encounters, NPD or ill-conditioned covariance, Chan aspect limit, HBR near miss, dilution); CARA-style covariance remediation and realism scaling; maximum Pc with a missing covariance (Frisbee) and the dilution maximum |
| **NASA CARA Validation** | `python -m sda.cara` reruns 53 NASA CARA CDMs and the 11 Alfano 2009 test cases; Foster matches CARA's 2D values on all 53, of which CARA flags 29 as outside the 2D method's validity ([details](validation.md)); a CI job |
| **Risk Classification** | Five-level assessment: CRITICAL / HIGH / MODERATE / LOW / NEGLIGIBLE |
| **Maneuver Planning** | Along-track, cross-track, and radial delta-V options per lead time |
| **Monte Carlo Analysis** | Gaussian position-noise miss-distance distributions; cross-check for the analytic Pc |
| **Orbital Decay Estimation** | Harris-Priester-style atmospheric model with F10.7 solar-flux scaling |
| **CCSDS CDM Exchange** | Conjunction Data Messages per CCSDS 508.0-B-1: KVN and XML readers, KVN writer with the Pc method stated, Pc recomputed from the message covariances |
| **Pass Prediction and Sensors** | Observer look angles (azimuth, elevation, range, range-rate), rise / max / set passes with sunlit and shadow flags, a bundled sensor network with field-of-view coverage, geofences and DOP |
| **Breakup and Re-entry** | NASA Standard Breakup Model (EVOLVE 4.0) fragment clouds with Gabbard data and a collision-consequence summary; fragments fitted to TLEs so the cloud screens like any other object; re-entry watch list |
| **TLE History and Replay** | Epoch-keyed element archive (optional JSONL on disk), decay-aware maneuver detection with vis-viva delta-V, historical replay with an optional conjunction screen |
| **Operations** | Space-Track GP, TIP and public-CDM pulls with rate throttling, alert rules with webhook delivery, PDF conjunction reports (optional fpdf2), fleet screening, `/doctor` self-check, Kubernetes manifests |
| **Agent Front Door** | `POST /agent/chat` with nine typed tools (run screening, explain Pc, predict passes, fly the globe) over Anthropic, OpenAI-compatible or Ollama backends, plus an MCP stdio server |
| **Security Posture** | Binds to 127.0.0.1 unless `SDA_HOST` is set, CORS allowlist, token-bucket rate limit on the feed proxies and agent, security headers |
| **3D Visualization** | Plotly Earth + orbits + screening volumes; CesiumJS globe with worker-side SGP4 for the whole catalog, clock-driven time control, share links, covariance shells at TCA, a contacts roster and an installable static demo |
| **Globe Styles and Tactical View** | Five GLSL post-process styles (CRT, night vision, FLIR white-hot / black-hot, noir, snow) with a CSS fallback, detection glow, chase / cockpit / orbit / tour camera modes, fading trails, a screen-space label arbiter, sensor field-of-regard cones with inside-cone highlighting |
| **Live Data** | Async CelesTrak OMM multi-group fetch, NOAA space weather, background refresh; when CelesTrak delivers nothing for two hours, SatNOGS DB and COMSPOC Spacebook take over, with per-source provenance on `/health` |
| **Six-Digit Catalog** | OMM JSON ingestion through `sgp4.omm` (WGS72), alpha-5 TLE ids above 99,999, so the catalog keeps working past the five-digit NORAD limit |
| **Object Dossier** | Owner, launch date and site, status, size and mass for any object, from the public SATCAT (Spacebook, Space-Track, GCAT), cached daily |
| **Basemaps and NASA Imagery** | Eight basemaps (Blue Marble, day/night, night lights, high-res, hybrid, streets, topographic, dark) with no key; NASA GIBS imagery for any date with a swipe compare, and NASA EONET natural events on the globe |
| **3D Cities** | A 3D cities basemap: Google Photorealistic 3D Tiles through a free Cesium ion token (`CESIUM_ION_TOKEN`), or without one OpenStreetMap buildings extruded from their height and level tags, which come up by themselves below 3 km, each clickable for its height; a height measure in the map tools |
| **Public Cameras** | 194,219 public cameras (178,542 playable, 19,447 live video) in SQLite with an R*Tree index, ethics filters on import, clustered on the globe |
| **Sky View and Aurora** | Stand anywhere and look up: 2,851 stars, constellation lines, the Sun, Moon and planets, satellites overhead; the OVATION aurora oval as a smooth texture at 110 km |
| **Summit Conditions** | Wind, temperature, chill, snow and cloud at summit height for any peak on Earth from Open-Meteo pressure levels, scored GO / MARG / NO per day, with weather alerts, avalanche and fire data where the source covers it |
| **World Peaks** | Every summit on Earth with at least 100 m of prominence (11.9 million, from Kirmse and de Ferranti's 2023 GLO-30 list) plus 359,000 named-only peaks from GeoNames, served by viewport from SQLite in tens of milliseconds; click one for its summit forecast. Built once on the server with `python -m sda.peaks import` |
| **Space Weather** | NOAA SWPC Kp, G/S/R scales and the 45-day Ap and F10.7 forecast in a globe panel; opt-in storm-aware decay (`/satellites/{id}/decay?forecast=true`) and a storm warning on conjunctions between low-perigee objects |
| **Weather** | RainViewer radar for the past two hours with playback, a global 10 m wind field drawn as flowing particles (Open-Meteo), and NHC and GDACS tropical cyclones with forecast tracks and cones |
| **Map Tools** | Cursor readout in decimal, DMS, MGRS and UTM with terrain height; go to any coordinate, grid reference or plus code; measure distance and area; pins, lines, polygons and range rings kept in the browser; elevation profile and line of sight; keyless terrain, on by default, with exaggeration; standing place names in a tilted view; 2D, 3D and Columbus view; lat/lon grid, day/night terminator, PNG export; GeoJSON, KML and GPX in and out; saved views |
| **Click Anything** | Every object on the globe opens a card that says what it is: satellites (with the SATCAT dossier), aircraft and military aircraft, ships, earthquakes, storms, cameras, peaks, infrastructure, conflict events, chokepoints, orbit lines, sensor coverage, and the aurora oval with the chance under the cursor. The Sun and the Moon are drawn where they really are, and a click on either gives the distance, the Moon's phase and the point on Earth below it. A browser check on 2026-11-20 clicked 105 objects of 59 kinds with every layer on and none came back unnamed. In the sky view a click on any star, planet, the Moon, the Sun or a satellite overhead gives its brightness, distance, constellation and next rise and set |
| **Armed Conflict** | The Ukraine line of contact and occupied areas from DeepStateMap, with every map since 2022-04-03; who holds each town in 13 more theatres from Wikipedia's maps; GeoConfirmed events verified against photo or video; 434,601 UCDP events since 1989 as density or single events; ACLED when an account is set |
| **Aviation Intel** | Military aircraft and 7500 / 7600 / 7700 squawks from adsb.lol under one daily budget, an aircraft card with registration, type, operator and route, OFAC and UK sanctions matching by tail number and Mode S code, dead reckoning over the oceans, and GPS interference hexes |
| **Maritime** | AIS vessels with OFAC and UK sanctions flags by IMO and MMSI, dark-ship estimates, and monitors on nine chokepoints: Gibraltar, Hormuz, Bab-el-Mandeb, Suez, Malacca, Panama, the Bosporus, Dover and the Taiwan Strait |
| **Infrastructure** | 174,861 sites: 34,741 power plants and 195 nuclear, 49,357 airports, 3,803 ports, 77,689 dams, 5,304 data centres and 1,843 radiation stations, plus submarine cables and 1,929 landing points |
| **Country Intel** | A country card on click: World Bank indicators, exchange hours, WHO outbreaks, botnet command-and-control counts, IODA internet outages, GDELT news grouped by place and an instability score, plus cells where three or more kinds of event meet within a day |
| **Orbit Visuals** | Colour the catalog by type, owner, orbit, element age, size, launch decade or eclipse; a watchlist with next passes; constellation planes; debris clouds from fragmentation events; the catalog year by year since 1957; Earth's shadow; footprints; the brightest passes tonight |
| **Search and Presentation** | One search pill, with places suggested while typing and a tilted landing, for coordinates, places, satellites (by name, NORAD id or nickname), aircraft, cameras and peaks; 3D aircraft, ships, the ISS and Hubble when zoomed in, with a ride-along camera; live infrared clouds; a hotspot tour; What's here at any point; a camera wall |
| **WebSocket Streaming** | Real-time satellite positions (lat/lon/alt/velocity) |
