"""Contact scheduler.

Problem
-------
Given candidate passes, pick contacts (a satellite, an antenna, a time span)
so that

* an antenna tracks at most one satellite at a time, and consecutive
  contacts on the same antenna are separated by at least ``setup_gap`` s
  (slew, reconfiguration, pre-pass checks);
* a satellite talks to at most one station at a time;
* no contact touches a station downtime window;
* every contact lasts at least ``min_contact`` s and lies inside a pass;
* each satellite gets ``required_minutes_per_day`` per 24 h planning day,
  with lower priority numbers (1 = most important) served first.

Algorithm (priority greedy + repair)
------------------------------------
1. Candidate windows = passes minus station downtime, keeping only pieces at
   least ``min_contact`` long.
2. Greedy, one priority tier at a time (1 first). Within a tier, repeatedly
   take the (satellite, day) with the largest fractional shortfall and give
   it its single best placement: over all its candidate windows that day and
   all antennas at that station, the longest free stretch (after removing
   time already used on the antenna, padded by the setup gap, and time the
   satellite is already in contact elsewhere). The contact is trimmed to the
   remaining shortfall (but never below ``min_contact``) and centred on the
   time of maximum elevation where possible, so the antenna stays free for
   others and the link is taken at its best geometry. Ties on length go to
   the window furthest (up to 6 h) from the satellite's existing contacts,
   then to the higher-elevation pass, so contacts spread through the day. A (satellite, day)
   with no feasible placement is retired.
3. Repair. For every (satellite, day) still short, try each of its blocked
   windows: remove the contacts that block it, place this satellite, then
   re-run the greedy for every satellite that was bumped. Keep the change
   only if this satellite's shortfall drops and no bumped satellite ends up
   worse off than before (a Pareto improvement); otherwise roll back.
4. Explain any shortfall that remains (see ``explain_unmet``).

This is a heuristic. It is fast and its decisions are easy to explain, but
it is not guaranteed optimal; see README for the known gaps.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import frames
from .model import Demand, Station
from .passes import Pass

EPS = 1e-6
DAY = 86400.0


# ---------------------------------------------------------------- interval helpers

def subtract(window: tuple[float, float], blocks) -> list[tuple[float, float]]:
    """``window`` minus the union of ``blocks``; returns sorted pieces."""
    pieces = [window]
    for bs, be in blocks:
        nxt = []
        for s, e in pieces:
            if be <= s or bs >= e:
                nxt.append((s, e))
                continue
            if bs > s:
                nxt.append((s, bs))
            if be < e:
                nxt.append((be, e))
        pieces = nxt
        if not pieces:
            break
    return sorted(pieces)


def union_length(intervals) -> float:
    total = 0.0
    cur_s = cur_e = None
    for s, e in sorted(intervals):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += cur_e - cur_s
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        total += cur_e - cur_s
    return total


# ---------------------------------------------------------------- data

@dataclass
class Candidate:
    satellite: str
    station: str
    start: float
    end: float
    tca: float
    max_elevation_deg: float
    day: int


@dataclass
class Contact:
    satellite: str
    station: str
    antenna: str
    start: float
    end: float
    max_elevation_deg: float
    day: int

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict:
        return {
            "satellite": self.satellite,
            "station": self.station,
            "antenna": self.antenna,
            "start": frames.iso(self.start),
            "end": frames.iso(self.end),
            "duration_min": round(self.duration / 60.0, 2),
            "pass_max_elevation_deg": round(self.max_elevation_deg, 1),
            "day": self.day,
        }


@dataclass
class Unmet:
    satellite: str
    day: int
    required_min: float
    scheduled_min: float
    reason: str
    detail: str

    @property
    def shortfall_min(self) -> float:
        return max(0.0, self.required_min - self.scheduled_min)

    def to_dict(self) -> dict:
        return {
            "satellite": self.satellite,
            "day": self.day,
            "required_min": round(self.required_min, 1),
            "scheduled_min": round(self.scheduled_min, 1),
            "shortfall_min": round(self.shortfall_min, 1),
            "reason": self.reason,
            "detail": self.detail,
        }


@dataclass
class Config:
    start: float
    end: float
    min_contact: float = 120.0
    setup_gap: float = 300.0

    def day_of(self, t: float) -> int:
        return int((t - self.start) // DAY)

    @property
    def n_days(self) -> int:
        return max(1, int(math.ceil((self.end - self.start) / DAY - EPS)))

    def day_fraction(self, d: int) -> float:
        """Length of planning day d as a fraction of 24 h (last day may be partial)."""
        s = self.start + d * DAY
        return max(0.0, min(self.end, s + DAY) - s) / DAY


@dataclass
class ScheduleResult:
    config: Config
    stations: list[Station]
    satellites: list[str]
    demand: dict[str, Demand]
    passes: list[Pass]
    candidates: list[Candidate]
    contacts: list[Contact] = field(default_factory=list)
    unmet: list[Unmet] = field(default_factory=list)
    repairs: int = 0

    # -------- derived metrics
    def required_seconds(self, sat: str, day: int) -> float:
        return self.demand[sat].required_minutes_per_day * 60.0 * self.config.day_fraction(day)

    def scheduled_seconds(self, sat: str, day: int | None = None) -> float:
        return sum(c.duration for c in self.contacts if c.satellite == sat and (day is None or c.day == day))

    def max_gap_hours(self, sat: str) -> float:
        """Longest stretch inside the planning window with no contact for ``sat``."""
        cs = sorted((c.start, c.end) for c in self.contacts if c.satellite == sat)
        prev = self.config.start
        gap = 0.0
        for s, e in cs:
            gap = max(gap, s - prev)
            prev = max(prev, e)
        gap = max(gap, self.config.end - prev)
        return gap / 3600.0

    def visible_seconds(self, sat: str) -> float:
        return union_length([(p.aos, p.los) for p in self.passes if p.satellite == sat])

    def antenna_utilisation(self) -> dict[str, float]:
        span = self.config.end - self.config.start
        out = {}
        for st in self.stations:
            for a in st.antenna_ids:
                out[a] = sum(c.duration for c in self.contacts if c.antenna == a) / span
        return out

    def satellite_summary(self) -> list[dict]:
        rows = []
        for sat in self.satellites:
            req = sum(self.required_seconds(sat, d) for d in range(self.config.n_days))
            sch = self.scheduled_seconds(sat)
            rows.append(
                {
                    "satellite": sat,
                    "priority": self.demand[sat].priority,
                    "required_min": round(req / 60.0, 1),
                    "scheduled_min": round(sch / 60.0, 1),
                    "met": sch + EPS >= req - 1.0,
                    "contacts": sum(1 for c in self.contacts if c.satellite == sat),
                    "visible_min": round(self.visible_seconds(sat) / 60.0, 1),
                    "max_gap_h": round(self.max_gap_hours(sat), 2),
                }
            )
        return rows

    def to_dict(self) -> dict:
        return {
            "window": {"start": frames.iso(self.config.start), "end": frames.iso(self.config.end)},
            "parameters": {
                "min_contact_s": self.config.min_contact,
                "setup_gap_s": self.config.setup_gap,
                "planning_days": self.config.n_days,
            },
            "stations": [
                {"name": s.name, "antennas": s.antenna_ids,
                 "downtime": [{"start": frames.iso(d.start), "end": frames.iso(d.end), "reason": d.reason}
                              for d in s.downtime]}
                for s in self.stations
            ],
            "contacts": [c.to_dict() for c in sorted(self.contacts, key=lambda c: (c.start, c.antenna))],
            "satellites": self.satellite_summary(),
            "antenna_utilisation_pct": {k: round(v * 100, 1) for k, v in self.antenna_utilisation().items()},
            "unmet": [u.to_dict() for u in self.unmet],
            "repair_moves_accepted": self.repairs,
            "constraint_violations": validate(self),
        }


# ---------------------------------------------------------------- scheduler

class _State:
    def __init__(self):
        self.by_antenna: dict[str, list[Contact]] = {}
        self.by_sat: dict[str, list[Contact]] = {}

    def add(self, c: Contact):
        self.by_antenna.setdefault(c.antenna, []).append(c)
        self.by_sat.setdefault(c.satellite, []).append(c)

    def remove(self, c: Contact):
        self.by_antenna[c.antenna].remove(c)
        self.by_sat[c.satellite].remove(c)

    def all(self) -> list[Contact]:
        return [c for cs in self.by_antenna.values() for c in cs]


def build_candidates(passes: list[Pass], stations: list[Station], cfg: Config) -> list[Candidate]:
    by_name = {s.name: s for s in stations}
    out = []
    for p in passes:
        st = by_name[p.station]
        pieces = subtract((p.aos, p.los), [(d.start, d.end) for d in st.downtime])
        for s, e in pieces:
            s, e = math.ceil(s), math.floor(e)
            if e - s + EPS >= cfg.min_contact:
                out.append(Candidate(p.satellite, p.station, s, e, min(max(p.tca, s), e), p.max_elevation_deg, cfg.day_of(s)))
    return out


class Scheduler:
    def __init__(self, stations, demand, cfg: Config, candidates: list[Candidate]):
        self.stations = {s.name: s for s in stations}
        self.demand = demand
        self.cfg = cfg
        self.cands: dict[tuple[str, int], list[Candidate]] = {}
        for c in candidates:
            self.cands.setdefault((c.satellite, c.day), []).append(c)
        self.state = _State()

    # ---- bookkeeping
    def required(self, sat, day) -> float:
        return self.demand[sat].required_minutes_per_day * 60.0 * self.cfg.day_fraction(day)

    def got(self, sat, day) -> float:
        return sum(c.duration for c in self.state.by_sat.get(sat, []) if c.day == day)

    def deficit(self, sat, day) -> float:
        return max(0.0, self.required(sat, day) - self.got(sat, day))

    # ---- placement
    def _free(self, cand: Candidate, antenna: str) -> list[tuple[float, float]]:
        g = self.cfg.setup_gap
        blocks = [(c.start - g, c.end + g) for c in self.state.by_antenna.get(antenna, [])]
        blocks += [(c.start, c.end) for c in self.state.by_sat.get(cand.satellite, [])]
        return subtract((cand.start, cand.end), blocks)

    def _place_in(self, cand: Candidate, antenna: str, want: float):
        """Best contact for ``cand`` on ``antenna`` of at most ``want`` seconds, or None."""
        best = None
        mn = self.cfg.min_contact
        for s, e in self._free(cand, antenna):
            s, e = math.ceil(s), math.floor(e)
            length = e - s
            if length + EPS < mn:
                continue
            take = min(length, max(mn, math.ceil(want)))
            cs = cand.tca - take / 2.0
            cs = math.floor(min(max(cs, s), e - take))
            # Prefer: longer contact, then spread in time from this satellite's
            # other contacts (capped at 6 h, in 30 min steps), then elevation.
            own = self.state.by_sat.get(cand.satellite, [])
            sep = min([abs(cs - o.start) for o in own] + [6 * 3600.0])
            score = (take, int(sep // 1800), cand.max_elevation_deg)
            if best is None or score > best[0]:
                best = (score, Contact(cand.satellite, cand.station, antenna, cs, cs + take, cand.max_elevation_deg, cand.day))
        return best

    def best_placement(self, sat, day, want, only=None):
        best = None
        for cand in self.cands.get((sat, day), []):
            if only is not None and cand is not only[0]:
                continue
            ants = self.stations[cand.station].antenna_ids if only is None else [only[1]]
            for a in ants:
                r = self._place_in(cand, a, want)
                if r and (best is None or r[0] > best[0]):
                    best = r
        return best[1] if best else None

    def greedy(self, pairs):
        """Fill the given (sat, day) pairs, largest fractional shortfall first."""
        live = {p for p in pairs if self.deficit(*p) > EPS}
        while live:
            sat, day = max(live, key=lambda p: (self.deficit(*p) / max(self.required(*p), EPS), p))
            c = self.best_placement(sat, day, self.deficit(sat, day))
            if c is None:
                live.discard((sat, day))
                continue
            self.state.add(c)
            if self.deficit(sat, day) <= EPS:
                live.discard((sat, day))

    def run(self):
        pairs = [(s, d) for s in self.demand for d in range(self.cfg.n_days)]
        for tier in sorted({dm.priority for dm in self.demand.values()}):
            self.greedy([p for p in pairs if self.demand[p[0]].priority == tier])
        return self.repair(pairs)

    def _blockers(self, cand: Candidate, antenna: str, sat: str) -> list[Contact]:
        g = self.cfg.setup_gap
        out = [c for c in self.state.by_antenna.get(antenna, [])
               if c.start - g < cand.end and c.end + g > cand.start and c.satellite != sat]
        return out

    def repair(self, pairs, max_rounds: int = 3) -> int:
        accepted = 0
        order = sorted(pairs, key=lambda p: (self.demand[p[0]].priority, p))
        for _ in range(max_rounds):
            changed = False
            for sat, day in order:
                if self.deficit(sat, day) <= EPS:
                    continue
                for cand in sorted(self.cands.get((sat, day), []), key=lambda c: -c.max_elevation_deg):
                    if self.deficit(sat, day) <= EPS:
                        break
                    for ant in self.stations[cand.station].antenna_ids:
                        blockers = self._blockers(cand, ant, sat)
                        if not blockers:
                            continue
                        if self._try_bump(sat, day, cand, ant, blockers):
                            accepted += 1
                            changed = True
                            break
            if not changed:
                break
        return accepted

    def _try_bump(self, sat, day, cand, ant, blockers) -> bool:
        before = {(c.satellite, c.day): self.deficit(c.satellite, c.day) for c in blockers}
        before[(sat, day)] = self.deficit(sat, day)
        saved = ({k: list(v) for k, v in self.state.by_antenna.items()},
                 {k: list(v) for k, v in self.state.by_sat.items()})
        for c in blockers:
            self.state.remove(c)
        new = self.best_placement(sat, day, self.deficit(sat, day), only=(cand, ant))
        if new is not None:
            self.state.add(new)
            self.greedy([k for k in before if k != (sat, day)])
            ok = self.deficit(sat, day) < before[(sat, day)] - 1.0 and all(
                self.deficit(*k) <= v + EPS for k, v in before.items() if k != (sat, day)
            )
            if ok:
                return True
        self.state.by_antenna, self.state.by_sat = saved
        return False


# ---------------------------------------------------------------- explanation

def explain_unmet(res: ScheduleResult) -> list[Unmet]:
    """Classify every remaining shortfall by its first binding cause."""
    out = []
    cfg = res.config
    for sat in res.satellites:
        for d in range(cfg.n_days):
            req = res.required_seconds(sat, d)
            got = res.scheduled_seconds(sat, d)
            if req <= EPS or got + 1.0 >= req:
                continue
            ps = [p for p in res.passes if p.satellite == sat and cfg.day_of(p.aos) == d]
            visible = union_length([(p.aos, p.los) for p in ps])
            cands = [c for c in res.candidates if c.satellite == sat and c.day == d]
            after_down = union_length(
                [iv for p in ps for iv in subtract(
                    (p.aos, p.los),
                    [(w.start, w.end) for s in res.stations if s.name == p.station for w in s.downtime])]
            )
            usable = union_length([(c.start, c.end) for c in cands])
            if not ps:
                reason, detail = "no_visibility", "no pass above any station's elevation mask in this day"
            elif visible < req:
                reason = "insufficient_visibility"
                detail = f"only {visible / 60:.1f} min above the mask across all stations"
            elif after_down < req:
                reason = "station_downtime"
                detail = f"downtime leaves {after_down / 60:.1f} of {visible / 60:.1f} visible min"
            elif usable < req:
                reason = "min_contact_duration"
                detail = (f"{after_down / 60:.1f} min visible outside downtime, but only {usable / 60:.1f} min "
                          f"is in windows of >= {cfg.min_contact / 60:g} min")
            else:
                rivals = set()
                for cand in cands:
                    g = cfg.setup_gap
                    for c in res.contacts:
                        if (c.station == cand.station and c.satellite != sat
                                and c.start - g < cand.end and c.end + g > cand.start):
                            rivals.add(c.satellite)
                names = ", ".join(sorted(rivals)) or "own concurrent contacts"
                reason = "antenna_contention"
                detail = f"{usable / 60:.1f} usable min, but antennas were taken by: {names}"
            out.append(Unmet(sat, d, req / 60.0, got / 60.0, reason, detail))
    return out


# ---------------------------------------------------------------- invariants

def validate(res: ScheduleResult) -> list[str]:
    """Check every hard constraint. Returns human-readable violations (empty = OK)."""
    v = []
    cfg = res.config
    stations = {s.name: s for s in res.stations}
    by_ant: dict[str, list[Contact]] = {}
    by_sat: dict[str, list[Contact]] = {}
    for c in res.contacts:
        by_ant.setdefault(c.antenna, []).append(c)
        by_sat.setdefault(c.satellite, []).append(c)
        if c.duration + EPS < cfg.min_contact:
            v.append(f"{c.satellite}@{c.antenna} {frames.iso(c.start)}: shorter than min contact")
        st = stations[c.station]
        if c.antenna not in st.antenna_ids:
            v.append(f"{c.antenna} is not an antenna of {c.station}")
        for w in st.downtime:
            if c.start < w.end and c.end > w.start:
                v.append(f"{c.satellite}@{c.antenna} {frames.iso(c.start)}: overlaps downtime")
        if not any(p.satellite == c.satellite and p.station == c.station
                   and p.aos - EPS <= c.start and c.end <= p.los + EPS for p in res.passes):
            v.append(f"{c.satellite}@{c.antenna} {frames.iso(c.start)}: not inside a pass")
    for ant, cs in by_ant.items():
        cs = sorted(cs, key=lambda c: c.start)
        for a, b in zip(cs, cs[1:]):
            if b.start < a.end + cfg.setup_gap - EPS:
                v.append(f"{ant}: {a.satellite} then {b.satellite} at {frames.iso(b.start)} violates overlap/setup gap")
    for sat, cs in by_sat.items():
        cs = sorted(cs, key=lambda c: c.start)
        for a, b in zip(cs, cs[1:]):
            if b.start < a.end - EPS:
                v.append(f"{sat}: simultaneous contacts at {a.station} and {b.station}")
    return v


def schedule(passes, stations, demand, start, end, min_contact=120.0, setup_gap=300.0) -> ScheduleResult:
    cfg = Config(start, end, float(min_contact), float(setup_gap))
    cands = build_candidates(passes, stations, cfg)
    sched = Scheduler(stations, demand, cfg, cands)
    repairs = sched.run()
    res = ScheduleResult(cfg, list(stations), list(demand), demand, list(passes), cands,
                         sorted(sched.state.all(), key=lambda c: (c.start, c.antenna)), repairs=repairs)
    res.unmet = explain_unmet(res)
    return res
