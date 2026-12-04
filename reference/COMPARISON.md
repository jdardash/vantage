# Capability comparison: this repo vs 14 reference projects

Date: 2026-09-02. Method: every reference repo was cloned at depth 1 into
`reference/` (pinned commits in [README.md](README.md)), inventoried by
read-only agents against one fixed template with `path:line` citations, and
the load-bearing claims about this repo were re-checked by hand (grep and
file reads, cited below). Nothing in any reference repo was modified.

This document answers two questions the user asked:

1. Does this repo do everything gods-eye-view does, and more?
2. Against the wider field of "open-source Palantir" style OSINT globes and
   space situational awareness (SSA) tools, is this repo as good or better?

Short answers: (1) No. (2) On conjunction analysis, yes, against every repo
except NASA CARA (a reference implementation, not a product) and
keeptrack.space in breadth. On the globe, data layers, AI and operational
polish, no. Details and evidence follow.

## 1. gods-eye-view vs this repo

gods-eye-view (bilawalsidhu, 15.9k stars, MIT, v0.1.1 at 65bc522) is an
OSINT globe: it has no orbital analysis at all. A grep of its `src/` for
conjunction, collision probability, covariance, CDM, maneuver and decay
returns only label-declutter code. This repo's WorldView page was modelled on
it, so the comparison is between its whole product and our globe page plus
our analysis engine.

### 1.1 What this repo does that gods-eye-view does not

Everything below `src/sda/` outside `templates/` and `routes/worldview.py`:

| Capability | This repo | gods-eye-view |
| --- | --- | --- |
| SGP4 propagation server-side, vectorized NumPy, WGS72 | `propagator.py` | none (client satellite.js only) |
| Conjunction screening, two-phase 60 s coarse then 1 s fine | `conjunction.py` | none |
| Collision probability, Foster quadrature + Chan series + Monte Carlo | `probability.py:315,370,421` | none |
| Covariance: TLE-age scaled, plus full 3x3 RTN from CDMs | `probability.py`, `cdm.py` | none |
| CCSDS CDM generation and KVN ingestion | `cdm.py` | none |
| Maneuver delta-V planning | `maneuver.py` | none |
| Atmospheric decay with F10.7 | `decay.py` | none |
| Cross-method Pc validation as a CI gate | `validation.py`, `.github/workflows/ci.yml` | none |
| REST API (27 endpoints) + WebSocket | `routes/` | Vite dev-middleware proxies only |
| Plotly 3D analysis view | `visualization.py` | none |
| Conjunction overlay on the globe (globe data + B-plane) | `routes/worldview.py` | none |
| Dockerfile + docker-compose | repo root | none (Pinokio + npm) |
| Static offline demo build published to GitHub Pages | `.github/workflows/pages.yml` | none |
| Python type checking in CI (mypy) | `ci.yml` | no lint or typecheck script |

### 1.2 What gods-eye-view does that this repo does not

| Area | gods-eye-view | This repo |
| --- | --- | --- |
| AIS ships (AISStream, key) | yes | no |
| NASA FIRMS fires (key) | yes | no |
| Radio Browser stations | yes | no |
| GBFS bikeshare | yes | no |
| Launch Library 2 upcoming launches | yes | no |
| OSM military installations | yes | no |
| Bundled datacenters, dams, submarine cables | yes | no |
| Flights from two feeds (OpenSky + adsb.lol) | yes | OpenSky only, 15 s |
| Satellite pass predictor | ISS only, `src/data/issPass.js` | none |
| Starlink DENSE mode, GMST-realigned orbit rings, satellite.js v6 | yes | ~1,400 objects, satellite.js 5.0.0, orbit rings from `/api/satellite-orbits` |
| Visual styles | GLSL post-process CRT, NVG, FLIR, Noir, Snow, Anime | CSS `filter:` on the Cesium canvas, CRT/NVG/FLIR only (`worldview.html:36-69`) |
| Detection overlay, bloom, label arbiter | yes | no |
| 3D aircraft models, aircraft trails, cockpit view | yes | no (points) |
| Contacts roster, CCTV viewshed | yes | no |
| Voice annotations, scene director, first-run missions | yes | no |
| Share links (URL state) | yes | no |
| Global context mode, HUD scene summary (OpenAI) | yes | HUD without AI |
| OpenAI Realtime voice agent with 28 tools | yes | none |
| Analyst engine | yes | none |
| Google Places search | yes | Nominatim geocode |
| Setup doctor, in-app provider settings, Pinokio one-click install | yes | pip/venv, Docker |
| Security: localhost bind, per-IP rate limits, server-side key broker with SSRF mitigation | yes | binds 0.0.0.0 (`api.py:240`), CORS `*` (`api.py:213`), no rate limiting |
| Tests | 165 `*.test.mjs` + 39 Puppeteer `scripts/qa-*.mjs`, CI on Node 24/26 plus a Windows onboarding job | 219 `def test_` in 22 files (227 collected), CI pytest 3.11-3.13 |
| Docs | README, DATA_SOURCES, SECURITY, TESTING, CONTRIBUTING, CHANGELOG, CURRENT-STATE (273 KB), KNOWN-ISSUES, PERFORMANCE | README, SECURITY, CONTRIBUTING, CHANGELOG, handoffs |
| Use-limitation statement | no named-person search or face recognition; not for navigation | README Disclaimer (`README.md:266-274`) |

### 1.3 Verdict on question 1

We do not do "everything and more". We do a different, deeper thing
(conjunction assessment) that gods-eye-view does not attempt, and our globe
page is a reduced copy of theirs: 6 of its 13+ live layers, CSS filters
instead of shaders, no voice or AI layer, no pass prediction, no share links,
and a weaker default network posture. Roughly: we cover about half of its
globe feature list and it covers none of our analysis feature list.

## 2. The two defects found in our WorldView while comparing

These were found by reading our own code during the comparison and are
reported here, not fixed, because the request was an assessment.

1. **The Pc evolution chart is fabricated.** `renderPcEvolutionChart` in
   `src/sda/templates/worldview.html:2868-2878` fills `pc_history` with
   `Math.random()` noise around the current Pc whenever the array is empty,
   and it is always empty: `pc_history` is only referenced at lines 2821,
   2868 and 2869, and the client never calls `POST
   /api/conjunction-pc-history` (`src/sda/routes/worldview.py:845`), which is
   the endpoint that would supply real history. Every trend line a user sees
   on that panel is synthetic.
2. **`/ws/positions` has no consumer.** The WebSocket at
   `src/sda/routes/worldview.py:173-200` is advertised in README and
   CLAUDE.md, but a grep for `ws/positions` and `new WebSocket` across
   `worldview.html` and `dashboard.html` returns nothing. The globe polls
   `/api/tles` instead.

Posture, not a defect: `allow_origins=["*"]` (`src/sda/api.py:213`) and
`host="0.0.0.0"` (`src/sda/api.py:240`) are the defaults. gods-eye-view
binds localhost and rate-limits per IP by default; a globe page that proxies
third-party feeds benefits from the same.

## 3. NASA CARA: the Pc reference, and the test vectors we can use

`nasa/CARA_Analysis_Tools` (MATLAB, NASA Open Source Agreement v1.3 via four
`NOSA_GSC-*.pdf` files, no LICENSE file) is not a product but the public
release of the Conjunction Assessment Risk Analysis team's methods. Our README
names it as the next validation tier. What it has that we do not:

| CARA capability | Path | Ours |
| --- | --- | --- |
| 2D Pc, Foster 1992 with circle, square and equal-area HBR | `DistributedMatlab/ProbabilityOfCollision/Pc2D_Foster.m` | Foster quadrature, circle only |
| Vectorized 2D circle Pc, Gauss-Chebyshev 64th order default | `PcCircle.m`, `PcCircleWithConjData.m` | none (scalar loop) |
| Elrod 2019 error-function quadrature | `PcElrod.m` | none |
| 2D-Nc and 3D-Nc curvilinear methods (Hall 2021) for slow or extended encounters | `Pc2D_Hall.m`, `Pc3D_Hall.m` | none; 2D linear only |
| Tiered orchestrator with usage-violation checks | `PcMultiStep.m`, `PcMultiStepWithSDMC.m` | `compute_pc_for_conjunction` picks Foster or Chan, no validity checks |
| Simple Dynamics Monte Carlo with confidence bounds (Linux MEX) | `Pc_SDMC.m` | 2D Gaussian sampling, no CI |
| Covariance cross-correlation via CDM DCP fields (Casali 2018) | `Utils/CovarianceDeCorrelationCode/Pc_CovXCorr.m` | none |
| Max-Pc when one covariance is missing; dilution analysis | `Maximum2DPc/FrisbeeMaxPc.m`, `DilutionMaxPc.m` | dilution regression test only |
| Non-positive-definite covariance remediation | `Utils/RemediateCovariance2x2.m`, `CovRemEigValClip.m` | none |
| Covariance realism from residuals | `DistributedMatlab/CovarianceRealism/` | none |
| Credibility / upper Pc bound (Delande 2023) | `CredibilityOfCollision/Uc2D_Credibility.m`, `Uc3D_Credibility.m` | none |
| Collision consequence: debris piece count, mass from RCS | `CollisionConsequence/` | none |
| OD quality assessment of a CDM | `ODQualityAssessment/CDM_ODQualityAssessment.m` | none |
| Ephemeris-based Pc over a whole trajectory | `EphemerisPc/src/EphPc.m` | none |
| RTN, VNB and equinoctial covariance transforms with Jacobians | `Utils/CovarianceTransformations/`, `Utils/OrbitTransformations/` | RTN to ECI only |

What we have that CARA does not: a TLE-age-scaled covariance model (CARA is
CDM/OD-covariance only; no "TLE" hits under `ProbabilityOfCollision` or
`Utils`), any propagation or screening, an API, a UI. CARA has no maneuver
planning or red/yellow threshold code either; thresholds live in its
reference papers.

Alfano, Patera, Serra and Coppola are present as reference PDFs and as test
data, not as functions. There is no `PcAlfano`.

