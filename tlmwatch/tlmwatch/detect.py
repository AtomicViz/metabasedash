"""Detectors. Each takes a series (ts list, value list) and returns a list of
detection dicts:

    {"detector", "severity" (yellow|red), "start", "end", "detected_at",
     "score", "detail"}

start/end describe the anomalous span (retrospective); detected_at is the
timestamp at which the detector could first have raised the alarm using only
data up to that point, which is what detection latency is measured against.
"""
import bisect
import collections
import statistics

from .config import channel_cfg
from . import store

MAD_SCALE = 1.4826


def _det(detector, severity, start, end, detected_at, score, detail):
    return {"detector": detector, "severity": severity, "start": int(start),
            "end": int(end), "detected_at": int(detected_at),
            "score": round(float(score), 3), "detail": detail}


# ---------------------------------------------------------------- baseline

def _bin(t, period_s, nbins):
    """Nearest phase bin, in integer arithmetic (float division put exact
    multiples of the interval into the wrong bin about half the time)."""
    return ((int(t) % period_s) * nbins * 2 + period_s) // (2 * period_s) % nbins


def orbital_profile(ts, vs, period_s, interval_s):
    """Median value per orbital-phase bin. Returns (profile, nbins).

    Bins are one sample interval wide (period/interval bins). The median keeps
    short faults from leaking into the profile. With less than two orbits of
    data there is nothing to average, so the profile is flat (global median).
    """
    nbins = max(1, int(round(period_s / interval_s)))
    if len(vs) < 2 * nbins:
        m = statistics.median(vs) if vs else 0.0
        return [m] * nbins, nbins
    bins = [[] for _ in range(nbins)]
    for t, v in zip(ts, vs):
        bins[_bin(t, period_s, nbins)].append(v)
    gm = statistics.median(vs)
    prof = [statistics.median(b) if b else gm for b in bins]
    return prof, nbins


def residuals(ts, vs, period_s, interval_s):
    prof, nbins = orbital_profile(ts, vs, period_s, interval_s)
    return [v - prof[_bin(t, period_s, nbins)] for t, v in zip(ts, vs)]


def robust_sigma(xs, floor):
    if not xs:
        return floor
    med = statistics.median(xs)
    mad = statistics.median([abs(x - med) for x in xs])
    return max(MAD_SCALE * mad, floor)


# ---------------------------------------------------------------- detectors

def detect_limits(ts, vs, limits, interval_s):
    out = []
    run = None

    def level(v):
        if "red_high" in limits and v > limits["red_high"]:
            return "red", "red_high", limits["red_high"]
        if "red_low" in limits and v < limits["red_low"]:
            return "red", "red_low", limits["red_low"]
        if "yellow_high" in limits and v > limits["yellow_high"]:
            return "yellow", "yellow_high", limits["yellow_high"]
        if "yellow_low" in limits and v < limits["yellow_low"]:
            return "yellow", "yellow_low", limits["yellow_low"]
        return None

    def close(run):
        sev = "red" if any(r == "red" for r in run["sev"]) else "yellow"
        worst = run["worst"]
        out.append(_det("limits", sev, run["start"], run["end"], run["start"],
                        abs(worst[0] - worst[2]),
                        "%s limit %g exceeded (peak %.4g)" % (worst[1], worst[2], worst[0])))

    for t, v in zip(ts, vs):
        lv = level(v)
        if lv is None:
            if run:
                close(run)
                run = None
            continue
        if run and t - run["end"] > 3 * interval_s:
            close(run)
            run = None
        if run is None:
            run = {"start": t, "end": t, "sev": [], "worst": (v, lv[1], lv[2])}
        run["end"] = t
        run["sev"].append(lv[0])
        if abs(v - lv[2]) > abs(run["worst"][0] - run["worst"][2]):
            run["worst"] = (v, lv[1], lv[2])
    if run:
        close(run)
    return out


