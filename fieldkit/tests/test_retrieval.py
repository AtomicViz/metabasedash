from fieldkit.retrieval import BM25Retriever, chunk_markdown, tokenize

DOC = """# Sample Runbook

Intro paragraph.

## Section A

Alpha text about gateways.

### Sub A1

```
# not a heading inside a fence
```

Detail about failover.

## Section B

Bravo text about snow.
"""


def test_chunks_carry_heading_paths():
    chunks = chunk_markdown("sample", DOC)
    paths = [c.heading_path for c in chunks]
    assert ("Sample Runbook",) in paths
    assert ("Sample Runbook", "Section A") in paths
    assert ("Sample Runbook", "Section A", "Sub A1") in paths
    assert ("Sample Runbook", "Section B") in paths
    sub = next(c for c in chunks if c.heading_path[-1] == "Sub A1")
    assert "# not a heading inside a fence" in sub.text
    assert sub.citation == "[sample § Section A > Sub A1]"


def test_long_sections_split_on_paragraphs():
    body = "\n\n".join(f"Paragraph {i} " + "word " * 50 for i in range(6))
    chunks = chunk_markdown("long", f"# T\n\n## S\n\n{body}\n", max_words=120)
    assert len(chunks) > 1
    assert all(c.heading_path == ("T", "S") for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)


def test_tokenize_stems_and_drops_stopwords():
    assert tokenize("The terminals were power-cycling") == ["terminal", "power", "cycl"]
    assert tokenize("cycle") == ["cycl"]


def test_bm25_ranks_the_matching_section_first():
    r = BM25Retriever(chunk_markdown("sample", DOC))
    hits = r.search("snow", 3)
    assert hits[0].chunk.heading_path[-1] == "Section B"
    assert r.search("zzzz-unknown", 3) == []


def test_corpus_retrieval_and_coverage(retriever):
    hits = retriever.search("manual gateway failover procedure", 3)
    assert hits[0].chunk.doc_id == "gateway-failover"
    assert retriever.coverage("manual gateway failover procedure", hits) > 0.8
    oos = "What's the weather forecast for Seattle tomorrow?"
    assert retriever.coverage(oos, retriever.search(oos, 3)) < 0.5


def test_every_runbook_is_marked_fictional(retriever):
    docs = {c.doc_id for c in retriever.chunks}
    assert len(docs) >= 12
    for d in docs:
        first = next(c for c in retriever.chunks if c.doc_id == d)
        assert "Fictional" in first.text, d
