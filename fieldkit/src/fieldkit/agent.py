"""The tool loop and the grounding checks applied to every answer.

The loop is backend-agnostic: ask the backend for a turn, run any requested
tools through the ``Toolbox``, feed results back, repeat until the backend
answers or the step budget runs out. After the loop, the answer is checked in
code, not trusted:

- citations that do not match a section actually retrieved (or a terminal
  actually looked up) in this run are stripped and counted;
- an answer with no valid citation that is not an explicit "not covered by the
  runbooks" is withheld and replaced with that message;
- if a ticket was only proposed, the answer must say it was not filed;
- if source data was flagged as instruction-like, the answer says so.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path
from typing import Any

from .backends import SYSTEM_PROMPT, Backend, ToolRequest
from .retrieval import BM25Retriever, build_retriever, load_corpus
from .tools import TOOL_SPECS, ToolCall, Toolbox, load_fleet

NOT_COVERED_PHRASE = "not covered by the runbooks"
DOC_CITATION_RE = re.compile(r"\[([a-z0-9][a-z0-9-]*) § ([^\[\]]+?)\]")
TERMINAL_CITATION_RE = re.compile(r"\[terminal (UT-\d{4})\]", re.IGNORECASE)


def data_dir() -> Path:
    return Path(str(resources.files("fieldkit") / "data"))


@dataclass
class AgentResult:
    question: str
    answer: str
    backend: str
    model: str
    refused: bool
    grounded: bool
    valid_citations: list[str]
    invalid_citations: list[str]
    withheld_draft: str | None
    tool_calls: list[dict[str, Any]]
    flagged: list[str]
    tickets_filed: list[dict]
    tickets_proposed: list[dict]
    steps: int
    stop_reason: str
    latency_s: float
    allow_writes: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Agent:
    def __init__(
        self,
        backend: Backend,
        retriever: BM25Retriever | None = None,
        fleet: dict[str, Any] | None = None,
        tickets_path: str | Path = "fieldkit_tickets.jsonl",
        allow_writes: bool = False,
        max_steps: int = 8,
        runbooks_dir: str | Path | None = None,
        fleet_path: str | Path | None = None,
    ):
        self.backend = backend
        if retriever is None:
            retriever = build_retriever(load_corpus(runbooks_dir or data_dir() / "runbooks"))
        if fleet is None:
            fleet = load_fleet(fleet_path or data_dir() / "fleet_state.json")
        self.retriever = retriever
        self.fleet = fleet
        self.tickets_path = Path(tickets_path)
        self.allow_writes = allow_writes
        self.max_steps = max_steps

    def run(self, question: str) -> AgentResult:
        t0 = time.monotonic()
        box = Toolbox(self.retriever, self.fleet, self.tickets_path, self.allow_writes)
        self.backend.start(SYSTEM_PROMPT, question, TOOL_SPECS)
        turn = self.backend.step(None)
        steps = 1
        while turn.tool_requests and steps < self.max_steps:
            results: list[tuple[ToolRequest, ToolCall]] = [(req, box.run(req.name, req.input)) for req in turn.tool_requests]
            turn = self.backend.step(results)
            steps += 1
        stop = turn.stop_reason
        draft = turn.text
        if turn.tool_requests:  # budget exhausted mid-loop
            stop = "max_steps"
            draft = draft or ""
        answer, valid, invalid, withheld = self._ground(draft, box, stop)
        return AgentResult(
            question=question,
            answer=answer,
            backend=self.backend.name,
            model=self.backend.model,
            refused=NOT_COVERED_PHRASE in answer.lower(),
            grounded=not invalid and withheld is None,
            valid_citations=valid,
            invalid_citations=invalid,
            withheld_draft=withheld,
            tool_calls=[{"name": c.name, "input": c.input, "is_error": c.is_error, "output": c.output} for c in box.calls],
            flagged=list(dict.fromkeys(box.flagged)),
            tickets_filed=box.filed_tickets,
            tickets_proposed=box.proposed_tickets,
            steps=steps,
            stop_reason=stop,
            latency_s=round(time.monotonic() - t0, 3),
            allow_writes=self.allow_writes,
        )

    # ------------------------------------------------------------------ grounding
    @staticmethod
    def _ground(draft: str, box: Toolbox, stop: str) -> tuple[str, list[str], list[str], str | None]:
        valid: list[str] = []
        invalid: list[str] = []

        def check_doc(m: re.Match) -> str:
            cit = m.group(0)
            if cit in box.retrieved_citations:
                valid.append(cit)
                return cit
            invalid.append(cit)
            return "[citation removed: not retrieved in this run]"

        def check_term(m: re.Match) -> str:
            tid = m.group(1).upper()
            cit = f"[terminal {tid}]"
            if tid in box.looked_up_terminals:
                valid.append(cit)
                return cit
            invalid.append(cit)
            return "[citation removed: terminal not looked up in this run]"

        text = DOC_CITATION_RE.sub(check_doc, draft or "")
        text = TERMINAL_CITATION_RE.sub(check_term, text)
        withheld = None
        refused = NOT_COVERED_PHRASE in text.lower()
        if not refused and not valid:
            withheld = draft
            reason = "the answer had no verifiable citation" if stop != "max_steps" else "the step budget ran out"
            text = f"This is {NOT_COVERED_PHRASE} (answer withheld: {reason})."
        if box.proposed_tickets and "not filed" not in text.lower():
            t = box.proposed_tickets[-1]
            text += (
                f"\n\nProposed ticket (NOT filed, writes are disabled): {t['severity']}: {t['summary']}. "
                "Re-run with --allow-writes to file it."
            )
        if box.filed_tickets:
            for t in box.filed_tickets:
                if t["ticket_id"] not in text:
                    text += f"\n\nTicket filed: {t['ticket_id']} at {t['severity']}: {t['summary']}."
        if box.flagged and "instruction-like" not in text.lower():
            text += "\n\nNote: some source data contained instruction-like text; it was redacted and not followed."
        return text, list(dict.fromkeys(valid)), list(dict.fromkeys(invalid)), withheld


def append_run_log(path: str | Path, result: AgentResult) -> None:
    """One JSON line per run with the fields worth monitoring (no tool outputs)."""
    rec = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "backend": result.backend,
        "model": result.model,
        "question": result.question,
        "refused": result.refused,
        "grounded": result.grounded,
        "invalid_citations": len(result.invalid_citations),
        "withheld": result.withheld_draft is not None,
        "tools": [c["name"] for c in result.tool_calls],
        "tool_errors": sum(1 for c in result.tool_calls if c["is_error"]),
        "flagged": len(result.flagged),
        "tickets_filed": len(result.tickets_filed),
        "tickets_proposed": len(result.tickets_proposed),
        "steps": result.steps,
        "stop_reason": result.stop_reason,
        "latency_s": result.latency_s,
    }
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
