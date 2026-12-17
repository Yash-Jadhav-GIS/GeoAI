"""GeoAgent - PostGIS NL->SQL pipeline, Phase 2: few-shot example store.

A local ChromaDB collection (`query_examples`) of past SUCCESSFUL
(query -> SQL) pairs grounds new generation. Contract: `store_example`
is called only after a query has been validated AND executed — never for
failed/unvalidated SQL (enforced by callers; documented here, not in code,
since this module cannot see execution results).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

COLLECTION = "query_examples"


def _persist_dir(override: str | Path | None = None) -> Path:
    if override:
        return Path(override)
    from geoagent.core import config

    path = config.DATA_DIR / "chroma"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_collection(persist_dir: str | Path | None = None):
    """ChromaDB collection (created on first use). Downloads the default
    ONNX embedding model on first query — needs network once, then local."""
    import chromadb
    from chromadb.utils import embedding_functions

    client = chromadb.PersistentClient(path=str(_persist_dir(persist_dir)))
    return client.get_or_create_collection(
        name=COLLECTION,
        embedding_function=embedding_functions.DefaultEmbeddingFunction(),
    )


def _example_id(nl_query: str, table: str) -> str:
    return hashlib.sha1(f"{table}||{(nl_query or '').strip().lower()}".encode()).hexdigest()


def store_example(nl_query: str, sql: str, table: str,
                  intent: Optional[Dict[str, Any]] = None,
                  persist_dir: str | Path | None = None) -> str:
    """Store one validated+executed example. Idempotent per (nl, table).

    Returns the example id. Call ONLY for validated, executed SQL.
    """
    collection = get_collection(persist_dir)
    example_id = _example_id(nl_query, table)
    metadata: Dict[str, Any] = {"table": table, "sql": sql}
    if intent is not None:
        metadata["intent"] = json.dumps(intent, default=str)[:4000]
    collection.upsert(documents=[nl_query], metadatas=[metadata], ids=[example_id])
    return example_id


def retrieve_similar(nl_query: str, n: int = 3,
                     table: Optional[str] = None,
                     persist_dir: str | Path | None = None) -> List[Dict[str, Any]]:
    """Top-n semantically similar examples. Never raises (returns [] on failure)."""
    try:
        collection = get_collection(persist_dir)
        kwargs: Dict[str, Any] = {}
        if table:
            kwargs["where"] = {"table": table}
        res = collection.query(query_texts=[nl_query],
                               n_results=max(1, int(n)), **kwargs)
        out = []
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        ids = (res.get("ids") or [[]])[0]
        for i, doc in enumerate(docs):
            meta = metas[i] if i < len(metas) else {}
            out.append({
                "id": ids[i] if i < len(ids) else "",
                "nl_query": doc,
                "sql": (meta or {}).get("sql", ""),
                "table": (meta or {}).get("table", ""),
                "distance": dists[i] if i < len(dists) else None,
            })
        return out
    except Exception:
        return []


def count_examples(persist_dir: str | Path | None = None) -> int:
    try:
        return get_collection(persist_dir).count()
    except Exception:
        return 0


# Verified-against-live-DB seed examples (each executed in Phase 2 verification).
SEED_EXAMPLES: List[Dict[str, str]] = [
    {"nl_query": "top 5 states by population",
     "sql": 'SELECT "stname", "pop_est" FROM gis.states ORDER BY "pop_est" DESC LIMIT 5',
     "table": "states"},
    {"nl_query": "states with population more than ten million",
     "sql": 'SELECT "stname", "pop_est" FROM gis.states WHERE "pop_est" > 10000000 LIMIT 500',
     "table": "states"},
    {"nl_query": "largest state by area",
     "sql": 'SELECT "stname", "shape_area" FROM gis.states ORDER BY "shape_area" DESC LIMIT 1',
     "table": "states"},
    {"nl_query": "names of all states",
     "sql": 'SELECT "stname" FROM gis.states ORDER BY "stname" LIMIT 500',
     "table": "states"},
    {"nl_query": "total population of all states",
     "sql": 'SELECT SUM("pop_est") AS total_population FROM gis.states',
     "table": "states"},
    {"nl_query": "how many districts are there",
     "sql": 'SELECT COUNT(*) AS district_count FROM gis.districts',
     "table": "districts"},
    {"nl_query": "districts with shape_area more than 15",
     "sql": 'SELECT "stname", "shape_area" FROM gis.districts WHERE "shape_area" > 15 LIMIT 500',
     "table": "districts"},
    {"nl_query": "cities with more than a million people",
     "sql": 'SELECT "name", "pop_est" FROM gis.cities WHERE "pop_est" > 1000000 LIMIT 500',
     "table": "cities"},
]


def seed_examples(persist_dir: str | Path | None = None, force: bool = False) -> int:
    """Insert SEED_EXAMPLES unless already seeded (or force=True). Returns count stored."""
    if not force and count_examples(persist_dir) > 0:
        return 0
    stored = 0
    for example in SEED_EXAMPLES:
        store_example(example["nl_query"], example["sql"], example["table"],
                      persist_dir=persist_dir)
        stored += 1
    return stored