### 3.1 Test vectors readable without MATLAB (verified 2026-09-02)

| Set | Path | Format | Count | Validates |
| --- | --- | --- | ---: | --- |
| Real conjunction CDMs with CARA's own Pc embedded (`COLLISION_PROBABILITY`, `COLLISION_PROBABILITY_METHOD = FOSTER-1992` at lines 16-17 of each file) | `DataFiles/PcTestCaseCDMs/*.cdm` | KVN text | 53 | our CDM ingest and Foster path end to end |
| Reference Pc under five methods per CDM, with SDMC confidence bounds and usage-violation flags. Columns: Primary, Secondary, HBR_m, Pc2D, Nc2D, Nc3D, Pc3DCoppola, PcSDMC, PcSDMCLo, PcSDMCHi, Violations*, NhitSDMC, NtotSDMC, Conjunction_ID | `DataFiles/PcTestCaseCDMs/CARA_PcMethod_Test_Conjunctions.xlsx` | xlsx, one sheet | 53 rows | Foster vs Pc2D, Monte Carlo vs PcSDMC interval, where 2D linear diverges from Nc3D |
| Adversarial edge cases: Alfano, Omitron (high Pc, max radial/in-track/cross-track sigma, min miss, min relative velocity, non-PD covariance, 3D-Nc), single-covariance, Frisbee | `DataFiles/SampleCDMs/*.cdm` | KVN text | 34 | robustness of the full-covariance path |
| Alfano 2009 AAS 09-233 benchmark cases at epoch and at TCA | `DataFiles/AlfanoInputData/Alfano_2009_Test_Cases/` | xls + xlsx | 12 | Monte Carlo vs analytic |
| Alfano expected Pc as literals (`1.46749549E-01`, `6.22226700E-03`, ...) plus Omitron literals | `DistributedMatlab/ProbabilityOfCollision/UnitTests/Pc2D_Foster_UnitTest.m:31-42`, `PcElrod_UnitTest.m:14-33` | MATLAB source, plain text | 11 + Omitron | Foster and Chan directly |
| Alfano 3D-Nc outputs | `Pc3D_Hall_Utils/Output_AlfanoTestCases_Pc3D/A09TestCases_01_12_Distributed.csv` | CSV | 12 | cross-check |

The README in `DataFiles/PcTestCaseCDMs/` (lines 35-49) notes that CDM
states are given at a millisecond-rounded TCA and must be re-propagated to
the true TCA before Pc is computed; `Pc2D_FromCDM.m` and
`ComparePc2D_to_CARAValues.m` (tolerance bands from 1e-15 to 1e-3 at lines
17-24) show the exact procedure. NOSA v1.3 grants use, modification,
distribution and redistribution with attribution and inclusion of the
agreement text, no copyleft, so these files can be vendored as test fixtures.

## 4. The field: 14 reference repos on fixed axes

Counts are grep counts from the pinned clones (test files or `def test_`
functions as noted), not claims from READMEs. "none" means the agent grep for
conjunction, probability, covariance, CDM, maneuver and decay found nothing.

| Repo | Screening | Pc and covariance | CDM | Maneuver | Decay | Satellite viz | Pass prediction | Other live layers | AI | Tests | CI gate | License | Maturity |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **this repo** | all-pairs two-phase, 60 s then 1 s (`conjunction.py:153`) | Foster, Chan, Monte Carlo; TLE-age and full RTN cov | KVN read + write | delta-V planning | F10.7 lifetime model | Cesium, ~1,400 client, Plotly 3D | none | 6: flights, military, quakes, traffic, CCTV, geocode | none | 22 files, 219 fn | ruff, mypy, pytest 3.11-3.13, Pc cross-method gate | MIT | usable, v0.3.0 |
| gods-eye-view | none | none | none | none | none | Cesium, ~840 client, GLSL styles, orbit rings | ISS only | 13+ | OpenAI Realtime voice, 28 tools, HUD summary | 165 files + 39 Puppeteer QA | Node 24/26 + Windows onboarding | MIT | production, v0.1.1 |
| keeptrack.space | two-phase in worker via ootk; RPO all-vs-all with golden-section TCA; hosted SOCRATES feed | Pc from ootk submodule (empty in clone); TLE-age capped cov; hosted covariance.json; 3D ellipsoids | none | ML detection only (OrbitGuard) | Space-Track TIP feed, no model | own WebGL, full catalog + debris + Vimpel, 9 workers, WASM SGP4 | multi-sensor look angles, DOPS, fences, best pass | breakup model (EVOLVE 4.0), missiles, launches, sensors | none | 394 test + 85 spec files | lint, typecheck, coverage gate, CodeQL, Playwright | AGPL-3.0 | very mature, v13.10.0 |
| worldmonitor | none | none | none | none | none | globe.gl + deck.gl, curated list, satellite.js 3 s | stubbed TODO (`src/services/satellites.ts:1-10`) | 58 layers, 38 service domains | multi-provider LLM chain, MCP server | 1,761 files + 52 e2e | 42 workflows | AGPL-3.0 | very mature, v2.10.0 |
| Shadowbroker | none | none | none | TLE-history change heuristic | mean-motion anomaly flag | MapLibre 2D, 2,000+ server sgp4, 24 h | none (SatNOGS, TinyGS) | 60+ feeds | HMAC agent command channel, no bundled LLM | ~3,099 py fn + 90 FE files | ruff, black, pytest, eslint, vitest; no mypy | AGPL-3.0 | sprawling prototype, v0.9.84 |
| osiris | none | none | none | none | none | MapLibre 2D, server satellite.js | none | ~12 | Gemini briefings | 35 files, 515 cases | Docker build only | MIT | prototype, v0.1.0 |
| ThingsInSpace | none | none | none | none | none | raw WebGL, 15,151 static 2019 snapshot, worker | none | 0 | none | 0 | none | none | abandoned 2019 |
| satvis | none | none | none | none | none | Cesium, 12,000+ client worker, OMM JSON, PWA offline | full: elevation and swath, notifications | 0 | none | 47 files, ~798 cases | lint, vitest, build | MIT | production tracker |
| CARA | n/a (methods only) | Foster, Circle, Elrod, 2D-Nc, 3D-Nc, SDMC, cross-correlation, max Pc, dilution | KVN read | none | none | none | none | n/a | none | ~60 unit test methods + 53 CDM oracles | none (MATLAB) | NOSA 1.3 | reference |
| spacetech-ssa | KD-tree radius query, no Pc | none; XGBoost residual on Cowell J2 | none | none | none | Cesium CZML | none | 0 | none | 5 fn | none | Apache-2.0 | research toy, 2021 |
| satlas | none (V2 roadmap) | none | none | none | none | Three.js, 30k client worker, skyfield server | full, with visibility score | clouds, star field | Claude agent, 6 typed tools | 183 FE + 119 py | lint, typecheck, pytest, Docker, ECS deploy; Stryker config | MIT | near production |
| satguard | KD-tree, 60-120 s, SatrecArray full catalog in 29 s | Foster, Chan, Alfano; regime default cov; Hejduk realism | write only | CW tradespace, Hill-validated | none | Cesium, 30k+ client | none | 0 | none | 21 files, 237 fn | mypy, ruff, pytest 3.12/3.13 | MIT | beta, v1.0.0 |
| orbveil | shell prefilter + KD-tree, bisection TCA | Foster + Monte Carlo; cov from CDM or user only | KVN + XML read | none (by design) | none | none | none | 0 | none | 8 files, 143 fn | none in clone | Apache-2.0 | pre-alpha |
| OrbitVoyage | O(n^2) at 30 s, 500-object cap | ad-hoc Gaussian in miss distance | none | cosmetic formula | none | Three.js textureless sphere | none | 0 | none | 0 | none | none | scaffold |
| worldview (shawn14) | none | none | none | none | none | Cesium + Google 3D tiles, GLSL CRT/NVG/FLIR | none | military, flights, quakes, NYC cams | none | 0 | none | none | toy |

## 5. Are we as good or better? Verdict by axis

**Conjunction analysis engine: yes, against every product-style repo.** Ten of
the fourteen have no Pc at all. Of the four that do, OrbitVoyage has a single
Gaussian formula, orbveil has Foster plus Monte Carlo and no maneuver or decay
by design, keeptrack keeps its Pc in a submodule that is empty in this clone
and its headline numbers come from a hosted, login-gated SOCRATES feed, and
CARA is a method library rather than a product. satguard is the only real
peer, and it beats us on three specific points:

- an Alfano series as a third Pc method (we have two, plus Monte Carlo);
- a KD-tree spatial index with vectorized `SatrecArray`, giving a full-catalog
  screen in 29 s, where our coarse phase is all-pairs `itertools.combinations`;
- a Clohessy-Wiltshire maneuver tradespace validated against Hill integration.

We beat satguard on Monte Carlo, atmospheric decay, CDM ingestion, the
full-covariance Pc path, the 1 s fine phase and the WebSocket. Against CARA we
are behind on everything in section 3 except TLE-based covariance.

**Satellite visualization: no.** keeptrack, satvis and satlas propagate 12k to
30k objects in a web worker; we propagate ~1,400 on the main thread. Three
repos have real pass prediction (satvis, satlas, keeptrack with multi-sensor
look angles) and we have none. gods-eye-view and shawn14/worldview use GLSL
post-process shaders where we use CSS filters.

**OSINT data layers: no.** Six layers against 13+ (gods-eye-view), 58
(worldmonitor), 60+ (Shadowbroker) and ~12 (osiris). We are ahead only of the
pure SSA tools, which have zero.

**AI and agent features: no.** Five repos ship something (gods-eye-view
voice, satlas Claude agent, osiris Gemini, worldmonitor LLM chain and MCP
server, Shadowbroker agent channel). We ship nothing, although our 27
endpoints are exactly the surface a satlas-style typed-tool agent needs.

**Engineering quality: mid-pack.** Our CI gate (ruff, mypy, three Python
versions, Pc cross-method validation) is stronger than the eight repos with
no enforced gate at all (osiris, orbveil, OrbitVoyage, shawn14/worldview,
ThingsInSpace, spacetech-ssa, CARA, and Shadowbroker on typing). Test volume
is well below gods-eye-view, keeptrack, worldmonitor, satvis, satlas and
Shadowbroker.

