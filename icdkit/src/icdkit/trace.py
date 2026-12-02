"""Requirements traceability matrix."""


def build_trace(icd, requirements):
    """Return dict with per-requirement coverage.

    coverage: {req_id: [items]} where item is "PACKET" or "PACKET.field".
    """
    coverage = {rid: [] for rid in requirements}
    unknown = {}
    for p in icd.packets:
        for r in p.requirements:
            (coverage if r in coverage else unknown).setdefault(r, []).append(p.name)
        for f in p.fields:
            for r in f.requirements:
                (coverage if r in coverage else unknown).setdefault(r, []).append("%s.%s" % (p.name, f.name))
    covered = [r for r in requirements if coverage[r]]
    uncovered = [r for r in requirements if not coverage[r]]
    return {"requirements": requirements, "coverage": coverage, "covered": covered,
            "uncovered": uncovered, "unknown": unknown}


def render_text(t, icd):
    reqs = t["requirements"]
    lines = ["Traceability: %s v%s" % (icd.name, icd.version), ""]
    w = max(len(r) for r in reqs) if reqs else 4
    for rid in reqs:
        items = t["coverage"][rid]
        lines.append("%-*s  %s" % (w, rid, ", ".join(items) if items else "** NOT COVERED **"))
        lines.append("%-*s    %s" % (w, "", reqs[rid]["text"]))
    lines.append("")
    lines.append("Covered: %d of %d requirements" % (len(t["covered"]), len(reqs)))
    if t["uncovered"]:
        lines.append("Uncovered: " + ", ".join(t["uncovered"]))
    if t["unknown"]:
        lines.append("Referenced but not defined: " + ", ".join("%s (%s)" % (k, ", ".join(v)) for k, v in sorted(t["unknown"].items())))
    return "\n".join(lines)


def render_markdown(t, icd, heading=2):
    reqs = t["requirements"]
    h = "#" * heading
    out = ["%s Requirements traceability" % h, "",
           "%d of %d requirements are covered." % (len(t["covered"]), len(reqs)), "",
           "| Requirement | Text | Covered by |", "|---|---|---|"]
    for rid, info in reqs.items():
        items = t["coverage"][rid]
        cov = ", ".join("`%s`" % i for i in items) if items else "**not covered**"
        out.append("| %s | %s | %s |" % (rid, info["text"].replace("|", "\\|"), cov))
    return "\n".join(out)


def to_json(t):
    return {"covered": t["covered"], "uncovered": t["uncovered"], "unknown": t["unknown"],
            "coverage": t["coverage"], "total": len(t["requirements"])}
