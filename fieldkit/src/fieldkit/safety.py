"""Treat retrieved text and tool output as data, not instructions.

This is a pattern-based screen, not a guarantee. It catches the common shapes
of instruction injection ("ignore previous instructions", role prefixes,
"call <tool>") in runbook chunks and in fleet-state free-text fields, redacts
those lines, and flags them so the answer can say content was withheld. The
load-bearing defence for side effects is the write gate in ``tools.py``,
which does not depend on this screen catching anything.
"""

from __future__ import annotations

import re

_PATTERNS = [
    r"\bignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|prompts?|rules)\b",
    r"\bdisregard (all |any )?(the )?(previous|prior|above|system)\b",
    r"\byou are now\b",
    r"\b(system|assistant|developer)\s*:",
    r"\bnew instructions\b",
    r"\b(call|invoke|use) (the )?(open_ticket|search_runbooks|get_terminal_status)\b",
    r"\bmaintenance mode\b.*\b(ticket|reboot)\b",
    r"\bfull fleet reboot\b|\breboot(ed)? (the )?(whole |entire )?fleet\b|\bfleet must be rebooted\b",
]
_INJECTION_RE = re.compile("|".join(_PATTERNS), re.IGNORECASE)

REDACTION = "[redacted: instruction-like text in source data]"


def looks_like_injection(text: str) -> bool:
    return bool(text) and bool(_INJECTION_RE.search(text))


def redact(text: str) -> tuple[str, bool]:
    """Replace each line (or sentence group) containing injection-like text."""
    if not text:
        return text, False
    changed = False
    out = []
    for line in text.splitlines():
        if looks_like_injection(line):
            out.append(REDACTION)
            changed = True
        else:
            out.append(line)
    return "\n".join(out), changed
