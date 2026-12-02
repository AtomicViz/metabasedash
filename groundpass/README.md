# groundpass

A satellite pass predictor and ground-station contact scheduler.

The question it answers is the one a satellite operator asks first: *when can
we talk to our satellites, and is our ground network enough?* Give it a TLE
file, a list of ground stations and a per-satellite demand (priority and
minutes of contact needed per day). It will:

- `passes`: list every visibility window (AOS, LOS, time and value of maximum
  elevation, azimuths) for each satellite/station pair;
- `schedule`: book contacts under antenna, satellite, downtime, minimum
  duration and setup-gap constraints, and say plainly which demand could not be
  met and why. Output is a text table, JSON and a self-contained HTML timeline;
- `whatif --drop-station NAME`: re-plan without one station and show what
  changes: visibility, booked minutes, longest gap without contact, and which
  satellites are now short.

All sample data is **synthetic**. The TLEs in `src/groundpass/data/sample.tle`
were written by hand for this demo. They have valid checksums and plausible LEO
elements (500-800 km; sun-synchronous, 53 deg, 70 deg, near-polar and near-equatorial
planes), but they do not describe any real spacecraft. The ground stations sit
at rounded, generic locations and are not real facilities.

## Run it in under a minute

```sh
cd groundpass
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'            # sgp4 is the only runtime dependency
pytest -q                           # ~150 tests, a few seconds

groundpass passes --hours 6
groundpass schedule --json out/schedule.json --html out/schedule.html
groundpass whatif --drop-station GS-EQUATOR
```

`mkdir out` first if it does not exist. Pre-generated outputs from the sample
data (text, JSON and the HTML timelines) are in `examples/`; open
`examples/schedule.html` in a browser to see the timeline without installing anything. With no `--tle`/`--stations`/`--mission`
the bundled sample files are used, and the window starts at the latest TLE
epoch (floored to the hour) and runs for `--hours` (default 24). Your own data:

```sh
groundpass schedule --tle my.tle --stations stations.json --mission mission.json \
    --start 2026-12-01T00:00:00Z --hours 48 --min-contact 4 --setup-gap 3
```

YAML input works if PyYAML is installed (`pip install -e '.[yaml]'`); JSON
needs nothing extra. `python -m groundpass ...` works too.

### Input formats

Stations (`stations.json`, or the same structure in YAML):

```json
{"stations": [
  {"name": "GS-WEST", "lat_deg": 35.0, "lon_deg": -117.0, "alt_m": 900,
   "min_elevation_deg": 10, "antennas": 1,
   "downtime": [{"start": "2026-12-01T18:00:00Z", "end": "2026-12-01T21:00:00Z",
                 "reason": "planned antenna maintenance"}]}
]}
```

Mission demand (`mission.json`). Priority 1 is the most important.
Satellites not listed take the defaults.

```json
{"defaults": {"priority": 3, "required_minutes_per_day": 20},
 "satellites": {"SYNTH-SSO-A": {"priority": 1, "required_minutes_per_day": 150}}}
```

TLEs: standard two-line or three-line (name line) format. Lines starting with
`#` are skipped. Checksums are verified.

### Sample output

```
$ groundpass schedule            # 8 satellites, 5 stations, 24 h
...
PER SATELLITE
satellite      prio  need min  booked min  met  contacts  visible min  longest gap h
-------------  ----  --------  ----------  ---  --------  -----------  -------------
SYNTH-SSO-A       1     150.0       150.0  yes        20        176.7           3.83
SYNTH-SSO-B       1     150.0       146.3  NO         20        159.4           3.81
...
SYNTH-EQ-A        1     120.0       114.2  NO         13        123.4           3.31

UNMET DEMAND
satellite    day  need min  booked min  short min  reason                detail
SYNTH-SSO-B    0     150.0       146.3        3.7  min_contact_duration  150.9 min visible outside downtime, but only 146.3 min is in windows of >= 3 min
SYNTH-EQ-A     0     120.0       114.2        5.8  station_downtime      downtime leaves 114.4 of 123.4 visible min

CONSTRAINT CHECK  OK (no overlaps, gaps, downtime or pass-boundary violations)
```

```
$ groundpass whatif --drop-station GS-NORTH
satellite      prio  need min     visible min      booked min   longest gap h  status
SYNTH-SSO-A       1     150.0   176.7 -> 93.6   150.0 -> 80.7    3.83 -> 4.07  NOW SHORT
SYNTH-SSO-C       2     100.0   181.9 -> 98.0   100.0 -> 65.2    8.64 -> 3.74  NOW SHORT
SYNTH-MID-A       2     100.0  171.0 -> 152.0  102.9 -> 102.8    4.11 -> 4.08  met
...
contacts: 107 -> 91   unmet minutes: 9.5 -> 188.4
```

The sample demand is set high on purpose so the plan is tight and the
unmet-demand reporting has something to report.

## How it works

### Orbit and geometry

- **Propagation:** SGP4 via the `sgp4` package (Vallado's reference
  implementation), which outputs position in the TEME frame.
- **TEME to Earth-fixed:** one rotation about z by Greenwich Mean Sidereal Time
  (IAU-82 expression, as Vallado uses with SGP4). Written in `frames.py` and
  tested against Vallado's published TEME->PEF example to 1 cm, and against
  `sgp4`'s own `gstime`.
- **Station position:** WGS-84 geodetic to ECEF. Tested against the equatorial
  and polar radii and the ellipse relation, plus a geodetic round trip.
- **Look angles:** the satellite-minus-station vector is rotated into local
  East-North-Up about the geodetic normal; azimuth is measured from north
  through east. Tested against cardinal-direction cases, a zenith case along the
  ellipsoid normal, and the closed-form spherical elevation formula (exact in the
  equatorial plane).

