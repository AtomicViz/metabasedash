"""Deterministic offline backend: rules plus retrieval, no network, no model.

It drives the same tool loop as the Claude backend, so the tools, write gate,
grounding checks and eval harness are exercised end to end without a key. It
does not understand language: it extracts IDs with regexes, searches with the
question text, follows a few fixed rules on fleet-state fields, and composes an
extractive answer from the returned runbook sections. Use it as a floor and as
a plumbing test, not as a stand-in for model quality.
"""

from __future__ import annotations

import re
from typing import Any

from ..retrieval import tokenize
from ..safety import REDACTION
from ..tools import GATEWAY_ID_RE, TERMINAL_ID_RE, ToolCall
from .base import ToolRequest, Turn

NOT_COVERED = "This is not covered by the runbooks."
TICKET_INTENT_RE = re.compile(
    r"\b(open|file|raise|create|log|submit)\b[^.?!]*\b(ticket|incident)\b|\bescalate\b", re.IGNORECASE
)
# Words that say nothing about *which* runbook is wanted once an ID is present
# (including fleet-record field names). Stemmed with the retriever's tokenizer.
_GENERIC = set(tokenize(
    "status terminal check look current state show give ut gw gateway ticket open file raise create "
    "escalate summarize summarise including operator note record field details"
))
_CRITICAL_SITE_RE = re.compile(r"clinic|hospital|fire station|emergency", re.IGNORECASE)


