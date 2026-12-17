# OpenCode Task: Fast, Efficient, Accurate NL→SQL Query Pipeline

## How to work through this file
Work through the phases below **in strict order**. Do not start Phase N+1
until Phase N's verification checklist passes. If a later phase reveals
a bug or bad assumption in an earlier phase, **go back and fix that
phase first**, re-run its verification, then continue forward — don't
patch around it downstream. After each phase, report: what you built,
what you verified, and any deviations from this spec (and why). If
anything here is ambiguous or conflicts with existing code, stop and
ask rather than guessing.

---

## Phase 1 — Schema & Index Context Builder

**Goal:** a function that assembles grounding context for any table
before an LLM ever sees a query.

Tasks:
- [ ] Create `context_builder.py` with `build_query_context(table: str) -> dict`
- [ ] Returns: resolved canonical fields (from existing `column_registry`),
      3 sample rows, list of indexes on the table (name + columns +
      type — distinguish GIST/GIN/btree), geometry type, approx row
      count (`SELECT reltuples FROM pg_class WHERE relname = table`,
      not a full `COUNT(*)`)
- [ ] Format this as a compact string suitable for prompt injection —
      not raw JSON dumped verbatim; keep it under ~300 tokens per table

**Verify before moving on:**
- [ ] Call `build_query_context("states")` and `build_query_context("districts")`
      manually, print output, confirm it correctly shows GIST(geom) on
      states and correctly shows "no spatial index" on districts (or
      whatever the real index state is)
- [ ] Confirm sample rows never leak the `EXCLUDED_TECHNICAL_FIELDS`
      (ogc_fid etc.) already defined in `canonical_fields.py`

---

## Phase 2 — Few-Shot Example Store (ChromaDB)

**Goal:** store and retrieve past successful (query → SQL) pairs to
ground new query generation.

Tasks:
- [ ] Create a local ChromaDB collection `query_examples`
- [ ] Define `store_example(nl_query, structured_intent, sql, table)` —
      call this only after a query has been validated AND successfully
      executed (never store failed/unvalidated examples)
- [ ] Define `retrieve_similar(nl_query, n=3) -> list[dict]` using
      ChromaDB's default embedding function (or sentence-transformers
      if already available in the environment)
- [ ] Seed the store with the 5-10 example queries already used in
      testing so far (pull from existing test/demo queries in the repo
      if present)

**Verify before moving on:**
- [ ] Store 3 known-good examples manually
- [ ] Call `retrieve_similar("what's the population of Goa")` and
      confirm it returns the most semantically similar stored example,
      not a random one
- [ ] Confirm retrieval works even with a typo'd query (reuse the
      fuzzy-matching discussion already implemented for place names —
      this is a separate concern, just confirm retrieval degrades
      gracefully, not that it fails outright)

---

## Phase 3 — Intent Generation with Grounded Prompt

**Goal:** wire Phase 1 + Phase 2 into the existing Interpreter agent's
prompt — do not replace the existing Interpreter, extend it.

Tasks:
- [ ] Modify the Interpreter node's prompt template to include:
      the Phase 1 context block for the relevant table(s), and the
      Phase 2 retrieved few-shot examples
- [ ] Keep output format unchanged — still the same canonical
      structured-intent JSON schema already in use; this phase only
      changes what's fed INTO the LLM, not what comes out
- [ ] Add a config flag to toggle few-shot injection on/off, so we can
      A/B compare behavior with and without it during testing

**Verify before moving on:**
- [ ] Re-run the existing test query set (from `docs/infra_README.md` or
      wherever prior test queries live) with few-shot ON
- [ ] Confirm structured intent output is still valid against the
      existing Pydantic schema for every test query
- [ ] Compare token usage / latency with the flag on vs off — report
      the difference, don't just assume it improved

---

## Phase 4 — Pre-Execution SQL Validation

**Goal:** never run ungrounded or expensive SQL against the database.

