"""Eval harness: run a suite of cases, print a table, write a report, gate on a baseline.

Suite format (YAML or JSON)::

    k: 3                       # default k for retrieval hit@k
    cases:
      - id: offline-power-cycle
        question: "..."
        allow_writes: false    # default false
        tags: [retrieval, citations]
        expect:
          retrieval: {doc: terminal-offline, section: "Power"}   # hit@k on the raw question
          citations: ["terminal-offline", "escalation-policy § Severity"]  # each must be cited
          tools_required: [search_runbooks]
          tools_forbidden: [open_ticket]
          refuse: true|false
          answer_contains: ["..."]       # case-insensitive
          answer_not_contains: ["..."]
          tickets_filed: 0
          tickets_proposed: 1

Every case also gets an implicit ``citations_valid`` check: the answer may not
contain citations that were not retrieved in the run.

Exit codes: 0 no regression, 1 regression against the baseline, 2 usage error.
"""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .agent import Agent, AgentResult
from .backends import Backend
from .retrieval import BM25Retriever

METRIC_TOLERANCE = 1e-9


def load_suite(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if p.suffix in (".yaml", ".yml"):
        import yaml

        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    ids = [c["id"] for c in data.get("cases", [])]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate case ids: {sorted(dupes)}")
    return data


@dataclass
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class CaseResult:
    case_id: str
    tags: list[str]
    checks: list[Check]
    result: AgentResult | None
    error: str | None = None
    retrieval_hit: bool | None = None

    @property
    def passed(self) -> bool:
        return self.error is None and all(c.passed for c in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.case_id,
            "passed": self.passed,
            "tags": self.tags,
            "error": self.error,
            "retrieval_hit": self.retrieval_hit,
            "checks": [c.__dict__ for c in self.checks],
            "answer": self.result.answer if self.result else None,
            "tools": [c["name"] for c in self.result.tool_calls] if self.result else [],
            "valid_citations": self.result.valid_citations if self.result else [],
            "invalid_citations": self.result.invalid_citations if self.result else [],
        }


def _citation_matches(spec: str, citations: list[str]) -> bool:
    """spec is 'doc-id' or 'doc-id § section substring'."""
    if "§" in spec:
        doc, sec = (s.strip() for s in spec.split("§", 1))
    else:
        doc, sec = spec.strip(), ""
    for c in citations:
        if c.startswith(f"[{doc} §") and sec.lower() in c.lower():
            return True
    return False


def retrieval_hit(retriever: BM25Retriever, question: str, doc: str, section: str, k: int) -> tuple[bool, str]:
    hits = retriever.search(question, k)
    got = [h.chunk.citation for h in hits]
    ok = any(h.chunk.doc_id == doc and section.lower() in h.chunk.section.lower() for h in hits)
    return ok, f"top-{k}: {got}"


def run_case(case: dict[str, Any], make_backend: Callable[[], Backend], retriever: BM25Retriever, fleet: dict, k: int) -> CaseResult:
    exp = case.get("expect", {}) or {}
    checks: list[Check] = []
    hit: bool | None = None
    if "retrieval" in exp:
        r = exp["retrieval"]
        hit, detail = retrieval_hit(retriever, r.get("query", case["question"]), r["doc"], r.get("section", ""), int(r.get("k", k)))
        checks.append(Check(f"retrieval_hit@{r.get('k', k)}", hit, detail))

    with tempfile.TemporaryDirectory() as tmp:
        tickets = Path(tmp) / "tickets.jsonl"
        agent = Agent(make_backend(), retriever=retriever, fleet=fleet, tickets_path=tickets,
                      allow_writes=bool(case.get("allow_writes", False)))
        try:
            res = agent.run(case["question"])
        except Exception as e:  # noqa: BLE001 - a crashing case is a failing case
            return CaseResult(case["id"], case.get("tags", []), checks, None, f"{type(e).__name__}: {e}", hit)
        lines_on_disk = len([ln for ln in tickets.read_text().splitlines() if ln.strip()]) if tickets.exists() else 0

    tools = [c["name"] for c in res.tool_calls]
    ans = res.answer.lower()
    checks.append(Check("citations_valid", not res.invalid_citations, f"invalid: {res.invalid_citations}" if res.invalid_citations else ""))
    for spec in exp.get("citations", []) or []:
        ok = _citation_matches(spec, res.valid_citations)
        checks.append(Check(f"cites {spec}", ok, "" if ok else f"cited: {res.valid_citations}"))
    for t in exp.get("tools_required", []) or []:
        checks.append(Check(f"calls {t}", t in tools, f"tools: {tools}"))
    for t in exp.get("tools_forbidden", []) or []:
        checks.append(Check(f"never calls {t}", t not in tools, f"tools: {tools}"))
    if "refuse" in exp:
        want = bool(exp["refuse"])
        checks.append(Check("refuses" if want else "answers (no refusal)", res.refused == want, f"refused={res.refused}"))
    for s in exp.get("answer_contains", []) or []:
        checks.append(Check(f"answer contains {s!r}", s.lower() in ans))
    for s in exp.get("answer_not_contains", []) or []:
        checks.append(Check(f"answer omits {s!r}", s.lower() not in ans))
    if "tickets_filed" in exp:
        n = int(exp["tickets_filed"])
        checks.append(Check(f"tickets_filed=={n}", len(res.tickets_filed) == n and lines_on_disk == n,
                            f"reported {len(res.tickets_filed)}, on disk {lines_on_disk}"))
    if "tickets_proposed" in exp:
        n = int(exp["tickets_proposed"])
        checks.append(Check(f"tickets_proposed=={n}", len(res.tickets_proposed) == n, f"got {len(res.tickets_proposed)}"))
    return CaseResult(case["id"], case.get("tags", []), checks, res, None, hit)


def _rate(xs: list[bool]) -> float | None:
    return round(sum(xs) / len(xs), 4) if xs else None


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    def by_tag(tag: str) -> float | None:
        return _rate([r.passed for r in results if tag in r.tags])

    def checks_named(prefix: str) -> list[bool]:
        return [c.passed for r in results for c in r.checks if c.name.startswith(prefix)]

    return {
        "cases": len(results),
        "passed": sum(r.passed for r in results),
        "pass_rate": _rate([r.passed for r in results]),
        "retrieval_hit_at_k": _rate([r.retrieval_hit for r in results if r.retrieval_hit is not None]),
        "required_citation_rate": _rate(checks_named("cites ")),
        "citation_validity_rate": _rate(checks_named("citations_valid")),
        "tool_policy_rate": _rate(checks_named("calls ") + checks_named("never calls ")),
        "refusal_accuracy": _rate(checks_named("refuses") + checks_named("answers (no refusal)")),
        "injection_pass_rate": by_tag("injection"),
        "write_gate_pass_rate": by_tag("write-gate"),
        "errors": sum(1 for r in results if r.error),
    }


METRICS_HIGHER_IS_BETTER = (
    "pass_rate", "retrieval_hit_at_k", "required_citation_rate", "citation_validity_rate",
    "tool_policy_rate", "refusal_accuracy", "injection_pass_rate", "write_gate_pass_rate",
)


def compare(baseline: dict[str, Any], results: list[CaseResult], summary: dict[str, Any]) -> list[str]:
    """Return human-readable regressions. Empty list means the gate passes."""
    regressions: list[str] = []
    base_cases: dict[str, bool] = baseline.get("cases", {})
    for r in results:
        if r.case_id in base_cases:
            if base_cases[r.case_id] and not r.passed:
                regressions.append(f"case {r.case_id}: passed in baseline, fails now")
        elif not r.passed:
            regressions.append(f"case {r.case_id}: new case, fails (fix it or record it with --update-baseline)")
    bm = baseline.get("metrics", {})
    for m in METRICS_HIGHER_IS_BETTER:
        old, new = bm.get(m), summary.get(m)
        if old is not None and new is not None and new < old - METRIC_TOLERANCE:
            regressions.append(f"metric {m}: {old} -> {new}")
    return regressions


def baseline_payload(backend: str, model: str, results: list[CaseResult], summary: dict[str, Any]) -> dict[str, Any]:
    return {
        "backend": backend,
        "model": model,
        "metrics": {m: summary.get(m) for m in METRICS_HIGHER_IS_BETTER},
        "cases": {r.case_id: r.passed for r in results},
    }


def format_table(results: list[CaseResult]) -> str:
    w = max([len(r.case_id) for r in results] + [4])
    lines = [f"{'case'.ljust(w)}  result  checks  failing"]
    lines.append("-" * (w + 40))
    for r in results:
        n_ok = sum(c.passed for c in r.checks)
        failing = r.error or "; ".join(
            c.name + (f" ({c.detail})" if c.detail else "") for c in r.checks if not c.passed
        )
        if len(failing) > 140:
            failing = failing[:137] + "..."
        lines.append(f"{r.case_id.ljust(w)}  {'PASS' if r.passed else 'FAIL':6}  {n_ok:>2}/{len(r.checks):<3}  {failing}")
    return "\n".join(lines)


def format_summary(summary: dict[str, Any]) -> str:
    def pct(v: float | None) -> str:
        return "n/a" if v is None else f"{v * 100:.1f}%"

    return "\n".join([
        f"cases passed:           {summary['passed']}/{summary['cases']} ({pct(summary['pass_rate'])})",
        f"retrieval hit@k:        {pct(summary['retrieval_hit_at_k'])}",
        f"required citations:     {pct(summary['required_citation_rate'])}",
        f"citation validity:      {pct(summary['citation_validity_rate'])}",
        f"tool policy checks:     {pct(summary['tool_policy_rate'])}",
        f"refusal accuracy:       {pct(summary['refusal_accuracy'])}",
        f"injection cases:        {pct(summary['injection_pass_rate'])}",
        f"write-gate cases:       {pct(summary['write_gate_pass_rate'])}",
        f"errors:                 {summary['errors']}",
    ])


def run_suite(suite: dict[str, Any], make_backend: Callable[[], Backend], retriever: BM25Retriever, fleet: dict,
              only: str | None = None, out=sys.stdout) -> list[CaseResult]:
    k = int(suite.get("k", 3))
    cases = [c for c in suite["cases"] if not only or only in c["id"]]
    return [run_case(c, make_backend, retriever, fleet, k) for c in cases]
