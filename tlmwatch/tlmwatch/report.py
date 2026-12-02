"""Static HTML shift-handover report (no JavaScript, inline SVG)."""
import html
import os

from . import api, store
from .config import load_config, channel_cfg, CHANNEL_ORDER

CSS = """
:root{--bg:#f4f6f9;--sf:#fff;--tx:#1a2230;--mu:#566175;--bd:#d3d9e3;--ln:#1d5fd1;--gr:#e1e6ee;
--okf:#14683a;--okb:#dff3e6;--yf:#7a5200;--yb:#fff0b8;--ys:#e0a800;--yband:rgba(224,168,0,.16);
--rf:#a3231b;--rb:#fbdcd9;--rs:#c9332a;--rband:rgba(201,51,42,.15);--sf2:#dde1e8;--sfx:#424b5c}
@media (prefers-color-scheme:dark){:root{--bg:#0e131a;--sf:#161d27;--tx:#e5eaf1;--mu:#9ba7b9;--bd:#2c3748;--ln:#7aa7ff;--gr:#263040;
--okf:#6fdc99;--okb:#16301f;--yf:#f2c94c;--yb:#3a3012;--ys:#e3b341;--yband:rgba(227,179,65,.18);
--rf:#ff8a80;--rb:#43211f;--rs:#f0584d;--rband:rgba(240,88,77,.2);--sf2:#2a3342;--sfx:#b6c0d0}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif}
.w{max-width:960px;margin:0 auto;padding:16px}h1{font-size:22px;margin:.2em 0}h2{font-size:15px;text-transform:uppercase;letter-spacing:.06em;color:var(--mu);margin:1.6em 0 .5em}
.meta{color:var(--mu)}.card{background:var(--sf);border:1px solid var(--bd);border-radius:8px;padding:12px 14px;margin:10px 0;break-inside:avoid}
table{border-collapse:collapse;width:100%;font-size:13px}td{white-space:nowrap}th,td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--bd)}th{color:var(--mu);font-size:12px}
.b{display:inline-block;font-size:11.5px;font-weight:700;padding:1px 7px;border-radius:4px;border:1px solid transparent;letter-spacing:.04em}
.ok{color:var(--okf);background:var(--okb)}.yellow{color:var(--yf);background:var(--yb);border-color:var(--ys)}.red{color:var(--rf);background:var(--rb);border-color:var(--rs)}
.stale{color:var(--sfx);background:var(--sf2);border:1px dashed var(--mu)}
.ih{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:baseline}.ih b{font-size:15px}
svg{width:100%;height:auto;display:block;margin-top:6px}svg text{fill:var(--mu);font:11px system-ui,sans-serif}.g{stroke:var(--gr)}
.notes{border:1px dashed var(--bd);border-radius:8px;min-height:90px;padding:8px;color:var(--mu)}
.n{font-variant-numeric:tabular-nums}
@media print{body{background:#fff}.card{break-inside:avoid}}
"""


def _fmt(v):
    a = abs(v)
    return "%.0f" % v if a >= 1000 else "%.1f" % v if a >= 100 else "%.2f" % v if a >= 10 else "%.3f" % v


def _dur(s):
    return "%d min" % round(s / 60) if s < 7200 else "%.1f h" % (s / 3600)


