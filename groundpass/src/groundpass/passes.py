"""Visibility windows (passes) for satellite/station pairs.

Method
------
1. Propagate each satellite on a coarse grid (default 30 s) and evaluate
   f(t) = elevation(t) - mask for every station.
2. Every sign change of f brackets an AOS or LOS; refine it by bisection on
   f with fresh SGP4 calls until the bracket is shorter than ``tol`` (0.1 s).
3. A coarse grid can step over a short, grazing pass entirely. Wherever the
   sampled f has a local maximum that is below zero but within a margin of
   it (3 deg per 30 s of step), a golden-section search looks for the true peak; if it clears the
   mask, that pass is recovered and its edges bisected as above.
4. Maximum elevation is found by golden-section search inside [AOS, LOS].
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from . import frames
from .model import Satellite, Station

GOLDEN = (math.sqrt(5.0) - 1.0) / 2.0


@dataclass
class Pass:
    satellite: str
    station: str
    aos: float
    los: float
    tca: float  # time of max elevation
    max_elevation_deg: float
    aos_azimuth_deg: float
    los_azimuth_deg: float
    starts_before_window: bool = False
    ends_after_window: bool = False

    @property
    def duration(self) -> float:
        return self.los - self.aos

    def to_dict(self) -> dict:
        return {
            "satellite": self.satellite,
            "station": self.station,
            "aos": frames.iso(self.aos),
            "los": frames.iso(self.los),
            "tca": frames.iso(self.tca),
            "duration_s": round(self.duration, 1),
            "max_elevation_deg": round(self.max_elevation_deg, 2),
            "aos_azimuth_deg": round(self.aos_azimuth_deg, 1),
            "los_azimuth_deg": round(self.los_azimuth_deg, 1),
            "starts_before_window": self.starts_before_window,
            "ends_after_window": self.ends_after_window,
        }


def look(sat: Satellite, st: Station, t: float):
    """(az rad, el rad, range km) of ``sat`` from ``st`` at time ``t``."""
    return frames.look_angles(sat.position_ecef(t), st.ecef, st.lat, st.lon)


def _f(sat, st, t):
    return look(sat, st, t)[1] - st.mask


def _bisect(sat, st, lo, hi, rising: bool, tol: float) -> float:
    """Root of f in [lo, hi] given f(lo) and f(hi) differ in sign."""
    while hi - lo > tol:
        mid = 0.5 * (lo + hi)
        above = _f(sat, st, mid) >= 0.0
        if above == rising:
            hi = mid
        else:
            lo = mid
    # Return the edge that is inside the visible region.
    return hi if rising else lo


def _golden_max(fn, a, b, tol=0.5):
    """Maximise a unimodal fn on [a, b]. Returns (t, fn(t))."""
    c = b - GOLDEN * (b - a)
    d = a + GOLDEN * (b - a)
    fc, fd = fn(c), fn(d)
    while b - a > tol:
        if fc > fd:
            b, d, fd = d, c, fc
            c = b - GOLDEN * (b - a)
            fc = fn(c)
        else:
            a, c, fc = c, d, fd
            d = a + GOLDEN * (b - a)
            fd = fn(d)
    t = 0.5 * (a + b)
    return t, fn(t)


def find_passes(
    sats: list[Satellite],
    stations: list[Station],
    start: float,
    end: float,
    step: float = 30.0,
    tol: float = 0.1,
    grazing_margin_deg: float = 3.0,
) -> list[Pass]:
    """All passes in [start, end], sorted by AOS. Edges are clipped to the window."""
    if end <= start:
        raise ValueError("end must be after start")
    n = max(2, int(math.ceil((end - start) / step)) + 1)
    times = [min(start + i * step, end) for i in range(n)]
    # Elevation can change by several degrees between coarse samples near a
    # high, short pass, so the search margin grows with the step size.
    margin = math.radians(grazing_margin_deg * max(1.0, step / 30.0))
    out: list[Pass] = []

    for sat in sats:
        ecefs = [sat.position_ecef(t) for t in times]
        for st in stations:
            f = [
                frames.look_angles(r, st.ecef, st.lat, st.lon)[1] - st.mask
                for r in ecefs
            ]
            windows: list[tuple[float, float, bool, bool]] = []
            # 1) sign changes on the grid
            in_pass = f[0] >= 0
            aos = start if in_pass else None
            for i in range(1, n):
                if not in_pass and f[i] >= 0:
                    aos = _bisect(sat, st, times[i - 1], times[i], True, tol)
                    in_pass = True
                elif in_pass and f[i] < 0:
                    los = _bisect(sat, st, times[i - 1], times[i], False, tol)
                    windows.append((aos, los, aos == start and f[0] >= 0, False))
                    in_pass = False
            if in_pass:
                windows.append((aos, end, aos == start and f[0] >= 0, True))

            # 2) grazing passes hidden between grid points
            for i in range(1, n - 1):
                if f[i] < 0 and f[i] > -margin and f[i] >= f[i - 1] and f[i] >= f[i + 1]:
                    tpk, fpk = _golden_max(lambda t: _f(sat, st, t), times[i - 1], times[i + 1], tol)
                    if fpk >= 0:
                        a = _bisect(sat, st, times[i - 1], tpk, True, tol)
                        b = _bisect(sat, st, tpk, times[i + 1], False, tol)
                        if b > a:
                            windows.append((a, b, False, False))

            # 3) describe each window
            for a, b, s_flag, e_flag in windows:
                tca, _ = _golden_max(lambda t: look(sat, st, t)[1], a, b, min(tol * 5, 0.5))
                max_el = look(sat, st, tca)[1]
                # The edges may beat the interior if the window is clipped.
                for edge in (a, b):
                    el_edge = look(sat, st, edge)[1]
                    if el_edge > max_el:
                        tca, max_el = edge, el_edge
                out.append(
                    Pass(
                        sat.name,
                        st.name,
                        a,
                        b,
                        tca,
                        math.degrees(max_el),
                        math.degrees(look(sat, st, a)[0]),
                        math.degrees(look(sat, st, b)[0]),
                        s_flag,
                        e_flag,
                    )
                )
    out.sort(key=lambda p: (p.aos, p.satellite, p.station))
    return out
