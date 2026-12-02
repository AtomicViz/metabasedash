import json

from tlmwatch import store


def rec(sc="S1", ch="c", ts=100, v=1.0):
    return json.dumps({"sc": sc, "ch": ch, "ts": ts, "v": v})


def new(tmp_path):
    return store.init_db(str(tmp_path / "t.db"))


def count(con):
    return con.execute("SELECT COUNT(*) FROM samples").fetchone()[0]


def test_basic_ingest(tmp_path):
    con = new(tmp_path)
    st = store.ingest_lines(con, [rec(ts=100), rec(ts=160), rec(ts=220)])
    assert st["lines"] == 3 and st["ingested"] == 3 and count(con) == 3
    assert st["duplicates"] == st["malformed"] == st["out_of_order"] == 0


def test_duplicates_counted_first_write_wins(tmp_path):
    con = new(tmp_path)
    st = store.ingest_lines(con, [rec(ts=100, v=1.0), rec(ts=100, v=1.0), rec(ts=100, v=9.0)])
    assert st["ingested"] == 1 and st["duplicates"] == 2 and st["conflicting_duplicates"] == 1
    assert con.execute("SELECT v FROM samples").fetchone()[0] == 1.0


def test_out_of_order_stored_and_counted(tmp_path):
    con = new(tmp_path)
    st = store.ingest_lines(con, [rec(ts=300), rec(ts=100), rec(ts=200), rec(ts=400)])
    assert st["ingested"] == 4 and st["out_of_order"] == 2
    assert [r[0] for r in con.execute("SELECT ts FROM samples ORDER BY ts")] == [100, 200, 300, 400]


def test_out_of_order_is_per_series(tmp_path):
    con = new(tmp_path)
    st = store.ingest_lines(con, [rec(ch="a", ts=500), rec(ch="b", ts=100)])
    assert st["out_of_order"] == 0


def test_malformed_variants(tmp_path):
    con = new(tmp_path)
    bad = [
        "{not json", '{"sc":"S","ch":"c","ts":1', "[1,2,3]", '"just a string"', "null",
        json.dumps({"sc": "S", "ch": "c", "ts": 1}),                    # no v
        json.dumps({"sc": "S", "ch": "c", "ts": 1, "v": "n/a"}),        # string v
        json.dumps({"sc": "S", "ch": "c", "ts": 1, "v": None}),
        json.dumps({"sc": "S", "ch": "c", "ts": True, "v": 1}),         # bool
        json.dumps({"sc": "", "ch": "c", "ts": 1, "v": 1}),
        json.dumps({"sc": 5, "ch": "c", "ts": 1, "v": 1}),
        json.dumps({"ch": "c", "ts": 1, "v": 1}),
        '{"sc":"S","ch":"c","ts":1,"v":NaN}',
        '{"sc":"S","ch":"c","ts":1,"v":Infinity}',
        json.dumps({"sc": "S", "ch": "c", "ts": -5, "v": 1}),
        "\x00\x01 binary junk",
    ]
    st = store.ingest_lines(con, bad + [rec(ts=7)])
    assert st["malformed"] == len(bad) and st["ingested"] == 1 and count(con) == 1


def test_blank_lines_and_trailing_whitespace(tmp_path):
    con = new(tmp_path)
    st = store.ingest_lines(con, ["", "   ", rec(ts=1) + "  \r\n"])
    assert st["blank"] == 2 and st["ingested"] == 1 and st["malformed"] == 0


def test_float_timestamp_truncated_and_reingest_idempotent(tmp_path):
    con = new(tmp_path)
    store.ingest_lines(con, [rec(ts=100.7)])
    st = store.ingest_lines(con, [rec(ts=100)])
    assert st["duplicates"] == 1 and count(con) == 1


def test_cumulative_meta_across_runs(tmp_path):
    con = new(tmp_path)
    store.ingest_lines(con, [rec(ts=1), "junk"])
    store.ingest_lines(con, [rec(ts=2), rec(ts=2)])
    m = store.get_meta(con, "ingest")
    assert m["lines"] == 4 and m["ingested"] == 2 and m["malformed"] == 1 and m["duplicates"] == 1


def test_ingest_file_tolerates_invalid_utf8(tmp_path):
    p = tmp_path / "x.ndjson"
    p.write_bytes(rec(ts=1).encode() + b"\n\xff\xfe\xfa garbage\n" + rec(ts=2).encode() + b"\n")
    con = new(tmp_path)
    st = store.ingest_file(con, str(p))
    assert st["ingested"] == 2 and st["malformed"] == 1
