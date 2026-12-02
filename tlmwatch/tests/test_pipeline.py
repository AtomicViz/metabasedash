import json

import pytest

from tlmwatch import sim, score, cli, store, api
from tlmwatch.config import load_config


def test_simulator_is_deterministic():
    a, la = sim.generate(seed=3, hours=10, per_type=1)
    b, lb = sim.generate(seed=3, hours=10, per_type=1)
    c, _ = sim.generate(seed=4, hours=10, per_type=1)
    assert a == b and la == lb and a != c


def test_labels_are_separate_and_well_formed(pipeline):
    faults = pipeline["labels"]["faults"]
    assert {f["type"] for f in faults} == set(sim.FAULT_TYPES)
    assert all(f["end"] >= f["start"] for f in faults)
    assert "faults" not in open(pipeline["dir"] + "/telemetry.ndjson").read(2000)


def test_ingest_counts_match_injected_noise(pipeline):
    inj = pipeline["labels"]["record_noise_injected"]
    st = pipeline["stats"]
    assert st["duplicates"] == inj["duplicates"]
    assert st["malformed"] == inj["malformed"]
    assert st["out_of_order"] >= 0.9 * inj["delayed"]    # a delayed record can land after its own series ends


def test_periodic_signal_does_not_flood_with_false_alarms(pipeline):
    res = pipeline["score"]
    assert res["false_alarms_per_sc_day"] < 0.5


def test_end_to_end_recall_and_precision_thresholds(pipeline):
    res = pipeline["score"]
    assert res["detected"] / res["faults"] >= 0.85
    assert res["matched_incidents"] / res["incidents"] >= 0.7
    for k in ("stuck", "dropout"):                         # unambiguous faults must be caught
        t = res["per_type"][k]
        assert t["detected"] == t["n"], k
    for k, t in res["per_type"].items():
        assert t["detected"] / t["n"] >= 0.6, k


def test_latency_is_small_for_stuck_and_dropout(pipeline):
    for k in ("stuck", "dropout"):
        lats = pipeline["score"]["per_type"][k]["latencies"]
        assert lats and max(lats) <= 15 * 60


def test_each_fault_is_one_incident(pipeline):
    assert pipeline["score"]["fragmented_faults"] <= 2


def test_score_report_formats(pipeline):
    txt = score.format_report(pipeline["score"])
    for k in sim.FAULT_TYPES:
        assert k in txt
    assert "recall" in txt and "precision" in txt


def test_cli_end_to_end(tmp_path, capsys):
    d = str(tmp_path)
    assert cli.main(["simulate", "--out", d, "--seed", "5", "--hours", "24", "--faults-per-type", "2"]) == 0
    assert cli.main(["ingest", d + "/telemetry.ndjson", "--db", d + "/t.db", "--reset"]) == 0
    assert cli.main(["detect", "--db", d + "/t.db"]) == 0
    assert cli.main(["score", "--db", d + "/t.db", "--labels", d + "/labels.json", "--json", d + "/s.json"]) == 0
    assert cli.main(["report", "--db", d + "/t.db", "--out", d + "/r.html", "--hours", "12"]) == 0
    out = capsys.readouterr().out
    assert "recall" in out and "wrote" in out
    assert json.load(open(d + "/s.json"))["faults"] >= 8


def test_config_override_disables_detector(tmp_path):
    cfgp = tmp_path / "c.json"
    cfgp.write_text(json.dumps({"detectors": {"flatline": {"enabled": False}}}))
    cfg = load_config(str(cfgp))
    assert cfg["detectors"]["flatline"]["enabled"] is False
    assert cfg["detectors"]["zscore"]["enabled"] is True      # rest untouched
