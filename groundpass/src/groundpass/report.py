"""Text tables and the self-contained HTML timeline."""
from __future__ import annotations

import html
import math

from . import frames
from .passes import Pass
from .scheduler import ScheduleResult


# ---------------------------------------------------------------- text

def table(headers: list[str], rows: list[list], align: str | None = None) -> str:
    cells = [[str(h) for h in headers]] + [[("" if v is None else str(v)) for v in r] for r in rows]
    widths = [max(len(r[i]) for r in cells) for i in range(len(headers))]
    align = align or "l" * len(headers)

    def fmt(r):
        return "  ".join(c.rjust(w) if a == "r" else c.ljust(w) for c, w, a in zip(r, widths, align)).rstrip()

    out = [fmt(cells[0]), "  ".join("-" * w for w in widths)]
    out += [fmt(r) for r in cells[1:]]
    return "\n".join(out)


def _hm(t: float) -> str:
    return frames.from_posix(round(t)).strftime("%m-%d %H:%M:%S")


def passes_table(passes: list[Pass]) -> str:
    rows = []
    for p in passes:
        flag = ("<" if p.starts_before_window else "") + (">" if p.ends_after_window else "")
        rows.append([
            p.satellite, p.station, _hm(p.aos), _hm(p.tca), _hm(p.los),
            f"{p.duration / 60:.1f}", f"{p.max_elevation_deg:.1f}",
            f"{p.aos_azimuth_deg:.0f}->{p.los_azimuth_deg:.0f}", flag,
        ])
    return table(
        ["satellite", "station", "AOS (UTC)", "max-el time", "LOS (UTC)", "dur min", "max el", "az deg", "clip"],
        rows, "lllllrrll",
    )


def schedule_tables(res: ScheduleResult) -> str:
    parts = []
    rows = [[c.antenna, c.satellite, _hm(c.start), _hm(c.end), f"{c.duration / 60:.1f}",
             f"{c.max_elevation_deg:.1f}"] for c in sorted(res.contacts, key=lambda c: (c.start, c.antenna))]
    parts.append(f"CONTACT PLAN  {frames.iso(res.config.start)} -> {frames.iso(res.config.end)}  "
                 f"(min contact {res.config.min_contact / 60:g} min, setup gap {res.config.setup_gap / 60:g} min)")
    parts.append(table(["antenna", "satellite", "start (UTC)", "end (UTC)", "min", "pass max el"], rows,
                       "llllrr"))
    parts.append("")
    parts.append("PER SATELLITE")
    srows = [[r["satellite"], r["priority"], r["required_min"], r["scheduled_min"],
              "yes" if r["met"] else "NO", r["contacts"], r["visible_min"], r["max_gap_h"]]
             for r in res.satellite_summary()]
    parts.append(table(["satellite", "prio", "need min", "booked min", "met", "contacts", "visible min",
                        "longest gap h"], srows, "lrrrlrrr"))
    parts.append("")
    util = res.antenna_utilisation()
    parts.append("ANTENNA UTILISATION  " + "  ".join(f"{k} {v * 100:.0f}%" for k, v in util.items()))
    parts.append("")
    if res.unmet:
        parts.append("UNMET DEMAND")
        parts.append(table(["satellite", "day", "need min", "booked min", "short min", "reason", "detail"],
                           [[u.satellite, u.day, f"{u.required_min:.1f}", f"{u.scheduled_min:.1f}",
                             f"{u.shortfall_min:.1f}", u.reason, u.detail] for u in res.unmet], "lrrrrll"))
    else:
        parts.append("UNMET DEMAND  none: every satellite's daily requirement is booked")
    v = res.to_dict()["constraint_violations"]
    parts.append("")
    parts.append("CONSTRAINT CHECK  " + ("OK (no overlaps, gaps, downtime or pass-boundary violations)"
                                          if not v else f"{len(v)} VIOLATIONS:\n  " + "\n  ".join(v)))
    return "\n".join(parts)


# ---------------------------------------------------------------- HTML

LIGHT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]