**Security posture: no.** gods-eye-view binds localhost and rate-limits per
IP, worldmonitor refuses to start without generated secrets, Shadowbroker
SSRF-guards its proxies. We bind 0.0.0.0 with CORS `*` and no rate limiting.

## 6. Gap backlog, prioritized

Each item names the reference that shows how it is done. AGPL repos
(keeptrack, worldmonitor, Shadowbroker) are design references only; MIT and
Apache repos can be copied with attribution; CARA data can be vendored with
the NOSA text; the three unlicensed repos cannot be copied.

| Pri | Gap | Reference | Notes |
| --- | --- | --- | --- |
| P0 | Fabricated Pc trend chart | our `worldview.html:2868-2878` | wire `POST /api/conjunction-pc-history` or remove the chart; a synthetic trend on a safety panel is worse than no panel |
| P0 | `/ws/positions` unused | our `routes/worldview.py:173-200` | consume it from the globe or delete it and the README and CLAUDE.md rows |
| P1 | Network defaults | gods-eye-view `server/`, worldmonitor `SELF_HOSTING.md` | bind 127.0.0.1 unless `SDA_HOST` is set, CORS allowlist, per-IP rate limit on the `/api/*` feed proxies |
| P1 | External Pc validation tier | CARA, section 3.1 | harness over 53 CDMs + xlsx, 11 Alfano literals, 34 adversarial CDMs; report Foster vs Pc2D and where 2D linear diverges from Nc3D |
| P2 | Full-catalog screening | satguard `screen/vectorized.py`, orbveil shell prefilter | apogee/perigee shell prefilter then KD-tree per step; keep the 1 s fine phase |
| P2 | Third Pc method and validity checks | satguard `assess/alfano.py`, CARA `PcMultiStep.m` | Alfano series; usage-violation flags for slow encounters |
| P2 | Covariance realism and NPD remediation | satguard `covariance/realism.py`, CARA `Utils/RemediateCovariance2x2.m` | |
| P2 | CDM XML reader | orbveil `data/cdm.py` | we read KVN only |
| P2 | Pass prediction | satvis `src/modules/PassPredictor.ts`, satlas `apps/orbital/passes.py` | ground station to azimuth, elevation, rise and set; one endpoint plus a globe panel |
| P2 | Worker-based client propagation of the full active catalog | satvis `src/modules/util/sgp4Worker.ts` | lifts the ~1,400 cap without touching the server |
| P3 | Share links (URL state) | satvis ADRs, gods-eye-view | |
| P3 | Three cheapest missing layers | gods-eye-view DATA_SOURCES | AIS (AISStream, key), FIRMS fires (key), Launch Library 2 (keyless) |
| P3 | GLSL post-process styles | gods-eye-view (MIT); shawn14/worldview `src/shaders/*.glsl` is unlicensed, design only | replace the CSS filters |
| P3 | Agent front door over the REST API | satlas `api/chat.ts:441-524` | typed tools: run conjunction, explain Pc, fly to event |
| P4 | Breakup model, sensor network, RPO survey | keeptrack (AGPL, design only) | outside current scope |

## 7. Method and limits

Inventories were produced by five read-only agents over the pinned clones,
one fixed template each, with `path:line` citations. Claims that drive the
verdicts were re-checked by hand: our screening loop, Pc entry points, test
counts, style implementation and README disclaimer; the CARA CDM count,
spreadsheet, Alfano literals and license files; the keeptrack empty submodule
and worker imports. No reference project was built or run. Star counts are as
of 2026-09-02. Two agent figures were corrected on inspection: CARA
`SampleCDMs` holds 34 files, not 30, and the "29,790 objects under 10 s"
figure for orbveil came from my brief, not its repo (its README says 30,070
objects in 15-20 s on a Jetson).

## 8. Status after the implementation wave (verified 2026-09-02, 16:20 PDT)

Branch `feat/reference-parity`, uncommitted on top of `e46b4df`. Every number in
this section was produced in this session by running the command shown, and every
agent claim that drives a verdict was re-checked by opening the cited line. Line
numbers in `worldview.html` move while other sessions edit it; the function names
are the stable reference.

### 8.1 Evidence

| Check | Command | Result |
| --- | --- | --- |
| Test suite | `pytest tests/ -x -q` | 875 passed, 1 skipped, 29 xfailed in 51 s |
| Lint and types | `ruff check src/ tests/`, `mypy src/sda` | both clean; 4 UP017 hits remain in `scripts/generate_preview.py`, outside the CI scope |
| CARA harness | `python -m sda.cara` | 53/53 CDMs and 11/11 Alfano 2009 cases pass; the harness itself reports 29 of 53 CDMs as outside the 2D method's validity |
| Cross-method gate | `python -m sda.validation` | passes |
| API surface | `python scripts/gen_api_table.py` | 63 REST endpoints + 1 WebSocket; README table in sync |
| Screening at scale | `python scripts/bench_screening.py` (numpy grid backend, scipy not installed) | 5,000 objects: all-pairs 225.0 s, spatial 15.3 s, identical 6,922 candidates. 12,000 objects: all-pairs 480.6 s, spatial 14.2 s, identical 41,362 candidates |

### 8.2 Section 6 backlog, item by item

| Pri | Item | Status | Evidence |
| --- | --- | --- | --- |
| P0 | Fabricated Pc chart | done | `routes/worldview.py:1100` `conjunction_pc_history`, fetched by the globe's Pc panel |
| P0 | `/ws/positions` never consumed | done | `routes/worldview.py:280` `websocket_positions`; `worldview.html` `new WebSocket(serverTrackUrl())` |
| P1 | Network defaults | done | `ratelimit.py:325` `bind_host` (127.0.0.1), `:351` `cors_origins`; middleware stack `api.py:229-246` |
| P1 | CARA validation tier | done | `sda/cara.py:590` `find_true_tca`, `:869` `compare_all`; fixtures `tests/data/cara/` under NOSA 1.3; CI job |
| P2 | Full-catalog screening | done | `screening.py:233` `grid_pairs_within`, `:369` `active_spatial_backend`; bench above |
| P2 | Alfano and validity checks | done | `probability.py:888` `pc_alfano`, `:1205` `pc_usage_checks` (8 codes) |
| P2 | Covariance realism and NPD | done | `probability.py:937` `remediate_covariance`, `:1526` `covariance_realism_scale`, `:1011` `frisbee_max_pc`, `:1078` `dilution_max_pc` |
| P2 | CDM XML | done | `cdm.py` XML reader, `POST /pc/cdm` |
| P2 | Pass prediction | done | `passes.py:242` `look_angles`, `:604` `predict_passes`; `sensors.py:460` `fence_crossings`, `:664` `compute_dop` |
| P2 | Worker propagation | done | `templates/static/js/sgp4-worker.js` |
| P3 | Share links | done | `worldview.html` `encodeShareState` / `parseShareHash` |
| P3 | AIS, FIRMS, Launch Library 2 layers | open | no code; no key path either (CLAUDE.md corrected) |
| P3 | GLSL styles | done, 5 of 6 | `static/js/styles.js:234` ORDER: crt, nvg, flir, noir, snow; gods-eye-view's Anime style not ported |
| P3 | Agent front door | done | `agent.py:882` `TOOL_SPECS` (9 tools), `mcp_server.py` |
| P4 | Breakup, sensors, RPO | done | `breakup.py:465` `simulate_breakup`, `:620` `gabbard_data`; `sensors.py:349-664`; `POST /conjunctions/survey` |

### 8.3 Verdict per reference

Counts are present / partial / absent over the capabilities each audit enumerated.
The globe family (gods-eye-view, worldview, ThingsInSpace, OrbitVoyage) and the
tracker family (keeptrack, satvis, satlas) were audited by read-only agents and then
spot-checked by hand; the engine family (CARA, satguard, orbveil, spacetech-ssa) and
the OSINT family (worldmonitor, Shadowbroker, osiris) were audited by hand in this
session after the agents assigned to them were cut off by a rate limit.

| Reference | Present / partial / absent | Ours ahead on | Theirs ahead on |
| --- | --- | --- | --- |
| NASA CARA | 2D methods, usage checks, remediation, realism, Frisbee, dilution, consequence: present. Elrod, PcCircle Gauss-Chebyshev, square and equal-area HBR, 2D-Nc and 3D-Nc Hall, PcMultiStep orchestration, SDMC confidence bounds, DCP cross-correlation, Delande credibility, OD quality, ephemeris Pc, VNB and equinoctial transforms: absent | runnable service, CDM XML read, globe, tests reproducing CARA's own numbers | Pc method depth; 3D-Nc matters most because CARA flags 29 of 53 real CDMs as outside 2D validity |
| satguard | all engine modules present (screening, Foster/Chan/Alfano, realism, CDM writer, fleet, history and replay, alerts, PDF reports, Space-Track); absent: Clohessy-Wiltshire tradespace (`maneuver/cw.py`), general CLI, conjunction browser with heatmap | CARA harness, usage checks, XML CDM, passes and sensors, breakup, agent, MCP | CW tradespace, CLI, web conjunction browser |
| orbveil | formations, composite risk, screening, CDM XML, Space-Track: present; absent: Python client library | everything above the screening layer | packaged API client |
| spacetech-ssa | conjunction search and Space-Track ETL present (ours two-phase with spatial index); absent: CZML export, ML residual orbit model | screening scale, Pc, CDM | CZML for Cesium ingest, ML residual model |
| gods-eye-view | 9 / 11 / 25 | SSA math the globe visualizes, full-catalog worker SGP4, CI and tests, uniform security middleware | OSINT layer breadth (AIS, radio, bikeshare, fires, launches, installations, cables), CCTV viewshed and gizmo, voice agent and annotations, Anime style, 3D aircraft models, one-click installer |
| worldview (shawn14) | 8 / 3 / 7 | SSA domain, CI, tests, rate limit and bind posture, worker propagation | named camera presets, geopolitical alert zones, live camera-feed panel, country labels |
| ThingsInSpace | 6 / 2 / 1 (2 unknown) | backend, analysis, live refresh, share links, camera modes | satellite name and NORAD search box, constellation filter checkboxes (ours loads CelesTrak groups instead) |
| OrbitVoyage | 14 / 2 / 8 (2 unknown) | entire assessment stack; their alerts module is an empty stub and their Pc is one ad-hoc formula | NORAD search overlay, playback-rate scrubber, idle auto-hide panels, WebSocket push of conjunction events |
| keeptrack.space | 21 / 14 / 19 | Pc rigor, CDM interop, CARA harness, MCP server, no hardcoded third-party credentials | WebGL renderer scale, WASM SGP4, missile modelling (deliberately excluded), RCS and magnitude estimators, polar plots, scenario persistence, i18n, CodeQL and Dependabot, Playwright e2e |
| satvis | 6 / 10 / 9 | Pc and conjunction analytics, CDM, breakup, decay, agent, MCP | AR sky view, real push notifications, declarative satellite metadata with SATCAT merge, ADRs, offline imagery pipeline, serverless deploy |
| satlas | 9 / 8 / 10 | conjunction analysis (their roadmap item), 63 endpoints vs 6, MCP, agent tool breadth, server-wide security headers | cloud and star layers, country mode, satellite trails, category pills, mobile control sheet, Terraform |
| worldmonitor, Shadowbroker, osiris | space-relevant subset only: flights, military flights, earthquakes, traffic, CCTV list, geocode, PWA, agent present; AIS, FIRMS, launches, radio, cables and datacenters, air quality, AI briefing, SAR and SIGINT, mesh, desktop packaging, i18n absent (the last three deliberately) | SSA domain, which none of the three attempt | OSINT breadth |