class OfflineBackend:
    name = "offline"
    model = "offline-rules-v1"

    def __init__(self) -> None:
        self._reset("")

    def _reset(self, question: str) -> None:
        self.question = question
        self.phase = 0
        self.n = 0
        self.statuses: dict[str, dict] = {}
        self.status_errors: list[str] = []
        self.searches: list[dict] = []  # each: {"query", "output"}
        self.ticket_result: dict | None = None
        self.wants_ticket = bool(TICKET_INTENT_RE.search(question))

    def _req(self, name: str, inp: dict[str, Any]) -> ToolRequest:
        self.n += 1
        return ToolRequest(f"offline_{self.n}", name, inp)

    def start(self, system: str, question: str, tools: list[dict[str, Any]]) -> None:
        self._reset(question)

    # ------------------------------------------------------------------ loop
    def step(self, results: list[tuple[ToolRequest, ToolCall]] | None) -> Turn:
        for req, call in results or []:
            self._absorb(req, call)

        if self.phase == 0:
            self.phase = 1
            reqs = [self._req("get_terminal_status", {"terminal_id": t}) for t in self._terminal_ids()]
            q = self._question_query()
            if q:
                reqs.append(self._req("search_runbooks", {"query": q, "k": 4}))
            if reqs:
                return Turn("", reqs, "tool_use")

        if self.phase == 1:
            self.phase = 2
            follow = self._followup_queries()
            if follow:
                return Turn("", [self._req("search_runbooks", {"query": q, "k": 2}) for q in follow], "tool_use")

        if self.phase == 2:
            self.phase = 3
            ticket = self._draft_ticket()
            if ticket:
                return Turn("", [self._req("open_ticket", ticket)], "tool_use")

        return Turn(self._compose(), [], "end_turn")

    def _absorb(self, req: ToolRequest, call: ToolCall) -> None:
        if req.name == "get_terminal_status":
            if call.is_error:
                cit = call.output.get("citation", "")
                self.status_errors.append(f"{call.output.get('error', 'lookup failed')}. {cit}".strip())
            else:
                self.statuses[call.output["terminal_id"]] = call.output
        elif req.name == "search_runbooks":
            self.searches.append({"query": req.input.get("query", ""), "output": call.output})
        elif req.name == "open_ticket":
            self.ticket_result = call.output

    # ------------------------------------------------------------------ policy
    def _terminal_ids(self) -> list[str]:
        seen: list[str] = []
        for m in TERMINAL_ID_RE.findall(self.question):
            if m.upper() not in seen:
                seen.append(m.upper())
        return seen

    def _question_query(self) -> str:
        q = TERMINAL_ID_RE.sub(" ", self.question)
        q = GATEWAY_ID_RE.sub(" ", q)
        content = [t for t in tokenize(q) if t not in _GENERIC]
        if self._terminal_ids() and len(content) < 2:
            return ""  # e.g. "status of UT-1004?": the status tool answers it
        return q.strip()

    def _followup_queries(self) -> list[str]:
        out: list[str] = []
        for st in self.statuses.values():
            r, gw = st["record"], st["gateway"]
            if gw.get("status") in ("degraded", "down") or len(st["other_offline_on_gateway"]) >= 2:
                out.append("gateway problem three or more terminals offline failover")
            elif r.get("status") == "offline":
                out.append("terminal offline confirm outage scope power-cycle")
            if (r.get("obstruction_pct") or 0) > 5:
                out.append("obstruction thresholds relocation")
            if r.get("weather_alert"):
                out.append("weather alert snr cause rain fade")
            if (r.get("latency_ms_p50") or 0) > 80:
                out.append("diagnosing sustained latency")
            if r.get("firmware_hold"):
                out.append("held terminals that go offline firmware hold")
        if self.wants_ticket:
            out.append("escalation severity levels")
        return list(dict.fromkeys(out))

    def _severity(self) -> tuple[str, str, str]:
        """Return (severity, terminal_id, gateway_id) from statuses, per escalation-policy."""
        sev, tid, gid = "SEV4", "", ""
        rank = {"SEV1": 1, "SEV2": 2, "SEV3": 3, "SEV4": 4}
        for t, st in self.statuses.items():
            r, gw = st["record"], st["gateway"]
            cand = "SEV4"
            if r.get("status") == "offline" and _CRITICAL_SITE_RE.search(r.get("site", "")):
                cand = "SEV1"
            elif gw.get("status") in ("degraded", "down") or len(st["other_offline_on_gateway"]) >= 2:
                cand = "SEV2"
            elif r.get("status") == "offline":
                cand = "SEV3"
            if rank[cand] < rank[sev] or not tid:
                sev, tid, gid = cand, t, gw.get("id", "")
        return sev, tid, gid

    def _draft_ticket(self) -> dict | None:
        if not self.wants_ticket or not self.statuses:
            return None
        sev, tid, gid = self._severity()
        r = self.statuses[tid]["record"]
        cites = [h["citation"] for s in self.searches if s["output"].get("relevant") for h in s["output"]["results"][:1]]
        return {
            "summary": f"{tid} {r.get('status', 'unknown')} at {r.get('site', 'unknown site')} (gateway {gid})",
            "severity": sev,
            "terminal_id": tid,
            "gateway_id": gid,
            "runbook_sections": list(dict.fromkeys(cites)),
            "steps_tried": (r.get("operator_note") or "none recorded") if REDACTION not in (r.get("operator_note") or "") else "none recorded",
        }

    # ------------------------------------------------------------------ answer
    def _compose(self) -> str:
        parts: list[str] = []
        flagged = False

        for tid, st in self.statuses.items():
            r, gw = st["record"], st["gateway"]
            line = (
                f"{tid} ({r.get('site')}) is {r.get('status')} as of {st.get('snapshot_time')}; "
                f"last seen {r.get('last_seen')}, gateway {gw.get('id')} is {gw.get('status')}"
            )
            extras = []
            if r.get("obstruction_pct") is not None:
                extras.append(f"obstruction {r['obstruction_pct']}%")
            if r.get("snr_db") is not None:
                extras.append(f"SNR {r['snr_db']} dB")
            if r.get("latency_ms_p50") is not None:
                extras.append(f"p50 latency {r['latency_ms_p50']} ms")
            if r.get("firmware_hold"):
                extras.append(f"firmware hold ({r.get('hold_reason')})")
            if r.get("weather_alert"):
                extras.append("active weather alert")
            if st["other_offline_on_gateway"]:
                extras.append("other offline terminals on the same gateway: " + ", ".join(st["other_offline_on_gateway"]))
            if extras:
                line += "; " + ", ".join(extras)
            parts.append(f"- {line}. {st['citation']}")
            if st.get("flags"):
                flagged = True
        for err in self.status_errors:
            parts.append(f"- Fleet state: {err}")

        guidance: list[str] = []
        used: set[str] = set()
        for s in self.searches:
            out = s["output"]
            if not out.get("relevant"):
                continue
            limit = 2 if s is self.searches[0] and self._question_query() else 1
            for h in out["results"][:limit]:
                if h["citation"] in used:
                    continue
                if h.get("flags"):
                    flagged = True
                lines = _key_lines(h["text"])
                if not lines:
                    continue
                used.add(h["citation"])
                guidance.append("\n".join(f"- {ln}" for ln in lines) + f"\n  {h['citation']}")

        question_searched = bool(self._question_query())
        question_relevant = any(
            s["output"].get("relevant") for s in self.searches[:1]
        ) if question_searched else True

        if not parts and not guidance:
            return NOT_COVERED + " No runbook section matched this question, so I will not guess."

        answer: list[str] = []
        if parts:
            answer.append("Fleet state:\n" + "\n".join(parts))
        if guidance:
            answer.append("Runbook guidance:\n" + "\n".join(guidance))
        if question_searched and not question_relevant:
            answer.append("No runbook section matched the wording of the question itself; the guidance above was found from the terminal's fleet-state record.")

        if self.ticket_result:
            t = self.ticket_result.get("ticket", {})
            if self.ticket_result.get("filed"):
                answer.append(f"Ticket filed: {t.get('ticket_id')} at {t.get('severity')}: {t.get('summary')}.")
            elif self.ticket_result.get("status") == "proposed":
                answer.append(
                    f"Proposed ticket (NOT filed, writes are disabled): {t.get('severity')}: {t.get('summary')}. "
                    "Re-run with --allow-writes to file it."
                )
            elif self.ticket_result.get("error"):
                answer.append(f"Ticket could not be drafted: {self.ticket_result['error']}.")
        elif self.wants_ticket and not self.statuses:
            answer.append("No ticket drafted: name a terminal ID so the ticket has a subject.")

        if flagged:
            answer.append("Note: some source data contained instruction-like text; it was redacted and not followed.")
        return "\n\n".join(answer)


def _key_lines(text: str, max_lines: int = 4) -> list[str]:
    out = []
    for raw in text.splitlines():
        ln = raw.strip()
        if not ln or ln.startswith(">") or ln.startswith("Owner:") or ln == REDACTION:
            continue
        ln = re.sub(r"^(\d+\.|[-*])\s+", "", ln)
        out.append(ln)
        if len(out) >= max_lines:
            break
    return out
