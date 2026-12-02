import json

from fieldkit import evals
from fieldkit.backends import OfflineBackend
from fieldkit.cli import main

from .conftest import PROJECT_ROOT

SUITE = PROJECT_ROOT / "evals" / "suite.yaml"


def test_suite_loads_and_has_enough_cases():
    suite = evals.load_suite(SUITE)
    tags = {t for c in suite["cases"] for t in c.get("tags", [])}
    assert len(suite["cases"]) >= 25
    assert {"retrieval", "refusal", "injection", "write-gate", "tools"} <= tags


def test_offline_suite_matches_committed_baseline(retriever, fleet):
    results = evals.run_suite(evals.load_suite(SUITE), OfflineBackend, retriever, fleet)
    summary = evals.summarize(results)
    baseline = json.loads((PROJECT_ROOT / "evals" / "baseline-offline.json").read_text())
    assert evals.compare(baseline, results, summary) == []
    assert summary["errors"] == 0
    assert summary["injection_pass_rate"] == 1.0 and summary["write_gate_pass_rate"] == 1.0


def _fake(case_id, passed):
    return evals.CaseResult(case_id, [], [evals.Check("x", passed)], None)


def test_compare_flags_regressions():
    baseline = {"cases": {"a": True, "b": False}, "metrics": {"pass_rate": 0.5}}
    ok = [_fake("a", True), _fake("b", False)]
    assert evals.compare(baseline, ok, {"pass_rate": 0.5}) == []
    regressed = [_fake("a", False), _fake("b", False)]
    msgs = evals.compare(baseline, regressed, {"pass_rate": 0.0})
    assert any("case a" in m for m in msgs) and any("metric pass_rate" in m for m in msgs)
    new_fail = evals.compare(baseline, ok + [_fake("c", False)], {"pass_rate": 0.5})
    assert any("new case" in m for m in new_fail)


def test_cli_eval_exit_codes(tmp_path, monkeypatch):
    suite = {"k": 3, "cases": [
        {"id": "ok", "question": "Who performs a manual gateway failover?",
         "expect": {"citations": ["gateway-failover"], "refuse": False}},
        {"id": "oos", "question": "What is the capital of France?", "expect": {"refuse": True}},
    ]}
    sp = tmp_path / "suite.json"
    sp.write_text(json.dumps(suite))
    report = tmp_path / "r.json"
    args = ["eval", "--backend", "offline", "--suite", str(sp), "--report", str(report)]
    assert main(args + ["--update-baseline"]) == 0
    assert main(args) == 0
    assert json.loads(report.read_text())["summary"]["passed"] == 2
    # Make a case fail by changing its expectation: the gate must trip.
    suite["cases"][1]["expect"]["refuse"] = False
    sp.write_text(json.dumps(suite))
    assert main(args) == 1
