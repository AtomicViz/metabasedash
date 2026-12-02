# tlmwatch

Telemetry ingest, anomaly detection and an operator console, in the Python
standard library only. It is the monitoring setup you could stand up at a
customer site in a day: take a feed of spacecraft telemetry, catch problems,
and give the operator an incident timeline they can read.

It runs against a built-in simulator of a small fictional constellation (6
spacecraft, 6 channels each, 72 hours at 60 s cadence, orbital day/night
cycle) with labelled faults, so the detectors can be scored against known
answers. There is no real mission data here and no claim that the thresholds
carry over to one.

![console](docs/console.png)

Dark theme: [docs/console-dark.png](docs/console-dark.png).

## One-minute quickstart

Needs Python 3.9+. No dependencies; `pytest` only for the tests.

```bash
pip install -e .            # or: PYTHONPATH=. python -m tlmwatch ...
tlmwatch demo --dir data    # simulate -> ingest -> detect -> score (about 3 s)
tlmwatch serve --db data/tlm.db --port 8080     # open http://127.0.0.1:8080/
tlmwatch report --db data/tlm.db --out data/handover.html --hours 24
pytest -q
```

The steps individually:

```bash
tlmwatch simulate --out data --seed 7 --hours 72   # data/telemetry.ndjson + data/labels.json
tlmwatch ingest data/telemetry.ndjson --db data/tlm.db --reset
tlmwatch detect --db data/tlm.db [--config my.json]
tlmwatch score  --db data/tlm.db --labels data/labels.json [--json out.json]
tlmwatch benchmark --seeds 5 --first-seed 11       # pooled score over fresh seeds
```

The console is one self-contained HTML page (inline CSS, JS and SVG, no CDN,
no fonts, no build step). A Content-Security-Policy on the page blocks any
external request. It follows the OS light/dark setting, with a toggle.

## What is in it

| Part | File | Notes |
|---|---|---|
| Simulator | `tlmwatch/sim.py` | Seeded. Writes NDJSON and, separately, `labels.json` with the injected faults. |
| Ingest | `tlmwatch/store.py` | NDJSON to SQLite. Counts duplicates, conflicting duplicates, malformed lines, out-of-order records. |
| Detectors | `tlmwatch/detect.py` | Limits, orbital-residual z-score, flatline, staleness, CUSUM. |
| Incidents | `tlmwatch/incidents.py` | Debounced grouping, severity, and a guess at the fault type. |
| Scoring | `tlmwatch/score.py` | Per-fault-type recall, latency, precision, false alarms. |
| Console / API | `tlmwatch/server.py`, `api.py`, `console.html` | `http.server` plus a JSON API. |
| Handover | `tlmwatch/report.py` | Static HTML, no JavaScript, server-rendered SVG charts. |
| Config | `tlmwatch/config.py` | Per-channel limits and sensor resolution; detector thresholds. `--config file.json` is merged over it. |

API (all GET, JSON): `/api/health`, `/api/summary`, `/api/fleet`,
`/api/incidents?sc=&ch=&severity=&since=&until=&limit=`,
`/api/series?sc=&ch=&start=&end=&max_points=`. Series are decimated by
min/max per bucket so spikes survive. Bad parameters return 400; an unknown
series returns 404. The server binds to 127.0.0.1 by default and opens the
database read-only; there is no authentication, so do not expose it.

### Record format

```json
{"sc": "AURORA-1", "ch": "batt_v", "ts": 1767225600, "v": 28.31}
```

`ts` is integer Unix seconds. A line is malformed if it is not a JSON object
with string `sc`/`ch` and finite numeric `ts`/`v` (NaN, Infinity, strings,
booleans and nulls are rejected). The first write for a `(sc, ch, ts)` key
wins; later ones are counted as duplicates. A new record older than the newest
one already seen for its series is stored and counted as out of order. The
simulator injects about 0.2% each of duplicates, late-delivered records and
corrupt lines (`--messiness 0` turns it off); the ingest counts match the
injected counts, and a test checks that.

## The detectors, and why each one exists

