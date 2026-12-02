"""Markdown-aware chunking and a stdlib BM25 retriever.

Everything the agent needs from retrieval goes through the ``Retriever``
protocol (``search(query, k) -> list[Hit]``). BM25 is the only implementation
here. An embedding retriever can be dropped in by implementing the same
protocol over the same ``Chunk`` objects (see ``build_retriever``); the agent,
tools and eval harness do not change.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Protocol

DEFAULT_MAX_WORDS = 180

STOPWORDS = frozenset(
    """a an and are as at be been but by can could did do does for from had has have how i if in into is it its
    me my no not of on or our should so than that the their them then there these they this to up us was we were
    what when where which who why will with would you your yours please about any some tell know need
    first next now then mean means meaning happen happens happening right get got going want help hi hello thanks""".split()
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def _stem(tok: str) -> str:
    """Very light suffix stripping: obstructions/obstruction, dropped/drop, cycling/cycle."""
    for suf, min_len in (("ing", 5), ("ed", 4), ("es", 4), ("s", 3)):
        if len(tok) > min_len and tok.endswith(suf):
            if suf == "s" and tok.endswith("ss"):
                break
            tok = tok[: -len(suf)]
            break
    if len(tok) > 4 and tok.endswith("e"):  # cycle/cycling -> cycl, relocate/relocated -> relocat
        tok = tok[:-1]
    return tok


def tokenize(text: str, drop_stopwords: bool = True) -> list[str]:
    toks = _TOKEN_RE.findall(text.lower())
    if drop_stopwords:
        toks = [t for t in toks if t not in STOPWORDS]
    return [_stem(t) for t in toks]


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    doc_title: str
    heading_path: tuple[str, ...]
    text: str

    @property
    def section(self) -> str:
        """Heading path below the document title, e.g. 'Step 2: Power and cabling checks'."""
        path = self.heading_path[1:] if len(self.heading_path) > 1 else self.heading_path
        return " > ".join(path)

    @property
    def citation(self) -> str:
        """Citation string used in answers: '[doc-id § Section > Subsection]'."""
        return f"[{self.doc_id} § {self.section}]"


@dataclass
class Hit:
    chunk: Chunk
    score: float
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "citation": self.chunk.citation,
            "doc_id": self.chunk.doc_id,
            "section": self.chunk.section,
            "score": round(self.score, 3),
            "text": self.chunk.text,
            "flags": list(self.flags),
        }


class Retriever(Protocol):
    chunks: list[Chunk]

    def search(self, query: str, k: int = 5) -> list[Hit]: ...


# --------------------------------------------------------------------------- chunking


def chunk_markdown(doc_id: str, text: str, max_words: int = DEFAULT_MAX_WORDS) -> list[Chunk]:
    """Split a markdown document into section chunks that carry their heading path.

    - Headings inside fenced code blocks are ignored.
    - Text before the first sub-heading belongs to the title section.
    - Sections longer than ``max_words`` are split on paragraph boundaries; each
      piece keeps the same heading path.
    """
    lines = text.splitlines()
    title = doc_id
    stack: list[tuple[int, str]] = []
    sections: list[tuple[tuple[str, ...], list[str]]] = []
    current_lines: list[str] = []
    in_fence = False

    def flush() -> None:
        path = tuple(h for _, h in stack) or (title,)
        body = "\n".join(current_lines).strip()
        if body:
            sections.append((path, body.splitlines()))

    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
            current_lines.append(line)
            continue
        m = None if in_fence else _HEADING_RE.match(line)
        if m:
            flush()
            current_lines = []
            level, heading = len(m.group(1)), m.group(2).strip()
            if level == 1 and not stack:
                title = heading
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading))
            continue
        current_lines.append(line)
    flush()

    chunks: list[Chunk] = []
    for path, body_lines in sections:
        for i, piece in enumerate(_split_long("\n".join(body_lines), max_words)):
            cid = f"{doc_id}#{len(chunks)}"
            if i:
                cid += f".{i}"
            chunks.append(Chunk(cid, doc_id, title, path, piece))
    return chunks


def _split_long(body: str, max_words: int) -> list[str]:
    if len(body.split()) <= max_words:
        return [body]
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    out: list[str] = []
    cur: list[str] = []
    for p in paras:
        if cur and len(" ".join(cur + [p]).split()) > max_words:
            out.append("\n\n".join(cur))
            cur = []
        cur.append(p)
    if cur:
        out.append("\n\n".join(cur))
    return out


def load_corpus(directory: str | Path, max_words: int = DEFAULT_MAX_WORDS) -> list[Chunk]:
    directory = Path(directory)
    files = sorted(directory.glob("*.md"))
    if not files:
        raise FileNotFoundError(f"no .md runbooks found in {directory}")
    chunks: list[Chunk] = []
    for f in files:
        chunks.extend(chunk_markdown(f.stem, f.read_text(encoding="utf-8"), max_words))
    return chunks


# --------------------------------------------------------------------------- BM25


class BM25Retriever:
    """Okapi BM25 over chunk text plus its heading path.

    Heading text is indexed with the body (headings carry a lot of signal in
    runbooks), and the document title is included so 'gateway failover'
    matches every section of the gateway-failover runbook a little.
    """

    def __init__(self, chunks: Iterable[Chunk], k1: float = 1.5, b: float = 0.75):
        self.chunks = list(chunks)
        self.k1, self.b = k1, b
        self._docs = [self._index_text(c) for c in self.chunks]
        self._tf = [Counter(d) for d in self._docs]
        self._len = [len(d) for d in self._docs]
        self._avgdl = (sum(self._len) / len(self._len)) if self._len else 0.0
        df: Counter[str] = Counter()
        for d in self._docs:
            df.update(set(d))
        n = len(self._docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        # Terms never seen in the corpus are treated as maximally informative.
        self.unknown_idf = math.log(1 + (n + 0.5) / 0.5) if n else 1.0

    @staticmethod
    def _index_text(c: Chunk) -> list[str]:
        heading = " ".join(c.heading_path)
        return tokenize(f"{heading} {heading} {c.text}")

    def term_set(self, chunk_index: int) -> set[str]:
        return set(self._tf[chunk_index])

    def search(self, query: str, k: int = 5) -> list[Hit]:
        q = tokenize(query)
        if not q or not self.chunks:
            return []
        scores = []
        for i, tf in enumerate(self._tf):
            s = 0.0
            dl = self._len[i]
            for t in q:
                f = tf.get(t)
                if not f:
                    continue
                idf = self.idf.get(t, 0.0)
                s += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self._avgdl))
            if s > 0:
                scores.append((s, i))
        scores.sort(key=lambda x: (-x[0], x[1]))
        return [Hit(self.chunks[i], s) for s, i in scores[:k]]

    def coverage(self, query: str, hits: list[Hit]) -> float:
        """IDF-weighted share of the query's content terms that occur in ``hits``.

        Used as the 'did retrieval find anything relevant' signal. A term the
        corpus has never seen gets the maximum weight, so a question about
        Seattle's weather forecast scores low even though 'weather' matches.
        """
        q = set(tokenize(query))
        if not q or not hits:
            return 0.0
        present: set[str] = set()
        for h in hits:
            present |= set(self._index_text(h.chunk))
        total = sum(self.idf.get(t, self.unknown_idf) for t in q)
        got = sum(self.idf.get(t, self.unknown_idf) for t in q if t in present)
        return got / total if total else 0.0


def build_retriever(chunks: list[Chunk], kind: str = "bm25") -> BM25Retriever:
    """Factory so callers do not name the implementation.

    To add an embedding retriever: implement ``search`` and ``coverage`` with
    the same signatures over the same chunks, register it here, and run
    ``fieldkit eval`` to compare it against the BM25 baseline.
    """
    if kind == "bm25":
        return BM25Retriever(chunks)
    raise ValueError(f"unknown retriever kind: {kind!r}")
