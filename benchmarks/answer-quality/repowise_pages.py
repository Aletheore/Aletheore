"""The Repowise arm: the wiki pages Repowise wrote for a repository, retrieved for a question.

Reads a saved Repowise index (`.repowise/wiki.db`) and ranks its pages with the index's own full-text table (BM25), with the
same budget as the facts arm (3000 tokens, about 12000 characters). It does not use Repowise's vector search or its
`get_answer` tool, which need an embedder or an LLM at query time, so this is Repowise's pages with plain keyword retrieval.
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

# repo name in this benchmark -> a saved Repowise run of the same checkout (identical files, checked by hash)
INDEXES = {"rw-c": "multi-rw-jq", "rw-cpp": "multi-rw-fmt"}
BASE = Path(os.environ.get("ALETHEORE_REPOWISE_BASE", Path.home() / ".aletheore-bench"))
STOP = {"the", "an", "of", "in", "to", "is", "are", "and", "or", "what", "how", "which", "does", "for", "on", "it", "that",
        "this", "with", "by", "when", "where", "why"}


def available(repo: str) -> bool:
    return repo in INDEXES and (BASE / INDEXES[repo] / ".repowise" / "wiki.db").exists()


def pages(repo: str, question: str, budget_chars: int = 12000) -> str:
    db = BASE / INDEXES[repo] / ".repowise" / "wiki.db"
    words = [w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", question) if w.lower() not in STOP]
    if not words:
        return ""
    query = " OR ".join(f'"{w}"' for w in dict.fromkeys(words))
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT p.page_type, p.title, p.target_path, p.content FROM page_fts f JOIN wiki_pages p ON p.id = f.page_id "
            "WHERE page_fts MATCH ? ORDER BY bm25(page_fts) LIMIT 12", (query,)).fetchall()
    finally:
        con.close()
    out, used = [], 0
    for ptype, title, path, content in rows:
        room = budget_chars - used
        if room < 600:
            break
        block = f"PAGE {title} [{ptype}] {path}\n{content}"[:room]
        out.append(block)
        used += len(block)
    return "\n\n".join(out)
