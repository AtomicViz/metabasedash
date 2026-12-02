"""Scheduler behaviour and constraint invariants."""
import random

import pytest

from groundpass.model import Demand, Downtime, Station
from groundpass.passes import Pass
from groundpass.scheduler import Config, Scheduler, build_candidates, schedule, subtract, union_length, validate

DAY = 86400.0


def P(sat, st, a, b, el=45.0):
    return Pass(sat, st, a, b, (a + b) / 2, el, 0.0, 180.0)


def S(name, antennas=1, downtime=()):
    return Station(name, 10.0, 10.0, 0, 5.0, antennas, [Downtime(a, b, "test") for a, b in downtime])


def check_invariants(res):
    """Independent re-statement of the hard constraints (not reusing validate)."""
    cfg = res.config
    st = {s.name: s for s in res.stations}
    for c in res.contacts:
        assert c.end - c.start >= cfg.min_contact - 1e-6
        assert any(p.satellite == c.satellite and p.station == c.station and p.aos <= c.start
                   and c.end <= p.los for p in res.passes)
        for w in st[c.station].downtime:
            assert c.end <= w.start or c.start >= w.end, "contact overlaps downtime"
        assert c.antenna in st[c.station].antenna_ids
    for a in res.contacts:
        for b in res.contacts:
            if a is b:
                continue
            if a.antenna == b.antenna:
                assert a.end + cfg.setup_gap <= b.start or b.end + cfg.setup_gap <= a.start, "antenna gap"
            if a.satellite == b.satellite:
                assert a.end <= b.start or b.end <= a.start, "satellite double-booked"


# ---------------------------------------------------------------- helpers

def test_interval_helpers():
    assert subtract((0, 10), [(2, 3), (5, 7)]) == [(0, 2), (3, 5), (7, 10)]
    assert subtract((0, 10), [(-5, 20)]) == []
    assert subtract((0, 10), [(10, 12)]) == [(0, 10)]
    assert union_length([(0, 5), (3, 8), (10, 11)]) == 9


# ---------------------------------------------------------------- targeted behaviour

def test_one_satellite_per_antenna_and_second_antenna_used():
    passes = [P("A", "G", 0, 600), P("B", "G", 0, 600)]
    dem = {"A": Demand(1, 10), "B": Demand(1, 10)}
    one = schedule(passes, [S("G")], dem, 0, DAY, 60, 0)
    assert len(one.contacts) == 1
    two = schedule(passes, [S("G", antennas=2)], dem, 0, DAY, 60, 0)
    assert len(two.contacts) == 2
    assert {c.antenna for c in two.contacts} == {"G/A1", "G/A2"}
    assert not two.unmet
    check_invariants(one)
    check_invariants(two)


def test_setup_gap_is_honoured():
    passes = [P("A", "G", 0, 600), P("B", "G", 600, 1200)]
    dem = {"A": Demand(1, 5), "B": Demand(1, 5)}
    res = schedule(passes, [S("G")], dem, 0, DAY, 60, 300)
    a = next(c for c in res.contacts if c.satellite == "A")
    b = next(c for c in res.contacts if c.satellite == "B")
    assert b.start - a.end >= 300
    check_invariants(res)


def test_downtime_splits_a_pass_and_is_never_used():
    passes = [P("A", "G", 0, 1200)]
    res = schedule(passes, [S("G", downtime=[(300, 900)])], {"A": Demand(1, 20)}, 0, DAY, 60, 0)
    check_invariants(res)
    assert sum(c.end - c.start for c in res.contacts) == pytest.approx(600)
    assert res.unmet and res.unmet[0].reason == "station_downtime"


def test_min_contact_filters_short_windows():
    passes = [P("A", "G", 0, 100), P("A", "G", 5000, 5090)]
    res = schedule(passes, [S("G")], {"A": Demand(1, 3)}, 0, DAY, 120, 0)
    assert res.contacts == []
    assert res.unmet[0].reason == "min_contact_duration"


def test_satellite_not_booked_on_two_stations_at_once():
    passes = [P("A", "G1", 0, 600), P("A", "G2", 0, 600)]
    res = schedule(passes, [S("G1"), S("G2")], {"A": Demand(1, 20)}, 0, DAY, 60, 0)
    check_invariants(res)
    assert sum(c.end - c.start for c in res.contacts) == pytest.approx(600)
    assert res.unmet[0].reason == "insufficient_visibility"


def test_priority_wins_and_contention_is_reported():
    passes = [P("HI", "G", 0, 600), P("LO", "G", 0, 600)]
    res = schedule(passes, [S("G")], {"HI": Demand(1, 10), "LO": Demand(2, 10)}, 0, DAY, 60, 0)
    assert [c.satellite for c in res.contacts] == ["HI"]
    (u,) = res.unmet
    assert u.satellite == "LO" and u.reason == "antenna_contention" and "HI" in u.detail


