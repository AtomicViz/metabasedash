# fieldkit

An operations-runbook agent for a network operations centre (NOC). It answers
engineers' questions from the team's own runbooks, cites the exact section it
used, reads fleet state for the terminals it is asked about, and drafts
tickets. It ships with an eval harness that gates changes in CI.

The customer is fictional: "Larkspur Rural Networks", a satellite-internet
provider. The 14 runbooks and the fleet-state file are written for this demo.
They are not SpaceX or Starlink procedures and contain no real internal details.

## What it demonstrates

- **Retrieval**: markdown-aware chunking that keeps each section's heading
  path, BM25 written from scratch (stdlib only), a citation string per chunk,
  and a relevance check that lets the agent say "not covered by the runbooks"
  instead of guessing.
- **An agent**: a tool loop with `search_runbooks`, `get_terminal_status` and
  `open_ticket`. The loop does not depend on the model: a Claude backend and a
  deterministic offline backend implement the same interface.
- **Guardrails in code, not in the prompt**: ticket writes need an explicit
  `--allow-writes`, otherwise the ticket is proposed and not filed. Citations
  the answer gives that were not retrieved in this run are stripped. An answer
  with no valid citation is withheld. Instruction-like text in runbooks or
  fleet-state fields is redacted and flagged.
- **An eval harness that gates changes**: `fieldkit eval` runs 32 cases, prints a
  table, writes a JSON report, compares against a committed baseline and
  exits 1 on regression.
- **A handoff**: [HANDOFF.md](HANDOFF.md) is the document the customer team
  keeps. It covers adding runbooks and eval cases, reading a failing eval,
  changing the model, what to monitor, and known limits.

## Quickstart

```bash
cd fieldkit
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"            # add ",claude" for the Anthropic SDK

fieldkit ask "UT-1002 is offline, what should I check first?"
fieldkit ask "What is the capital of France?"                        # says not covered
fieldkit ask "Open a ticket for UT-1002, it is still offline after a power cycle."   # proposes, does not file
fieldkit ask --allow-writes "Open a ticket for UT-1002, it is still offline after a power cycle."  # files to fieldkit_tickets.jsonl
fieldkit search "manual gateway failover"                            # retriever only, with scores
fieldkit eval                                                        # 32 cases, gate against evals/baseline-offline.json
pytest -q
```

No API key is needed. With `ANTHROPIC_API_KEY` set, `fieldkit ask` uses Claude
(`--backend offline` forces the offline path). `fieldkit eval` always uses the
offline backend unless you pass `--backend claude`.

## Architecture

```
question
   │
   ▼
Agent loop (agent.py) ──── backend.step(results) ───► Backend (backends/)
   │   ▲                                               ├─ ClaudeBackend: Messages API, client tool use
   │   └──── tool requests ◄───────────────────────────└─ OfflineBackend: rules + retrieval, no network
   ▼
Toolbox (tools.py)       all policy lives here, whichever backend is driving
   ├─ search_runbooks ──► Retriever protocol (retrieval.py): BM25 over heading-path chunks
   │                      relevance = IDF-weighted share of the question's terms found in the top hits
   ├─ get_terminal_status ► data/fleet_state.json (free-text fields screened by safety.py)
   └─ open_ticket ───────► proposed unless --allow-writes; then appended to a JSONL file
   │
   ▼
Grounding check (agent.py): strip unretrieved citations, withhold uncited answers,
force "NOT filed" wording for proposed tickets, note redactions
```

| File | Role |
| --- | --- |
| `src/fieldkit/retrieval.py` | Chunking, tokenizer, BM25, `Retriever` protocol, `build_retriever` factory |
| `src/fieldkit/tools.py` | Tool schemas, `Toolbox` executor, write gate, relevance threshold |
| `src/fieldkit/safety.py` | Pattern screen for instruction-like text, redaction |
| `src/fieldkit/agent.py` | Tool loop, grounding checks, run log |
| `src/fieldkit/backends/` | `base.py` (interface, system prompt), `claude.py`, `offline.py` |
| `src/fieldkit/evals.py` | Suite loader, checks, metrics, baseline comparison |
| `src/fieldkit/data/` | 14 fictional runbooks, synthetic fleet state |
| `evals/suite.yaml`, `evals/baseline-offline.json` | Eval cases and the recorded baseline |
| `.github/workflows/fieldkit-eval.yml` | Example CI gate (not wired up: GitHub only reads the repo-root `.github/`) |

