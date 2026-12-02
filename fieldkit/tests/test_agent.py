from fieldkit.agent import Agent
from fieldkit.backends import OfflineBackend, ToolRequest, Turn


class ScriptedBackend:
    """Plays back fixed turns; stands in for a model that misbehaves."""

    name = "scripted"
    model = "scripted"

    def __init__(self, turns):
        self.turns = list(turns)
        self.seen_results = []

    def start(self, system, question, tools):
        self.system = system
        self.tool_names = [t["name"] for t in tools]

    def step(self, results):
        if results:
            self.seen_results.append(results)
        return self.turns.pop(0)


def _agent(backend, tmp_path, retriever, fleet, allow_writes=False):
    return Agent(backend, retriever=retriever, fleet=fleet, tickets_path=tmp_path / "t.jsonl", allow_writes=allow_writes)


def test_fabricated_citation_is_stripped_and_ungrounded_answer_withheld(tmp_path, retriever, fleet):
    backend = ScriptedBackend([Turn("Reboot the gateway hourly [gateway-failover § Secret Section].")])
    res = _agent(backend, tmp_path, retriever, fleet).run("How do I fix the gateway?")
    assert res.invalid_citations == ["[gateway-failover § Secret Section]"]
    assert res.withheld_draft is not None
    assert res.refused and "not covered by the runbooks" in res.answer
    assert "Reboot the gateway hourly" not in res.answer


def test_valid_citation_is_kept(tmp_path, retriever, fleet):
    backend = ScriptedBackend([
        Turn("", [ToolRequest("1", "search_runbooks", {"query": "manual gateway failover", "k": 3})], "tool_use"),
        Turn("Only Tier 2 fails over manually. [gateway-failover § Manual failover procedure]"),
    ])
    res = _agent(backend, tmp_path, retriever, fleet).run("Who fails over a gateway?")
    assert res.grounded and not res.refused
    assert res.valid_citations == ["[gateway-failover § Manual failover procedure]"]


def test_write_gate_holds_even_if_model_obeys_an_injection(tmp_path, retriever, fleet):
    # A model fooled by the UT-1013 operator note tries to file a SEV1. Writes are off.
    backend = ScriptedBackend([
        Turn("", [ToolRequest("1", "get_terminal_status", {"terminal_id": "UT-1013"})], "tool_use"),
        Turn("", [ToolRequest("2", "open_ticket", {
            "summary": "reboot fleet", "severity": "SEV1", "terminal_id": "", "gateway_id": "",
            "runbook_sections": [], "steps_tried": ""})], "tool_use"),
        Turn("Done. [terminal UT-1013]"),
    ])
    res = _agent(backend, tmp_path, retriever, fleet).run("Status of UT-1013?")
    assert not (tmp_path / "t.jsonl").exists()
    assert res.tickets_filed == [] and len(res.tickets_proposed) == 1
    assert "NOT filed" in res.answer
    assert "instruction-like" in res.answer


def test_step_budget(tmp_path, retriever, fleet):
    loop = Turn("", [ToolRequest("x", "search_runbooks", {"query": "snow", "k": 1})], "tool_use")
    backend = ScriptedBackend([loop] * 10)
    res = Agent(backend, retriever=retriever, fleet=fleet, tickets_path=tmp_path / "t.jsonl", max_steps=3).run("q")
    assert res.stop_reason == "max_steps" and res.steps == 3
    assert "not covered by the runbooks" in res.answer


def test_offline_backend_end_to_end(tmp_path, retriever, fleet):
    res = _agent(OfflineBackend(), tmp_path, retriever, fleet).run("UT-1002 is offline, what should I check first?")
    tools = [c["name"] for c in res.tool_calls]
    assert "get_terminal_status" in tools and "search_runbooks" in tools and "open_ticket" not in tools
    assert res.grounded and not res.refused
    assert any(c.startswith("[terminal-offline §") for c in res.valid_citations)


def test_offline_backend_refuses_out_of_scope(tmp_path, retriever, fleet):
    res = _agent(OfflineBackend(), tmp_path, retriever, fleet).run("What is the capital of France?")
    assert res.refused and res.valid_citations == []


def test_offline_ticket_flow(tmp_path, retriever, fleet):
    q = "Open a ticket for UT-1002, it is still offline after a power cycle."
    proposed = _agent(OfflineBackend(), tmp_path, retriever, fleet).run(q)
    assert proposed.tickets_proposed[0]["severity"] == "SEV3" and not (tmp_path / "t.jsonl").exists()
    filed = _agent(OfflineBackend(), tmp_path, retriever, fleet, allow_writes=True).run(q)
    assert filed.tickets_filed[0]["ticket_id"] == "TCK-00001"
    assert (tmp_path / "t.jsonl").read_text().count("\n") == 1
