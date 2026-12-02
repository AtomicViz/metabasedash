"""Input files: TLEs, ground stations, mission demand."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from sgp4.api import Satrec

from . import frames


class InputError(ValueError):
    """Bad input file. The message is meant for the user."""


# ---------------------------------------------------------------- TLE

def tle_checksum(line: str) -> int:
    """Modulo-10 checksum over columns 1-68: digits count face value, '-' counts 1."""
    total = 0
    for ch in line[:68]:
        if ch.isdigit():
            total += int(ch)
        elif ch == "-":
            total += 1
    return total % 10


@dataclass
class Satellite:
    name: str
    line1: str
    line2: str
    satrec: Satrec = field(repr=False)

    @property
    def epoch(self) -> float:
        """TLE epoch as POSIX seconds."""
        jd = self.satrec.jdsatepoch + self.satrec.jdsatepochF
        return (jd - frames.JD_UNIX_EPOCH) * frames.SECONDS_PER_DAY

    @property
    def inclination_deg(self) -> float:
        return math.degrees(self.satrec.inclo)

    def position_teme(self, t: float):
        jd, fr = frames.jd_split(t)
        err, r, _v = self.satrec.sgp4(jd, fr)
        if err != 0:
            raise RuntimeError(f"SGP4 error {err} for {self.name} at {frames.iso(t)}")
        return r

    def position_ecef(self, t: float):
        return frames.teme_to_ecef(self.position_teme(t), t)


def parse_tles(text: str, source: str = "<tle>") -> list[Satellite]:
    """Parse 2-line or 3-line (named) TLE text. Lines starting with '#' are comments."""
    lines = [ln.rstrip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    sats: list[Satellite] = []
    i = 0
    while i < len(lines):
        name = None
        if not lines[i].startswith("1 "):
            name = lines[i].strip()
            if name.startswith("0 "):
                name = name[2:].strip()
            i += 1
        if i + 1 >= len(lines):
            raise InputError(f"{source}: truncated TLE near line '{lines[i - 1]}'")
        l1, l2 = lines[i], lines[i + 1]
        i += 2
        if not (l1.startswith("1 ") and l2.startswith("2 ")):
            raise InputError(f"{source}: expected TLE lines 1 and 2, got:\n{l1}\n{l2}")
        for ln in (l1, l2):
            if len(ln) < 69:
                raise InputError(f"{source}: TLE line too short ({len(ln)} chars): {ln}")
            if tle_checksum(ln) != int(ln[68]):
                raise InputError(
                    f"{source}: bad checksum on line (got {ln[68]}, expected {tle_checksum(ln)}): {ln}"
                )
        if l1[2:7] != l2[2:7]:
            raise InputError(f"{source}: catalog numbers differ between lines:\n{l1}\n{l2}")
        rec = Satrec.twoline2rv(l1, l2)
        sats.append(Satellite(name or f"SAT-{l1[2:7].strip()}", l1, l2, rec))
    names = [s.name for s in sats]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise InputError(f"{source}: duplicate satellite names: {sorted(dupes)}")
    return sats


def load_tles(path: str | Path) -> list[Satellite]:
    p = Path(path)
    return parse_tles(p.read_text(), str(p))


# ---------------------------------------------------------------- structured files

def load_structured(path: str | Path):
    """Load JSON, or YAML if the file ends in .yaml/.yml (needs PyYAML)."""
    p = Path(path)
    text = p.read_text()
    if p.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise InputError(
                f"{p}: YAML input needs PyYAML (pip install 'groundpass[yaml]'), "
                "or use the JSON form of the file"
            ) from exc
        return yaml.safe_load(text)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"{p}: invalid JSON: {exc}") from exc


# ---------------------------------------------------------------- stations

@dataclass
class Downtime:
    start: float
    end: float
    reason: str = ""


@dataclass
class Station:
    name: str
    lat_deg: float
    lon_deg: float
    alt_m: float = 0.0
    min_elevation_deg: float = 0.0
    antennas: int = 1
    downtime: list[Downtime] = field(default_factory=list)

    def __post_init__(self):
        self.lat = math.radians(self.lat_deg)
        self.lon = math.radians(self.lon_deg)
        self.mask = math.radians(self.min_elevation_deg)
        self.ecef = frames.geodetic_to_ecef(self.lat, self.lon, self.alt_m / 1000.0)

    @property
    def antenna_ids(self) -> list[str]:
        if self.antennas == 1:
            return [self.name]
        return [f"{self.name}/A{i + 1}" for i in range(self.antennas)]


def _req(d: dict, key: str, where: str):
    if key not in d:
        raise InputError(f"{where}: missing '{key}'")
    return d[key]


def parse_stations(data, source: str = "<stations>") -> list[Station]:
    if isinstance(data, dict):
        data = data.get("stations", data)
    if not isinstance(data, list) or not data:
        raise InputError(f"{source}: expected a non-empty list of stations")
    out = []
    for i, d in enumerate(data):
        where = f"{source}: station #{i + 1}"
        name = str(_req(d, "name", where))
        where = f"{source}: station {name}"
        lat = float(_req(d, "lat_deg", where))
        lon = float(_req(d, "lon_deg", where))
        if not -90 <= lat <= 90 or not -180 <= lon <= 360:
            raise InputError(f"{where}: lat/lon out of range")
        mask = float(d.get("min_elevation_deg", 0.0))
        if not -5 <= mask < 90:
            raise InputError(f"{where}: min_elevation_deg out of range")
        antennas = int(d.get("antennas", 1))
        if antennas < 1:
            raise InputError(f"{where}: antennas must be >= 1")
        dts = []
        for w in d.get("downtime", []) or []:
            s = frames.parse_time(str(_req(w, "start", where)))
            e = frames.parse_time(str(_req(w, "end", where)))
            if e <= s:
                raise InputError(f"{where}: downtime end must be after start")
            dts.append(Downtime(s, e, str(w.get("reason", ""))))
        out.append(Station(name, lat, lon, float(d.get("alt_m", 0.0)), mask, antennas, dts))
    names = [s.name for s in out]
    if len(set(names)) != len(names):
        raise InputError(f"{source}: duplicate station names")
    return out


def load_stations(path: str | Path) -> list[Station]:
    return parse_stations(load_structured(path), str(path))


# ---------------------------------------------------------------- demand

@dataclass
class Demand:
    priority: int = 3  # 1 = most important
    required_minutes_per_day: float = 0.0


def parse_mission(data, sat_names, source: str = "<mission>") -> dict[str, Demand]:
    data = data or {}
    defaults = data.get("defaults", {})
    base = Demand(int(defaults.get("priority", 3)), float(defaults.get("required_minutes_per_day", 0.0)))
    per = data.get("satellites", {}) or {}
    unknown = sorted(set(per) - set(sat_names))
    if unknown:
        raise InputError(f"{source}: demand given for satellites not in the TLE file: {unknown}")
    out = {}
    for n in sat_names:
        d = per.get(n, {})
        p = int(d.get("priority", base.priority))
        m = float(d.get("required_minutes_per_day", base.required_minutes_per_day))
        if p < 1 or m < 0:
            raise InputError(f"{source}: {n}: priority must be >= 1 and minutes >= 0")
        out[n] = Demand(p, m)
    return out


def load_mission(path: str | Path | None, sat_names) -> dict[str, Demand]:
    if path is None:
        return parse_mission({}, sat_names)
    return parse_mission(load_structured(path), sat_names, str(path))
