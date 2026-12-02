"""Coordinate maths against published values and closed-form geometry."""
import math
from datetime import datetime, timezone

import pytest
from sgp4.api import Satrec
from sgp4.propagation import gstime

from groundpass import frames as f


def test_gmst_vallado_example_3_5():
    # Vallado, Fundamentals of Astrodynamics, Example 3-5:
    # 1992 Aug 20 12:14 UT1 -> GMST = 152.578787...°
    jd = 2448854.5 + (12 + 14 / 60) / 24
    assert math.degrees(f.gmst(jd)) == pytest.approx(152.5787878, abs=1e-6)


@pytest.mark.parametrize("jd", [2451545.0, 2455197.5, 2461011.25, 2440000.123456])
def test_gmst_matches_sgp4_reference_implementation(jd):
    assert f.gmst(jd) == pytest.approx(gstime(jd), abs=1e-10)


def test_teme_to_pef_vallado_2006():
    # Vallado et al. 2006, "Revisiting Spacetrack Report #3", TEME->PEF example.
    # 2004-04-06 07:51:28.386009 UTC, dUT1 = -0.4399619 s.
    t = f.to_posix(datetime(2004, 4, 6, 7, 51, 28, 386009, tzinfo=timezone.utc))
    r = f.teme_to_ecef((5094.18016210, 6127.64465950, 6380.34453270), t, dut1=-0.4399619)
    expected = (-1033.4750313, 7901.3055856, 6380.3445327)
    for a, b in zip(r, expected):
        assert a == pytest.approx(b, abs=1e-5)  # 1 cm


def test_sgp4_wrapper_reference_vector():
    # Vallado's SGP4 verification case, satellite 00005 at epoch.
    s = Satrec.twoline2rv(
        "1 00005U 58002B   00179.78495062  .00000023  00000-0  28098-4 0  4753",
        "2 00005  34.2682 348.7242 1859667 331.7664  19.3264 10.82419157413667",
    )
    _, r, _ = s.sgp4(s.jdsatepoch, s.jdsatepochF)
    assert r == pytest.approx((7022.46529266, -1400.08296755, 0.03995155), abs=1e-6)


def test_geodetic_to_ecef_reference_points():
    assert f.geodetic_to_ecef(0, 0, 0) == pytest.approx((6378.137, 0, 0), abs=1e-9)
    # WGS-84 polar radius b = a (1 - f) = 6356.752314245 km
    assert f.geodetic_to_ecef(math.pi / 2, 0, 0) == pytest.approx((0, 0, 6356.752314245), abs=1e-6)
    assert f.geodetic_to_ecef(0, math.pi / 2, 1.0) == pytest.approx((0, 6379.137, 0), abs=1e-9)


@pytest.mark.parametrize("lat_deg", [10.0, 35.0, 45.0, 67.0, -33.0])
def test_surface_point_satisfies_ellipse_relation(lat_deg):
    # On the ellipsoid surface z / p = (1 - e^2) tan(geodetic lat)
    x, y, z = f.geodetic_to_ecef(math.radians(lat_deg), math.radians(20), 0.0)
    p = math.hypot(x, y)
    assert z / p == pytest.approx((1 - f.WGS84_E2) * math.tan(math.radians(lat_deg)), rel=1e-12)
    assert (p / f.WGS84_A) ** 2 + (z / (f.WGS84_A * (1 - f.WGS84_F))) ** 2 == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize(
    "lat,lon,alt",
    [(0, 0, 0), (51.5, -0.1, 0.05), (-45, 170, 2.0), (89.9, 10, 500), (-89.99, -120, 0), (20, 200, 35786)],
)
def test_geodetic_round_trip(lat, lon, alt):
    r = f.geodetic_to_ecef(math.radians(lat), math.radians(lon), alt)
    la, lo, h = f.ecef_to_geodetic(r)
    assert math.degrees(la) == pytest.approx(lat, abs=1e-9)
    assert (math.degrees(lo) - lon + 180) % 360 - 180 == pytest.approx(0, abs=1e-9)
    assert h == pytest.approx(alt, abs=1e-6)


def test_look_angles_cardinal_directions():
    site = f.geodetic_to_ecef(0, 0, 0)
    # 1000 km north and 1000 km up from (0N, 0E): az 0, el 45
    az, el, rng = f.look_angles((site[0] + 1000, 0, 1000), site, 0, 0)
    assert (math.degrees(az), math.degrees(el), rng) == pytest.approx((0, 45, math.sqrt(2) * 1000))
    # due east on the horizon
    az, el, _ = f.look_angles((site[0], 500, 0), site, 0, 0)
    assert (math.degrees(az), math.degrees(el)) == pytest.approx((90, 0), abs=1e-9)
    # due west, slightly below horizon
    az, el, _ = f.look_angles((site[0] - 1, -500, 0), site, 0, 0)
    assert math.degrees(az) == pytest.approx(270)
    assert el < 0


@pytest.mark.parametrize("lat,lon", [(40, -105), (-33, 151), (67, 21), (0, 0)])
def test_target_along_ellipsoid_normal_is_at_zenith(lat, lon):
    la, lo = math.radians(lat), math.radians(lon)
    site = f.geodetic_to_ecef(la, lo, 0.2)
    sat = f.geodetic_to_ecef(la, lo, 550.0)
    _, el, rng = f.look_angles(sat, site, la, lo)
    assert math.degrees(el) == pytest.approx(90, abs=1e-6)
    assert rng == pytest.approx(549.8, abs=1e-9)


@pytest.mark.parametrize("lam_deg", [2, 10, 20, 22])
def test_elevation_matches_spherical_formula_in_equatorial_plane(lam_deg):
    # In the equatorial plane the ellipsoid is a circle of radius a, so the
    # classic tan(el) = (cos L - R/(R+h)) / sin L holds exactly.
    h, lam = 550.0, math.radians(lam_deg)
    site = f.geodetic_to_ecef(0, 0, 0)
    sat = f.geodetic_to_ecef(0, lam, h)
    _, el, rng = f.look_angles(sat, site, 0, 0)
    R = f.WGS84_A
    expected = math.atan2(math.cos(lam) - R / (R + h), math.sin(lam))
    assert el == pytest.approx(expected, abs=1e-12)
    assert rng == pytest.approx(math.sqrt(R ** 2 + (R + h) ** 2 - 2 * R * (R + h) * math.cos(lam)), rel=1e-12)


def test_time_helpers():
    t = f.parse_time("2026-12-01T12:00:00Z")
    assert f.iso(t) == "2026-12-01T12:00:00Z"
    jd, fr = f.jd_split(t)
    assert jd + fr == pytest.approx(2461011.0, abs=1e-9)
    assert f.parse_time("2026-12-01T12:00:00") == t  # naive = UTC
