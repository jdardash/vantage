"""Session-wide test setup: the repo root on sys.path, and no network.

`scripts/` is not part of the installed package (only `src/sda` is), so a test
that exercises a build script cannot import it without the repo root on the
path. pytest imports conftest before collecting any test module, which is what
lets those tests keep their imports at the top of the file.

The network guard is installed at import for the same reason: it has to be in
place before the first test module pulls in the app. Several tests run the real
app lifespan, whose background task asks CelesTrak for every group and NOAA for
the solar flux. Until this guard existed one run of
tests/test_build_static_demo.py alone made 139 requests to celestrak.org, and
CelesTrak blocks an address that repeats a download inside its two-hour window.
Every lookup of a name that is not this machine is now refused before a DNS
query or a connection is made, so the lifespan's fetch fails the way it does on
a machine with no network and the bundled catalog is used. A test that needs an
upstream reply supplies a fake client, as tests/test_api_lifecycle.py does.

Names are refused at lookup and literal addresses at connect. A literal
address reached through the asyncio proactor loop on Windows does not pass
through socket.connect; nothing in this project connects by literal address.
"""

from __future__ import annotations

import socket
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


#: Hosts a test reached for and was refused, in order. Read it when a test
#: behaves as if it were offline and you want to know what it asked for.
REFUSED_HOSTS: list[str] = []

# "testserver" is the host name Starlette's TestClient puts in its URLs.
_LOCAL_NAMES = frozenset({"localhost", "testserver", "::1", "0.0.0.0", ""})
_real_getaddrinfo = socket.getaddrinfo
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _host_name(host: object) -> str:
    """The host as text. asyncio hands getaddrinfo the name as bytes."""
    if host is None:
        return ""
    return host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)


def _is_local(name: str) -> bool:
    return name in _LOCAL_NAMES or name.startswith("127.")


def _guarded_getaddrinfo(host, *args, **kwargs):
    name = _host_name(host)
    if _is_local(name):
        return _real_getaddrinfo(host, *args, **kwargs)
    REFUSED_HOSTS.append(name)
    raise socket.gaierror(11001, f"tests are offline: lookup of {name!r} refused")


def _guarded_connect(self, address):
    if isinstance(address, tuple):
        name = _host_name(address[0])
        if not _is_local(name):
            REFUSED_HOSTS.append(name)
            raise ConnectionRefusedError(f"tests are offline: connect to {name!r} refused")
    return _real_connect(self, address)


def _guarded_connect_ex(self, address):
    if isinstance(address, tuple):
        name = _host_name(address[0])
        if not _is_local(name):
            REFUSED_HOSTS.append(name)
            return 10061  # WSAECONNREFUSED
    return _real_connect_ex(self, address)


socket.getaddrinfo = _guarded_getaddrinfo  # type: ignore[assignment]
socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign]


@pytest.fixture(autouse=True)
def _celestrak_memory_starts_empty() -> None:
    """The app remembers which CelesTrak groups it asked for and keeps their text.
    Each test starts the way a new process does, or one test's fake download
    would rest the next test's groups."""
    api = sys.modules.get("sda.api")
    if api is not None:
        api._forget_celestrak()


@pytest.fixture(autouse=True)
def _no_real_tle_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """Several tests run the real app lifespan, which loads SDA_TLE_CACHE_DIR
    when it is set. A developer's cache must never leak into a test catalog."""
    monkeypatch.delenv("SDA_TLE_CACHE_DIR", raising=False)


@pytest.fixture(autouse=True)
def _no_automatic_live_screen(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that runs the real lifespan would start a whole-catalog conjunction screen
    in a thread after the first refresh pass. Tests that want the live screen install one."""
    monkeypatch.setenv("SDA_LIVE_SCREEN", "0")


@pytest.fixture(autouse=True)
def _no_real_satcat_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The app lifespan loads the SATCAT cache from SDA_SATCAT_DIR (default the user
    cache dir). Tests read an empty scratch directory instead of a developer's copy."""
    monkeypatch.setenv("SDA_SATCAT_DIR", str(tmp_path_factory.getbasetemp() / "satcat-empty"))


@pytest.fixture(autouse=True)
def _no_real_peak_catalog(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The peaks routes open peaks.sqlite under SDA_PEAK_DIR (default the user cache
    dir, 1.2 GB once imported). Tests see an empty scratch directory unless a test
    points the variable somewhere itself."""
    monkeypatch.setenv("SDA_PEAK_DIR", str(tmp_path_factory.getbasetemp() / "peaks-empty"))


@pytest.fixture(autouse=True)
def _no_real_sanctions_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The sanctions routes read the OFAC and UK lists cached under SDA_SANCTIONS_DIR
    (default the user cache dir). Tests see an empty scratch directory instead."""
    monkeypatch.setenv("SDA_SANCTIONS_DIR",
                       str(tmp_path_factory.getbasetemp() / "sanctions-empty"))


@pytest.fixture(autouse=True)
def _no_real_intel_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Country intel keeps the Natural Earth borders under SDA_INTEL_DIR (default the
    user cache dir). Tests see an empty scratch directory instead."""
    monkeypatch.setenv("SDA_INTEL_DIR", str(tmp_path_factory.getbasetemp() / "intel-empty"))


@pytest.fixture(autouse=True)
def _no_real_snow_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """California snow keeps per-day SNODAS samples under SDA_SNOW_DIR (default the
    user cache dir). Tests see an empty scratch directory instead."""
    monkeypatch.setenv("SDA_SNOW_DIR", str(tmp_path_factory.getbasetemp() / "snow-empty"))


@pytest.fixture(autouse=True)
def _no_real_infra_catalog(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The infrastructure routes open infra.sqlite and the cable cache under
    SDA_INFRA_DIR (default the user cache dir). Tests see an empty scratch directory."""
    monkeypatch.setenv("SDA_INFRA_DIR", str(tmp_path_factory.getbasetemp() / "infra-empty"))


@pytest.fixture(autouse=True)
def _no_real_conflict_store(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The conflict layer keeps its caches and the 230 MB UCDP store under
    SDA_CONFLICT_DIR (default the user cache dir). Tests see an empty scratch
    directory and start with no cached answers or open store."""
    from sda import conflict as cf

    monkeypatch.setenv("SDA_CONFLICT_DIR", str(tmp_path_factory.getbasetemp() / "conflict-empty"))
    cf.clear_caches()
    cf.reset_store()


@pytest.fixture(autouse=True)
def _fresh_aviation_state() -> None:
    """sda.aviation keeps a daily adsb.lol budget and lookup caches in module state,
    read by the aviation and search routes. Each test starts from a clean slate."""
    from sda import aviation

    aviation.reset_state()
