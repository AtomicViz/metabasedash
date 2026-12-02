"""Read-side queries shared by the HTTP server, the CLI and the report."""
import datetime

from . import store
from .config import channel_cfg, CHANNEL_ORDER

ACTIVE_WINDOW_S = 3600
RANK = {"ok": 0, "yellow": 1, "stale": 2, "red": 3}


def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


def _row(r):
    d = dict(r)
    d["detectors"] = d["detectors"].split(",") if d.get("detectors") else []
    return d


def incidents(con, sc=None, ch=None, severity=None, since=None, until=None, limit=None):
    q = "SELECT * FROM incidents WHERE 1=1"
    a = []
    if sc:
        q += " AND sc=?"; a.append(sc)
    if ch:
        q += " AND ch=?"; a.append(ch)
    if severity:
        q += " AND severity=?"; a.append(severity)
    if since is not None:
        q += " AND end>=?"; a.append(since)
    if until is not None:
        q += " AND start<=?"; a.append(until)
    q += " ORDER BY start, id"
    if limit:
        q += " LIMIT %d" % int(limit)
    return [_row(r) for r in con.execute(q, a)]


def summary(con):
    lo, hi, n = store.data_bounds(con)
    incs = incidents(con)
    return {
        "start": lo, "now": hi, "n_samples": n,
        "spacecraft": [r[0] for r in con.execute("SELECT DISTINCT sc FROM samples ORDER BY sc")],
        "ingest": store.get_meta(con, "ingest", {}),
        "detect": store.get_meta(con, "detect", {}),
        "incidents": {"total": len(incs),
                      "red": sum(1 for i in incs if i["severity"] == "red"),
                      "yellow": sum(1 for i in incs if i["severity"] == "yellow")},
    }


def limit_state(v, limits):
    if "red_high" in limits and v > limits["red_high"]:
        return "red"
    if "red_low" in limits and v < limits["red_low"]:
        return "red"
    if "yellow_high" in limits and v > limits["yellow_high"]:
        return "yellow"
    if "yellow_low" in limits and v < limits["yellow_low"]:
        return "yellow"
    return "ok"


def _max_state(states):
    return max(states, key=lambda s: RANK[s]) if states else "ok"


def fleet(con, cfg):
    lo, now, _ = store.data_bounds(con)
    if now is None:
        return {"now": None, "spacecraft": []}
    interval = cfg["interval_s"]
    active = incidents(con, since=now - ACTIVE_WINDOW_S)
    last = {(r[0], r[1]): (r[2], r[3]) for r in con.execute(
        "SELECT s.sc, s.ch, s.ts, s.v FROM samples s JOIN "
        "(SELECT sc, ch, MAX(ts) m FROM samples GROUP BY sc, ch) x "
        "ON s.sc=x.sc AND s.ch=x.ch AND s.ts=x.m")}
    out = []
    for sc in sorted({k[0] for k in last}):
        chans = []
        names = sorted({k[1] for k in last if k[0] == sc},
                       key=lambda c: CHANNEL_ORDER.index(c) if c in CHANNEL_ORDER else 99)
        for ch in names:
            ts, v = last[(sc, ch)]
            cc = channel_cfg(cfg, ch)
            states = [limit_state(v, cc.get("limits", {}))]
            incs = [i for i in active if i["sc"] == sc and i["ch"] == ch]
            states += [i["severity"] for i in incs]
            status = _max_state(states)
            # no recent data overrides everything: the last value is not current
            if now - ts > cfg["detectors"]["staleness"]["gap_factor"] * interval:
                status = "stale"
            chans.append({"ch": ch, "unit": cc.get("unit", ""), "last_ts": ts, "value": v,
                          "status": status, "incidents": [i["id"] for i in incs]})
        out.append({"sc": sc, "status": _max_state([c["status"] for c in chans]),
                    "channels": chans})
    return {"now": now, "active_window_s": ACTIVE_WINDOW_S, "spacecraft": out}


def downsample(ts, vs, max_points):
    """Min/max bucket decimation so spikes survive."""
    n = len(ts)
    if n <= max_points:
        return list(zip(ts, vs))
    buckets = max(1, max_points // 2)
    out = []
    for b in range(buckets):
        lo, hi = b * n // buckets, (b + 1) * n // buckets
        if lo >= hi:
            continue
        seg = range(lo, hi)
        imin = min(seg, key=lambda i: vs[i])
        imax = max(seg, key=lambda i: vs[i])
        for i in sorted({imin, imax}):
            out.append((ts[i], vs[i]))
    return out


def series(con, cfg, sc, ch, start=None, end=None, max_points=1200):
    ts, vs = store.load_series(con, sc, ch, start, end)
    cc = channel_cfg(cfg, ch)
    lo = start if start is not None else (ts[0] if ts else None)
    hi = end if end is not None else (ts[-1] if ts else None)
    incs = incidents(con, sc=sc, ch=ch, since=lo, until=hi) if lo is not None else []
    pts = downsample(ts, vs, max_points)
    thr = cfg["detectors"]["staleness"]["gap_factor"] * cfg["interval_s"]
    gaps = [[a + cfg["interval_s"], b - cfg["interval_s"]]
            for a, b in zip(ts, ts[1:]) if b - a > thr]
    return {"gaps": gaps, "sc": sc, "ch": ch, "unit": cc.get("unit", ""), "interval_s": cfg["interval_s"],
            "limits": cc.get("limits", {}), "n_raw": len(ts),
            "points": [[t, round(v, 5)] for t, v in pts], "incidents": incs}
