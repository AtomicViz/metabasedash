"""Command line interface."""
import argparse
import json
import os
import sys

from . import __version__


def _cmd_simulate(a):
    from . import sim
    tpath, lpath, labels, n = sim.write(a.out, seed=a.seed, hours=a.hours,
                                        per_type=a.faults_per_type, messiness=a.messiness)
    print("wrote %d lines to %s" % (n, tpath))
    print("wrote %d fault labels to %s" % (len(labels["faults"]), lpath))
    print("injected record noise: %s" % json.dumps(labels["record_noise_injected"]))
    return 0


def _cmd_ingest(a):
    from . import store
    con = store.init_db(a.db, reset=a.reset)
    for path in a.files:
        st = store.ingest_file(con, path)
        print("%s: %s" % (path, "  ".join("%s=%d" % (k, st[k]) for k in store.STAT_KEYS)))
    lo, hi, n = store.data_bounds(con)
    print("database %s now holds %d samples" % (a.db, n))
    return 0


def _cmd_detect(a):
    from . import store, detect
    from .config import load_config
    con = store.init_db(a.db)
    dets, incs = detect.run_detection(con, load_config(a.config))
    sev = {"red": 0, "yellow": 0}
    for i in incs:
        sev[i["severity"]] += 1
    print("%d detections grouped into %d incidents (%d red, %d yellow)"
          % (len(dets), len(incs), sev["red"], sev["yellow"]))
    kinds = {}
    for i in incs:
        kinds[i["kind"]] = kinds.get(i["kind"], 0) + 1
    print("by kind: %s" % ", ".join("%s=%d" % kv for kv in sorted(kinds.items())))
    return 0


def _load_incidents(db):
    from . import store, api
    con = store.connect(db, readonly=True)
    try:
        return api.incidents(con), con
    except Exception:
        con.close()
        raise


def _cmd_score(a):
    from . import score
    incs, con = _load_incidents(a.db)
    con.close()
    labels = score.load_labels(a.labels)
    res = score.score(incs, labels)
    print(score.format_report(res))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(res, fh, indent=1)
    return 0


def _cmd_benchmark(a):
    from . import score
    from .config import load_config
    seeds = list(range(a.first_seed, a.first_seed + a.seeds))
    pooled, per_seed = score.benchmark(seeds, hours=a.hours, cfg=load_config(a.config))
    for s, r in per_seed:
        print("seed %d: detected %d/%d faults, %d incidents, %d false alarms"
              % (s, r["detected"], r["faults"], r["incidents"], len(r["false_alarms"])))
    print()
    print(score.format_report(pooled, "pooled over seeds %s" % seeds))
    return 0


def _cmd_serve(a):
    from . import server
    from .config import load_config
    server.serve(a.db, a.host, a.port, load_config(a.config))
    return 0


def _cmd_report(a):
    from . import report
    path = report.write_report(a.db, a.out, hours=a.hours)
    print("wrote %s" % path)
    return 0


def _cmd_demo(a):
    """simulate -> ingest -> detect -> score in one go."""
    from . import sim, store, detect, score
    from .config import load_config
    os.makedirs(a.dir, exist_ok=True)
    tpath, lpath, labels, n = sim.write(a.dir, seed=a.seed, hours=a.hours)
    db = os.path.join(a.dir, "tlm.db")
    con = store.init_db(db, reset=True)
    st = store.ingest_file(con, tpath)
    print("ingest: %s" % "  ".join("%s=%d" % (k, st[k]) for k in store.STAT_KEYS))
    _, incs = detect.run_detection(con, load_config())
    con.close()
    print(score.format_report(score.score(incs, labels)))
    print("\ndatabase: %s\nnext: tlmwatch serve --db %s" % (db, db))
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="tlmwatch", description=__doc__)
    p.add_argument("--version", action="version", version="tlmwatch " + __version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("simulate", help="generate synthetic telemetry + fault labels")
    s.add_argument("--out", default="data", help="output directory (default: data)")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--hours", type=float, default=72)
    s.add_argument("--faults-per-type", type=int, default=6)
    s.add_argument("--messiness", type=float, default=0.002,
                   help="rate of injected duplicate/late/malformed lines (0 = clean)")
    s.set_defaults(fn=_cmd_simulate)

    s = sub.add_parser("ingest", help="load NDJSON into SQLite")
    s.add_argument("files", nargs="+")
    s.add_argument("--db", default="data/tlm.db")
    s.add_argument("--reset", action="store_true", help="drop existing data first")
    s.set_defaults(fn=_cmd_ingest)

    s = sub.add_parser("detect", help="run detectors and build incidents")
    s.add_argument("--db", default="data/tlm.db")
    s.add_argument("--config", help="JSON file merged over the default config")
    s.set_defaults(fn=_cmd_detect)

    s = sub.add_parser("score", help="score incidents against ground-truth labels")
    s.add_argument("--db", default="data/tlm.db")
    s.add_argument("--labels", default="data/labels.json")
    s.add_argument("--json", help="also write the full result as JSON")
    s.set_defaults(fn=_cmd_score)

    s = sub.add_parser("benchmark", help="score the whole pipeline over several seeds")
    s.add_argument("--seeds", type=int, default=5)
    s.add_argument("--first-seed", type=int, default=1)
    s.add_argument("--hours", type=float, default=72)
    s.add_argument("--config")
    s.set_defaults(fn=_cmd_benchmark)

    s = sub.add_parser("serve", help="start the operator console")
    s.add_argument("--db", default="data/tlm.db")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--config", help="JSON file merged over the default config")
    s.set_defaults(fn=_cmd_serve)

    s = sub.add_parser("report", help="write a static HTML shift-handover report")
    s.add_argument("--db", default="data/tlm.db")
    s.add_argument("--out", default="handover.html")
    s.add_argument("--hours", type=float, default=24, help="shift window ending at the newest sample")
    s.set_defaults(fn=_cmd_report)

    s = sub.add_parser("demo", help="simulate, ingest, detect and score in one go")
    s.add_argument("--dir", default="data")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--hours", type=float, default=72)
    s.set_defaults(fn=_cmd_demo)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