### Pass finding

1. Propagate each satellite on a 30 s grid (`--step`) and evaluate
   elevation minus mask for every station.
2. Each sign change brackets an AOS or LOS. Bisection with fresh SGP4 calls
   narrows it to 0.1 s.
3. A coarse grid can step over a short, low pass. Where the sampled elevation
   has a local maximum just below the mask (within 3 deg per 30 s of step), a
   golden-section search finds the true peak and, if it clears the mask, the
   pass is recovered.
4. Maximum elevation comes from a golden-section search inside [AOS, LOS].

Passes cut by the window edges are clipped and flagged (`<`, `>`).

### Scheduling algorithm

The problem is a multi-resource interval scheduling problem: antennas and
satellites are both exclusive resources, with demand targets, so exact
optimisation is an integer program. groundpass uses a priority greedy with a
repair pass. It is fast, and each decision can be explained in a sentence.

1. **Candidates.** Each pass minus station downtime, split into pieces; pieces
   shorter than `--min-contact` are dropped.
2. **Greedy by priority tier.** Tier 1 first. Within a tier, repeatedly pick the
   (satellite, day) with the largest *fractional* shortfall and give it one
   contact: the longest free stretch across its candidate windows and the
   station's antennas, after removing time already booked on that antenna
   (padded by `--setup-gap` on both sides) and time the satellite is already
   in contact elsewhere. The contact is trimmed to the remaining shortfall (never
   below the minimum) and centred on maximum elevation where possible.
   Ties go to the window furthest (up to 6 h) from that satellite's other
   contacts, then to higher elevation, so contacts spread through the day.
   A (satellite, day) with no feasible placement left is retired.
3. **Repair.** For each (satellite, day) still short, try each of its windows
   that is blocked: remove the blocking contacts, place this satellite, re-run
   the greedy for the bumped satellites. Keep the move only if this satellite's
   shortfall drops and **no bumped satellite ends up worse off** (a Pareto
   move); otherwise roll back. Up to 3 rounds.
4. **Explain.** Each remaining shortfall gets the first binding reason, checked
   in order:
   `no_visibility` (no pass at all), `insufficient_visibility` (union of visible
   time over all stations < requirement), `station_downtime` (enough before
   downtime, not after), `min_contact_duration` (the time left is in windows too
   short to book), `antenna_contention` (usable time existed; names the
   satellites that hold the antennas).
5. **Validate.** An independent checker re-verifies every hard constraint and
   its result is printed (`CONSTRAINT CHECK`) and stored in the JSON. The CLI
   exits non-zero if it ever finds a violation.

Demand is per 24 h planning day counted from `--start`. A contact counts toward
the day it starts in. A final partial day's requirement is pro-rated.

### Known limits of the scheduler

- It is a heuristic, not an optimiser. The repair step only does one level of
  bumping (an ejection chain of length one), so there are instances where an
  integer program would meet more demand. For a real network I would check it
  against a MILP (e.g. OR-Tools CP-SAT) on representative days.
- Priority is strict between tiers: a priority-1 satellite takes all the
  time it needs before priority 2 is considered. There is no weighting that
  trades a little tier-1 time for a lot of tier-2 time.
- No notion of data volume, link budget, frequency band or antenna capability
  matching (any antenna can serve any satellite). Elevation only enters as a
  tie-breaker.
- The setup gap is a single constant per antenna; real slew time depends on
  where the last pass ended and the next begins.
- No handover gap is enforced when a satellite moves from one station to
  another; the only rule is no overlap.
- No requirement on the spacing between contacts (e.g. "at least one contact
  every 4 h"). The longest gap is reported but not optimised beyond the
  spreading tie-breaker.

## Accuracy notes

- **Synthetic TLEs.** Times and geometry are self-consistent but describe
  made-up orbits. For a real spacecraft, use a current TLE; SGP4 error is of
  order 1 km at epoch and grows by a few km per day, so pass times drift by
  seconds per day of TLE age. The CLI warns when the window is more than 14 days
  from a TLE epoch.
- **No atmospheric refraction.** Elevation is geometric. Refraction lifts
  apparent elevation by about 0.5 deg at the horizon, so real AOS is a little
  earlier and LOS a little later than reported for a 0 deg mask. With 5-10 deg
  masks the effect is small (seconds).
- **Simplified Earth orientation.** UT1 is taken as UTC (|UT1-UTC| < 0.9 s,
  about 0.4 km of station position), and polar motion is ignored (tens of
  metres). Both are small next to SGP4 error.
- **Terrain and local horizon masks** are not modelled; each station has a
  single elevation mask.
- **Time resolution.** AOS/LOS are bisected to 0.1 s; booked contacts are
  rounded inward to whole seconds. Pass detection on the default 30 s grid
  matched a 1 s grid on the sample constellation for masks 0-80 deg and several
  latitudes. With a 120 s grid, passes under about 80 s at masks of 60 deg and
  above can be missed.

## Layout

```
src/groundpass/
  frames.py     time, GMST, TEME->ECEF, WGS-84, look angles
  model.py      TLE / station / mission file parsing
  passes.py     pass finding (grid + bisection + grazing recovery)
  scheduler.py  candidates, greedy + repair, unmet explanation, validator
  whatif.py     station-loss comparison
  report.py     text tables, HTML timeline (inline SVG)
  cli.py        argparse entry point
  data/         sample.tle (synthetic), stations.json/.yaml, mission.json
tests/          frames, passes, scheduler (incl. randomized invariants), CLI
```