def svg_chart(ts, vs, limits, incidents, t0, t1, selected=None, width=900, height=210):
    """Inline-SVG line chart with limit bands and incident shading."""
    L, R, T, B = 56, 10, 8, 24
    if not ts:
        return "<p class='meta'>no samples in window</p>"
    lo, hi = min(vs), max(vs)
    span = max(hi - lo, 1e-9)
    ylo, yhi = lo - 0.08 * span, hi + 0.08 * span
    for k in ("red_low", "yellow_low"):
        if k in limits and limits[k] >= lo - 0.25 * span:
            ylo = min(ylo, limits[k] - 0.05 * span)
    for k in ("red_high", "yellow_high"):
        if k in limits and limits[k] <= hi + 0.25 * span:
            yhi = max(yhi, limits[k] + 0.05 * span)

    def X(t):
        return L + (t - t0) / max(1, t1 - t0) * (width - L - R)

    def Y(v):
        return T + (1 - (v - ylo) / (yhi - ylo)) * (height - T - B)

    def cy(v):
        return max(T, min(height - B, Y(v)))

    o = ['<svg viewBox="0 0 %d %d" role="img" aria-label="channel chart">' % (width, height)]
    for i in range(5):
        v = ylo + (yhi - ylo) * i / 4
        o.append('<line class="g" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/><text x="%d" y="%.1f" text-anchor="end">%s</text>'
                 % (L, width - R, Y(v), Y(v), L - 5, Y(v) + 4, _fmt(v)))
    n_t = 6
    for i in range(n_t + 1):
        t = t0 + (t1 - t0) * i / n_t
        o.append('<text x="%.1f" y="%d" text-anchor="middle">%s</text>' % (X(t), height - 7, api.iso(t)[5:]))

    def band(a, b, col):
        ya, yb = cy(a), cy(b)
        if abs(ya - yb) >= 0.5:
            o.append('<rect x="%d" y="%.1f" width="%d" height="%.1f" fill="var(--%s)"/>'
                     % (L, min(ya, yb), width - L - R, abs(ya - yb), col))

    if "yellow_high" in limits:
        band(limits["yellow_high"], limits.get("red_high", yhi), "yband")
    if "red_high" in limits:
        band(limits["red_high"], yhi, "rband")
    if "yellow_low" in limits:
        band(limits["yellow_low"], limits.get("red_low", ylo), "yband")
    if "red_low" in limits:
        band(limits["red_low"], ylo, "rband")
    for i in incidents:
        x0, x1 = max(L, X(i["start"])), min(width - R, X(i["end"]))
        col = "var(--rs)" if i["severity"] == "red" else "var(--ys)"
        o.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="%s" opacity="%s"/>'
                 % (x0, T, max(3, x1 - x0), height - T - B, col, "0.32" if i["id"] == selected else "0.16"))
        o.append('<text x="%.1f" y="%d">%s</text>' % (x0 + 3, height - B - 5, html.escape(i["id"])))
    # polyline broken at gaps (> 4 intervals)
    segs, cur = [], []
    for k, (t, v) in enumerate(zip(ts, vs)):
        if cur and t - ts[k - 1] > 300:
            segs.append(cur)
            cur = []
        cur.append("%.1f,%.1f" % (X(t), Y(v)))
    segs.append(cur)
    for s in segs:
        if len(s) == 1:
            x, y = s[0].split(",")
            o.append('<circle cx="%s" cy="%s" r="2" fill="var(--ln)"/>' % (x, y))
        else:
            o.append('<polyline points="%s" fill="none" stroke="var(--ln)" stroke-width="1.3"/>' % " ".join(s))
    o.append("</svg>")
    return "".join(o)


