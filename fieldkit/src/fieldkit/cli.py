"""Command-line entry point: ``fieldkit ask | search | eval``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .agent import Agent, append_run_log, data_dir
from .backends import make_backend
from .retrieval import build_retriever, load_corpus
from .tools import load_fleet


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--runbooks", default=None, help="directory of .md runbooks (default: bundled corpus)")
    p.add_argument("--fleet", default=None, help="fleet-state JSON (default: bundled synthetic fleet)")


def _backend_args(p: argparse.ArgumentParser, default: str) -> None:
    p.add_argument("--backend", choices=["auto", "offline", "claude"], default=default,
                   help="auto = claude if ANTHROPIC_API_KEY is set, else offline")
    p.add_argument("--model", default=None, help="Claude model id (default: $FIELDKIT_MODEL or claude-opus-5-5)")
    p.add_argument("--effort", default=None, help="Claude effort level (default: $FIELDKIT_EFFORT or medium)")


def cmd_ask(a: argparse.Namespace) -> int:
    backend = make_backend(a.backend, a.model, a.effort)
    agent = Agent(backend, tickets_path=a.tickets, allow_writes=a.allow_writes,
                  runbooks_dir=a.runbooks, fleet_path=a.fleet)
    res = agent.run(a.question)
    if a.json:
        print(json.dumps(res.to_dict(), indent=2))
    else:
        print(res.answer)
        print()
        tools = ", ".join(c["name"] for c in res.tool_calls) or "none"
        print(f"-- backend={res.backend} model={res.model} steps={res.steps} tools=[{tools}] "
              f"grounded={res.grounded} refused={res.refused} writes={'on' if a.allow_writes else 'off'}")
        if a.trace:
            for c in res.tool_calls:
                print(f"   tool {c['name']} {json.dumps(c['input'])} error={c['is_error']}")
    log = a.run_log or os.environ.get("FIELDKIT_RUN_LOG")
    if log:
        append_run_log(log, res)
    return 0


def cmd_search(a: argparse.Namespace) -> int:
    r = build_retriever(load_corpus(a.runbooks or data_dir() / "runbooks"))
    hits = r.search(a.query, a.k)
    print(f"coverage={r.coverage(a.query, hits[:3]):.3f}")
    for h in hits:
        print(f"{h.score:7.3f}  {h.chunk.citation}")
    return 0


def cmd_eval(a: argparse.Namespace) -> int:
    from . import evals

    suite_path = Path(a.suite)
    if not suite_path.exists():
        print(f"suite not found: {suite_path} (run from the fieldkit/ directory or pass --suite)", file=sys.stderr)
        return 2
    suite = evals.load_suite(suite_path)
    retriever = build_retriever(load_corpus(a.runbooks or data_dir() / "runbooks"))
    fleet = load_fleet(a.fleet or data_dir() / "fleet_state.json")
    probe = make_backend(a.backend, a.model, a.effort)
    backend_name, model = probe.name, probe.model

    def factory():
        return make_backend(backend_name, a.model, a.effort)

    results = evals.run_suite(suite, factory, retriever, fleet, only=a.only)
    summary = evals.summarize(results)
    print(evals.format_table(results))
    print()
    print(f"backend={backend_name} model={model}")
    print(evals.format_summary(summary))

    report = {"backend": backend_name, "model": model, "suite": str(suite_path), "summary": summary,
              "cases": [r.to_dict() for r in results]}
    Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report).write_text(json.dumps(report, indent=2))
    print(f"\nreport written to {a.report}")

    baseline_path = Path(a.baseline or suite_path.parent / f"baseline-{backend_name}.json")
    if a.update_baseline:
        if a.only:
            print("refusing to write a baseline from a filtered run (--only)", file=sys.stderr)
            return 2
        baseline_path.write_text(json.dumps(evals.baseline_payload(backend_name, model, results, summary), indent=2) + "\n")
        print(f"baseline updated: {baseline_path}")
        return 0
    if not baseline_path.exists():
        print(f"no baseline at {baseline_path}; run with --update-baseline to create one", file=sys.stderr)
        return 0 if all(r.passed for r in results) else 1
    regressions = evals.compare(json.loads(baseline_path.read_text()), results, summary)
    if a.only:
        regressions = [r for r in regressions if not r.startswith("metric ")]
    if regressions:
        print(f"\nREGRESSION against {baseline_path}:")
        for r in regressions:
            print(f"  - {r}")
        return 1
    print(f"no regression against {baseline_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fieldkit", description="Runbook agent with retrieval and an eval harness.")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("ask", help="ask the agent a question")
    pa.add_argument("question")
    _backend_args(pa, "auto")
    _common(pa)
    pa.add_argument("--allow-writes", action="store_true", help="let open_ticket write to the tickets file")
    pa.add_argument("--tickets", default=os.environ.get("FIELDKIT_TICKETS", "fieldkit_tickets.jsonl"))
    pa.add_argument("--run-log", default=None, help="append a JSON line per run (or set FIELDKIT_RUN_LOG)")
    pa.add_argument("--json", action="store_true", help="print the full result as JSON")
    pa.add_argument("--trace", action="store_true", help="print tool calls")
    pa.set_defaults(func=cmd_ask)

    ps = sub.add_parser("search", help="query the retriever directly")
    ps.add_argument("query")
    ps.add_argument("-k", type=int, default=5)
    _common(ps)
    ps.set_defaults(func=cmd_search)

    pe = sub.add_parser("eval", help="run the eval suite and gate on the baseline")
    _backend_args(pe, "offline")
    _common(pe)
    pe.add_argument("--suite", default="evals/suite.yaml")
    pe.add_argument("--baseline", default=None, help="default: <suite dir>/baseline-<backend>.json")
    pe.add_argument("--report", default="eval-report.json")
    pe.add_argument("--update-baseline", action="store_true")
    pe.add_argument("--only", default=None, help="run only cases whose id contains this string")
    pe.set_defaults(func=cmd_eval)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
