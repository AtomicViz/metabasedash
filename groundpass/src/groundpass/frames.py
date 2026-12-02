"""Coordinate frames and time.

Everything here is plain Python (math module only) so it can be checked
against textbook values in the tests.

Conventions
-----------
* Distances in km, angles in radians unless a name ends in ``_deg``.
* Times are POSIX seconds (UTC). UT1 is approximated by UTC unless a
  ``dut1`` (UT1 - UTC, seconds) is passed; |dut1| < 0.9 s by definition.
* TEME -> ECEF is a single rotation about z by GMST (IAU-82 GMST, as used by
  Vallado for SGP4 output). Polar motion and the equation of the equinoxes
  are ignored; see README for what that costs.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

# WGS-84
WGS84_A = 6378.137  # km, equatorial radius
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)  # first eccentricity squared

TWO_PI = 2.0 * math.pi
JD_UNIX_EPOCH = 2440587.5
SECONDS_PER_DAY = 86400.0


# ---------------------------------------------------------------- time

def to_posix(dt: datetime) -> float:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def from_posix(t: float) -> datetime:
    return datetime.fromtimestamp(t, tz=timezone.utc)


def parse_time(s: str) -> float:
    """Parse an ISO-8601 time; naive times are taken as UTC."""
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return to_posix(datetime.fromisoformat(s))


def iso(t: float, seconds: bool = True) -> str:
    fmt = "%Y-%m-%dT%H:%M:%SZ" if seconds else "%Y-%m-%dT%H:%MZ"
    return from_posix(round(t, 3)).strftime(fmt)


def jd_split(t: float) -> tuple[float, float]:
    """POSIX seconds -> (jd whole part, fraction) for full precision in sgp4."""
    days = t / SECONDS_PER_DAY
    whole = math.floor(days)
    return JD_UNIX_EPOCH + whole, days - whole


def julian_date(t: float) -> float:
    a, b = jd_split(t)
    return a + b


def gmst(jd_ut1: float) -> float:
    """Greenwich mean sidereal time (rad), IAU-82 expression (Vallado gstime)."""
    tut1 = (jd_ut1 - 2451545.0) / 36525.0
    sec = (
        -6.2e-6 * tut1 ** 3
        + 0.093104 * tut1 ** 2
        + (876600.0 * 3600.0 + 8640184.812866) * tut1
        + 67310.54841
    )
    # seconds of time -> radians (1 s of time = 1/240 deg)
    theta = math.radians(sec / 240.0) % TWO_PI
    return theta


# ---------------------------------------------------------------- frames

def teme_to_ecef(r_teme, t: float, dut1: float = 0.0):
    """Rotate a TEME position (km) to Earth-fixed (pseudo-Earth-fixed) km."""
    theta = gmst(julian_date(t + dut1))
    c, s = math.cos(theta), math.sin(theta)
    x, y, z = r_teme
    return (c * x + s * y, -s * x + c * y, z)


def geodetic_to_ecef(lat: float, lon: float, alt_km: float):
    """WGS-84 geodetic (rad, rad, km) -> ECEF (km)."""
    slat, clat = math.sin(lat), math.cos(lat)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * slat * slat)
    return (
        (n + alt_km) * clat * math.cos(lon),
        (n + alt_km) * clat * math.sin(lon),
        (n * (1.0 - WGS84_E2) + alt_km) * slat,
    )


def ecef_to_geodetic(r):
    """ECEF (km) -> WGS-84 geodetic (lat rad, lon rad, alt km). Iterative."""
    x, y, z = r
    lon = math.atan2(y, x)
    p = math.hypot(x, y)
    if p < 1e-9:  # on the polar axis
        lat = math.copysign(math.pi / 2, z)
        b = WGS84_A * (1 - WGS84_F)
        return lat, 0.0, abs(z) - b
    lat = math.atan2(z, p * (1.0 - WGS84_E2))
    for _ in range(10):
        slat = math.sin(lat)
        n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * slat * slat)
        alt = p / math.cos(lat) - n
        new = math.atan2(z, p * (1.0 - WGS84_E2 * n / (n + alt)))
        if abs(new - lat) < 1e-13:
            lat = new
            break
        lat = new
    slat = math.sin(lat)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * slat * slat)
    alt = p / math.cos(lat) - n
    return lat, lon, alt


def ecef_to_enu(d, lat: float, lon: float):
    """Rotate an ECEF difference vector into local East-North-Up."""
    dx, dy, dz = d
    sl, cl = math.sin(lat), math.cos(lat)
    so, co = math.sin(lon), math.cos(lon)
    e = -so * dx + co * dy
    n = -sl * co * dx - sl * so * dy + cl * dz
    u = cl * co * dx + cl * so * dy + sl * dz
    return e, n, u


def look_angles(r_sat_ecef, site_ecef, lat: float, lon: float):
    """Azimuth (rad, from north, clockwise), elevation (rad), range (km)."""
    d = (
        r_sat_ecef[0] - site_ecef[0],
        r_sat_ecef[1] - site_ecef[1],
        r_sat_ecef[2] - site_ecef[2],
    )
    e, n, u = ecef_to_enu(d, lat, lon)
    rng = math.sqrt(e * e + n * n + u * u)
    az = math.atan2(e, n) % TWO_PI
    el = math.asin(max(-1.0, min(1.0, u / rng)))
    return az, el, rng