def test_no_visibility_reason():
    res = schedule([P("A", "G", 0, 600)], [S("G")], {"A": Demand(1, 5), "B": Demand(1, 5)}, 0, DAY, 60, 0)
    (u,) = res.unmet
    assert u.satellite == "B" and u.reason == "no_visibility"


def test_contacts_trimmed_to_demand_and_centred_on_max_elevation():
    passes = [Pass("A", "G", 0, 900, 300, 80.0, 0, 0)]
    res = schedule(passes, [S("G")], {"A": Demand(1, 4)}, 0, DAY, 60, 0)
    (c,) = res.contacts
    assert c.end - c.start == 240
    assert c.start <= 300 <= c.end


def test_repair_pass_fixes_greedy_mistake():
    # Same priority. Greedy gives B the only window A can use (B's window
    # has the higher elevation); the repair pass moves B to its other window.
    passes = [
        P("A", "G", 0, 600, el=30),
        P("B", "G", 0, 600, el=80),
        P("B", "G", 3000, 3600, el=20),
    ]
    dem = {"A": Demand(1, 10), "B": Demand(1, 10)}
    stations = [S("G")]
    cfg = Config(0, DAY, 60, 0)
    sch = Scheduler(stations, dem, cfg, build_candidates(passes, stations, cfg))
    sch.greedy([("B", 0), ("A", 0)])
    assert sch.deficit("A", 0) > 0  # greedy alone fails A
    res = schedule(passes, stations, dem, 0, DAY, 60, 0)
    assert res.repairs >= 1
    assert res.unmet == []
    check_invariants(res)


def test_sample_schedule_is_valid(sample_passes, stations, demand, window):
    res = schedule(sample_passes, stations, demand, *window, 180, 300)
    assert validate(res) == []
    check_invariants(res)
    assert len(res.contacts) > 50
    for u in res.unmet:
        assert u.reason in {"no_visibility", "insufficient_visibility", "station_downtime",
                            "min_contact_duration", "antenna_contention"}


# ---------------------------------------------------------------- property-style

def random_problem(rng: random.Random):
    n_st = rng.randint(1, 4)
    stations = []
    for i in range(n_st):
        dts = []
        for _ in range(rng.randint(0, 2)):
            a = rng.uniform(0, 2 * DAY)
            dts.append((a, a + rng.uniform(600, 4 * 3600)))
        stations.append(S(f"G{i}", antennas=rng.randint(1, 2), downtime=dts))
    sats = [f"S{i}" for i in range(rng.randint(1, 7))]
    passes = []
    for s in sats:
        for st in stations:
            t = rng.uniform(0, 3000)
            while t < 2 * DAY:
                dur = rng.uniform(30, 900)
                if t + dur < 2 * DAY:
                    passes.append(Pass(s, st.name, t, t + dur, t + rng.uniform(0, dur), rng.uniform(5, 90), 0, 0))
                t += rng.uniform(1500, 9000)
    demand = {s: Demand(rng.randint(1, 3), rng.choice([0, 10, 30, 60, 120, 240])) for s in sats}
    return passes, stations, demand, rng.choice([30, 60, 120, 300]), rng.choice([0, 60, 300, 600])


@pytest.mark.parametrize("seed", range(60))
def test_randomized_invariants(seed):
    rng = random.Random(seed)
    passes, stations, demand, min_c, gap = random_problem(rng)
    res = schedule(passes, stations, demand, 0, 2 * DAY, min_c, gap)
    assert validate(res) == []
    check_invariants(res)
    # every shortfall is explained; nothing reported as unmet when it was met
    for s in demand:
        for d in range(2):
            short = res.required_seconds(s, d) - res.scheduled_seconds(s, d)
            listed = [u for u in res.unmet if u.satellite == s and u.day == d]
            assert bool(listed) == (short > 1.0)


@pytest.mark.parametrize("seed", range(30))
def test_repair_never_makes_anyone_worse(seed):
    passes, stations, demand, min_c, gap = random_problem(random.Random(1000 + seed))
    cfg = Config(0, 2 * DAY, min_c, gap)
    sch = Scheduler(stations, demand, cfg, build_candidates(passes, stations, cfg))
    pairs = [(s, d) for s in demand for d in range(cfg.n_days)]
    for tier in sorted({dm.priority for dm in demand.values()}):
        sch.greedy([p for p in pairs if demand[p[0]].priority == tier])
    before = {p: sch.deficit(*p) for p in pairs}
    sch.repair(pairs)
    for p in pairs:
        assert sch.deficit(*p) <= before[p] + 1e-6