### 8.4 Answer to "all features, and better than all of them"

On the axis this repository exists for, conjunction detection and collision
probability delivered as a service, ours is ahead of all thirteen non-CARA
references: none of them has a validated multi-method Pc, a CDM reader in both
formats, a CARA harness or a typed agent surface, and the screening benchmark
above shows the full-catalog path working at 12,000 objects. Against CARA itself
we match the 2D methods to CARA's published values but do not have its 3D
methods, its Monte Carlo confidence bounds or its ephemeris path.

On globe and OSINT breadth ours is not the broadest. gods-eye-view, worldmonitor
and keeptrack each carry layers and interaction modes we have not ported. The
CHANGELOG line that claimed every importable capability was implemented has been
corrected, along with two attribution claims for code that does not exist (a
Web Speech voice path and satlas cloud and star layers) and a CLAUDE.md line that
documented AIS and FIRMS keys with no code behind them.

### 8.5 Remaining gaps, prioritized

| Pri | Gap | Source | Rough size |
| --- | --- | --- | --- |
| P1 | 3D-Nc (Hall) Pc for the 29 of 53 encounters outside 2D validity, plus SDMC confidence bounds on `pc_monte_carlo_2d` | CARA | large; the A09 3D reference CSV is already vendored in `tests/data/cara/` |
| P2 | Elrod and PcCircle Gauss-Chebyshev, square and equal-area HBR, DCP cross-correlation | CARA | medium |
| P2 | Satellite name and NORAD search on the globe (search is geocode only, `doSearch`) | ThingsInSpace, OrbitVoyage, satlas | small |
| P2 | AIS, FIRMS and Launch Library 2 layers behind server-side keys | gods-eye-view, worldmonitor | medium each |
| P3 | Clohessy-Wiltshire tradespace and its verification script | satguard | medium |
| P3 | CZML export for external Cesium clients; Python client package | spacetech-ssa, orbveil | small |
| P3 | Anime style, satellite trails, category pills, country mode | gods-eye-view, satlas | small each |
| P3 | CCTV viewshed and gizmo, 3D aircraft models, voice agent, annotations | gods-eye-view | large |
| P4 | Ephemeris-based Pc, OD quality, Delande credibility, VNB transforms | CARA | large |
| P4 | WebGL point renderer at keeptrack scale, WASM SGP4, polar plots, RCS and magnitude estimators | keeptrack | large |
| P4 | Playwright e2e, CodeQL and Dependabot, ADRs, DATA_SOURCES and TESTING docs | keeptrack, satvis, gods-eye-view | small |

## 9. Re-check against the twelve maps (verdict 2026-10-09, evidence rerun 2026-10-10)

The question this time was narrower than section 8: is the application ahead of
every other map in `reference/`? Twelve of the fourteen references draw a map or
a globe. CARA is a MATLAB library and orbveil is an API, so neither is counted
here; section 8.3 still covers them.

The answer is no. Ours is ahead of six, mixed against six, and behind none.

A fresh reviewer on the strong model read the code of all twelve with the
instruction to score against us when unsure, and returned one structured line:
`BEATS_ALL=NO AHEAD=6 MIXED=6 BEHIND=0`. Three of its claims were then checked by
hand: `reference/keeptrack.space/src/plugins` holds 92 entries (87 directories),
the `src/engine/ootk` submodule in that checkout is empty, so keeptrack's own Pc
code could not be read, and the realtime voice, cyclone and sky-view code it
cited in gods-eye-view and satvis is where it said.

### 9.1 Evidence

| Check | Command | Result |
| --- | --- | --- |
| Test suite | `pytest tests/ -q` | 1564 passed, 1 skipped, 29 xfailed in 107 s |
| Lint and types | `ruff check src/ tests/`, `mypy src/sda` | both clean (45 source files); `scripts/generate_preview.py`, outside the CI scope, had 4 UP017 hits on 2026-10-09 |
| CARA reference harness | `python -m sda.cara` | 53/53 Foster cases inside CARA's tolerance bands, 11/11 Alfano literals matched |
| Cross-method Pc validation | `python -m sda.validation` | all checks passed |
| API surface | `python scripts/gen_api_table.py --write` | 73 REST operations + 1 WebSocket; README table unchanged by the rewrite |
| No network from tests | `tests/test_network_guard.py` | 4 passed; a lookup of any host that is not this machine is refused |
| Live catalog | `GET /health` on the launcher's server | 16,081 objects after a live download of 11 CelesTrak groups at 04:43 local on 2026-10-10 |

### 9.2 What moved since section 8

| Section 8.5 row | Status now | Where |
| --- | --- | --- |
| Satellite name and NORAD search on the globe | done, with alpha-5 ids | `static/js/satsearch.js` (alpha-5 decode adapted from satlas, MIT) |
| AIS, FIRMS and Launch Library 2 layers | done as three of ten feed layers; ships and fires each need a free key and say so | `static/js/layers.js`, `routes/worldview.py` |
| Category pills | done, fourteen categories with counts | `static/js/categories.js` (classifier and pills adapted from satlas, MIT) |
| Live camera-feed panel | done for the ISS | `static/js/isscam.js` (feed list and embed parameters adapted from osiris, MIT) |
| Web conjunction browser | partly: Pc method comparison, avoidance options and a breakup preview on the open event; no heatmap | `static/js/conjactions.js` (Pc presentation rules adapted from satguard, MIT) |
| Real-Earth imagery | done, keyless: NASA Blue Marble, day and night with Black Marble city lights, Esri World Imagery | `worldview.html` `setBasemap` |
| Pass prediction on the globe | done | `static/js/passpanel.js` |
| Agent on the globe | done, on a local model by default | `static/js/agentpanel.js` |

Everything else in section 8.5 is unchanged, including all of the CARA rows.

### 9.3 Verdict per map

| Reference | License | Call | Ours ahead on | Theirs ahead on |
| --- | --- | --- | --- | --- |
| satlas | MIT | ahead | conjunction analysis, 73 routes, agent and MCP, constellation filter now matched | cloud and star layers, country mode, mobile control sheet |
| satguard | MIT | ahead | CARA harness, usage checks, CDM XML, a globe at all, passes, breakup, agent | Clohessy-Wiltshire tradespace, conjunction heatmap |
| ThingsInSpace | none stated | ahead | backend, analysis, live refresh; its search box and group filter are now matched | nothing found in its code that ours lacks |
| spacetech-ssa | Apache 2.0 | ahead | screening scale, Pc, CDM, the globe | CZML export, ML residual orbit model |
| OrbitVoyage | none stated | ahead | the whole assessment stack; search is now matched | idle auto-hide panels, WebSocket push of conjunction events |
| worldview (shawn14) | none stated | ahead | SSA domain, tests, worker propagation, security posture | country labels, geopolitical alert zones |
| gods-eye-view | MIT | mixed | the SSA math, full-catalog worker SGP4, tests and CI | weather layers, 3D aircraft models, realtime voice, Anime style, CCTV viewshed |
| keeptrack.space | AGPL 3.0 | mixed | Pc rigor checked against CARA, CDM in both formats, agent and MCP | 87 plugin directories against our ten modules: polar plot, watchlist, stereo map, RPO tools, scenario persistence, renderer scale; its catalog loader accepts OMM columns (section 9.6) |
| worldmonitor | AGPL 3.0 | mixed | SSA domain, which it does not attempt | about 70 layer definitions against our ten feed layers |
| Shadowbroker | AGPL 3.0 | mixed | SSA domain | more than 40 layers, SAR; its satellite fetcher reads OMM fields (section 9.6) |
| osiris | MIT | mixed | SSA domain | 16 layers, recon routes |
| satvis | MIT | mixed | Pc and conjunction analytics, CDM, breakup, agent | phone sky view, pass notifications, a PWA that works on the live app (ours is static-build only), satellites built from OMM JSON (section 9.6) |

keeptrack is scored mixed and not behind because its collision list comes from a
hosted feed and its own Pc code was not in the checkout. For looking at
satellites, as opposed to assessing conjunctions, it is well ahead of ours and
that will not close by copying: it is AGPL, so it is a source of ideas only.

### 9.4 What only this application has

- Monte Carlo Pc beside Foster, Chan and Alfano, with coded usage checks, the
  Frisbee and dilution maxima, and a harness that reproduces NASA CARA's numbers.
