"""Score incidents against ground-truth fault labels."""
import json
import os
import statistics
import tempfile

SLACK_S = 600
KINDS = ["stuck", "drift", "step", "spike", "dropout"]


def load_labels(path):
    with open(path) as fh:
        return json.load(fh)


def _overlaps(inc, f, slack):
    return (inc["sc"] == f["sc"] and inc["ch"] == f["ch"]
            and inc["start"] <= f["end"] + slack and inc["end"] >= f["start"] - slack)


def score(incidents, labels, slack=SLACK_S):
    """Return a result dict. A fault is detected when at least one incident on
    the same spacecraft/channel overlaps [start-slack, end+slack]. Latency is
    first-alarm time (causal) minus fault start."""
    faults = labels["faults"]
    per_fault = []
    for f in faults:
        ms = [i for i in incidents if _overlaps(i, f, slack)]
        lat = None
        if ms:
            lat = max(0, min(i["detected_at"] for i in ms) - f["start"])
        per_fault.append({
            "id": f["id"], "type": f["type"], "sc": f["sc"], "ch": f["ch"],
            "detected": bool(ms), "typed": any(i["kind"] == f["type"] for i in ms),
            "latency_s": lat, "n_incidents": len(ms),
            "kinds": sorted({i["kind"] for i in ms}),
        })
    per_type = {}
    for k in KINDS:
        pf = [p for p in per_fault if p["type"] == k]
        lats = [p["latency_s"] for p in pf if p["latency_s"] is not None]
        per_type[k] = {
            "n": len(pf), "detected": sum(p["detected"] for p in pf),
            "typed": sum(p["typed"] for p in pf),
            "latencies": lats,
        }
    inc_rows = []
    for i in incidents:
        ms = [f for f in faults if _overlaps(i, f, slack)]
        inc_rows.append({"id": i["id"], "kind": i["kind"], "sc": i["sc"], "ch": i["ch"],
                         "matched": bool(ms), "type_ok": any(f["type"] == i["kind"] for f in ms),
                         "start": i["start"], "end": i["end"], "severity": i["severity"],
                         "summary": i["summary"]})
    per_kind = {}
    for k in KINDS + ["limit"]:
        rows = [r for r in inc_rows if r["kind"] == k]
        per_kind[k] = {"incidents": len(rows), "matched": sum(r["matched"] for r in rows),
                       "type_ok": sum(r["type_ok"] for r in rows)}
    hours = labels.get("hours", 0)
    n_sc = len(labels.get("spacecraft", [])) or 1
    false_alarms = [r for r in inc_rows if not r["matched"]]
    return {
        "faults": len(faults), "detected": sum(p["detected"] for p in per_fault),
        "incidents": len(incidents), "matched_incidents": sum(r["matched"] for r in inc_rows),
        "false_alarms": false_alarms,
        "false_alarms_per_sc_day": len(false_alarms) / (n_sc * hours / 24.0) if hours else 0.0,
        "fragmented_faults": sum(1 for p in per_fault if p["n_incidents"] > 1),
        "per_type": per_type, "per_kind": per_kind, "per_fault": per_fault,
    }


def _pct(a, b):
    return "%5.1f%%" % (100.0 * a / b) if b else "   n/a"


def _med(xs):
    return "%6.1f" % (statistics.median(xs) / 60.0) if xs else "   n/a"


def _max(xs):
    return "%6.1f" % (max(xs) / 60.0) if xs else "   n/a"


def format_report(res, title=""):
    L = []
    if title:
        L.append(title)
    L.append("faults: %d   detected: %d (%s)   incidents: %d   matched to a fault: %d (%s)"
             % (res["faults"], res["detected"], _pct(res["detected"], res["faults"]).strip(),
                res["incidents"], res["matched_incidents"],
                _pct(res["matched_incidents"], res["incidents"]).strip()))
    L.append("false-alarm incidents: %d (%.2f per spacecraft-day)   faults split over >1 incident: %d"
             % (len(res["false_alarms"]), res["false_alarms_per_sc_day"], res["fragmented_faults"]))
    L.append("")
    L.append("%-9s %4s %9s %8s %9s %12s %12s" % (
        "fault", "n", "detected", "recall", "typed ok", "med lat min", "max lat min"))
    for k in KINDS:
        t = res["per_type"][k]
        L.append("%-9s %4d %9d %8s %9s %12s %12s" % (
            k, t["n"], t["detected"], _pct(t["detected"], t["n"]), _pct(t["typed"], t["n"]),
            _med(t["latencies"]), _max(t["latencies"])))
    L.append("")
    L.append("%-10s %9s %9s %10s %9s" % ("predicted", "incidents", "real", "precision", "type ok"))
    for k in KINDS + ["limit"]:
        p = res["per_kind"][k]
        L.append("%-10s %9d %9d %10s %9s" % (
            k, p["incidents"], p["matched"], _pct(p["matched"], p["incidents"]),
            _pct(p["type_ok"], p["incidents"]) if k != "limit" else "n/a"))
    L.append("")
    L.append("typed ok = an overlapping incident was classified as the right fault type.")
    L.append("real = incident overlaps a labelled fault on the same spacecraft/channel.")
    return "\n".join(L)


def merge_results(results):
    """Pool several seeds into one result-like dict (sums, not averages)."""
    out = {"faults": 0, "detected": 0, "incidents": 0, "matched_incidents": 0,
           "false_alarms": [], "fragmented_faults": 0, "hours_sc": 0.0,
           "per_type": {k: {"n": 0, "detected": 0, "typed": 0, "latencies": []} for k in KINDS},
           "per_kind": {k: {"incidents": 0, "matched": 0, "type_ok": 0} for k in KINDS + ["limit"]}}
    for r, hsc in results:
        for key in ("faults", "detected", "incidents", "matched_incidents", "fragmented_faults"):
            out[key] += r[key]
        out["false_alarms"] += r["false_alarms"]
        out["hours_sc"] += hsc
        for k in KINDS:
            for f in ("n", "detected", "typed"):
                out["per_type"][k][f] += r["per_type"][k][f]
            out["per_type"][k]["latencies"] += r["per_type"][k]["latencies"]
        for k in KINDS + ["limit"]:
            for f in ("incidents", "matched", "type_ok"):
                out["per_kind"][k][f] += r["per_kind"][k][f]
    out["false_alarms_per_sc_day"] = len(out["false_alarms"]) / (out["hours_sc"] / 24.0) if out["hours_sc"] else 0.0
    return out


def run_pipeline(workdir, seed=7, hours=72, cfg=None, messiness=0.002):
    """simulate -> ingest -> detect -> score in a working directory."""
    from . import sim, store, detect
    from .config import load_config
    cfg = cfg or load_config()
    tpath, lpath, labels, _ = sim.write(workdir, seed=seed, hours=hours, messiness=messiness)
    con = store.init_db(os.path.join(workdir, "tlm.db"), reset=True)
    stats = store.ingest_file(con, tpath)
    _, incidents = detect.run_detection(con, cfg)
    res = score(incidents, labels)
    con.close()
    return res, labels, stats


def benchmark(seeds, hours=72, cfg=None):
    pooled = []
    per_seed = []
    for s in seeds:
        with tempfile.TemporaryDirectory() as d:
            res, labels, _ = run_pipeline(d, seed=s, hours=hours, cfg=cfg)
        per_seed.append((s, res))
        pooled.append((res, len(labels["spacecraft"]) * hours))
    return merge_results(pooled), per_seed
