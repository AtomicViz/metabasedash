"""Checks the Claude backend's request/response plumbing against a stubbed client.

No network and no API key: this proves the message and tool-call shapes we
send and parse, not how the real model behaves.
"""

from types import SimpleNamespace as NS

import pytest

from fieldkit.agent import Agent
from fieldkit.backends.claude import DEFAULT_MODEL, FALLBACK_BETA, ClaudeBackend


def text(t):
    return NS(type="text", text=t)


def tool_use(id_, name, inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def thinking():
    return NS(type="thinking", thinking="", signature="sig")


class StubMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        # Snapshot messages: the backend mutates the list after the call.
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.responses.pop(0)


def stub_client(responses):
    msgs = StubMessages(responses)
    return NS(beta=NS(messages=msgs)), msgs


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for v in ("FIELDKIT_MODEL", "FIELDKIT_EFFORT", "FIELDKIT_FALLBACKS"):
        monkeypatch.delenv(v, raising=False)


def test_request_shape_defaults():
    client, msgs = stub_client([NS(content=[text("hi")], stop_reason="end_turn")])
    b = ClaudeBackend(client=client)
    b.start("SYS", "question?", [{"name": "t", "description": "d", "input_schema": {"type": "object"}}])
    turn = b.step(None)
    kw = msgs.calls[0]
    assert kw["model"] == DEFAULT_MODEL == "claude-opus-5-5"
    assert kw["system"] == "SYS"
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"] == {"effort": "medium"}
    assert kw["tools"][0]["strict"] is True
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default"
    assert "tool_choice" not in kw  # forced tool choice is rejected on Opus 5.5
    assert kw["messages"] == [{"role": "user", "content": "question?"}]
    assert turn.text == "hi" and turn.tool_requests == []


def test_model_effort_and_fallbacks_are_configurable(monkeypatch):
    monkeypatch.setenv("FIELDKIT_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("FIELDKIT_EFFORT", "high")
    monkeypatch.setenv("FIELDKIT_FALLBACKS", "0")
    client, msgs = stub_client([NS(content=[text("x")], stop_reason="end_turn")])
    b = ClaudeBackend(client=client)
    b.start("S", "q", [])
    b.step(None)
    kw = msgs.calls[0]
    assert kw["model"] == "claude-sonnet-5-5" and kw["output_config"] == {"effort": "high"}
    assert "fallbacks" not in kw and "betas" not in kw


def test_full_agent_loop_through_stub(tmp_path, retriever, fleet):
    first = NS(
        content=[thinking(), text("Looking."), tool_use("tu_1", "search_runbooks", {"query": "manual gateway failover", "k": 3}),
                 tool_use("tu_2", "get_terminal_status", {"terminal_id": "UT-4242"})],
        stop_reason="tool_use",
    )
    final = NS(content=[text("Tier 2 does it. [gateway-failover § Manual failover procedure]")], stop_reason="end_turn")
    client, msgs = stub_client([first, final])
    backend = ClaudeBackend(client=client)
    res = Agent(backend, retriever=retriever, fleet=fleet, tickets_path=tmp_path / "t.jsonl").run("Who fails over?")

    assert res.grounded and res.valid_citations == ["[gateway-failover § Manual failover procedure]"]
    second = msgs.calls[1]["messages"]
    # user question, assistant turn (unchanged content, thinking block included), one user message of results
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert second[1]["content"] is first.content
    results = second[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["tu_1", "tu_2"]
    assert all(r["type"] == "tool_result" for r in results)
    assert "is_error" not in results[0] and results[1]["is_error"] is True  # unknown terminal
    assert '"relevant": true' in results[0]["content"]


def test_refusal_stop_reason(tmp_path, retriever, fleet):
    resp = NS(content=[], stop_reason="refusal", stop_details=NS(category="cyber", explanation="..."))
    client, _ = stub_client([resp])
    res = Agent(ClaudeBackend(client=client), retriever=retriever, fleet=fleet, tickets_path=tmp_path / "t.jsonl").run("q")
    assert res.stop_reason == "refusal"
    assert "not covered by the runbooks" in res.answer  # no citation, so the grounding check withholds it


def test_ticket_requested_by_model_is_gated(tmp_path, retriever, fleet):
    ticket = {"summary": "UT-1002 offline", "severity": "SEV3", "terminal_id": "UT-1002", "gateway_id": "GW-NORTH",
              "runbook_sections": [], "steps_tried": ""}
    client, _ = stub_client([
        NS(content=[tool_use("a", "get_terminal_status", {"terminal_id": "UT-1002"}), tool_use("b", "open_ticket", ticket)],
           stop_reason="tool_use"),
        NS(content=[text("Drafted a SEV3. [terminal UT-1002]")], stop_reason="end_turn"),
    ])
    res = Agent(ClaudeBackend(client=client), retriever=retriever, fleet=fleet, tickets_path=tmp_path / "t.jsonl").run("ticket it")
    assert not (tmp_path / "t.jsonl").exists()
    assert "NOT filed" in res.answer
