<div align="center">

# Vantage

**Satellites, collision odds and the world underneath, on one live 3D globe.**

[Live demo](https://jdardash.github.io/vantage/) &nbsp;|&nbsp; [Run it](#run-it) &nbsp;|&nbsp; [Accuracy](#accuracy) &nbsp;|&nbsp; [Features](docs/features.md) &nbsp;|&nbsp; [API](docs/api.md)

[![CI](https://github.com/jdardash/vantage/actions/workflows/ci.yml/badge.svg)](https://github.com/jdardash/vantage/actions)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue?logo=python&logoColor=white)](https://python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

![The Vantage globe](docs/gallery/hero.jpg)

</div>

Pick a satellite and Vantage shows where it is, what it is, and what passes close to it. It screens the public catalog for close approaches, and works out the collision probability. The same globe carries aircraft, weather, earthquakes, public cameras (after a one-time import), dated satellite imagery, the night sky and mountain forecasts.

It needs no account and no API key. The backend is Python and FastAPI; the globe is CesiumJS.

## What you can do with it

| | |
| --- | --- |
| ![Object dossier](docs/gallery/dossier.jpg) | ![Sky view](docs/gallery/sky.jpg) |
| **Look up an object.** Owner, launch, size and orbit for anything in the public catalog, and its next passes over you. | **Look up.** Stand anywhere and see the stars, the planets and every satellite above the horizon. |
| ![NASA imagery](docs/gallery/nasa.jpg) | ![Map tools](docs/gallery/maptools.jpg) |
| **Go back in time.** NASA imagery by date, with two days side by side. | **Measure.** Distance, area, elevation profile, line of sight; GeoJSON, KML and GPX in and out. |
| ![Weather](docs/gallery/weather.jpg) | ![Summit conditions](docs/gallery/summit.jpg) |
| **Watch the weather.** Radar and wind, as shown; storm tracks and the aurora are layers too. | **Screen a summit.** Seven days marked GO, MARG or NO from the forecast at its height. It is a screen and not a go/no-go decision. |

The engineering underneath:

- **Screening.** Two-phase search over the catalog, coarse, then one-second steps. The spatial index returns the same candidates as checking every pair, and `scripts/bench_screening.py` compares the two on 5,000 simulated objects.
- **Collision probability.** Foster, Chan, Alfano and Monte Carlo on full covariances, with eight coded warnings on `POST /pc/compare`, in the Compare panel and in the assistant. Screening and CDM ingest do not run those checks.
- **Data exchange.** CCSDS conjunction messages in and out, plus a REST and WebSocket API.
- **Outages.** When CelesTrak delivers nothing for two hours, SatNOGS DB and COMSPOC Spacebook take over, and `/health` says which source answered.

The complete list is in [docs/features.md](docs/features.md).

## Accuracy

The collision code is checked in CI against NASA CARA's published reference data, and the result needs its second half to mean anything:

| Check | Result |
| --- | --- |
| Foster 2D against CARA's own 2D values | inside CARA's tolerance on 53 of 53 |
| Alfano 2009 benchmark cases | 11 of 11 |
| Cases CARA flags as outside the 2D method's validity | 29 of those 53, kept in the suite as expected failures against CARA's 3D Monte Carlo |
| The 24 cases it does not flag, against the same Monte Carlo | within 5% (the worst is 2%) |

So the 2D arithmetic is right, and on more than half of these encounters CARA says 2D is the wrong tool. The warnings do not close that gap: on the same 53 cases the two codes that test the 2D motion assumption fire on 6 of the 29 and on none of the other 24. CARA's 3D method is not implemented here. `python -m sda.cara` reproduces the first two rows and `pytest tests/test_cara_validation.py` the other two; the method is in [docs/validation.md](docs/validation.md). NASA has not reviewed or endorsed this project.

## Run it

```bash
git clone https://github.com/jdardash/vantage.git
cd vantage
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m sda.api
```

Open [localhost:8000/worldview](http://localhost:8000/worldview). It starts on a bundled catalog and fetches current elements in the background. Cameras, peaks, infrastructure, conflict history, airspace and the aircraft database each need one import first, listed under [data imports](docs/running.md#data-imports). Docker, the Windows launcher, optional keys and deployment are in [docs/running.md](docs/running.md).

The [live demo](https://jdardash.github.io/vantage/) is the globe alone, in the browser, on 38 objects with elements from March 2026. Its positions are illustrative, since SGP4 drifts within a couple of weeks. Screening and the server-backed feeds need the server; the hero picture above is the full program.

## How it is built

A FastAPI server does the orbital work in NumPy and proxies the public feeds. The page propagates the catalog in a web worker, so the globe keeps moving while the math runs. Over 5,000 tests run offline. Diagrams and a module map are in [docs/architecture.md](docs/architecture.md), a dated comparison with other tools in [docs/how-it-compares.md](docs/how-it-compares.md).

## What it is not

Vantage is for learning and research. **Do not use it to decide a manoeuvre.**

- Public elements are kilometres off, by roughly 1 to 3 km more per day in low orbit.
- They carry no covariance, so unless you supply a conjunction message the one used here is a model.
- The decay and manoeuvre models are first-order approximations.

Operators use their own ephemerides, calibrated covariances and validated tools. See [SECURITY.md](SECURITY.md).

## Credits and license

[MIT](LICENSE). Every adapted piece of code and data source is listed in [THIRD_PARTY.md](THIRD_PARTY.md), and some data sources are for non-commercial use only, so read it before you charge for anything.

Parts of this project were adapted from open-source references, each credited in the module docstring: satguard (MIT) for the screening design and covariance realism helpers, orbveil (Apache-2.0) for the CDM XML structure and the exclusion-table design, satvis (MIT) for the worker propagation and PWA setup and gods-eye-view (MIT) for the globe post-processing and camera modes. AGPL and unlicensed projects surveyed in `reference/COMPARISON.md` were used as design references only; no code was copied from them.

To cite it, use [CITATION.cff](CITATION.cff). To help, start with [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md).
