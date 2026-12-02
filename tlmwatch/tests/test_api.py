import json
import re
import urllib.error
import urllib.request

import pytest

from tlmwatch import server, report, store
from tlmwatch.config import load_config


@pytest.fixture(scope="module")
def base(pipeline):
    srv, url = server.start_background(pipeline["db"])
    yield url
    srv.shutdown()
    srv.server_close()


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def getj(url):
    s, h, b = get(url)
    return s, json.loads(b)


def test_index_page_is_self_contained(base):
    s, h, b = get(base + "/")
    page = b.decode()
    assert s == 200 and h["Content-Type"].startswith("text/html")
    assert "Fleet status" in page and "Incident timeline" in page
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", page)     # no external assets
    assert "url(http" not in page and "@import" not in page
    assert "prefers-color-scheme: dark" in page and 'data-theme="dark"' in page
    assert "default-src 'none'" in h["Content-Security-Policy"]


def test_health_and_unknown_routes(base):
    assert getj(base + "/api/health") == (200, {"ok": True})
    assert getj(base + "/api/nope")[0] == 404
    assert getj(base + "/elsewhere")[0] == 404


def test_summary(base, pipeline):
    s, d = getj(base + "/api/summary")
    assert s == 200
    assert d["n_samples"] == pipeline["stats"]["ingested"]
    assert len(d["spacecraft"]) == 6 and d["now"] > d["start"]
    assert d["ingest"]["malformed"] == pipeline["stats"]["malformed"]
    assert d["incidents"]["total"] == len(pipeline["incidents"])


def test_fleet_shape_and_status_vocabulary(base):
    s, d = getj(base + "/api/fleet")
    assert s == 200 and len(d["spacecraft"]) == 6
    sc = d["spacecraft"][0]
    assert len(sc["channels"]) == 6
    assert {"ch", "unit", "last_ts", "value", "status", "incidents"} <= set(sc["channels"][0])
    for s_ in d["spacecraft"]:
        assert s_["status"] in {"ok", "yellow", "red", "stale"}
    # the simulator leaves one dropout running at the end of the data
    assert any(c["status"] == "stale" for s_ in d["spacecraft"] for c in s_["channels"])


def test_incidents_filters(base, pipeline):
    s, d = getj(base + "/api/incidents")
    assert s == 200 and len(d["incidents"]) == len(pipeline["incidents"])
    red = getj(base + "/api/incidents?severity=red")[1]["incidents"]
    assert red and all(i["severity"] == "red" for i in red)
    one = getj(base + "/api/incidents?sc=AURORA-1")[1]["incidents"]
    assert all(i["sc"] == "AURORA-1" for i in one)
    assert len(getj(base + "/api/incidents?limit=3")[1]["incidents"]) == 3
    assert getj(base + "/api/incidents?severity=purple")[0] == 400
    assert getj(base + "/api/incidents?since=abc")[0] == 400
    assert isinstance(d["incidents"][0]["detectors"], list)


def test_series(base, pipeline):
    inc = pipeline["incidents"][0]
    url = "%s/api/series?sc=%s&ch=%s&max_points=300" % (base, inc["sc"], inc["ch"])
    s, d = getj(url)
    assert s == 200 and d["sc"] == inc["sc"] and d["ch"] == inc["ch"]
    assert 0 < len(d["points"]) <= 300 and d["n_raw"] > 300
    assert d["interval_s"] == 60 and "unit" in d and isinstance(d["limits"], dict)
    assert any(i["id"] == inc["id"] for i in d["incidents"])
    ts = [p[0] for p in d["points"]]
    assert ts == sorted(ts)


def test_series_window_and_downsample_keeps_spike(base, pipeline):
    sp = [i for i in pipeline["incidents"] if i["kind"] == "spike"][0]
    url = "%s/api/series?sc=%s&ch=%s&start=%d&end=%d&max_points=50" % (
        base, sp["sc"], sp["ch"], sp["start"] - 6 * 3600, sp["end"] + 6 * 3600)
    d = getj(url)[1]
    con = store.connect(pipeline["db"], readonly=True)
    ts, vs = store.load_series(con, sp["sc"], sp["ch"], sp["start"] - 6 * 3600, sp["end"] + 6 * 3600)
    con.close()
    assert len(d["points"]) <= 50
    assert max(p[1] for p in d["points"]) == pytest.approx(max(vs), abs=1e-4)   # min/max kept
    assert min(p[1] for p in d["points"]) == pytest.approx(min(vs), abs=1e-4)


def test_series_errors(base):
    assert getj(base + "/api/series")[0] == 400
    assert getj(base + "/api/series?sc=AURORA-1")[0] == 400
    assert getj(base + "/api/series?sc=NOPE&ch=batt_v")[0] == 404
    assert getj(base + "/api/series?sc=AURORA-1&ch=batt_v&start=x")[0] == 400
    # SQL metacharacters are just an unknown series
    assert getj(base + "/api/series?sc=%27%3B+DROP+TABLE+samples%3B--&ch=x")[0] == 404


def test_series_reports_gap(base, pipeline):
    d = [f for f in pipeline["labels"]["faults"] if f["type"] == "dropout"][0]
    out = getj("%s/api/series?sc=%s&ch=%s" % (base, d["sc"], d["ch"]))[1]
    assert any(g[0] <= d["start"] + 300 and g[1] >= d["end"] - 300 for g in out["gaps"])


def test_static_report(pipeline, cfg, tmp_path):
    out = tmp_path / "r.html"
    report.write_report(pipeline["db"], str(out), hours=24, cfg=cfg)
    page = out.read_text()
    assert "Shift handover" in page and "<svg" in page and "<script" not in page
    assert "INC-" in page and "prefers-color-scheme:dark" in page
    assert not re.search(r"""(src|href)\s*=\s*["']?(https?:)?//""", page)