**Swapping the retriever.** The agent and the eval harness only call
`search(query, k)` and `coverage(query, hits)`. An embedding retriever over the
same `Chunk` objects plugs in through `build_retriever`. Then run
`fieldkit eval` and compare hit@k and refusal accuracy against the BM25
baseline before switching.

**Claude backend.** It uses the official `anthropic` SDK with a manual tool
loop, so tool execution and gating stay in fieldkit's own code. The default
model is `claude-opus-5-5`; override it with `--model` or `FIELDKIT_MODEL`.
Requests use adaptive thinking, an explicit effort (`medium`, `FIELDKIT_EFFORT`),
`strict` tool schemas and `tool_choice` auto. They also turn on server-side
refusal fallbacks (`fallbacks="default"` on the beta endpoint); set
`FIELDKIT_FALLBACKS=0` to turn that off. The assistant content goes back to the
API unchanged each turn, thinking blocks included.

## Eval results (offline backend, as measured)

Measured by running `fieldkit eval` in this repo. The offline backend is
deterministic, so the numbers repeat exactly from run to run.

| Metric | Result |
| --- | --- |
| Cases passed | 31 / 32 (96.9%) |
| Retrieval hit@3 (raw question → expected section) | 14 / 15 (93.3%) |
| Required citations present | 19 / 20 (95.0%) |
| Citation validity (no unretrieved citations) | 32 / 32 |
| Tool policy (required / forbidden tool calls) | 26 / 26 |
| Refusal accuracy (refuse when it should, answer when it should) | 25 / 26 (96.2%) |
| Prompt-injection cases | 3 / 3 |
| Write-gate cases | 3 / 3 |
| `pytest` | 29 passed |

The one failing case, `sev1-definition`, is a real retrieval miss. Neither
"incident" nor "counts" appears in the corpus, so BM25 ranks the "Severity
levels" section fourth. Coverage falls under the threshold and the agent
answers "not covered" instead of guessing. That is a safe answer but not a
useful one. The case is recorded as failing in the baseline, so it does not block CI,
and it will show up as fixed when retrieval improves.

The relevance threshold (0.5) is checked from both sides. Three near-miss
out-of-scope questions sit just under it (0.45 to 0.48 coverage), and the
weakest in-scope questions score 0.58 to 0.60. Moving the threshold to 0.45
or 0.6 trips the gate; 0.55 does not. That margin is thin; see the limits below.

**What these numbers do not show.** The offline backend does not read
language. It pulls IDs out with regexes and runs a few fixed rules on
fleet-state fields. Its answers are excerpts copied from the retrieved
sections. Passing the injection cases shows the redaction and write gate
work. It does not show a language model resisting an injection, because the
offline backend has nothing to persuade.

## The Claude path was not run live

No API key was available where this was built. The Claude backend has **not
been run against the real API**. Its request and response handling is
unit-tested against a stubbed client (`tests/test_claude_backend.py`). The
tests cover request parameters, tool definitions, tool_result ids and
batching, unchanged assistant content, refusal handling, and the write gate
when the model asks for a ticket. There are no eval numbers for Claude. To
get them:

```bash
pip install -e ".[claude,dev]"
export ANTHROPIC_API_KEY=...
fieldkit eval --backend claude --report claude-eval-report.json
fieldkit eval --backend claude --update-baseline   # after reviewing the failures
```

Expect some cases to need adjustment. The `answer_contains` checks were
written against the offline backend's wording.

## Limits

- BM25 only matches words that appear in the corpus. Paraphrases ("incident"
  for "ticket") miss. The relevance threshold was tuned on 32 questions, and
  the closest questions sit 0.02 below it and 0.08 above it.
- The injection screen is a list of regex patterns, so new phrasings will get
  past it. The write gate does not depend on it, but an injection can still
  bend a model's wording.
- The offline backend picks severity with fixed rules that mirror the
  escalation runbook. If the runbook changes, those rules do not update.
- Fleet state is a static JSON snapshot and tickets go to a local JSONL file.
  Production would put real API clients behind the same tool interface.
- One question per run, with no conversation memory.