CSS = """
:root{color-scheme:light;--bg:#ffffff;--surface:#f7f7f5;--text:#191919;--text2:#666666;--grid:#e4e4e0;
--pass:#c9c9c4;--down:#999999;--border:#dcdcd6;--bad:#b3261e;--good:#1e7d32;%LIGHT%}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){color-scheme:dark;--bg:#141414;
--surface:#1d1d1d;--text:#efefef;--text2:#9c9c9c;--grid:#2c2c2c;--pass:#4a4a4a;--down:#777777;
--border:#333333;--bad:#f28b82;--good:#81c995;%DARK%}}
:root[data-theme="dark"]{color-scheme:dark;--bg:#141414;--surface:#1d1d1d;--text:#efefef;--text2:#9c9c9c;
--grid:#2c2c2c;--pass:#4a4a4a;--down:#777777;--border:#333333;--bad:#f28b82;--good:#81c995;%DARK%}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:28px 0 8px}
.sub{color:var(--text2);margin:0 0 16px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:12px;overflow-x:auto}
svg{display:block;width:100%;min-width:760px;height:auto}
svg text{fill:var(--text2);font-size:11px}
svg .lbl{fill:var(--text);font-size:12px}
svg .barlbl{fill:#fff;font-size:10px;pointer-events:none}
.grid{stroke:var(--grid);stroke-width:1}
.pass{fill:none;stroke:var(--pass);stroke-width:1}
.passfill{fill:var(--pass);opacity:.55}
.down{fill:url(#hatch);stroke:var(--down);stroke-width:1}
.bar{stroke:var(--surface);stroke-width:2}
.bar:hover,.passfill:hover{opacity:.8}
.legend{display:flex;flex-wrap:wrap;gap:6px 16px;margin:8px 0 0;padding:0;list-style:none;color:var(--text2);font-size:12px}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;vertical-align:-2px;margin-right:6px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--border);white-space:nowrap}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
td.wrap{white-space:normal}
.bad{color:var(--bad);font-weight:600}.good{color:var(--good)}
#tip{position:fixed;pointer-events:none;background:var(--surface);color:var(--text);border:1px solid var(--border);
border-radius:6px;padding:6px 8px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.15);display:none;white-space:pre;z-index:9}
"""

JS = """
(function(){var tip=document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(function(el){
el.addEventListener('mousemove',function(e){tip.textContent=el.getAttribute('data-tip');tip.style.display='block';
var x=e.clientX+14,y=e.clientY+14;if(x+tip.offsetWidth>innerWidth-8)x=e.clientX-tip.offsetWidth-14;
tip.style.left=x+'px';tip.style.top=y+'px';});
el.addEventListener('mouseleave',function(){tip.style.display='none';});});})();
"""


def _esc(s) -> str:
    return html.escape(str(s), quote=True)


class _Axis:
    def __init__(self, start, end, x0, x1):
        self.start, self.end, self.x0, self.x1 = start, end, x0, x1

    def x(self, t):
        t = min(max(t, self.start), self.end)
        return self.x0 + (t - self.start) / (self.end - self.start) * (self.x1 - self.x0)

    def ticks(self):
        span_h = (self.end - self.start) / 3600
        step_h = next(s for s in (1, 2, 3, 6, 12, 24, 48) if span_h / s <= 14)
        t = math.ceil(self.start / (step_h * 3600)) * step_h * 3600
        while t <= self.end:
            yield t
            t += step_h * 3600