All statistical detectors work on the **residual after removing the orbital
component**. For each series the baseline is the median value in each of
`period/interval` orbital-phase bins (95 bins for a 5700 s orbit at 60 s).
Without this, a battery voltage that swings 1.7 V every orbit would either
alarm constantly or need limits wide enough to hide real faults. Medians keep
a short fault from leaking into the baseline. This is a batch, whole-window
fit: it needs at least two orbits of data and it uses data from the future
when judging a sample. The alarm time reported for latency is still causal
(see below).

| Detector | What it does | Catches | Why it is separate |
|---|---|---|---|
| `limits` | Yellow/red hard limits per channel from config. | Anything that actually crosses a limit. | This is what operators already trust and what a customer will ask for first. It says nothing about problems inside the limits. |
| `zscore` | Robust rolling z-score (median/MAD of the previous 120 residuals). Alarm on 3 consecutive samples at \|z\| >= 5, or one at >= 9. Flagged samples are kept out of the reference window for up to 360 samples, so a sustained step stays flagged instead of becoming the new normal. | Steps, spikes. | Fast and sensitive to abrupt changes. Blind to anything slower than its window (it adapts). |
| `flatline` | 8+ consecutive samples equal to within 2% of the channel's sensor resolution. | Stuck sensors. | A frozen value sits right in the normal range, so the other detectors see little until the orbit moves away from it. |
| `staleness` | A gap of more than 5 intervals, or a series that stopped while the rest of the fleet kept reporting. | Dropouts and silent channels. | Absence of data produces no samples to test. Single missed samples (the simulator drops some on purpose) are tolerated. |
| `cusum` | Two-sided CUSUM on the standardised residual (k=1, h=16, each sample clipped to +/-4 sigma, statistic capped so it recovers). | Slow drifts. | The rolling z-score adapts to a slow ramp and never fires. CUSUM accumulates it. |

Each detection carries `start`/`end` (retrospective extent) and
`detected_at`, the time the detector could first have raised the alarm using
only earlier samples. Latency is `detected_at` minus the labelled fault start.

**Incidents.** Detections on the same spacecraft and channel whose gaps are
under 30 minutes (debounce) become one incident, with the worst severity, the
earliest alarm time and a classified kind: dropout if staleness fired, stuck
if flatline fired, otherwise spike (short z-score burst, no CUSUM), drift
(CUSUM started well before any z-score alarm, or alone), step (sustained
shift), or `limit` (limits only). Severity: red for a red limit breach, a gap
of 15+ intervals, a z-score peak of 30+, or a flatline of 90+ samples;
everything else is yellow. CUSUM alone is never red.

## Measured results

Scoring rule: a fault counts as detected if some incident on the same
spacecraft and channel overlaps `[start - 10 min, end + 10 min]`. "Typed ok"
additionally requires one overlapping incident to have been classified as the
right fault type. An incident is "real" if it overlaps any labelled fault.
Faults: stuck, drift (6-20 sigma over 2-4 h), step (3-12 sigma, 1.5-3.3 h),
spike (5-20 sigma, 1-2 samples), dropout (20-90 min); 6 of each per 72 h run,
plus 2 more still in progress when the data ends.

**The thresholds were tuned on seeds 1-3** (mainly the CUSUM `k` and `h`; with
k=0.75, h=12 the drift detector raised 87 false alarms over those three runs).
Seed 7 is the default `tlmwatch demo` run, and seeds 11-15 were not used for
tuning. Treat the seed 11-15 table as the honest one.

Seeds 11-15 pooled (`tlmwatch benchmark --seeds 5 --first-seed 11`; 157 faults):

| Fault | n | Detected | Recall | Typed ok | Median latency | Max latency |
|---|---|---|---|---|---|---|
| stuck | 30 | 30 | 100.0% | 100.0% | 7 min | 7 min |
| drift | 30 | 30 | 100.0% | 100.0% | 33 min | 98 min |
| step | 35 | 35 | 100.0% | 80.0% | 2 min | 7 min |
| spike | 30 | 25 | 83.3% | 83.3% | 0 min | 1 min |
| dropout | 32 | 32 | 100.0% | 100.0% | 4 min | 4 min |
| **all** | 157 | 152 | 96.8% | | | |

