# Forward deployed engineer portfolio

Four small, working projects built against SpaceX's forward deployed engineer postings. Each one targets a skill the postings name, runs from a clean checkout in about a minute, and ships with tests and a README that states its limits.

All data is synthetic and every customer, spacecraft and runbook is fictional. Nothing here describes real SpaceX, Starlink or Starshield systems.

## The role

SpaceX has two forward-deployed tracks. The details below come from job aggregators, which disagree with each other on IDs and pay, so check the live postings.

| | Mission Systems (Starshield) | AI forward deployed engineer |
|---|---|---|
| Work | Ground segment architecture, interface control documents, satellite command and control, operations planning, data processing | Embed with a customer team, own an outcome, leave a production AI system that keeps running |
| Customer side | Interface at meetings, tests and reviews; travel to customer and ground sites | Lead discovery conversations; relay field feedback to product engineering |
| Asks for | Engineering degree, 1+ years of software or electrical engineering, hands-on project work | 2+ years customer-facing, depth in agents, eval harnesses and retrieval |
| Location, pay | Hawthorne, about $100–135K | San Francisco, New York or remote, about $235–320K |
| Status | At least two aggregators mark it closed | Listings dated late November 2026 |

Both require US person status under ITAR; the Starshield role also requires Air Force base background checks.

## The projects

| Project | Skill it shows | What it does |
|---|---|---|
| [`groundpass`](groundpass/) | Operations planning | Predicts satellite passes over ground stations and schedules contacts under antenna, downtime and priority constraints. Explains unmet demand and answers "what if we lose this station". |
| [`icdkit`](icdkit/) | Interface control documents | One YAML file drives validation, the generated document, a bit-level packet encoder and decoder, a breaking-change diff and a requirements trace. |
| [`tlmwatch`](tlmwatch/) | Monitoring and data processing | Ingests telemetry, detects five fault types, groups them into incidents and scores itself against injected faults. Includes an operator console. |
| [`fieldkit`](fieldkit/) | Agents, retrieval, evals | A runbook agent that cites its sources, refuses when the runbooks don't cover a question, gates side effects, and has an eval suite that fails CI on regression. Includes the handoff doc for the customer. |

## Running them

Each project is an independent Python package. From its directory:

```
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'     # groundpass and tlmwatch; use '.[dev]' for fieldkit and icdkit
pytest -q
```

Then the main command for each:

```
groundpass schedule
icdkit diff examples/lumen2_icd_v1.yaml examples/lumen2_icd_v2.yaml
tlmwatch demo --dir data && tlmwatch serve --db data/tlm.db
fieldkit ask "UT-1002 is offline, what should I check first?" && fieldkit eval
```

## State of each

| Project | Tests | Measured result | Main gap |
|---|---|---|---|
| `groundpass` | 147 pass | 107 contacts scheduled for 8 satellites and 5 stations over 24 h; coordinate maths matches published reference values | Heuristic scheduler, not an optimiser; no link budget or data volume model |
| `icdkit` | 471 pass | Example v1→v2 diff finds 5 breaking and 8 compatible changes | Fixed-length packets only; no arrays or variable-length fields |
| `tlmwatch` | 49 pass | 152 of 157 injected faults detected on held-out seeds, 2 false alarms | Simulator and detectors were written together; batch, not streaming |
| `fieldkit` | 29 pass | 31 of 32 eval cases pass on the offline backend | The Claude backend has only been tested against a stub, never the live API |

## How it was built

Planned in one session, then built by four agents in parallel, one per project, each working only in its own directory. Every project was re-run after the build to confirm its reported results before being committed.
