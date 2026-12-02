"""Group raw detections into incidents."""

SEV_RANK = {"yellow": 1, "red": 2}


def classify(dets, interval_s):
    """Guess the fault type from which detectors fired.

    Priority: gap -> dropout; frozen value -> stuck; then residual detectors:
    a short z-score burst with no CUSUM is a spike; a CUSUM alarm that began
    well before any z-score alarm is a drift; otherwise a shift is a step.
    Limit-only incidents stay "limit".
    """
    by = {}
    for d in dets:
        by.setdefault(d["detector"], []).append(d)
    if "staleness" in by:
        return "dropout"
    if "flatline" in by:
        return "stuck"
    z, c = by.get("zscore"), by.get("cusum")
    if z or c:
        if c and not z:
            return "drift"
        if c and z:
            if min(d["start"] for d in c) < min(d["start"] for d in z) - 10 * interval_s:
                return "drift"
            return "step"
        if max(d["end"] - d["start"] for d in z) <= 2 * interval_s:
            return "spike"
        return "step"
    return "limit"


def group_detections(dets, debounce_s, interval_s=60):
    """One incident per cluster of detections on the same spacecraft/channel
    whose gaps are no longer than debounce_s."""
    by_series = {}
    for d in dets:
        by_series.setdefault((d["sc"], d["ch"]), []).append(d)
    clusters = []
    for (sc, ch), ds in by_series.items():
        ds = sorted(ds, key=lambda d: (d["start"], d["end"]))
        cur = None
        for d in ds:
            if cur and d["start"] <= cur["end"] + debounce_s:
                cur["dets"].append(d)
                cur["end"] = max(cur["end"], d["end"])
            else:
                cur = {"sc": sc, "ch": ch, "dets": [d], "end": d["end"]}
                clusters.append(cur)
    out = []
    for c in clusters:
        ds = c["dets"]
        sev = max((d["severity"] for d in ds), key=lambda s: SEV_RANK[s])
        kind = classify(ds, interval_s)
        detectors = sorted({d["detector"] for d in ds})
        main = max(ds, key=lambda d: (SEV_RANK[d["severity"]], d["score"]))
        out.append({
            "sc": c["sc"], "ch": c["ch"], "kind": kind, "severity": sev,
            "start": min(d["start"] for d in ds), "end": c["end"],
            "detected_at": min(d["detected_at"] for d in ds),
            "detectors": detectors, "n_detections": len(ds),
            "peak": max(d["score"] for d in ds),
            "summary": "%s: %s" % (kind, main["detail"]),
        })
    out.sort(key=lambda i: (i["start"], i["sc"], i["ch"]))
    for n, i in enumerate(out, 1):
        i["id"] = "INC-%04d" % n
    return out
