"""Command-line interface: ``groundpass passes | schedule | whatif``."""
from __future__ import annotations

import argparse
import json
import math
import sys
from importlib import resources
from pathlib import Path

from . import __version__, frames
from .model import InputError, load_mission, load_stations, load_tles
from .passes import find_passes
from .report import passes_table, schedule_html, schedule_tables
from .scheduler import schedule
from .whatif import compare, compare_text, drop_station


def _sample(name: str) -> str:
    return str(resources.files("groundpass") / "data" / name)


def _common(p: argparse.ArgumentParser, demand: bool):
    p.add_argument("--tle", help="TLE file (2- or 3-line). Default: bundled synthetic sample")
    p.add_argument("--stations", help="stations file, .json or .yaml. Default: bundled sample")
    if demand:
        p.add_argument("--mission", help="per-satellite priority/demand file (.json/.yaml). Default: bundled sample")
    p.add_argument("--start", help="window start, ISO-8601 UTC. Default: latest TLE epoch, floored to the hour")
    p.add_argument("--hours", type=float, default=24.0, help="window length in hours (default 24)")
    p.add_argument("--step", type=float, default=30.0, help="coarse search step in seconds (default 30)")
    p.add_argument("--sat", action="append", help="only this satellite (repeatable)")
    p.add_argument("--json", metavar="PATH", help="also write JSON here ('-' for stdout instead of the table)")
    if demand:
        p.add_argument("--min-contact", type=float, default=3.0, help="minimum contact length, minutes (default 3)")
        p.add_argument("--setup-gap", type=float, default=5.0,
                       help="gap between contacts on one antenna, minutes (default 5)")


def _load(args, demand: bool):
    tle = args.tle or _sample("sample.tle")
    stp = args.stations or _sample("stations.json")
    if not args.tle or not args.stations:
        print(f"[groundpass] using bundled sample data ({'TLE' if not args.tle else ''}"
              f"{' + ' if not args.tle and not args.stations else ''}"
              f"{'stations' if not args.stations else ''}); synthetic, not real spacecraft", file=sys.stderr)
    sats = load_tles(tle)
    if args.sat:
        missing = set(args.sat) - {s.name for s in sats}
        if missing:
            raise InputError(f"unknown satellite(s): {sorted(missing)}")
        sats = [s for s in sats if s.name in args.sat]
    stations = load_stations(stp)
    if args.start:
        start = frames.parse_time(args.start)
    else:
        start = math.floor(max(s.epoch for s in sats) / 3600.0) * 3600.0
    end = start + args.hours * 3600.0
    oldest = max(max(abs(start - s.epoch), abs(end - s.epoch)) for s in sats) / 86400.0
    if oldest > 14:
        print(f"[groundpass] warning: window is up to {oldest:.0f} days from a TLE epoch; "
              "SGP4 error grows quickly beyond a few days", file=sys.stderr)
    dem = None
    if demand:
        mp = args.mission or (_sample("mission.json") if not args.tle else None)
        dem = load_mission(mp, [s.name for s in sats])
    return sats, stations, dem, start, end


def _emit_json(path: str, obj):
    text = json.dumps(obj, indent=2)
    if path == "-":
        print(text)
    else:
        Path(path).write_text(text + "\n")
        print(f"[groundpass] wrote {path}", file=sys.stderr)


def cmd_passes(args) -> int:
    sats, stations, _, start, end = _load(args, False)
    ps = find_passes(sats, stations, start, end, step=args.step)
    if args.min_el is not None:
        ps = [p for p in ps if p.max_elevation_deg >= args.min_el]
    if args.json != "-":
        print(f"PASSES  {frames.iso(start)} -> {frames.iso(end)}  "
              f"({len(ps)} passes, {len(sats)} satellite(s), {len(stations)} station(s); clip: < starts before / "
              "> ends after window)")
        print(passes_table(ps))
    if args.json:
        _emit_json(args.json, {"window": {"start": frames.iso(start), "end": frames.iso(end)},
                               "passes": [p.to_dict() for p in ps]})
    return 0


def _plan(args):
    sats, st, dem, start, end = _load(args, True)
    ps = find_passes(sats, st, start, end, step=args.step)
    return sats, st, dem, start, end, ps


def cmd_schedule(args) -> int:
    _sats, stations, dem, start, end, ps = _plan(args)
    res = schedule(ps, stations, dem, start, end, args.min_contact * 60, args.setup_gap * 60)
    if args.json != "-":
        print(schedule_tables(res))
    if args.json:
        _emit_json(args.json, res.to_dict())
    if args.html:
        Path(args.html).write_text(schedule_html(res))
        print(f"[groundpass] wrote {args.html}", file=sys.stderr)
    return 1 if res.to_dict()["constraint_violations"] else 0


def cmd_whatif(args) -> int:
    _sats, stations, dem, start, end, ps = _plan(args)
    try:
        base, alt = drop_station(ps, stations, dem, start, end, args.drop_station,
                                 min_contact=args.min_contact * 60, setup_gap=args.setup_gap * 60)
    except KeyError as exc:
        raise InputError(exc.args[0]) from exc
    c = compare(base, alt, args.drop_station)
    if args.json != "-":
        print(compare_text(c))
    if args.json:
        _emit_json(args.json, c)
    if args.html:
        Path(args.html).write_text(schedule_html(alt, title=f"Contact plan without {args.drop_station}",
                                                 note=f"what-if: {args.drop_station} removed"))
        print(f"[groundpass] wrote {args.html}", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="groundpass", description="Satellite pass prediction and ground-station contact scheduling.")
    ap.add_argument("--version", action="version", version=f"groundpass {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("passes", help="list visibility windows (AOS/LOS/max elevation)")
    _common(p, False)
    p.add_argument("--min-el", type=float, help="only show passes whose max elevation reaches this (deg)")
    p.set_defaults(fn=cmd_passes)

    p = sub.add_parser("schedule", help="allocate contacts under antenna/satellite/downtime constraints")
    _common(p, True)
    p.add_argument("--html", metavar="PATH", help="write a self-contained HTML timeline")
    p.set_defaults(fn=cmd_schedule)

    p = sub.add_parser("whatif", help="re-plan with a station removed and compare")
    _common(p, True)
    p.add_argument("--drop-station", required=True, metavar="NAME")
    p.add_argument("--html", metavar="PATH", help="write the HTML timeline of the degraded plan")
    p.set_defaults(fn=cmd_whatif)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (InputError, FileNotFoundError) as exc:
        print(f"groundpass: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