def _gantt(rows, axis: _Axis, label_w: int, width: int, title: str) -> str:
    """rows: list of (label, [svg elements built from callbacks])."""
    row_h, top = 30, 26
    h = top + row_h * len(rows) + 8
    out = [f'<svg viewBox="0 0 {width} {h}" role="img" aria-label="{_esc(title)}">',
           '<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" '
           'patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" stroke="var(--down)" '
           'stroke-width="2"/></pattern></defs>']
    for t in axis.ticks():
        x = axis.x(t)
        d = frames.from_posix(t)
        lab = d.strftime("%H:%M") if d.hour or d.minute else d.strftime("%d %b")
        out.append(f'<line class="grid" x1="{x:.1f}" y1="{top - 6}" x2="{x:.1f}" y2="{h - 8}"/>')
        out.append(f'<text x="{x:.1f}" y="{top - 10}" text-anchor="middle">{lab}</text>')
    for i, (label, draw) in enumerate(rows):
        y = top + i * row_h
        out.append(f'<line class="grid" x1="{label_w}" y1="{y + row_h:.1f}" x2="{width - 24}" y2="{y + row_h:.1f}"/>')
        out.append(f'<text class="lbl" x="{label_w - 8}" y="{y + row_h / 2 + 4:.1f}" text-anchor="end">{_esc(label)}</text>')
        out.extend(draw(y + 5, row_h - 10))
    out.append("</svg>")
    return "\n".join(out)


def schedule_html(res: ScheduleResult, title: str = "groundpass contact plan", note: str = "") -> str:
    sats = res.satellites
    color_idx = {s: i % len(LIGHT) for i, s in enumerate(sats)}
    width, label_w = 1160, 130
    axis = _Axis(res.config.start, res.config.end, label_w, width - 24)
    station_of = {a: s for s in res.stations for a in s.antenna_ids}

    def rect(x0, x1, y, h, cls, tip, extra=""):
        w = max(x1 - x0, 1.5)
        return (f'<rect class="{cls}" x="{x0:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="3" '
                f'{extra}data-tip="{_esc(tip)}"/>')

    def contact_tip(c):
        return (f"{c.satellite} on {c.antenna}\n{frames.iso(c.start)} to {frames.iso(c.end)}\n"
                f"{c.duration / 60:.1f} min, pass max el {c.max_elevation_deg:.1f} deg")

    # --- by antenna
    ant_rows = []
    for st in res.stations:
        for ant in st.antenna_ids:
            def draw(y, h, ant=ant, st=st):
                els = []
                for w in st.downtime:
                    if w.end > res.config.start and w.start < res.config.end:
                        els.append(rect(axis.x(w.start), axis.x(w.end), y - 3, h + 6, "down",
                                        f"{st.name} downtime\n{frames.iso(w.start)} to {frames.iso(w.end)}\n{w.reason}"))
                for p in res.passes:
                    if p.station == st.name:
                        els.append(rect(axis.x(p.aos), axis.x(p.los), y + h * 0.15, h * 0.7, "pass",
                                        f"visible: {p.satellite}\n{frames.iso(p.aos)} to {frames.iso(p.los)}\n"
                                        f"max el {p.max_elevation_deg:.1f} deg"))
                for c in res.contacts:
                    if c.antenna == ant:
                        x0, x1 = axis.x(c.start), axis.x(c.end)
                        els.append(rect(x0, x1, y, h, "bar", contact_tip(c),
                                        f'style="fill:var(--s{color_idx[c.satellite]})" '))
                return els
            ant_rows.append((ant, draw))

    # --- by satellite
    sat_rows = []
    for s in sats:
        def draw(y, h, s=s):
            els = []
            for p in res.passes:
                if p.satellite == s:
                    els.append(rect(axis.x(p.aos), axis.x(p.los), y + h * 0.15, h * 0.7, "passfill",
                                    f"{s} visible from {p.station}\n{frames.iso(p.aos)} to {frames.iso(p.los)}\n"
                                    f"max el {p.max_elevation_deg:.1f} deg"))
            for c in res.contacts:
                if c.satellite == s:
                    els.append(rect(axis.x(c.start), axis.x(c.end), y, h, "bar", contact_tip(c),
                                    f'style="fill:var(--s{color_idx[s]})" '))
                    if axis.x(c.end) - axis.x(c.start) > 34:
                        els.append(f'<text class="barlbl" x="{(axis.x(c.start) + axis.x(c.end)) / 2:.1f}" '
                                   f'y="{y + h / 2 + 3.5:.1f}" text-anchor="middle">'
                                   f'{_esc(station_of[c.antenna].name.replace("GS-", ""))}</text>')
            return els
        sat_rows.append((s, draw))

    legend = "".join(f'<li><i style="background:var(--s{color_idx[s]})"></i>{_esc(s)}</li>' for s in sats)
    legend += ('<li><i style="border:1px solid var(--pass)"></i>visible pass (not booked)</li>'
               '<li><i style="background:var(--down)"></i>station downtime</li>')

    summ = res.satellite_summary()
    srows = "".join(
        f"<tr><td>{_esc(r['satellite'])}</td><td class=n>{r['priority']}</td><td class=n>{r['required_min']}</td>"
        f"<td class=n>{r['scheduled_min']}</td><td class='{'good' if r['met'] else 'bad'}'>"
        f"{'met' if r['met'] else 'short'}</td><td class=n>{r['contacts']}</td>"
        f"<td class=n>{r['visible_min']}</td><td class=n>{r['max_gap_h']}</td></tr>" for r in summ)
    if res.unmet:
        urows = "".join(
            f"<tr><td>{_esc(u.satellite)}</td><td class=n>{u.day}</td><td class=n>{u.shortfall_min:.1f}</td>"
            f"<td>{_esc(u.reason)}</td><td class=wrap>{_esc(u.detail)}</td></tr>" for u in res.unmet)
        unmet = ("<table><thead><tr><th>satellite</th><th class=n>day</th><th class=n>short min</th>"
                 f"<th>reason</th><th>detail</th></tr></thead><tbody>{urows}</tbody></table>")
    else:
        unmet = "<p>None. Every satellite's daily requirement is booked.</p>"
    crows = "".join(
        f"<tr><td>{_esc(c.antenna)}</td><td>{_esc(c.satellite)}</td><td>{frames.iso(c.start)}</td>"
        f"<td>{frames.iso(c.end)}</td><td class=n>{c.duration / 60:.1f}</td>"
        f"<td class=n>{c.max_elevation_deg:.1f}</td></tr>"
        for c in sorted(res.contacts, key=lambda c: (c.start, c.antenna)))
    viol = res.to_dict()["constraint_violations"]
    check = ("<span class=good>constraint check passed</span>" if not viol
             else f"<span class=bad>{len(viol)} constraint violations</span>")

    css = (CSS.replace("%LIGHT%", "".join(f"--s{i}:{c};" for i, c in enumerate(LIGHT)))
              .replace("%DARK%", "".join(f"--s{i}:{c};" for i, c in enumerate(DARK))))
    sub = (f"{frames.iso(res.config.start)} to {frames.iso(res.config.end)} &middot; "
           f"{len(res.contacts)} contacts &middot; min contact {res.config.min_contact / 60:g} min &middot; "
           f"setup gap {res.config.setup_gap / 60:g} min &middot; {check}")
    if note:
        sub += f" &middot; {_esc(note)}"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Groundpass Contact Plan</title><style>{css}</style></head>