Incident precision, same runs: 154 incidents, 152 real (98.7%), 2 false
alarms (0.02 per spacecraft-day). By predicted kind: stuck 30/30 real, dropout
32/32, step 28/28, spike 25/25, drift 37/39 real. Drift is where type
confusion lands: only 77% of incidents labelled "drift" overlap a real drift
fault, because a small step that only CUSUM notices is called a drift, and
step recall by type is 80% for the same reason.

Seed 7 (the `tlmwatch demo` default; 32 faults): 32/32 detected, 34 incidents,
2 false alarms (both labelled drift), drift incident precision 7/9, step typed
ok 6/7, median drift latency 28 min. Stuck, dropout and spike were all 6/6 or
7/7 with the same latencies as above.

What the numbers do and do not say:

- **Spikes are the weak spot.** The 5 missed spikes in seeds 11-15 were all
  small: 5.0 to 9.6 sigma of the channel's nominal noise, on one or two
  samples. After the orbital fit the residual spread is wider than the nominal
  noise, so they fall below the single-sample threshold of z = 9 and are too
  short for the 3-sample run rule. Lowering the threshold buys them back at
  the cost of false alarms on noisy channels; I did not tune for it.
- **Drift is detected late.** CUSUM needs the shift to accumulate: median 33
  min, worst 98 min after onset. Worst cases are the smallest drifts. A
  drift that is slow enough relative to the noise would be missed entirely.
- **Dropouts and stuck sensors are easy here** because the simulator makes
  them exact (no data, or bit-identical repeats). Real stuck sensors often
  jitter in the last bit.
- **Hard limits contributed almost nothing.** The injected faults are mostly
  inside limits, so no incident was caused by limits alone. The limits
  detector is unit-tested and runs, but this benchmark does not exercise it.
- **Ablation, seeds 11-15:** without CUSUM, overall recall falls from 96.8% to
  74.5% (drift 2/30). Without the z-score, it falls to 82.2% (spike 2/30) and
  every step is typed wrong.
- **Latency of 0 min** for steps and spikes is real: the alarm fires on the
  first or third flagged sample, within the one-minute sample interval for a
  spike.
- The simulator and the detectors were written together, and the simulated
  noise is Gaussian AR(1) with no heavy tails. Real telemetry will do worse.

## Tests

`pytest -q` runs 49 tests in about 4 s: each detector on constructed signals
(including negative cases), incident debounce and classification, ingest edge
cases, the HTTP API on a live local server, the static report, simulator
determinism, a check that ingest counts equal the injected noise, and an
end-to-end simulate, ingest, detect, score run on the seeded data that
requires at least 85% recall, 70% incident precision and complete detection of
stuck sensors and dropouts.

## Limits

- **Batch, not streaming.** `detect` reads the whole database and rewrites the
  incident tables. The orbital baseline is a whole-window fit. There is no
  incremental or live-tail mode, and the console is a replay: "now" is the
  newest sample, not the wall clock. It re-polls every 30 s.
- **Fixed cadence and period assumed.** The baseline bins by `period_s` and
  `interval_s` from config. Irregular sampling, per-spacecraft orbit
  differences, or a drifting period would need a different baseline.
- **No cross-channel reasoning.** Each channel is judged alone. Six channels
  on one spacecraft failing together show as six incidents, not one.
- **No incident lifecycle.** No acknowledgement, assignment, notes, or
  notification. The handover report has an empty notes box.
- **Dropouts are per channel**, not whole-spacecraft link loss.
- **Thresholds are hand-set** for the simulated channels. The limits in
  `config.py` are made up. A real deployment would take them from the
  spacecraft database.
- **Scale.** About 155k samples ingest, detect and score in about 3 s. SQLite
  and the pure-Python detectors are not sized for millions of samples per
  channel.
- **Security.** Plain HTTP, no authentication or TLS. Bind to localhost or put
  it behind something that does auth.
