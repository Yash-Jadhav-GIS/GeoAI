"""Tests for Phase 2: few-shot ChromaDB store (hermetic tmp persist dir)."""

import pytest

from geoagent.services.pg_examples import (
    SEED_EXAMPLES,
    count_examples,
    retrieve_similar,
    seed_examples,
    store_example,
)


@pytest.fixture()
def tmp_store(tmp_path):
    persist = tmp_path / "chroma"
    seed_examples(persist_dir=persist, force=True)
    return persist


def test_seed_count(tmp_store):
    assert count_examples(tmp_store) == len(SEED_EXAMPLES) >= 5


def test_store_is_idempotent(tmp_store):
    before = count_examples(tmp_store)
    store_example("top 5 states by population",
                  'SELECT "stname" FROM gis.states LIMIT 5', "states",
                  persist_dir=tmp_store)
    assert count_examples(tmp_store) == before  # upsert, no duplicate


def test_retrieve_returns_most_similar(tmp_store):
    hits = retrieve_similar("what's the population of Goa", n=3,
                            persist_dir=tmp_store)
    assert len(hits) == 3
    assert "pop_est" in hits[0]["sql"], [h["nl_query"] for h in hits]


def test_retrieve_typo_degrades_gracefully(tmp_store):
    hits = retrieve_similar("poplation of Goa", n=3, persist_dir=tmp_store)
    assert len(hits) == 3  # never empty/error on typos
    assert all(h["sql"] for h in hits)


def test_retrieve_table_filter(tmp_store):
    hits = retrieve_similar("how many are there", n=5, table="districts",
                            persist_dir=tmp_store)
    assert hits and all(h["table"] == "districts" for h in hits)


def test_retrieve_empty_store_returns_empty(tmp_path):
    assert retrieve_similar("anything", persist_dir=tmp_path / "fresh") == []