<body><main>
<h1>{_esc(title)}</h1>
<p class="sub">{sub}</p>
<h2>By antenna</h2>
<div class="card">{_gantt(ant_rows, axis, label_w, width, "Contacts by antenna")}
<ul class="legend">{legend}</ul></div>
<h2>By satellite</h2>
<div class="card">{_gantt(sat_rows, axis, label_w, width, "Contacts by satellite")}
<ul class="legend"><li><i style="background:var(--pass)"></i>visible from some station</li>
<li>coloured bar: booked contact (hover for station, times, elevation)</li></ul></div>
<h2>Demand</h2>
<div class="card"><table><thead><tr><th>satellite</th><th class=n>priority</th><th class=n>need min</th>
<th class=n>booked min</th><th>status</th><th class=n>contacts</th><th class=n>visible min</th>
<th class=n>longest gap h</th></tr></thead><tbody>{srows}</tbody></table></div>
<h2>Unmet demand</h2>
<div class="card">{unmet}</div>
<h2>Contact list</h2>
<div class="card"><table><thead><tr><th>antenna</th><th>satellite</th><th>start (UTC)</th><th>end (UTC)</th>
<th class=n>min</th><th class=n>pass max el</th></tr></thead><tbody>{crows}</tbody></table></div>
</main><div id="tip" role="tooltip"></div><script>{JS}</script></body></html>
"""
