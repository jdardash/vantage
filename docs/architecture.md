# Architecture

[Back to the README](../README.md)

## Architecture

```mermaid
graph TB
    subgraph Data Sources
        CEL[CelesTrak TLE Feed]
        NOAA[NOAA Space Weather]
    end

    subgraph FastAPI Service
        API[REST API - see API Reference]
        WS[WebSocket /ws/positions]
        DASH[Dashboard UI]
    end

    subgraph Core Engine
        TLE[TLE Store<br/>In-memory catalog<br/>Freshness tracking]
        SGP4[SGP4 Propagator<br/>WGS72 - ECI frame<br/>Vectorized NumPy]
        CONJ[Conjunction Pipeline<br/>Shell prefilter + spatial index<br/>Coarse 60s to Fine 1s]
        PC[Collision Probability<br/>Foster - Chan - Alfano - MC<br/>Usage checks, CARA harness]
    end

    subgraph Advanced Analysis
        MAN[Maneuver Planning<br/>Along/Cross/Radial dV]
        MC[Monte Carlo<br/>Position perturbations]
        DEC[Decay Estimation<br/>Atmospheric drag]
        CDM[CDM KVN + XML<br/>CCSDS 508.0-B-1]
        PASS[Passes + Sensors<br/>Look angles, coverage]
        BRK[Breakup + History<br/>EVOLVE 4.0, replay]
        AGENT[Agent + MCP<br/>Typed tools over the API]
    end

    subgraph Visualization
        PLOT[Plotly 3D<br/>Earth - Orbits - Markers]
        CES[CesiumJS Globe<br/>CRT - NVG - FLIR]
    end

    CEL -->|async httpx| TLE
    NOAA -->|F10.7| DEC
    TLE --> SGP4
    SGP4 --> CONJ
    CONJ --> PC
    CONJ --> MAN
    CONJ --> MC
    CONJ --> CDM
    SGP4 --> PASS
    SGP4 --> BRK
    API --> AGENT
    SGP4 --> PLOT
    SGP4 --> CES
    API --> CONJ
    API --> MAN
    API --> MC
    API --> DEC
    API --> TLE
    WS --> SGP4
    DASH --> API
```

### Module Map

| Module | Purpose |
| ------ | ------- |
| `propagator.py` | SGP4 wrapper: `(jd, fr)` Julian date handling, ECI propagation, vectorized NumPy mode |
| `conjunction.py` | Two-phase detection pipeline, risk classification, event history |
| `probability.py` | 2D Pc: encounter-plane projection, Bessel I0 integration, TLE-age sigma scaling, full-covariance Foster/Chan/Monte-Carlo methods |
| `validation.py` | Cross-method Pc validation suite (`python -m sda.validation`) |
| `cara.py` | NASA CARA reference harness over the vendored CDMs and Alfano cases (`python -m sda.cara`) |
| `screening.py` | Shell prefilter, spatial index, vectorized catalog propagation, regime survey, formation exclusions, composite risk score |
| `tle_store.py` | In-memory TLE catalog, 2/3-line parser, freshness tracking |
| `maneuver.py` | Orbital elements extraction, along/cross/radial delta-V options |
| `montecarlo.py` | Gaussian position-noise miss-distance distributions |
| `decay.py` | Atmospheric density model, F10.7 scaling, lifetime estimation |
| `cdm.py` | CCSDS 508.0-B-1 CDM generation, KVN and XML parsing, and Pc from real covariances |
| `passes.py` / `sensors.py` | Observer look angles, pass prediction, sensor network, coverage, fences, DOP |
| `breakup.py` / `rv2tle.py` | NASA Standard Breakup Model, Gabbard data, state-vector to TLE fitter |
| `tle_history.py` / `replay.py` | Epoch-keyed TLE archive, maneuver detection, historical replay |
| `spacetrack.py` / `alerts.py` / `report.py` / `fleet.py` / `doctor.py` | Space-Track client, alert rules, PDF reports, fleet screening, self-check |
| `ratelimit.py` | Token-bucket limiter used by the API middleware |
| `llm.py` / `agent.py` / `mcp_server.py` | Provider chain, typed tool loop, MCP stdio server |
| `constants.py` | Shared WGS72 physical constants (matching SGP4 internals) |
| `visualization.py` | Plotly 3D Earth, orbit traces, screening volumes |
| `routes/` | FastAPI routers: satellites, conjunctions, analysis, system, worldview, pc, passes, history, ops, agent |
| `templates/` | Dashboard and CesiumJS WorldView HTML plus `static/` (SGP4 worker, styles, layers, PWA files) |
| `models.py` | Pydantic data models (TLERecord, StateVector, ConjunctionEvent, ...) |
| `api.py` | App assembly, lifespan, CelesTrak/NOAA background tasks |


## Tech Stack

| Component | Library | Purpose |
| --------- | ------- | ------- |
| Propagation | **sgp4** | NORAD SGP4/SDP4 (WGS72 gravity) |
| Numerics | **NumPy** | Vectorized orbital computations |
| API | **FastAPI** + **Uvicorn** | Async REST + WebSocket |
| Validation | **Pydantic** | Data models + serialization |
| HTTP Client | **httpx** | Async CelesTrak/NOAA integration |
| 3D Viz | **Plotly** | Interactive orbit visualization |
| Globe | **CesiumJS** (CDN) | WorldView globe, worker-side SGP4 via satellite.js |
| Optional | **scipy** (`[screening]`), **fpdf2** (`[reports]`) | KD-tree screening index, PDF reports; both degrade cleanly when absent |
