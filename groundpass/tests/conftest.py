from importlib import resources

import pytest

from groundpass.model import load_mission, load_stations, load_tles


def sample(name):
    return str(resources.files("groundpass") / "data" / name)


@pytest.fixture(scope="session")
def sats():
    return load_tles(sample("sample.tle"))


@pytest.fixture(scope="session")
def stations():
    return load_stations(sample("stations.json"))


@pytest.fixture(scope="session")
def demand(sats):
    return load_mission(sample("mission.json"), [s.name for s in sats])


@pytest.fixture(scope="session")
def window():
    from groundpass.frames import parse_time
    start = parse_time("2026-12-01T12:00:00Z")
    return start, start + 86400.0


@pytest.fixture(scope="session")
def sample_passes(sats, stations, window):
    from groundpass.passes import find_passes
    return find_passes(sats, stations, *window)
