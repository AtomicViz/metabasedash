"""SQLite storage and NDJSON ingest."""
import json
import math
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    sc TEXT NOT NULL, ch TEXT NOT NULL, ts INTEGER NOT NULL, v REAL NOT NULL,
    PRIMARY KEY (sc, ch, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS detections (
    id INTEGER PRIMARY KEY, sc TEXT, ch TEXT, detector TEXT, severity TEXT,
    start INTEGER, end INTEGER, detected_at INTEGER, score REAL, detail TEXT
);
CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY, sc TEXT, ch TEXT, kind TEXT, severity TEXT,
    start INTEGER, end INTEGER, detected_at INTEGER, detectors TEXT,
    n_detections INTEGER, peak REAL, summary TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

STAT_KEYS = ["lines", "ingested", "duplicates", "conflicting_duplicates",
             "malformed", "out_of_order", "blank"]


def connect(path, readonly=False):
    if readonly:
        con = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    else:
        con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


def init_db(path, reset=False):
    con = connect(path)
    if reset:
        for t in ("samples", "detections", "incidents", "meta"):
            con.execute("DROP TABLE IF EXISTS %s" % t)
    con.executescript(SCHEMA)
    con.commit()
    return con


def get_meta(con, key, default=None):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def set_meta(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)",
                (key, json.dumps(value)))


def parse_record(line):
    """Return (sc, ch, ts, v) or None if the line is not a valid record."""
    try:
        rec = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(rec, dict):
        return None
    sc, ch, ts, v = rec.get("sc"), rec.get("ch"), rec.get("ts"), rec.get("v")
    if not (isinstance(sc, str) and sc and isinstance(ch, str) and ch):
        return None
    # bool is an int subclass; reject it explicitly
    for x in (ts, v):
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            return None
    if not math.isfinite(v) or not math.isfinite(ts) or ts < 0:
        return None
    return sc, ch, int(ts), float(v)


def ingest_lines(con, lines):
    """Load an iterable of NDJSON lines. Returns a stats dict.

    Rules: first write wins for a (sc, ch, ts) key. An identical repeat is a
    duplicate; a repeat with a different value is also dropped and counted as a
    conflicting duplicate. A new record older than the newest already seen for
    its series counts as out_of_order (it is still stored).
    """
    st = {k: 0 for k in STAT_KEYS}
    newest = {}
    cur = con.cursor()
    for line in lines:
        st["lines"] += 1
        line = line.strip()
        if not line:
            st["blank"] += 1
            continue
        rec = parse_record(line)
        if rec is None:
            st["malformed"] += 1
            continue
        sc, ch, ts, v = rec
        key = (sc, ch)
        if key not in newest:
            row = cur.execute("SELECT MAX(ts) FROM samples WHERE sc=? AND ch=?",
                              key).fetchone()
            newest[key] = row[0] if row[0] is not None else -1
        cur.execute("INSERT OR IGNORE INTO samples(sc,ch,ts,v) VALUES(?,?,?,?)",
                    (sc, ch, ts, v))
        if cur.rowcount == 0:
            st["duplicates"] += 1
            old = cur.execute("SELECT v FROM samples WHERE sc=? AND ch=? AND ts=?",
                              key + (ts,)).fetchone()[0]
            if old != v:
                st["conflicting_duplicates"] += 1
            continue
        st["ingested"] += 1
        if ts < newest[key]:
            st["out_of_order"] += 1
        else:
            newest[key] = ts
    prev = get_meta(con, "ingest", {k: 0 for k in STAT_KEYS})
    total = {k: prev.get(k, 0) + st[k] for k in STAT_KEYS}
    set_meta(con, "ingest", total)
    con.commit()
    return st


def ingest_file(con, path):
    with open(path, "r", errors="replace") as fh:
        return ingest_lines(con, fh)


def series_list(con):
    return [(r[0], r[1]) for r in con.execute(
        "SELECT DISTINCT sc, ch FROM samples ORDER BY sc, ch")]


def load_series(con, sc, ch, start=None, end=None):
    q = "SELECT ts, v FROM samples WHERE sc=? AND ch=?"
    args = [sc, ch]
    if start is not None:
        q += " AND ts>=?"
        args.append(start)
    if end is not None:
        q += " AND ts<=?"
        args.append(end)
    q += " ORDER BY ts"
    rows = con.execute(q, args).fetchall()
    return [r[0] for r in rows], [r[1] for r in rows]


def data_bounds(con):
    r = con.execute("SELECT MIN(ts), MAX(ts), COUNT(*) FROM samples").fetchone()
    return r[0], r[1], r[2]