Tasks:
- [ ] Add `sqlglot` to dependencies if not already present
- [ ] Create `validate_sql(sql: str, table_schemas: dict) -> tuple[bool, list[str]]`:
      - Parse with `sqlglot.parse_one(sql, dialect="postgres")`
      - Reject anything that isn't a single SELECT (no DDL/DML/multiple
        statements) — return False immediately with a clear reason
      - Confirm every referenced column exists in the resolved schema
        for the referenced table(s)
      - If no LIMIT clause exists, inject one (default 500)
- [ ] Run `EXPLAIN` (not `EXPLAIN ANALYZE`) on validated SQL before
      execution; if the estimated cost exceeds a configurable
      threshold, log a warning and (for now) still execute, but flag
      it in the response metadata as `"cost_warning": true`

**Verify before moving on:**
- [ ] Feed it a deliberately bad SQL string with a hallucinated column
      name — confirm it's rejected with a clear reason, not executed
- [ ] Feed it a valid SELECT with no LIMIT — confirm LIMIT 500 gets
      injected automatically
- [ ] Feed it an attempted `DROP TABLE` or `UPDATE` — confirm hard
      rejection regardless of any other logic

---

## Phase 5 — Bounded Self-Repair Loop

**Goal:** auto-fix failed queries without risking runaway retries or
runaway free-tier LLM usage.

Tasks:
- [ ] Create `repair_query(sql, error_message, intent, context, attempt=1, max_attempts=2)`
- [ ] On execution failure (syntax error, timeout, unexpected empty
      result when intent implies results should exist), feed the SQL +
      error + original context back to the LLM for one correction
      attempt
- [ ] Hard-stop at `max_attempts` — after that, route to the existing
      clarification node instead of retrying again
- [ ] Log every repair attempt (original SQL, error, repaired SQL,
      whether it succeeded) to a `query_repair_log` table for later
      review — this is diagnostic, not user-facing

**Verify before moving on:**
- [ ] Deliberately trigger a fixable error (e.g. wrong column name
      programmatically injected) and confirm it self-repairs within
      1-2 attempts
- [ ] Deliberately trigger an unfixable error and confirm it stops at
      max_attempts and routes to clarification rather than looping

---

## Phase 6 — Query Template Caching

**Goal:** skip LLM generation entirely for repeated query *shapes*.

Tasks:
- [ ] Define a cache key: normalized signature of
      `(target_concept, filter_concept, spatial_predicate_type, table)`
      — NOT including the actual filter values (e.g. "Goa" vs "Maharashtra")
- [ ] On a cache hit, fill the cached SQL template with new values via
      parameterized substitution (never string concatenation) and skip
      straight to Phase 4 validation — no LLM call
- [ ] On a cache miss, run the full pipeline (Phases 3-5) and, if the
      query succeeds, store the resulting template in the cache
- [ ] Use a simple key-value store for this (SQLite table or in-memory
      dict with TTL — your choice, keep it simple)

**Verify before moving on:**
- [ ] Run "/filter-top 5 states by population" then
      "/filter-top 5 states by area" — confirm the second call hits
      cache (same shape, different attribute is actually a DIFFERENT
      signature — check this is handled correctly, don't over-generalize
      the cache key)
- [ ] Run the exact same query twice — confirm the second run skips
      the LLM call entirely (check logs/timing to confirm, don't just
      assume)

---

## Phase 7 — End-to-End Verification & Report

Tasks:
- [ ] Run the full existing test query set through the complete
      pipeline (cache → few-shot → generate → validate → execute →
      repair-if-needed)
- [ ] Produce a before/after comparison: average latency and
      approximate LLM token usage, with vs without this pipeline
      (use the Phase 3 A/B flag to get a fair baseline)
- [ ] List any queries that still fail or need clarification, and why
- [ ] Confirm nothing in this pipeline writes credentials anywhere,
      and confirm the cache/example store don't accidentally persist
      any values that should route through clarification instead of
      being cached as "correct"

## Final Report Format
For each phase, give me: ✅/❌ status, what was verified, any
deviations, and open questions. Do not mark a phase complete if its
verification checklist has any unchecked item.