- CDM ingestion in KVN and XML, with Pc computed from the covariances in the message.
- Conjunction analysis and live OSINT feeds on the same globe.
- An assistant with typed tools that runs on a local model, and the same tools over MCP.

### 9.5 Remaining gaps, with what may be taken

| Pri | Gap | Donor | License | May copy |
| --- | --- | --- | --- | --- |
| P1 | Objects cataloged since July 2026 (section 9.6) | satvis `src/modules/util/gp.ts` for the browser side; `sgp4.omm` in python-sgp4, already installed, for the server side | MIT | yes |
| P2 | Weather layers (radar, cyclones) | gods-eye-view | MIT | yes |
| P2 | Phone sky view and pass notifications; PWA for the live app | satvis | MIT | yes |
| P2 | Mobile layout, cloud layer, country panel, debris drawn on the globe | satlas | MIT | yes |
| P3 | Clohessy-Wiltshire tradespace and conjunction heatmap | satguard | MIT | yes |
| P3 | 3D aircraft models, realtime voice, Anime style | gods-eye-view | MIT | yes; voice needs a paid realtime API |
| P3 | More OSINT layers | osiris | MIT | yes |
| P3 | More OSINT layers | worldmonitor, Shadowbroker | AGPL 3.0 | no, ideas only |
| P4 | Polar plot, watchlist, stereo map, RPO tools | keeptrack.space | AGPL 3.0 | no, ideas only |
| P1 to P4 | Every CARA row of section 8.5 | CARA | NOSA 1.3 | fixtures only |

### 9.6 The catalog stops in July 2026

Found on 2026-10-10 while checking the live download, not by the reviewer.

CelesTrak's `last-30-days` group, asked for in TLE format, answered HTTP 404 with
a 16 character body, the length of "No GP data found". The `active` group from
the same pass holds 15,941 objects; the highest catalog number in it is 69998 and
the newest launch designator is 2026-159Z, about the middle of July. The public
five-digit catalog numbers ran out around 2026-07-20, and a TLE has no room for
the six-digit numbers issued since, so those objects are published only in the
OMM formats (JSON, CSV, XML, KVN).

This application reads TLEs only (`TLEStore.load_from_text`, `Satrec.twoline2rv`,
and `twoline2satrec` in the browser worker on satellite.js 5.0.0). Every object
cataloged since then is therefore missing from the globe and from conjunction
screening, and the gap grows with each launch.

satvis builds its satellites with `json2satrec` (`src/modules/util/gp.ts`, line
214), so it can show them. keeptrack's catalog loader and Shadowbroker's
satellite fetcher both parse OMM field names; neither was read further than that.
No OMM reader was found in the other nine by a search for the OMM field names
and `FORMAT=json` or `csv` requests; gods-eye-view asks CelesTrak for
`FORMAT=tle` as we do.

What was done here: `last-30-days` is no longer requested (it could only return
an error on every refresh) and is gone from the globe's catalog menu. What is
open: an OMM path through the store, the worker, `rv2tle`, CDM output and the
alpha-5 search. It changes the rule that all ingestion goes through
`TLEStore.load_from_text`, so it waits for a decision.

## 10. Against NASA, government and paid SDA products (2026-11-19)

The question this time came from the owner: compare with NASA and keep working
until the application is better than the best sites, government and Palantir
included. Section 9 compared open-source maps; this one compares products.

