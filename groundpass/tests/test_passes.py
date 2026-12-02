"""Pass detection sanity checks on the bundled synthetic constellation."""
import math

import pytest

from groundpass.model import Station
from groundpass.passes import find_passes, look


def by_name(items, name):
    return next(i for i in items if i.name == name)


def test_low_inclination_satellite_never_seen_from_high_latitude(sats, window):
    # 6 deg inclination at ~640 km: the sub-satellite point never leaves
    # |lat| <= 6 deg and the 0-deg-elevation footprint radius is ~24 deg of arc,
    # so nothing poleward of ~30 deg can ever see it.
    eq = by_name(sats, "SYNTH-EQ-A")
    assert eq.inclination_deg == pytest.approx(6.0)
    north = [Station("HI-LAT", 70.0, 20.0, 0, 0.0), Station("HI-LAT-S", -60.0, -60.0, 0, 0.0)]
    assert find_passes([eq], north, *window) == []
    # ...whereas an equatorial station sees it every orbit (~14.85 orbits/day)
    eqst = Station("EQ", 0.0, 30.0, 0, 10.0)
    n = len(find_passes([eq], [eqst], *window))
    assert 12 <= n <= 16


def test_pass_edges_sit_on_the_mask(sats, stations, sample_passes):
    st = {s.name: s for s in stations}
    sat = {s.name: s for s in sats}
    assert len(sample_passes) > 100
    for p in sample_passes:
        s, g = sat[p.satellite], st[p.station]
        mask = g.min_elevation_deg
        assert p.los > p.aos
        if not p.starts_before_window:
            assert math.degrees(look(s, g, p.aos)[1]) == pytest.approx(mask, abs=0.01)
            assert math.degrees(look(s, g, p.aos - 1.0)[1]) < mask
        if not p.ends_after_window:
            assert math.degrees(look(s, g, p.los)[1]) == pytest.approx(mask, abs=0.01)
            assert math.degrees(look(s, g, p.los + 1.0)[1]) < mask
        mid = 0.5 * (p.aos + p.los)
        assert math.degrees(look(s, g, mid)[1]) >= mask - 1e-6
        assert p.aos <= p.tca <= p.los
        assert p.max_elevation_deg >= mask - 1e-6
        assert p.max_elevation_deg <= 90.0
        # max elevation really is the max: sample the pass densely
        n = 40
        dense = max(math.degrees(look(s, g, p.aos + i * (p.los - p.aos) / n)[1]) for i in range(n + 1))
        assert p.max_elevation_deg >= dense - 0.01


def test_leo_pass_durations_are_physical(sample_passes):
    for p in sample_passes:
        if not (p.starts_before_window or p.ends_after_window):
            # A 500-800 km LEO pass above a >=5 deg mask lasts at most ~16 min.
            assert p.duration < 17 * 60


def test_bisection_result_independent_of_coarse_step(sats, stations, window):
    s = [by_name(sats, "SYNTH-SSO-A"), by_name(sats, "SYNTH-INCL-A")]
    start, _ = window
    end = start + 6 * 3600
    fine = find_passes(s, stations, start, end, step=5.0)
    coarse = find_passes(s, stations, start, end, step=60.0)
    assert len(fine) == len(coarse) > 0
    for a, b in zip(fine, coarse):
        assert (a.satellite, a.station) == (b.satellite, b.station)
        assert a.aos == pytest.approx(b.aos, abs=0.2)
        assert a.los == pytest.approx(b.los, abs=0.2)
        assert a.max_elevation_deg == pytest.approx(b.max_elevation_deg, abs=0.02)


def test_grazing_pass_recovered_with_coarse_step(sats, window):
    # Raise the mask until some passes are very short, then check a 120 s grid
    # still finds the same passes as a 2 s grid.
    s = [by_name(sats, "SYNTH-MID-A")]
    st = [Station("MID", 30.0, 0.0, 0, 50.0)]
    fine = find_passes(s, st, *window, step=2.0)
    coarse = find_passes(s, st, *window, step=120.0)
    assert any(p.duration < 120 for p in fine), "test needs at least one short pass"
    assert [round(p.aos) for p in coarse] == [round(p.aos) for p in fine]


def test_higher_mask_gives_subset_of_shorter_passes(sats, window):
    s = [by_name(sats, "SYNTH-POLAR-A")]
    lo = find_passes(s, [Station("X", 50.0, 10.0, 0, 0.0)], *window)
    hi = find_passes(s, [Station("X", 50.0, 10.0, 0, 20.0)], *window)
    assert 0 < len(hi) < len(lo)
    for p in hi:
        parent = [q for q in lo if q.aos <= p.aos and p.los <= q.los]
        assert len(parent) == 1
        assert parent[0].max_elevation_deg == pytest.approx(p.max_elevation_deg, abs=0.01)


def test_window_clipping_flags(sats, stations, window):
    start, end = window
    ps = find_passes(sats, stations, start, end)
    first = [p for p in ps if p.starts_before_window]
    for p in first:
        assert p.aos == start
    for p in ps:
        assert start <= p.aos < p.los <= end
