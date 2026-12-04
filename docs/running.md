# Running it

[Back to the README](../README.md)

## Quick Start

```bash
git clone https://github.com/jdardash/vantage.git
cd vantage
python -m venv .venv && source .venv/bin/activate  # .venv\Scripts\activate on Windows
pip install -e ".[dev]"
python -m sda.api
```

Open [localhost:8000](http://localhost:8000). The server starts instantly with a bundled demo catalog, then seeds live data from CelesTrak in the background. Interactive API docs at [localhost:8000/docs](http://localhost:8000/docs).

> PyPI publication is planned; until then, install from source as above.

### Windows launcher

```powershell
.\scripts\launch.ps1            # start the server and open the globe
.\scripts\launch.ps1 -SetKeys   # enter API keys once, then start
.\scripts\launch.ps1 -Status    # which keys are set, and which ones can cost money
.\scripts\launch.ps1 -UseMapKeys  # hand the Cesium ion and Google keys to this one server
.\scripts\launch.ps1 -MoveKeys    # seal map keys an older launcher left as user variables
.\scripts\launch.ps1 -WhatIf    # show the port and the variable names it would use, change nothing
```

The globe and every core feature run with no key at all. The launcher reads optional keys from the Windows user environment (never from a file in the repo), uses a local Ollama model for the agent when one is running, binds the first free port from 8010, and sets `SDA_TLE_CACHE_DIR` so a restart keeps the last good catalog. CelesTrak refuses a repeat download of the same group for two hours, so without that cache a quick restart falls back to the small bundled catalog.

The Cesium ion and Google keys are the exception to the user environment: they are sealed with DPAPI under `%LOCALAPPDATA%\sda\keys` and used only with `-UseMapKeys`. Even then nothing of Cesium's or Google's is drawn until you press its button in the tab the launcher opened; a reload, a share link or the assistant cannot. `SECURITY.md` says what this does not protect against.

Nothing that can bill reaches the server unless you ask for it. A paid key (Anthropic, OpenAI) is saved under a private `SDA_STORED_` name so other tools on the machine do not pick it up, and it is handed to the server only on a run started with `-AllowPaid`; the Google key needs `-UseMapKeys` as well. Without that switch the agent answers from the local model alone, and the launcher's own environment changes are undone when it exits.

### Data imports

The server does not fetch these by itself. Each command downloads its source once and stores it, and until then the panel says so and stays empty.

```bash
python -m sda.cameras import     # public cameras, about 100 MB, no key (launch.ps1 runs this once itself unless -NoCameraImport)
python -m sda.peaks import       # summits and their names, about 1 GB
python -m sda.infra import       # infrastructure and submarine cables
python -m sda.conflict import    # conflict history
python -m sda.airspace import    # airspace
python -m sda.aircraftdb import  # aircraft registrations
```

### Docker

```bash
docker compose up --build
# -> http://localhost:8000
```

### Make Targets

```bash
make dev        # Install with dev dependencies
make test       # Run tests (fail-fast)
make cov        # Coverage report with HTML output
make lint       # ruff + mypy
make serve      # Start FastAPI dev server
make benchmark  # Run propagation benchmark
make docker     # Build and run via Docker
```


## Testing

```bash
pytest tests/ -x --tb=short          # Fast, fail-first
pytest tests/ --cov=src/sda          # With coverage
make lint                            # ruff + mypy
```

| Module | Coverage Target |
| ------ | --------------- |
| propagator | 90% |
| tle_store | 90% |
| conjunction | 85% |
| probability | 85% |
| api | 80% |
| maneuver / decay / montecarlo | 80% |


## Deployment

Kubernetes manifests live in `deploy/` (see `deploy/README.md`). Set `SDA_HOST=0.0.0.0` in containers; the default bind is loopback.

```bash
# Railway
railway login && railway init && railway up

# Fly.io
fly launch && fly deploy
```

The `Dockerfile` includes a container health check. No environment variables are required; the app starts with a bundled demo catalog and seeds live CelesTrak data in the background.
