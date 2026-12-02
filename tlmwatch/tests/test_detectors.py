import random

from conftest import make_signal, PERIOD, STEP
from tlmwatch import detect

MIN_SIGMA = 0.05


def _res(ts, vs):
    return detect.residuals(ts, vs, PERIOD, STEP)


def test_orbital_residual_removes_periodic_component():
    ts, vs = make_signal(noise=0.1)
    res = _res(ts, vs)
    assert max(abs(r) for r in res) < 0.6          # noise only, not the +/-7 swing
    assert detect.robust_sigma(res, 0.01) < 0.2
    assert detect.robust_sigma(vs, 0.01) > 3       # raw signal is dominated by the orbit


def test_zscore_quiet_on_clean_periodic_signal():
    ts, vs = make_signal(noise=0.1, seed=3)
    out = detect.detect_zscore(ts, _res(ts, vs), {"window": 120, "z_low": 5, "z_high": 9,
                                                  "min_run": 3, "max_freeze": 360, "z_red": 30},
                               MIN_SIGMA, STEP)
    assert out == []


def test_zscore_finds_step_and_spans_it():
    ts, vs = make_signal(noise=0.1, seed=4)
    for i in range(1500, 1650):
        vs[i] += 1.2                               # 12 sigma step
    p = {"window": 120, "z_low": 5, "z_high": 9, "min_run": 3, "max_freeze": 360, "z_red": 30}
    out = detect.detect_zscore(ts, _res(ts, vs), p, MIN_SIGMA, STEP)
    assert len(out) == 1                           # freeze keeps it one detection
    d = out[0]
    assert abs(d["start"] - ts[1500]) <= 2 * STEP
    assert d["end"] >= ts[1640]
    assert d["detected_at"] - ts[1500] <= 5 * STEP


def test_zscore_single_sample_spike():
    ts, vs = make_signal(noise=0.1, seed=5)
    vs[2000] += 2.0
    p = {"window": 120, "z_low": 5, "z_high": 9, "min_run": 3, "max_freeze": 360, "z_red": 30}
    out = detect.detect_zscore(ts, _res(ts, vs), p, MIN_SIGMA, STEP)
    assert len(out) == 1 and out[0]["start"] == out[0]["end"] == ts[2000]


def test_zscore_ignores_small_excursion():
    ts, vs = make_signal(noise=0.1, seed=6)
    vs[2000] += 0.3                                 # 3 sigma: normal tail
    p = {"window": 120, "z_low": 5, "z_high": 9, "min_run": 3, "max_freeze": 360, "z_red": 30}
    assert detect.detect_zscore(ts, _res(ts, vs), p, MIN_SIGMA, STEP) == []


def test_flatline_detects_frozen_value_with_causal_alarm_time():
    ts, vs = make_signal(noise=0.1, seed=7)
    frozen = vs[1000]
    for i in range(1000, 1030):
        vs[i] = frozen
    p = {"min_run": 8, "eps_sigma": 0.02, "red_run": 90}
    out = detect.detect_flatline(ts, vs, p, MIN_SIGMA)
    assert len(out) == 1
    assert out[0]["start"] == ts[1000] and out[0]["end"] == ts[1029]
    assert out[0]["detected_at"] == ts[1007]       # 8th identical sample
    assert out[0]["severity"] == "yellow"


def test_flatline_ignores_short_runs_and_noise():
    ts, vs = make_signal(noise=0.1, seed=8)
    for i in range(500, 505):
        vs[i] = vs[500]
    assert detect.detect_flatline(ts, vs, {"min_run": 8, "eps_sigma": 0.02, "red_run": 90}, MIN_SIGMA) == []


def test_staleness_gap_and_trailing():
    ts = [i * STEP for i in range(100)]
    ts = [t for t in ts if not 30 <= t // STEP < 50]     # 20 missing samples
    out = detect.detect_staleness(ts, {"gap_factor": 5, "red_factor": 15}, STEP, now=99 * STEP)
    assert len(out) == 1
    assert out[0]["start"] == 29 * STEP + STEP and out[0]["end"] == 50 * STEP - STEP
    assert out[0]["detected_at"] == 29 * STEP + 5 * STEP
    assert out[0]["severity"] == "red"
    # a series that just stops while the fleet clock moves on
    out = detect.detect_staleness(ts, {"gap_factor": 5, "red_factor": 15}, STEP, now=99 * STEP + 3600)
    assert any(d["end"] == 99 * STEP + 3600 for d in out)


def test_staleness_tolerates_single_missed_samples():
    ts = [i * STEP for i in range(200) if i % 7 != 3]
    assert detect.detect_staleness(ts, {"gap_factor": 5, "red_factor": 15}, STEP, now=ts[-1]) == []


def test_cusum_catches_slow_drift_that_zscore_misses():
    ts, vs = make_signal(noise=0.1, seed=9)
    for i in range(1500, 1740):
        vs[i] += 1.5 * (i - 1500) / 240            # ramps to 15 sigma over 4 h
    res = _res(ts, vs)
    z = detect.detect_zscore(ts, res, {"window": 120, "z_low": 5, "z_high": 9, "min_run": 3,
                                       "max_freeze": 360, "z_red": 30}, MIN_SIGMA, STEP)
    c = detect.detect_cusum(ts, res, {"k": 1.0, "h": 16.0, "cap_factor": 3.0}, MIN_SIGMA)
    assert len(c) == 1 and c[0]["start"] <= ts[1650]
    assert c[0]["detected_at"] < ts[1740]
    # the rolling z-score only wakes up late, if at all
    assert not z or z[0]["detected_at"] > c[0]["detected_at"]


def test_cusum_quiet_on_noise_and_spike():
    ts, vs = make_signal(noise=0.1, seed=10)
    vs[2000] += 3.0
    res = _res(ts, vs)
    assert detect.detect_cusum(ts, res, {"k": 1.0, "h": 16.0, "cap_factor": 3.0}, MIN_SIGMA) == []


def test_limits_yellow_red_and_runs():
    limits = {"yellow_low": 10, "red_low": 5, "yellow_high": 20, "red_high": 25}
    ts = [i * STEP for i in range(40)]
    vs = [15.0] * 40
    for i in (5, 6):
        vs[i] = 21                                   # yellow high
    for i in (20, 21, 22):
        vs[i] = 4                                    # red low
    vs[30] = 18
    out = detect.detect_limits(ts, vs, limits, STEP)
    assert [(d["severity"], d["start"], d["end"]) for d in out] == [
        ("yellow", 5 * STEP, 6 * STEP), ("red", 20 * STEP, 22 * STEP)]
    assert "red_low" in out[1]["detail"]


def test_limits_run_escalates_to_red():
    limits = {"yellow_high": 20, "red_high": 25}
    ts = [i * STEP for i in range(10)]
    vs = [15, 21, 22, 26, 22, 15, 15, 15, 15, 15]
    out = detect.detect_limits(ts, vs, limits, STEP)
    assert len(out) == 1 and out[0]["severity"] == "red"


def test_detect_series_runs_all_and_respects_enabled_flags(cfg):
    import copy
    ts, vs = make_signal(noise=0.05, seed=11, base=28.0, amp=0.5)
    for i in range(1200, 1260):
        vs[i] = vs[1200]
    out = detect.detect_series(ts, vs, "batt_v", cfg)
    assert "flatline" in {d["detector"] for d in out}
    c2 = copy.deepcopy(cfg)
    c2["detectors"]["flatline"]["enabled"] = False
    assert "flatline" not in {d["detector"] for d in detect.detect_series(ts, vs, "batt_v", c2)}