def detect_zscore(ts, res, p, min_sigma, interval_s):
    """Robust rolling z-score on the orbital residual.

    The reference window is the previous `window` residuals. Samples that are
    themselves flagged are kept out of the window ("freeze") for up to
    `max_freeze` samples, so a sustained step stays flagged instead of becoming
    the new normal after half a window. Flag: |z| >= z_low; an alarm needs
    min_run consecutive same-sign flags, or one sample with |z| >= z_high.
    """
    W, z_low, z_high = p["window"], p["z_low"], p["z_high"]
    min_run, max_freeze = p["min_run"], p["max_freeze"]
    min_fill = max(20, W // 4)
    dq = collections.deque()
    srt = []
    med = 0.0
    sigma = min_sigma
    since_scale = 0
    freeze = 0
    out = []
    run = None  # dict: i0, i1, sign, peak, alarm_i

    def close():
        r = run
        if r["alarm_i"] is None:
            return
        sev = "red" if r["peak"] >= p["z_red"] else "yellow"
        out.append(_det("zscore", sev, ts[r["i0"]], ts[r["i1"]], ts[r["alarm_i"]],
                        r["peak"], "peak |z|=%.1f, %s excursion of the residual, %d sample(s)"
                        % (r["peak"], "positive" if r["sign"] > 0 else "negative",
                           r["i1"] - r["i0"] + 1)))

    for i, r in enumerate(res):
        flagged = False
        z = 0.0
        if len(srt) >= min_fill:
            n = len(srt)
            med = srt[n // 2] if n % 2 else 0.5 * (srt[n // 2 - 1] + srt[n // 2])
            if since_scale <= 0:
                devs = sorted(abs(x - med) for x in srt)
                m = devs[n // 2] if n % 2 else 0.5 * (devs[n // 2 - 1] + devs[n // 2])
                sigma = max(MAD_SCALE * m, min_sigma)
                since_scale = 10
            since_scale -= 1
            z = (r - med) / sigma
            flagged = abs(z) >= z_low
        # run tracking
        if flagged:
            sign = 1 if z > 0 else -1
            if run and (run["sign"] != sign or ts[i] - ts[run["i1"]] > 3 * interval_s):
                close()
                run = None
            if run is None:
                run = {"i0": i, "i1": i, "sign": sign, "peak": 0.0, "alarm_i": None}
            run["i1"] = i
            run["peak"] = max(run["peak"], abs(z))
            if run["alarm_i"] is None and (i - run["i0"] + 1 >= min_run or abs(z) >= z_high):
                run["alarm_i"] = i
        elif run:
            close()
            run = None
        # window update
        if flagged and freeze < max_freeze:
            freeze += 1
            continue
        if not flagged:
            freeze = 0
        dq.append(r)
        bisect.insort(srt, r)
        if len(dq) > W:
            old = dq.popleft()
            del srt[bisect.bisect_left(srt, old)]
    if run:
        close()
    return out


def detect_flatline(ts, vs, p, min_sigma):
    eps = p["eps_sigma"] * min_sigma
    out = []
    i = 0
    n = len(vs)
    while i < n:
        j = i
        while j + 1 < n and abs(vs[j + 1] - vs[j]) <= eps:
            j += 1
        length = j - i + 1
        if length >= p["min_run"]:
            sev = "red" if length >= p["red_run"] else "yellow"
            out.append(_det("flatline", sev, ts[i], ts[j], ts[i + p["min_run"] - 1],
                            length, "value frozen at %.5g for %d samples" % (vs[i], length)))
        i = j + 1
    return out


def detect_staleness(ts, p, interval_s, now):
    out = []
    thr = p["gap_factor"] * interval_s
    red = p["red_factor"] * interval_s
    for a, b in zip(ts, ts[1:]):
        dt = b - a
        if dt > thr:
            out.append(_det("staleness", "red" if dt >= red else "yellow",
                            a + interval_s, b - interval_s, a + thr, dt / interval_s,
                            "no data for %d s (%.0f missed samples)" % (dt, dt / interval_s - 1)))
    if ts and now - ts[-1] > thr:
        dt = now - ts[-1]
        out.append(_det("staleness", "red" if dt >= red else "yellow",
                        ts[-1] + interval_s, now, ts[-1] + thr, dt / interval_s,
                        "stale: nothing received for the last %d s" % dt))
    return out


def detect_cusum(ts, res, p, min_sigma):
    """Two-sided CUSUM on the orbital residual, standardised with the series'
    own robust sigma. Each sample is clipped to +/-4 sigma so one spike cannot
    trip it; the statistic is capped so it recovers quickly when the signal
    returns. Alarm start is the last time the statistic was zero.
    """
    if len(res) < 30:
        return []
    mu = statistics.median(res)
    sigma = robust_sigma(res, min_sigma)
    k, h = p["k"], p["h"]
    cap = p["cap_factor"] * h
    out = []
    for sgn, name in ((1, "upward"), (-1, "downward")):
        s = 0.0
        last_zero = -1
        alarm = None
        for i, r in enumerate(res):
            z = max(-4.0, min(4.0, sgn * (r - mu) / sigma))
            s = min(cap, max(0.0, s + z - k))
            if s == 0.0:
                last_zero = i
            if alarm is None:
                if s > h:
                    alarm = {"i0": last_zero + 1, "det": i, "peak": s, "last": i}
            else:
                if s > h / 2:
                    alarm["last"] = i
                    alarm["peak"] = max(alarm["peak"], s)
                else:
                    out.append(_cusum_det(ts, alarm, name, cap))
                    alarm = None
        if alarm:
            out.append(_cusum_det(ts, alarm, name, cap))
    return out


def _cusum_det(ts, a, name, cap):  # CUSUM alone is never red: it says 'shifted', not 'how bad'
    return _det("cusum", "yellow", ts[a["i0"]],
                ts[a["last"]], ts[a["det"]], a["peak"],
                "sustained %s shift of the residual (CUSUM peak %.1f)" % (name, a["peak"]))


# ---------------------------------------------------------------- driver

def detect_series(ts, vs, ch, cfg, now=None):
    """Run every enabled detector on one series."""
    if not ts:
        return []
    d = cfg["detectors"]
    cc = channel_cfg(cfg, ch)
    interval = cfg["interval_s"]
    min_sigma = cc["min_sigma"]
    now = ts[-1] if now is None else now
    out = []
    if d["limits"]["enabled"] and cc.get("limits"):
        out += detect_limits(ts, vs, cc["limits"], interval)
    if d["staleness"]["enabled"]:
        out += detect_staleness(ts, d["staleness"], interval, now)
    if d["flatline"]["enabled"]:
        out += detect_flatline(ts, vs, d["flatline"], min_sigma)
    if d["zscore"]["enabled"] or d["cusum"]["enabled"]:
        res = residuals(ts, vs, cfg["period_s"], interval)
        if d["zscore"]["enabled"]:
            out += detect_zscore(ts, res, d["zscore"], min_sigma, interval)
        if d["cusum"]["enabled"]:
            out += detect_cusum(ts, res, d["cusum"], min_sigma)
    return out


def run_detection(con, cfg):
    """Detect on every series in the DB and (re)write detections + incidents."""
    from .incidents import group_detections
    _, now, _ = store.data_bounds(con)
    all_det = []
    for sc, ch in store.series_list(con):
        ts, vs = store.load_series(con, sc, ch)
        for d in detect_series(ts, vs, ch, cfg, now):
            d["sc"], d["ch"] = sc, ch
            all_det.append(d)
    incidents = group_detections(all_det, cfg["incidents"]["debounce_s"], cfg["interval_s"])
    con.execute("DELETE FROM detections")
    con.execute("DELETE FROM incidents")
    con.executemany(
        "INSERT INTO detections(sc,ch,detector,severity,start,end,detected_at,score,detail)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        [(d["sc"], d["ch"], d["detector"], d["severity"], d["start"], d["end"],
          d["detected_at"], d["score"], d["detail"]) for d in all_det])
    con.executemany(
        "INSERT INTO incidents(id,sc,ch,kind,severity,start,end,detected_at,detectors,"
        "n_detections,peak,summary) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        [(i["id"], i["sc"], i["ch"], i["kind"], i["severity"], i["start"], i["end"],
          i["detected_at"], ",".join(i["detectors"]), i["n_detections"], i["peak"],
          i["summary"]) for i in incidents])
    store.set_meta(con, "detect", {"detections": len(all_det), "incidents": len(incidents)})
    con.commit()
    return all_det, incidents