Method. Twenty-one products were read from their public pages and, where they
answer without an account, probed live (`reference/notes/gap-nasa-gov-palantir.md`,
section 1, with every source). Paid and closed products (LeoLabs, Slingshot,
COMSPOC's paid tier, STK, Palantir) are judged only from their own published
material; Palantir has no public SDA product to open, so nothing about it here
was run. The note ranked twelve gaps by harm avoided for an operator first, and
they were worked in that order alongside the map items asked for in the same
session.

### 10.1 The twelve gaps, item by item

| # | Gap | Status | Where |
| --- | --- | --- | --- |
| 1 | A second keyless catalog source, six-digit objects | done: OMM reader with alpha-5 ids; SatNOGS DB and COMSPOC Spacebook asked in turn when CelesTrak delivers nothing for two hours; `/health` names the source of every held set | `omm.py`, `tle_store.py`, `api.py` |
| 2 | Object-specific covariance for screening Pc | open | |
| 3 | Object dossier and per-object hard-body radius | dossier done (owner, launch, type, RCS, mass and span from Spacebook SATCAT and GCAT, with COMSPOC's 5 kg, 10 m no-data placeholder never shown as a size); HBR into Pc open, the dossier is metadata only and never feeds Pc or risk | `satcat.py`, `routes/satcat.py`, `static/js/dossier.js` |
| 4 | Operational screening volumes scored against the TraCSS answer key | open; the coarse-screen recall work in section 10.4 is the first half | |
| 5 | Operator ephemeris screening | open | |
| 6 | Storm-aware drag and prediction confidence | done: SWPC 45-day Ap and F10.7 integrated from the element epoch, storm term an upper bound, storm check on low-perigee conjunctions; passed the safety reviewer on its third round | `decay.py`, `spaceweather.py`, `routes/space.py` |
| 7 | Fragmentation detection with a measured Gabbard diagram | open (the breakup model and its Gabbard preview predate this pass) | |
| 8 | Reentry board on the globe | open on the globe; `/reentries` reads Space-Track TIP when credentials are set | `routes/ops.py` |
| 9 | Behaviour baselines and alerts | open | |
| 10 | Investigation timeline and case file | open | |
| 11 | Dated NASA imagery and natural events with swipe compare | done: GIBS MODIS Terra, Aqua, VIIRS NOAA-20 true colour and the Day/Night Band for any day on the clock, two-date swipe, EONET events | `static/js/nasaimagery.js`, `routes/eonet.py` |
| 12 | The rest of CARA (3D Pc, Nc, SDMC, Elrod) | open | |

### 10.2 Map items added in the same pass

| Item | What it is | Where |
| --- | --- | --- |
| Weather | RainViewer radar (13 frames), an Open-Meteo 10 m wind field animated as particles (2,232 points in four paced passes, at most twice a day), NHC and GDACS cyclones with track and cone | `routes/weather.py`, `static/js/weather.js` |
| Map tools | distance, area, pins, range rings, elevation profile and line of sight on keyless Esri terrain, MGRS, UTM and plus codes, GeoJSON, KML and GPX in and out, bookmarks, graticule, terminator with twilight bands, reverse geocoding | `static/js/maptools.js`, `routes/worldview.py` |
| Aurora and space weather | OVATION oval, Kp, G/S/R scales and the 45-day outlook | `static/js/aurora.js`, `static/js/spaceweather.js` |
| Sky view | 2,851 stars, constellation lines, planets and every satellite above the horizon from any point | `static/js/skyview.js` |
| Public cameras | 194,219 cameras in 170 countries, 19,447 of them live video, private-device sources excluded at import | `cameras.py`, `static/js/cameras.js` |
| World peaks with conditions | 12,226,094 summits (11,866,713 with prominence), summit forecast scored GO / MARG / NO on click | `peaks.py`, `summit.py`, `static/js/peaks.js` |

### 10.3 Evidence

Run on 2026-11-19 against the tree that was committed (the screening recall work
of section 10.4 held back), in a clean worktree, except the live rows, which come
from the launcher's server on port 8010.

| Check | Command | Result |
| --- | --- | --- |
| Test suite | `pytest tests/ -q` | 2424 passed, 1 skipped, 29 xfailed in 1,176 s (machine under memory pressure) |
| Lint and types | `ruff check src/ tests/`, `mypy src/sda` | both clean (58 source files) |
| CARA reference harness | `python -m sda.cara` | 53/53 Foster cases inside CARA's tolerance bands, 11/11 Alfano literals matched |
| Cross-method Pc validation | `python -m sda.validation` | all checks passed |
| API surface | `python scripts/gen_api_table.py --write` | 100 REST operations + 1 WebSocket, up from 73 in section 9 |
| Live catalog | `GET /health` | 32,887 objects; CelesTrak had delivered nothing for two hours, so 32,119 element sets came from Spacebook and 757 from SatNOGS DB, which is gap 1 doing its job |
| Live peaks | `GET /api/peaks/summary` | 12,226,094 summits, 980,452 named, 243 countries |
| Live cameras | `GET /api/cameras/summary` | 194,219 cameras, 178,542 playable in the browser, 19,447 live video (re-imported 2026-11-24) |

### 10.4 Verdict

Against free public sites the claim holds. No free web application found
computes Pc four ways with coded usage checks and reproduces NASA CARA's own
cases (CARA's own toolkit does the math, as a library rather than a site),
and none puts that beside live weather, map tools, every summit on Earth with a forecast, the
sky from any point, public cameras and dated NASA imagery on one globe.
Worldview still carries more imagery: over a thousand GIBS layers against the
four true-colour and night products used here, which suits a conjunction tool
but is a real difference.

Against government and paid products it does not hold, and code alone will not
make it hold. Space-Track and TraCSS hold the full catalog with analyst objects,
covariance for each object and operator ephemerides; LeoLabs, Slingshot and
COMSPOC run their own sensors. This application estimates position error from
the age of a TLE. The three gaps that matter most to an operator, object
covariance (2), screening volumes scored against TraCSS (4) and operator
ephemeris screening (5), are all data gaps first. Palantir has no public SDA
product; its published strength is fusing many sources into a case file, which
is gaps 9 and 10 here, and nothing about it was run.

Gap 4's first half is in (2026-11-20): a rewrite of the coarse screen so that no
close approach can fall between two samples. An interval is kept when the two
objects' straight chords come within the threshold plus the linear-interpolation
error bound, so the margin follows the physics instead of a fixed multiple. On
2,000 objects over 6 h it finds 282 of the 282 approaches a dense 1 s reference
finds (the old screen found 67), and the full pipeline went from 84.5 s to 2.2 s.
The safety reviewer returned PASS on the tenth round. The ninth round's REVISE was a
0.29 km approach lost to a last-bit timing difference between two paths.

Next, in order: gap 4's screening volumes, then
gap 2 through CDM covariances already ingested (`cdm.py`), then gap 8's reentry
board on the globe, which needs nothing new from upstream.

## 11. Against ARGOS ATLAS and the other OSINT world maps (2026-11-19)

ARGOS ATLAS (argosatlas.com) is the camera-heavy world map the owner asked to be
matched. It is closed and freemium, with no public repository, so it is compared
from its public feature list (research log, 2026-11-19). The six build tracks
that came out of it (aviation, maritime and sanctions, conflict, country intel,
infrastructure, cameras) all landed in this branch, each behind its own tests.

| Track | ARGOS ATLAS | Vantage |
| --- | --- | --- |
| Cameras | 200,000+ public cameras, 18,838 live video | 194,219, of which 178,542 play in the page and 19,447 are live video (2026-11-24) |
| Aviation | ADS-B with a military flag, 7500/7600/7700, OFAC aircraft match, dead reckoning over ocean | adsb.lol `/v2/mil` and squawks under one daily request budget, OFAC and UK lists by tail and Mode S, dead reckoning, GPS interference hexes, a route on the aircraft card |
| Maritime | AIS, dark-ship flags, OFAC vessels by IMO, strait monitors | AIS through AISStream (free key), dark-ship estimates, OFAC and UK lists by IMO and MMSI, nine chokepoint monitors |
| Conflict | 16 front lines, GeoConfirmed events, UCDP history | Ukraine drawn from DeepStateMap with all 1,813 maps since 2022-04-03, 13 more theatres as towns held (Wikipedia maps), GeoConfirmed (2,451 events in 90 days), UCDP GED 26.1 plus the Candidate set (434,601 events, 1989 to 2026), ACLED when keyed |
| Country intel | GDELT risk zones, World Bank card, instability index, WHO outbreaks, cyber C2, outages, convergence | the same set, GDELT taken from the 2.0 event export because the GEO API now answers 404 |
| Infrastructure | 34,936 plants, 47,927 airports, 1,081 ports, 4,072 data centres, 5,356 dams, cables | 34,741 plants and 195 nuclear, 49,357 airports, 3,803 ports, 5,304 data centres, 77,689 dams, 1,843 radiation stations, cables with 1,929 landing points |
| VIP jets and yachts | yes | left out on purpose: it tracks people |
| 3D globe | paid tier | free |

Where ARGOS ATLAS is still ahead: drawn front lines in fifteen more theatres (ours
are points there). Live video is level since the 2026-11-24 re-import (19,447 streams
against its 18,838). Where nothing on its
list reaches: the whole orbital side (catalog, collision probability checked
against NASA CARA, sky view, aurora), summits and NASA imagery.

Click-to-identify was checked in a real browser on the same day: every layer was
switched on, each kind of object the page draws was found by walking Cesium's
primitives and entities, and one of each was clicked through the page's own
handler and again with the mouse. Two gaps came out of it and were fixed: the
aurora oval answered nothing (it now gives the chance under the cursor, and the
page looks beneath it so an aircraft under the oval still opens its own card),
and the sky view named only what sat under the crosshair (a click on any star,
planet, the Moon, the Sun or a satellite overhead now opens a card). A third, the
conflict layer's checkbox passing an undefined name, left the whole layer dead
until fixed; a test now holds every toggle to the argument it is given.

A second pass on 2026-11-20 switched on all 19 layers and walked ten places
(the whole globe, Ukraine, New York from 60 km, the Alps, Rotterdam, Paris,
Singapore, Everest, the Middle East, Tokyo). It found 59 kinds of object and
clicked 105 of them; none answered "Unknown". Getting there took five fixes:

- The 150 orbit lines, the sensor spokes, the conjunction markers and
  uncertainty shells, and the road-traffic dots had no name, so a click said
  "Tracking: Unknown entity". They are named now, a click on an orbit line
  selects its satellite, and a test reads every `entities.add` in the page and
  fails on one without a name.
- With every layer on, cameras, peaks, infrastructure and ships never drew.
  `/api/satellite-orbits` ignored its `limit` and propagated the whole catalog
  for over two minutes, and `/api/flights` waited 72 s on OpenSky with no
  cache; a browser opens six connections to one host, so those two held the
  rest back. Orbits now answer in 0.2 s, and flights in 1.7 s, then 0.05 s
  from a 10 s cache that keeps serving the last good copy for five minutes.
  The camera layer also threw away its own answer when a repeat refresh
  arrived while it was loading.
- The six aircraft models answered 404: the static route had no `.glb` type.
- The globe hid the Sun and the Moon. Both are now drawn where they are at the
  simulation time, and a click on either gives the distance, the Moon's phase
  and the point on Earth it stands over (78% lit and 381,766 km on the day,
  matching the sky view's own card).
- In the sky view a satellite a degree away could take a click aimed squarely
  at a star (Betelgeuse came back as GEESAT 6-03). The tie-break between kinds
  is now 5% of the click reach per step instead of half a degree.

Ships were not clicked live: the vessel layer needs an AISStream key, and none
is set on this machine. The vessel and chokepoint cards are covered by
`tests/test_globe_maritime.py`.

## 12. Are we better than all of them yet? (2026-11-20)

The owner asked it plainly. Not yet.

On depth the application is ahead of every open project and free site found: none
of them computes Pc four ways with coded usage checks and reproduces NASA CARA's
own cases, and none puts that on one globe with live aircraft and ships, conflict
and country intelligence, 194,219 public cameras, every summit with a forecast,
the sky from any point and dated NASA imagery. On a short list of named features
it is still behind named rivals (12.3), five of those rivals pushed new work
today (12.1), and against government and paid products it is behind on data that
no amount of code creates (12.4).

### 12.1 The rivals kept moving

Checked through the GitHub API on 2026-11-20 against the commit each clone in
`reference/` was read at. On 2026-11-23 (task 0 of the plan in 12.6) the six active
clones were fetched to their default-branch heads and the code behind each row was
read there: gods-eye-view fca2c81d (2026-11-23), worldmonitor c770a787 (2026-11-23),
keeptrack.space 575a8da (2026-11-21), satvis a6dff83 (2026-11-23), Shadowbroker
b369362 (2026-11-23) and osiris 231881e (2026-11-22). The last column now says what
the code does and where; the notes with line numbers are kept on this machine in
`reference/notes/rescan-2026-11-20.md`. One claim from the commit titles was not
found in the code: worldmonitor's alerts on collapsing airline departures.

| Repo | Last push | Commits since our read | What the code at the new head adds |
| --- | --- | --- | --- |
| gods-eye-view | 2026-11-20 | 4,553 | camera viewshed (`src/data/cctvViewshed.js`) now with a monitor plane at the far end of each cone (`src/data/cctvFootprint.js`); Anime, Retro and Surveillance looks (`src/styles/`); live transit vehicles in about 50 cities and trains from 30 operator feeds; fire perimeters, restricted airspace, lightning, wildlife sightings and shipwrecks (`src/layers/`) |
| worldmonitor | 2026-11-20 | 4,373 | "Orbital Watch" (`server/worldmonitor/orbital/v1/`, `shared/orbital/`): imaging passes over any point from 33 sensor profiles with a modelled swath each, scenes from five archives, watched sites and reservoirs; built but off unless the build sets `VITE_ENABLE_ORBITAL_WATCH` |
| keeptrack.space | 2026-11-20 | 1,078 | a Most Tracked menu; proximity operations in the RIC frame with all-pairs GEO and LEO surveys and a Pc per pair (`src/plugins/proximity-ops/`); a "scenario" that is a named time window the clock stays inside (`src/plugins/scenario-management/`) |
| satvis | 2026-11-17 | 663 | an iOS app; an installable PWA with offline tiles (`vite.config.ts`); several ground stations picked on the globe; pass notifications while the page is open; a sky view aimed by the phone's compass (`src/modules/DeviceAim.ts`); the 24-hour sun-synchronous crossing chart; imagery of past passes from NASA CMR and GIBS (`src/modules/overpassReplay.ts`) |
| Shadowbroker | 2026-11-20 | 301 | an OSM basemap behind a cached tile proxy (`backend/routers/osm_tiles.py`); public SDR receivers, APRS and Meshtastic; Amtrak and Digitraffic trains; Sentinel-1 passes and ground change; a replay of every live layer |
| osiris | 2026-11-20 | 39 | cameras from Italy, Idaho, France, Delaware, Virginia, Maryland, South Carolina and Bizkaia, then Scotland, Ireland and South Africa (`src/app/api/cctv/`); all but Traffic Scotland and Mississippi DOT's live streams are already in this application's import, Autostrade and SANRAL kept as links by their terms; keyless wind and rain; "AI Analyze" on camera frames; Shodan port scans |
| satlas | 2026-09-10 | | quiet |
| satguard | 2026-03-23 | | quiet |
| worldview (shawn14) | 2026-03-03 | | quiet |
| ThingsInSpace | 2024-01-09 | | renamed jeyoder/StuffInSpace; dormant |
| spacetech-ssa | archived | | read-only on GitHub |
| OrbitVoyage | gone | | the repository answers 404; the gap it set (12.3) stays on the list |

worldmonitor's Orbital Watch is the first rival move onto this application's
ground: which satellites see a place, and what they saw. It is AGPL, so it is an
idea source only, and it ships switched off. satvis (MIT) has the copyable half:
the scenes a satellite took on a past pass over a ground station.

### 12.2 Closed since section 9

| Gap named in 9.3 | Rival | Closed by |
| --- | --- | --- |
| Weather layers | gods-eye-view | radar, animated wind, cyclone tracks and cones (`static/js/weather.js`) |
| 3D aircraft models | gods-eye-view | six CC BY 4.0 models (`static/models/`, `static/js/models.js`) |
| Polar plot, watchlist | keeptrack.space | `static/js/passpanel.js`, `static/js/orbitviz.js` |
| Cloud and star layers, country mode | satlas | `static/js/clouds.js`, `static/js/skyview.js`, the country card (`intel.py`) |
| Country labels, geopolitical alert zones | worldview (shawn14) | the country card, GDELT zones and the instability score (`intel.py`) |
| Idle auto-hide panels | OrbitVoyage | `static/js/presentation.js` |
| Phone control sheet | satlas | `static/js/presentation.js`: at 700 px wide or less the controls become a bottom sheet with a handle; not yet checked on a phone-sized browser (task 8) |
| Objects cataloged since July 2026 (9.6) | keeptrack, Shadowbroker, satvis | the OMM reader (`omm.py`, section 10.1 row 1) |
| Realtime voice | gods-eye-view | partly: browser speech in and out on the agent panel; no streaming voice model, which would need a paid API |
| More OSINT layers | osiris, worldmonitor, Shadowbroker | partly: 19 globe layers and the six ARGOS tracks of section 11; worldmonitor still lists more |

### 12.3 Still open, per rival

| Rival | Open gap | Plan task (12.6) |
| --- | --- | --- |
| OrbitVoyage | conjunction events pushed to the page as they are found | 1 |
| satguard | conjunction heatmap | 2 |
| spacetech-ssa | CZML export | 3 |
| keeptrack.space | saved scenarios (theirs is a named time window; task 4 saves every module's settings) | 4 |
| satguard, keeptrack.space | Clohessy-Wiltshire tradespace (satguard), proximity operations with all-pairs GEO and LEO surveys and a Pc per pair (keeptrack) | 5 |
| ARGOS ATLAS | drawn front lines in the 13 theatres shown as towns | 6 |
| gods-eye-view | camera viewshed | 7 |
| satvis | the PWA on the live app (ours installs only from the static build) | 8 |
| satvis | pass notifications | 9 |
| satvis | a sky view that follows the phone | 10 |
| osiris, ARGOS ATLAS | live video: 7,061 playable streams here against ARGOS's 18,838, with 12,692 HLS rows held but not played; Traffic Scotland and Mississippi DOT's live streams, which osiris has and we lack (its other new cameras are already in our import) | 11 |
| worldmonitor, satvis | which satellites image a place, and when (worldmonitor, switched off in its builds); the scenes a past pass took (satvis) | 12 |
| gods-eye-view | Anime style | 13 |
| gods-eye-view | Retro and Surveillance looks | not yet planned (task 0 gap list) |
| gods-eye-view, Shadowbroker | live transit vehicles and trains | not yet planned (task 0 gap list) |
| gods-eye-view | fire perimeters, lightning, prohibited and restricted airspace | not yet planned (task 0 gap list) |
| satvis | several ground stations picked on the globe; sun-synchronous crossing and orbit charts over the catalog | not yet planned (task 0 gap list) |
| Shadowbroker | public SDR receivers and APRS; Sentinel-1 passes and ground change; replay of every live layer | not yet planned (task 0 gap list) |
| keeptrack.space | renderer scale | measured in task 14 before it is claimed either way |
| keeptrack.space | stereographic map | dropped: 2D mode with ground tracks and the polar plot already show what it shows |
| keeptrack.space | Most Tracked | not planned: it ranks keeptrack's own usage, which no one else has |
| spacetech-ssa | ML residual orbit model | not planned: training it needs precise ephemerides as truth, a data gap (12.4) |

Left out on purpose, and staying out unless the owner overrules: ARGOS ATLAS's
VIP jets and yachts (they track people), osiris's Shodan port scans (they probe
hosts we do not own), and osiris's AI identification of vehicles on street
cameras (following a vehicle across cameras is following its driver).

### 12.4 What code cannot close

Section 10.4 stands. Space-Track and TraCSS hold covariance for each object,
analyst objects and operator ephemerides; LeoLabs, Slingshot and COMSPOC run
their own sensors. This application estimates position error from the age of a
TLE. Until one of those sources opens, "better than government and paid
products" cannot be claimed for conjunction assessment, only for what a free,
open, local tool can show.

### 12.5 How this was checked

| Check | Result |
| --- | --- |
| Test suite, 2026-11-20 | 2,925 passed, 1 skipped, 29 xfailed in 127 s |
| Browser click audit, 2026-11-20 | 19 layers on, ten places, 59 kinds of object, 105 clicks, none unnamed (section 11) |
| Rival activity | GitHub API: `pushed_at`, archive flag, and the compare count from each clone's read commit to the default branch |
| Rival features | commit titles only; no code read this time |

No independent reviewer was run on this verdict. Saying "not yet" does not need
one; claiming "ahead of all" will, as section 9 did.

### 12.6 The plan

The working plan, with interfaces and tests for each task, is kept on this
machine at `docs/superpowers/plans/2026-11-20-close-the-gaps.md` (`docs/superpowers/`
is ignored by this repository). In order:

0. Rescan the six active rivals: pull the clones, read the code behind each row of
   12.1, amend 12.3 with what is really there.
1. Live conjunctions: one catalog-wide screen per catalog refresh, pushed over a
   new `/ws/conjunctions` socket with new, changed and cleared events.
2. Conjunction heatmap on the globe, weighted by Pc, with a card under the cursor.
3. CZML export of tracks and conjunctions for Cesium and STK users.
4. Saved scenarios: the share link plus every module's settings, named, exported
   and imported as a file.
5. Relative motion: RIC tracks for the open conjunction, a Clohessy-Wiltshire
   tradespace of avoidance burns, and a neighbours search for any object. Safety
   reviewer before merge.
6. Estimated front lines in the 13 theatres, drawn from towns held and labelled
   as estimates.
7. Camera viewshed: a pose per camera and the ground it can see, clipped by terrain.
8. Phone: the PWA served by the live app, and the existing control sheet checked
   at phone size, with what that check finds fixed.
9. Pass notifications for watched satellites.
10. A sky view that follows the phone's compass and tilt.
11. More keyless road cameras, and a live-video count.
12. Site watch: which imaging satellites pass over a place and whether it falls in
    their swath.
13. A cel-shaded style.
14. Verification: the browser click audit moved into `scripts/`, a phone-sized
    run, the full suite, the CARA harness, and this section rewritten with the
    results.

## 13. Against Google Earth and Google Maps (2026-11-20)

The owner set the bar on 2026-11-20 with a Google Earth link: Kano, Nigeria, seen
from 465 m at a 35 degree tilt, a photorealistic 3D city. The ask was to do all of
what Google Earth and Google Maps do, at that quality, for no pay, and to build
on it afterwards. This section is the parity list; the plan that closes it is
`docs/superpowers/plans/2026-11-20-google-parity.md` (local), and it runs before
the rival plan of 12.6.

Does the application have all of it today? Nearly all, as of 2026-11-28. Every row
below that says a file name is built and in the rail. What is still missing is the 3D
city mesh in the owner's link, and one thing stands between the code and it: the free
Cesium ion token of 13.1, which only the owner can create. Section 13.5 compares the
look.

### 13.1 The quality in the link

Google Earth's 3D cities are Google Photorealistic 3D Tiles. The page already
can load them with a Google key (`launch.ps1 -UseMapKeys`, `static/js/iongate.js`), but
a Google key needs a billing account, and Google's free allowance (1,000 root
tile requests a month) has no hard cap. The same tiles reach Cesium through a
Cesium ion Community account: free, no card, meant for personal non-commercial
use, 1,000 scene loads of the Google tiles a month, limits Cesium describes as
soft. That is the no-pay route to the quality in the link, and it needs one thing
only the owner can do: sign up at cesium.com and store an ion token with `launch.ps1 -SetKeys`. Without
it, the keyless fallback is OpenStreetMap buildings extruded from their mapped
heights, which reads as a model of the city, not a photograph of it.

### 13.2 Google Earth, feature by feature

| Google Earth | Vantage now | Free way to close it | Task |
| --- | --- | --- | --- |
| Photorealistic 3D cities | `buildings3d.js`: Google tiles once a token is set (not yet seen with one); extruded OpenStreetMap buildings come up by themselves below 3 km without | Google tiles through a free Cesium ion token; OSM buildings keyless | G1 |
| Satellite imagery | Esri World Imagery, NASA Blue Marble and Black Marble, keyless | | have |
| Terrain | Esri elevation, keyless, on by default; marks are put on it (`maptools.js`, `groundsnap.js`) | | have |
| Search and fly to | one pill over the globe: places while typing (Photon), everything else on Enter (Nominatim), a great circle flight that keeps the place in frame, then a pin and one place card (`omnisearch.js`, `flight.js`, `whatshere.js`) | | have |
| Roads, borders and place labels over imagery | `reflayers.js` from above, standing names below 60 km, in a tilted view and in a turned one, with streets, parks and landmarks (`placelabels.js`) | Esri reference layers, keyless | G2 |
| Historical imagery | `imagehistory.js` (Wayback) and NASA GIBS by day; the two sides of a swipe are never the same picture date | Esri World Imagery Wayback, about 200 dated versions since 2014, keyless | G3 |
| Timelapse | `imagehistory.js`, `loops.js` | NASA GIBS Harmonized Landsat Sentinel-2 by year, keyless | G3 |
| Detect change (experimental) | swipe and difference in `imagehistory.js` | the same swipe on Wayback, plus a pixel-difference overlay | G3 |
| Elevation contours, slope | `terrainviz.js` | Cesium globe materials on the keyless terrain | G4 |
| Street View | `streetlevel.js` | Panoramax (keyless) and Mapillary (free token, no card) | G5 |
| Measure distance and area | yes, plus elevation profile and line of sight | building height on 3D tiles | G1 |
| Projects, placemarks, KML | drawings, pins, bookmarks, KML, GeoJSON and GPX in and out | rich placemark text and a photo | G9 |
| Voyager stories, present mode | tours and presentation mode | | have |
| I'm Feeling Lucky | `knowledge.js` | a random named place from the peak and Wikipedia sets | G8 |
| Places, photos, knowledge cards | `whatshere.js`, `knowledge.js` | Wikipedia geosearch and Wikimedia Commons, keyless | G8 |
| Data layers: footprints, hydrants, storm drains, traffic lights | `places.js` street layers, `infra.js`, `datalayers.js` | OpenStreetMap through Overpass for the view, keyless | G10 |
| Animated clouds, gridlines | yes | | have |
| Flight simulator (web since 2026) | `flightsim.js` | a camera flight model with a HUD, no service needed | G11 |
| Sky, Moon and Mars (Earth Pro) | `skyview.js`, `bodies.js` (page `/bodies`) | NASA Moon Trek and Mars Trek tiles, keyless | G12 |
| Gemini in Earth | assistant with typed tools on a local model | | have |
| AI image generation (experimental) | none | not planned: invented pictures of real places |  |
| Land parcels | `cadastre.js`, where a government publishes them | no free global source |  |

### 13.3 Google Maps, feature by feature

| Google Maps | Vantage now | Free way to close it | Task |
| --- | --- | --- | --- |
| Directions: drive, walk, cycle | `directions.js`, the route framed clear of the open drawer | OSRM and Valhalla public servers, keyless, light use | G6 |
| Directions: transit | `directions.js` | Transitous (MOTIS), keyless | G6 |
| Explore nearby: food, fuel, hospitals, hotels | `places.js`, from two named Overpass servers (overpass-api.de, overpass.private.coffee); others only when the owner names them in `SDA_OVERPASS_MIRRORS` | Overpass by category for the view | G7 |
| Place card: hours, phone, website, access | `places.js` | OpenStreetMap tags plus Wikidata | G7 |
| Reviews and popular times | none | not planned: no free source exists |  |
| Live traffic | `mapsoverlays.js` with a free TomTom key, never cached; without it the panel says so and links to the key page. State traffic counts cover seven US states only | TomTom flow tiles with a free key (no card) | G13 |
| Transit lines layer | `mapsoverlays.js` | OpenRailwayMap and public transport tiles, keyless | G13 |
| Air quality layer | `mapsoverlays.js` | Open-Meteo air quality (CAMS), keyless | G13 |
| Wildfires layer | NASA FIRMS (free key) | | have |
| Street View | `streetlevel.js` | as G5 | G5 |
| Saved lists | bookmarks, watchlist, camera favourites | scenarios (12.6 task 4) | have |
| Offline maps | `offline.js` | the live-app PWA (12.6 task 8) | plan 12.6 |
| Ask Maps (Gemini) | the assistant, with place search as a tool | | have |
| Timeline, location sharing | none | not planned: it records where a person goes |  |
| Immersive Navigation | none | not planned for a desktop globe; the route over 3D tiles comes with G1 and G6 |  |

What only this application has against both: the whole orbital side (catalog,
conjunctions with Pc checked against NASA CARA, passes, the sky view, aurora),
live aircraft and ships, conflict and country intelligence, 194,219 public
cameras, 12.2 million summits with forecasts, and an assistant that runs on a
local model. Google Earth draws none of it.

### 13.4 Google Earth's paid plans (2026-11-20)

Since 2025-10-01 Google Earth has sold plans through Google Maps Platform. Standard is $0. Professional is $75 per user per month and Professional Advanced is $150 ([plans](https://developers.google.com/maps/documentation/earth/earth-plans)). Google Earth Pro on the desktop stays free until its downloads stop on 2027-06-25 ([versions](https://www.google.com/earth/about/versions/)).

The rows below are what the money buys, plus the free web features added in 2024 to 2026 that section 13.2 did not list. The Task column refers to the parity plan (local, `docs/superpowers/plans/2026-11-20-google-parity.md`). Every row is built here without paying.

| Google Earth feature | Plan | Here | Task |
|---|---|---|---|
| Ask Google Earth (Gemini), with the view as context | all, higher limits paid | Claude on the owner's own subscription, owner-only, drives the globe and reads a snapshot of the view | A1 to A4 |
| Imagery search with a vision model (US) | Professional and up | Claude reads the view in sight; searching a whole region is out | A3 |
| 20 m contours, slope, aspect, cut and fill, profile statistics | Professional / free web (limited) | free terrain | G4, P3 |
| Flood history | Professional | JRC Global Surface Water | P1 |
| Population, land cover, forest, surface water, land surface temperature, census tracts | Standard | GIBS, ESA WorldCover, Hansen, JRC, TIGERweb | P1 |
| Building footprints | Professional Advanced | OpenStreetMap | G1 |
| Hydrants, street lights, stop and speed signs, storm drains, maintenance covers, traffic lights | Professional Advanced | OpenStreetMap tags | G10 |
| EV charging | Professional Advanced | OpenStreetMap | G7 |
| Building and solar designs | all, quota by plan | PVGIS yield for any drawn roof | P5 |
| Imports up to 20 GB: KML, KMZ, GeoJSON, shapefile, CSV, Sheets, GLB; data table and styling | quota by plan | in the browser, 20,000 features drawn, more clustered | P2 |
| Historical imagery, detect change | free web | Esri Wayback, Sentinel-2 yearly | G3 |
| Historical Street View | free web | dated Panoramax and Mapillary captures | P7 |
| 15-day weather overlay | free web | Open-Meteo 16-day grid | P6 |
| Flight simulator | free web and desktop | | G11 |
| Movie Maker, high-resolution print | desktop | canvas capture at up to 4x, WebM recording | P4 |
| Address geocoding from a spreadsheet, GeoTIFF drape | desktop | Nominatim batch at 1 a second, geotiff.js | P2 |
| Parcels and tax lots, zoning, vehicle and cycling trips, signal level of service | Professional and up | out: no free global data | |
| Classify (Random Forest over AlphaEarth embeddings) | free web | out: the embeddings need Earth Engine | |
| Gemini image generation over imagery | free web | out on purpose: made-up pictures of real places | |
| Drive-style sharing with roles | all | out for a personal app: share links and files | |

### 13.5 How it looks next to Google Earth (2026-11-28)

The owner asked for a globe that looks and handles like Google Earth on the web, under
the Vantage name and with its own icons. Round 1 was judged by an independent reader on
2026-11-28, who scored it 57 of 100 against Google Earth (`judge1/` in
`C:/Dev/briefs/2026-11-28/earthlook/`) and found this table wrong in places: several
panels could not be opened at all, the poles were open holes with terrain on, the imagery
credit named the wrong provider, and the phone had none. Round 2 (2026-11-29, branch
`par/earthlook`, captures in `round2/`, real GPU, no keys) answers those findings and has
not been scored.

| What a visitor sees | Before | Now | Where |
|---|---|---|---|
| First view | panels, satellites and layers over a half-dark globe | a daylit planet on the Milky Way, nothing else; a saved setting still wins | `worldview.html`, `visuals.js` |
| Loading | a checklist that waits for the catalog | the name on a starfield until the planet is drawn; the catalog follows | `worldview.html`, `earthui.css` |
| Controls | one long panel | a narrow rail; each icon opens a drawer, and every old panel is in exactly one of them and opens from it (round 1 hid some) | `earthui.js` |
| Search | results only after Enter | places while typing, Enter flies a great circle, lands tilted at a distance fitted to the place, drops a pin and opens one place card | `omnisearch.js`, `flight.js`, `whatshere.js`, `photon.py` |
| Map type | a list inside a drawer | a thumbnail button bottom left, as Google has it, with nine choices | `mappicker.js` |
| Colour | amber on black, capitals, a terminal font | neutral dark cards, sentence case, one blue; amber only where it is data | `earthui.css`, `worldview.html` |
| Poles | open holes with terrain on | the ground and NASA's picture carry on to both poles | `polarcaps.js` |
| Credit | Esri credited for NASA's picture; none on a phone | the line names the layers that are drawn, on a phone too, with logos where the terms ask for them | `credits.js` |
| A lost graphics context | a grey error panel for good | a card, then the same view put back by itself | `recover.js` |
| A feature that needs a key | a dead button | says which key and links to where it is given | `needskey.js`, `/api/keys` |
| Navigation | scattered buttons | my location, compass, 2D/3D and zoom, bottom right | `maptools.js` |
| Bottom edge | readouts in several corners | imagery credit and date, scale, camera height on one strip | `earthui.js` |
| Mountains | a flat ellipsoid until terrain was switched on | terrain on, marks put on the ground | `maptools.js`, `groundsnap.js` |
| Names | smeared across the ground in a tilted view, upside down in a turned one | standing text from OpenFreeMap vector tiles | `placelabels.js` |
| Cities | a basemap to choose | OpenStreetMap buildings come up below 3 km and go above 4 km | `buildings3d.js` |
| Sharpness | half resolution on a slow machine | full resolution whenever the view stands still | `visuals.js` |

Where it still falls short of Google Earth, in order of how much a visitor notices:

1. Cities are grey blocks. The photographic mesh needs the token of 13.1, and no one has
   seen this build with it.
2. Esri's imagery is mosaicked from many dates, so neighbouring tiles differ in tone and
   season, with straight seams over the water off Manhattan and across Los Angeles. The
   tone is corrected a little overall; the seams are in the picture Esri serves. Google
   blends its own. No keyless source fixes this.
3. Mountain detail stops where Esri's elevation does; Google's mesh holds cliffs and
   overhangs a height grid cannot.
4. Buildings wait on two public Overpass servers, which are often busy (the main one
   answered 502 on the evening of round 1). No other server is asked unless the owner
   names it.
5. Motion: a 20 s drag at 1440x900 on this machine's GPU had a median frame of 33 ms and
   a 95th percentile of 45 ms, about 30 pictures a second.

**How high a share link stands.** The height in `c=lat,lon,height,...` was first written
on a globe with no terrain, where height above the ellipsoid and height above the ground
were the same number. So a link with no other mark keeps that meaning: its height is
above the ground, whatever the terrain is (the Kano link at 465 m over ground at 483 m
now stands at 948 m; with terrain on it used to open under the street). A link made now
adds `ag=` with the metres above the ground it was seen from, or `e=1` when the ground
below was not loaded and the height is above the ellipsoid. No link opens closer than
30 m to the ground, above 60 km the ground is ignored, and a view the visitor has already
moved is left alone (`static/js/groundview.js`).
