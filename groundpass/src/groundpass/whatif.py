"""Station-loss what-if: re-plan without one station and compare."""
from __future__ import annotations

from .model import Station
from .report import table
from .scheduler import ScheduleResult, schedule


def drop_station(passes, stations: list[Station], demand, start, end, name: str, **kw):
    names = [s.name for s in stations]
    if name not in names:
        raise KeyError(f"unknown station '{name}'; known: {', '.join(names)}")
    base = schedule(passes, stations, demand, start, end, **kw)
    kept = [s for s in stations if s.name != name]
    alt = schedule([p for p in passes if p.station != name], kept, demand, start, end, **kw)
    return base, alt


def compare(base: ScheduleResult, alt: ScheduleResult, dropped: str) -> dict:
    b = {r["satellite"]: r for r in base.satellite_summary()}
    a = {r["satellite"]: r for r in alt.satellite_summary()}
    rows = []
    for sat in base.satellites:
        rb, ra = b[sat], a[sat]
        rows.append({
            "satellite": sat,
            "priority": rb["priority"],
            "required_min": rb["required_min"],
            "visible_min_before": rb["visible_min"],
            "visible_min_after": ra["visible_min"],
            "booked_min_before": rb["scheduled_min"],
            "booked_min_after": ra["scheduled_min"],
            "met_before": rb["met"],
            "met_after": ra["met"],
            "max_gap_h_before": rb["max_gap_h"],
            "max_gap_h_after": ra["max_gap_h"],
            "lost_all_visibility": rb["visible_min"] > 0 and ra["visible_min"] == 0,
        })
    def short(res):
        return round(sum(u.shortfall_min for u in res.unmet), 1)
    return {
        "dropped_station": dropped,
        "contacts_before": len(base.contacts),
        "contacts_after": len(alt.contacts),
        "unmet_minutes_before": short(base),
        "unmet_minutes_after": short(alt),
        "satellites_short_before": sorted({u.satellite for u in base.unmet}),
        "satellites_short_after": sorted({u.satellite for u in alt.unmet}),
        "satellites": rows,
        "unmet_after": [u.to_dict() for u in alt.unmet],
    }


def compare_text(c: dict) -> str:
    out = [f"WHAT-IF: lose station {c['dropped_station']}", ""]
    rows = []
    for r in c["satellites"]:
        status = {(True, True): "met", (True, False): "NOW SHORT", (False, False): "short (already)",
                  (False, True): "met (now)"}[(r["met_before"], r["met_after"])]
        if r["lost_all_visibility"]:
            status += ", NO VISIBILITY"
        rows.append([r["satellite"], r["priority"], r["required_min"],
                     f"{r['visible_min_before']} -> {r['visible_min_after']}",
                     f"{r['booked_min_before']} -> {r['booked_min_after']}",
                     f"{r['max_gap_h_before']} -> {r['max_gap_h_after']}", status])
    out.append(table(["satellite", "prio", "need min", "visible min", "booked min", "longest gap h", "status"],
                     rows, "lrrrrrl"))
    out.append("")
    out.append(f"contacts: {c['contacts_before']} -> {c['contacts_after']}   "
               f"unmet minutes: {c['unmet_minutes_before']} -> {c['unmet_minutes_after']}")
    newly = sorted(set(c["satellites_short_after"]) - set(c["satellites_short_before"]))
    out.append("newly short: " + (", ".join(newly) if newly else "none"))
    if c["unmet_after"]:
        out.append("")
        out.append("UNMET DEMAND WITHOUT " + c["dropped_station"])
        out.append(table(["satellite", "day", "short min", "reason", "detail"],
                         [[u["satellite"], u["day"], u["shortfall_min"], u["reason"], u["detail"]]
                          for u in c["unmet_after"]], "lrrll"))
    return "\n".join(out)