def build_report(con, cfg, hours=24):
    lo, now, n = store.data_bounds(con)
    if now is None:
        raise ValueError("database has no samples")
    t0 = max(lo, now - int(hours * 3600))
    S = api.summary(con)
    fleet = api.fleet(con, cfg)
    incs = api.incidents(con, since=t0, until=now)
    rank = {"red": 0, "yellow": 1}
    incs.sort(key=lambda i: (rank[i["severity"]], -i["start"]))
    nred = sum(1 for i in incs if i["severity"] == "red")
    by_sc = {}
    for i in incs:
        by_sc[i["sc"]] = by_sc.get(i["sc"], 0) + 1
    ing = S["ingest"]
    h = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>"
         "<meta name='viewport' content='width=device-width,initial-scale=1'>"
         "<title>tlmwatch shift handover</title><style>%s</style></head><body><div class='w'>" % CSS]
    h.append("<h1>Shift handover</h1><div class='meta'>Window %s to %s UTC (%s). Generated from %d samples; "
             "times are the data's own clock.</div>" % (api.iso(t0), api.iso(now), _dur(now - t0), n))
    worst = sorted(by_sc.items(), key=lambda kv: -kv[1])
    h.append("<div class='card'><b>%d incident(s)</b> in this window: %d red, %d yellow, across %d of %d spacecraft."
             % (len(incs), nred, len(incs) - nred, len(by_sc), len(S["spacecraft"])))
    if worst:
        h.append(" Busiest: %s." % ", ".join("%s (%d)" % (html.escape(k), v) for k, v in worst[:3]))
    h.append("</div>")

    # fleet table
    chans = [c for c in CHANNEL_ORDER if any(c == x["ch"] for s in fleet["spacecraft"] for x in s["channels"])]
    h.append("<h2>Fleet status at end of window</h2><div class='card' style='overflow-x:auto'><table><tr><th>Spacecraft</th><th>Status</th>")
    h += ["<th>%s</th>" % html.escape(c) for c in chans]
    h.append("</tr>")
    for s in fleet["spacecraft"]:
        h.append("<tr><td><b>%s</b></td><td><span class='b %s'>%s</span></td>" % (html.escape(s["sc"]), s["status"], s["status"].upper()))
        for c in chans:
            x = next((y for y in s["channels"] if y["ch"] == c), None)
            h.append("<td class='n'>%s</td>" % ("-" if not x else "<span class='b %s'>%s</span> %s %s" % (
                x["status"], x["status"].upper(), _fmt(x["value"]), html.escape(x["unit"]))))
        h.append("</tr>")
    h.append("</table></div>")

    # incidents
    h.append("<h2>Incidents (red first, then newest first)</h2>")
    if not incs:
        h.append("<div class='card'>No incidents in this window.</div>")
    for i in incs:
        cc = channel_cfg(cfg, i["ch"])
        pad = max(3 * 3600, (i["end"] - i["start"]) * 2)
        a, b = max(lo, i["start"] - pad), min(now, i["end"] + pad)
        ts, vs = store.load_series(con, i["sc"], i["ch"], a, b)
        others = api.incidents(con, sc=i["sc"], ch=i["ch"], since=a, until=b)
        h.append("<div class='card'><div class='ih'><b>%s</b><span class='b %s'>%s</span><span><b>%s</b> %s</span>"
                 "<span>kind: %s</span><span class='n'>%s UTC, lasted %s</span><span class='n'>first alarm %s after onset</span></div>"
                 % (html.escape(i["id"]), i["severity"], i["severity"].upper(), html.escape(i["sc"]),
                    html.escape(i["ch"]), html.escape(i["kind"]), api.iso(i["start"]),
                    _dur(i["end"] - i["start"] + cfg["interval_s"]), _dur(max(0, i["detected_at"] - i["start"]))))
        h.append("<div class='meta'>%s<br>Detectors: %s (%d detections)</div>" % (
            html.escape(i["summary"]), html.escape(", ".join(i["detectors"])), i["n_detections"]))
        h.append(svg_chart(ts, vs, cc.get("limits", {}), others, a, b, selected=i["id"]))
        h.append("</div>")
    h.append("<h2>Data quality since ingest</h2><div class='card'>lines read %s, stored %s, duplicates %s, malformed %s, "
             "arrived out of order %s.</div>" % tuple(ing.get(k, 0) for k in ("lines", "ingested", "duplicates", "malformed", "out_of_order")))
    h.append("<h2>Notes for the incoming shift</h2><div class='notes'>Open actions, customer contacts, anything the detectors cannot see:</div>")
    h.append("</div></body></html>")
    return "".join(h)


def write_report(db, out, hours=24, cfg=None):
    con = store.connect(db, readonly=True)
    try:
        doc = build_report(con, cfg or load_config(), hours)
    finally:
        con.close()
    with open(out, "w") as fh:
        fh.write(doc)
    return os.path.abspath(out)
