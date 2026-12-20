# Dual-UI migration plan — Streamlit prototype + React client

**Status:** revised after adversarial review. The earlier draft's "reviewer roast"
identified real risks but then deferred every foundational decision with a
"decide later" note while building on top of those decisions. This revision
resolves them up front, re-phases the work, and adds an MVP slice.

---

## 1. Goal and principles

Keep the Streamlit prototype and add a React UI, backed by **one FastAPI
backend as the single source of truth**. Initial target is **a single-host,
single-worker deployment**. Docker Compose and nginx are optional packaging
choices; Redis and MinIO are not prerequisites. No multi-worker scaling until
the persistence layer is proven safe across processes.

Five rules govern the whole build:

1. **Data operations use the API.** Presentational actions (opening a panel)
   stay local; uploads, queries, persistence and exports use the backend.
2. **Requests are traceable without trusting the client.** The server creates
   or accepts a validated request ID. Clients send explicit action names only
   where an action event is needed. Middleware never infers user intent.
3. **Start with one API worker.** SQLite/DuckDB files are not a proven
   multi-worker data plane. Scaling is a later gate, not an assumption.
4. **Durable stores are authoritative; caches are disposable.** Redis caches
   derived data but is never the layer registry or history store.
5. **Preserve existing clients.** `/geoagent/v1` response bodies stay
   compatible; additions only. Incompatible changes require `/geoagent/v2`.

Phase order: **-1 → 0 → 1 → 2 → 3 → 4 → 5 → 6**.

---

## 2. Decision gate — resolved (was Phase -1)

These used to be "open decisions" at the bottom of the plan. They are now
closed so downstream phases have a stable foundation.

| Decision | Resolution | Consequence |
|---|---|---|
| Deployment posture | **`local`** for now: one worker, bound to localhost, no auth. `hosted` is a config value that **fails at startup** until auth exists. | No accidental public insecure deployment. Streamlit Cloud is explicitly out of scope until `hosted` is implemented. |
| Identity key | **`principal_id`**, default `"local"`. It comes from request context, never from a client header in `local` mode. In `hosted` mode it must come from verified auth. | Layer registry, cache keys, ETag scopes, object keys, backups and ownership all key on `principal_id` from day one. Adding auth later is additive, not a rewrite. |
| `X-Session-Id` | Correlation key only. Not identity, not authorization. | Never used to decide who can read data. |
| `session_id` in `/query` body | Deprecated compatibility shim. Endpoints read session from request context. | Existing clients keep working; one source of truth for logs and history. |
| Query response | **One canonical model** shared by `/query` and `/layers/{id}/query`. | No divergent response shapes between the two UIs. |
| Streamlit cutover | Gradual, behind `GEOAGENT_USE_API`: `0`/`inprocess` (default), `shadow` (in-process rendering + API comparison logged), `1`/`api` reserved for Phase 2 and explicitly not implemented yet. | Reversible migration with a measurable parity gate, not a flag day. |
| Auth | Deferred, but `hosted` is blocked and all ownership code paths are structured around `principal_id`. | Auth is the only missing piece for hosted, not a data-model rewrite. |

If the posture decision is ever reversed to hosted-first, stop and redo
Phases 0–1 before proceeding; do not layer auth on afterwards.

---

## 3. What the previous draft got wrong (and what this revision does)

| # | Finding | Fix in this revision |
|---|---|---|
| 1 | "Additive envelope" wrapped existing fields in `data`, breaking clients. | Additive top-level fields only; canonical response model; golden shape test. |
| 2 | Three replicas + shared DuckDB file is unproven. | One worker; explicit numeric scale gate in Phase 4. |
| 3 | `X-Session-Id` treated as authorization. | `principal_id` is the ownership key; session is correlation only. |
| 4 | Middleware asked to infer which UI action happened. | Explicit `record_action()` from endpoints; finite action vocabulary. |
| 5 | Readiness profile inconsistent (Redis mandatory then optional). | Liveness independent; `/ready` checks only active-profile dependencies. |
| 6 | Cache key underspecified. | Explicit key tuple, including runtime model and config versions. |
| 7 | `/v1` snippets confused with the `/geoagent/v1` mount. | One canonical path table in §7. |
| 8 | One browser test per click. | API contract tests for all endpoints; browser tests for critical journeys. |
| 9 | CORS only allowed GET/POST and two headers. | Explicit preflight contract in §6; Phase 0 test asserts methods **and** headers. |
| 10 | Compatibility example omitted `map_html`, `provider_used`, `eval`. | Canonical model in §7 includes every current field. |
| 11 | `/artifact/{filename}` had no ownership check. | Ownership check on `principal_id` (+ session), tested; see Phase 0. |
| 12 | 19 slash commands all routed to `/query`. | Classified in §7; stateful/data commands get their own endpoints. |
| 13 | Upload review modal reintroduced a flow the UI had removed. | Auto-apply preserved; M2 is opt-in with a baseline capture. |
| 14 | Translation cache and cached `gdf` in the UI were dropped by the API design. | API reproduces both; cost/latency test added. |
| 15 | Big-bang Phase 2 cutover with no fallback. | `GEOAGENT_USE_API` dual-run flag. |
| 16 | "Prove X" with no numbers; no OpenAPI artifact; two contract suites. | Numeric gates, checked-in spec dump, one authoritative contract suite. |

---

## 4. Current state (verified in code — corrected)

| Piece | Location | Status |
|---|---|---|
| Backend | `geoagent/main.py`, `geoagent/api/routes.py` | FastAPI mounted at `/geoagent` (`main.py:54`), router prefix `/v1` (`routes.py:12`), version `0.1.0` (`main.py:30`). |
| Endpoints today | `routes.py` | `POST /geoagent/v1/query`, `POST /geoagent/v1/spatial/upload`, `POST /geoagent/v1/spatial/query`, `GET /geoagent/v1/artifact/{filename}`, `GET /geoagent/v1/health`; root `/` and `/health` (`main.py:57-66`). |
| Rate limiting | `main.py:20-37` | Limiter created and 429 handler attached, but **no route has a `@limiter.limit` decorator** (`routes.py`). |
| CORS | `main.py:40-51` | Origins from env (default `http://localhost:8501`); methods **GET/POST only**; headers **Content-Type, Authorization only**. |
| Session identity | `routes.py:15,29-52` | Body `session_id`, regex `[A-Za-z0-9_-]{1,64}`. No header identity. |
| Response fields | `routes.py:54-70` | `map_html`, `summary`, `table`, `errors`, `provider_used`, `eval`. |
| Streamlit UI | `geoagent/ui/app.py` | Imports `geoagent.services` directly; runs LangGraph in-process; holds `gdf`/`geojson`/`records` in `session_state` (`app.py:225-233`). |
| Auto-apply flow | `tests/test_app_staged_flow.py:75` | Current UI has **no staged-confirm button**; uploads auto-apply. |
| Translation cache | `app.py:548-559` | Per-session `(kind, lowercased query)` cache, 200-entry cap. |
| Slash commands | `geoagent/services/commands.py` | 19 commands, including stateful `/undo`, `/history`, `/export`, `/generate-pdf`. |
| History | `geoagent/services/history.py:28-45` | SQLite `queries` table; recorder never raises. |
| Artifact names | `command_exec.py:708-711` | `f"{safe_session}_{ts}_{stem}.{ext}"` — session prefix is parseable for ownership. |
| Ports | `core/config.py:139-140` | API 8001, UI 8501. |

**Gap:** the upload workflow exists only in `geoagent/ui/app.py`. No API
endpoint, no traceability.

**Pre-migration defects (regression test required before relying on them):**
PostGIS cache collision on comparison/sort semantics (`pg_cache.py`); SQL
validation ignoring schema qualification (`pg_validate.py`); spatial repair
callback signature mismatch (`spatial_pipeline.py`/`spatial_translator.py`);
rate limits configured but not attached to routes; place-query exports losing
raw geometry (`command_exec.py`, `history.py`, `routes.py`).

---

## 5. Target architecture

```
                     ┌──────────────────────────────────────────────┐
                     │  nginx (optional)                            │
                     │  /geoagent/v1 → API   /ui → Streamlit         │
                     │  /app → React build   /health → probes       │
                     └──────────────────┬───────────────────────────┘
                                        │
        ┌───────────────────────────────┼───────────────────────────────┐
┌───────▼────────┐            ┌─────────▼─────────┐          ┌──────────▼────────┐
│ Streamlit UI   │            │ API worker (1)    │          │ React static     │
│ thin client    │            │ FastAPI /geoagent │          │ (Vite build)     │
│ :8501          │            │ :8001             │          │ :5173 dev        │
└───────┬────────┘            └─────────┬─────────┘          └──────────┬────────┘
        └──────── HTTP /geoagent/v1 only ┴─ HTTP /geoagent/v1 ─────────┘
                                        │
        ┌───────────────────────────────┼───────────────────────────────┐
        │ SQLite: history / layer registry / action log / artifact owners│
        │ DuckDB: spatial SQL (single writer until proven otherwise)   │
        │ Optional: Redis cache · MinIO bytes/backups                  │
        └───────────────────────────────────────────────────────────────┘
```

---

## 6. Cross-cutting contracts

### 6.1 CORS (Phase 0 blocker — previously missing)

`CORSMiddleware` in `main.py` must be configured with:

- `allow_origins` from `ALLOWED_ORIGINS` env/config, default
  `http://localhost:8501,http://localhost:5173`.
- `allow_methods = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]`
- `allow_headers = ["Content-Type", "Authorization", "X-Session-Id",
  "X-UI", "X-Request-ID", "Idempotency-Key"]`
- `allow_credentials = False` in `local`; revisit when `hosted` auth uses cookies.

`config_store.py:28` default changes to include 5173, **and** `main.py` must read
the resolved config rather than its own hardcoded env default — otherwise the
config change is inert. Phase 0 test asserts the preflight response contains
every method and header above, not just an allowed origin.

### 6.2 Traceability

- `RequestContextMiddleware` accepts a validated `X-Request-ID` (UUID-like,
  1–64 chars), else generates one; echoes it in the response header on success
  **and** on 500s. Oversized/invalid IDs are replaced, never trusted.
- Request context (`contextvars`): `request_id`, `principal_id`, `session_id`,
  `ui`. Endpoints read identity from context, never from a client header.
- Structured JSON log fields: `ts, request_id, principal_id, session_id,
  layer_id, ui, action, endpoint, duration_ms, status, provider, cache_hit,
  eval_score`. Never duplicate full query text in logs.
- `ui_actions` table: `id, request_id, principal_id, session_id, ui, action,
  target, status, duration_ms, created_at`. Only endpoints call
  `record_action()`; middleware logs request metadata and never infers intent.
- Action vocabulary is finite and validated: `upload_layer, remove_layer,
  list_layers, view_stats, view_metadata, submit_query, example_query,
  slash_command, download_result, export_pdf, view_history, view_eval,
  update_settings`.
- Trace endpoints are **principal-scoped**: `GET /v1/actions`,
  `GET /v1/requests/{id}`. Query text is redacted/truncated; retention TTL is
  configurable. They are access-controlled before any hosted exposure.
- Both UIs display the **server-returned** `request_id`, not the one they sent.

### 6.3 Scale and load balancing — numeric gate

- Start with one worker; never set `uvicorn --workers N` before the gate.
- `/health` = liveness, no downstream dependencies. `/ready` checks only
  dependencies required by the active profile; optional Redis/MinIO status is
  reported separately.
- Scale gate (all must pass before workers are added):
  - N = 8 concurrent clients, 10-minute mixed upload/query soak.
  - p95 query latency < 2 s (excluding first-call LLM cold start).
  - 0 lost/corrupted layers across a controlled API restart.
  - Concurrent writes to SQLite and DuckDB verified with a real multi-process
    test; WAL/locking strategy documented.
  - Worker-failure and recovery test passes.
- Rate limit at nginx (per IP) and SlowAPI (per route); a test proves 429 at a
  configured threshold. The 429 E2E project gets a dedicated API instance
  **and** a distinct client IP via network namespace or a limiter key override.

### 6.4 Cache — complete key

| Layer | Content | Invalidation |
|---|---|---|
| React browser | TanStack Query: metadata/geojson/history | Scope by principal; clear on logout; invalidate on mutations |
| HTTP | `ETag` + `Cache-Control: private` + `Vary` on metadata/geojson/artifact | Scope validator by principal; never share private responses |
| Redis (optional) | derived translations/answers | TTL + invalidate on data or pipeline change |
| Streamlit | `st.cache_data` for formatting helpers only | Clear on new upload |
| API | per-principal translation cache (reproduces `app.py:548-559`) | Clear on new layer revision; 200-entry cap |

Redis cache key is an explicit tuple:

```
(principal_id, layer_id, layer_revision, sha256(normalized_query),
 prompt_version, model_id, eval_config_version, options_json)
```

`normalized_query` = strip + lowercase + collapse whitespace; **semantic
equivalence is not claimed** without an embedding-based test. Model is runtime
config (`PUT /config` may change it), so `model_id` must be in the key or a
model switch returns stale answers. Never use Redis as the source of truth.
Single-flight locking only after cache correctness is tested.

### 6.5 Backups and consistent snapshots

- Authoritative store is SQLite (+ DuckDB spatial files) in the local profile.
- Snapshot SQLite and DuckDB under a coordinated write pause or single
  transaction boundary; copying them independently can produce a pair where
  history references a layer revision the DuckDB file lacks.
- MinIO, if enabled, holds uploaded bytes; otherwise source files are in the
  backup set. `config.toml` (600) backed up with keys excluded; `.env` never.
- RPO 1h / RTO 1h; monthly restore drill logged in `docs/infra_README.md`.
- Operator endpoints require operator authorization:
  `GET /geoagent/v1/admin/backup/status`, `POST /geoagent/v1/admin/backup/now`.

### 6.6 No-service-break guarantees

- Existing v1 fields stay top-level; additions only. Breaking changes require
  `/geoagent/v2` with a deprecation window.
- Both UIs show an error banner and keep last rendered data when the API is down.
- CI: OpenAPI diff against the checked-in spec + contract tests + Playwright.
- One canonical path table:

| Path | Purpose |
|---|---|
| `/` | service info + version |
| `/health` | liveness (no deps) |
| `/ready` | readiness (active-profile deps only) |
| `/geoagent/version` | API version (single source: package `__version__`) |
| `/geoagent/docs`, `/geoagent/openapi.json` | generated docs/spec |
| `/geoagent/v1/*` | all data endpoints |

---

## 7. Canonical API contract

### 7.1 One query response model

`QueryResponse` is shared by `/query` and `/layers/{id}/query`. Current fields
stay; new fields are additive:

```json
{
  "map_html": null, "summary": "...", "table": [], "errors": [],
  "provider_used": "groq", "eval": null,
  "source": "instant|sql|filter|overpass|command",
  "records": [], "sql": null, "matches_geojson": null, "bounds": [],
  "interpretation": null, "map_note": null,
  "request_id": "uuid", "cache": "hit|miss", "error_code": null
}
```

New endpoints may use an envelope only if agreed in the contract before client
generation. Upload-query response:

```json
{
  "answer": "...", "source": "instant|sql|filter", "records": [],
  "sql": null, "matches_geojson": null, "bounds": [],
  "interpretation": "...", "eval": null, "map_note": null,
  "request_id": "uuid", "cache": "miss"
}
```

### 7.2 Error contract

Existing endpoints keep their fields and add top-level `error_code` where
applicable. New endpoints may use:

```json
{"error": {"code": "UPLOAD_TOO_LARGE", "message": "...",
           "request_id": "uuid", "retry_after": null}}
```

| Code | HTTP | UI behavior |
|---|---:|---|
| `UPLOAD_TOO_LARGE` | 413 | Inline on dropzone; show configured limit |
| `UNSUPPORTED_FORMAT` | 415 | Inline; list supported formats |
| `INVALID_GEOMETRY` | 422 | Upload review with safe repair choice |
| `SQL_REJECTED` | 422 | Answer area; safe reason + rephrase |
| `QUERY_TIMEOUT` | 504 | Toast; preserve last result |
| `RATE_LIMITED` | 429 | Toast with `Retry-After` countdown |
| `LAYER_NOT_FOUND` | 404 | M7 when the UI had a previously valid layer |
| `SESSION_MISMATCH` | 403 | Generic access message; no existence disclosure |

Query deadlines must bound the actual work, not just the HTTP wait. With
threaded execution a timed-out HTTP request can leave a worker running; the
implementation must stop or bound the underlying LLM/DuckDB work and test it.
`AbortController` cancels the client request only; Streamlit cannot cancel an
in-flight request. Retries of uploads require an idempotency key.

### 7.3 Data operation → endpoint map

| Operation | Endpoint (under `/geoagent/v1`) | `action` |
|---|---|---|
| Upload file | `POST /layers/uploads/prepare` → `POST /layers/uploads/{id}/commit` | `upload_layer` |
| Remove layer | `DELETE /layers/{layer_id}` | `remove_layer` |
| List layers | `GET /layers` | `list_layers` |
| Stats (first open) | `GET /layers/{layer_id}/stats` | `view_stats` |
| Metadata (first open) | `GET /layers/{layer_id}/metadata` | `view_metadata` |
| Send query | `POST /layers/{layer_id}/query` / `POST /query` | `submit_query` |
| 4 example queries | `POST /query` (prefill text client-side) | `example_query` |
| Slash commands | see §7.4 | per command |
| Reset map / clear chat | local state | — |
| Download result | `GET /layers/{layer_id}/matches.geojson` | `download_result` |
| Export PDF | `POST /export/pdf` → `GET /artifact/{file}` | `export_pdf` |
| History | `GET /history` | `view_history` |
| Eval | `GET /history/{id}/eval` | `view_eval` |
| Settings | `GET`/`PUT /config` (allowlisted keys only) | `update_settings` |
| Translated SQL | last query response | `view_sql` (optional) |
| Session id | `X-Session-Id` correlation header | — |

### 7.4 Slash command classification (all 19)

| Class | Commands | Route |
|---|---|---|
| Query semantics | `/show`, `/buffer`, `/intersect`, `/union`, `/difference`, `/nearest`, `/within`, `/route`, `/filter-top`, `/filter`, `/compare`, `/stats` | `POST /query`, `action: slash_command` |
| Export/data | `/export`, `/generate-pdf` | `POST /export/pdf` or `/export/{format}`, `action: export_pdf`/`download_result` |
| Read | `/history`, `/schema`, `/help` | `GET /history`, `GET /layers/{id}/metadata`, static help |
| Stateful | `/undo`, `/clarify` | `POST /query` with explicit prior-result reference; state ownership defined in Phase 1 |

Lumping all 19 into `POST /query` violates Rule 1 for the stateful and export
commands. This table is the contract; tests cover every command class.

### 7.5 Upload review contract

Staged upload so Cancel creates no layer:

1. `POST /layers/uploads/prepare` (multipart, size-limited) → parse, stage,
   return `upload_id`, `feature_count`, summary, `warnings[]`. No `layer_id`.
2. M2 only for warnings requiring confirmation (e.g. missing CRS). Mixed
   geometry alone is informational when downstream supports it.
3. `POST /layers/uploads/{upload_id}/commit` creates the layer;
   `DELETE /layers/uploads/{upload_id}` discards. Staged objects expire.
4. Large-layer warning threshold is separate from the hard cap; 413/422 above
   hard limit, never silent truncation. `feature_count` returned before large
   map/download operations.

**Note:** the current UI auto-applies uploads (`test_app_staged_flow.py:75`).
M2 is a behavior change, not a preservation. It stays off by default; enabling
it requires a captured baseline and an explicit product decision.

---

## 8. Shared UI states and dialogs

(The well-specified interaction rules from the original draft are retained.)

### Interaction rules
- Modal only when the user must decide or cannot safely continue.
- Inline details/drawers/toasts for informational states; at most one modal.
- Modals have a title, short explanation, Cancel/default focus where allowed,
  and a clearly named action.
- Destructive actions name the target and use danger label + styling.
- The two UIs share behavior and outcomes, not pixel-perfect presentation.

### State contract

| State | Trigger | Required behavior |
|---|---|---|
| Idle | No layer selected | Dropzone + four example queries |
| Uploading | Prepare request | Progress; cancel discards staged upload |
| Upload review | Prepare returns warnings | Explain CRS/geometry warning; commit after confirmation |
| Querying | Layer/place query | Spinner + elapsed time; React may best-effort cancel |
| Success | Query completes | Answer, map/results, server request-ID chip with Copy |
| Partial | `warnings[]` non-empty | Inline warning with safe explanation |
| Error | Mapped API error | Error-code UX; preserve last good result |
| Offline | Network/API unavailable | Banner, keep last result, retry only safe operations |

### Dialogs

| ID | Dialog | Behavior |
|---|---|---|
| M1 | Remove layer | Confirm; Cancel default; history remains |
| M2 | Upload review | Confirm staged warnings; Cancel discards (opt-in) |
| M3 | Large layer | Confirm expensive operation above threshold; hard limits reject |
| M7 | Layer/session gone | Blocking recovery; no disclosure of other principals' data |
| M8 | Clear history | Only with an approved, ownership-checked delete endpoint |

SQL detail, Settings and error details are read-only/inline; rate-limit,
export-ready and copy-success are toasts. Accessibility: focus moves into and
returns from dialogs; Escape closes non-blocking dialogs; M7 prevents Escape;
color is never the only signal; toasts `role="status"`, errors `role="alert"`.
Pin and test a Streamlit release with `st.dialog`; M7 stays blocking via
persistent state even if the dialog is dismissed.

---

## 9. Detailed phases

Each phase has a verification step. No phase is "done" until its verification
passes and the five rules hold for the touched surface.

### Phase 0 — Contract, identity, CORS, observability · ~4–6 days

**Files created:** `core/context.py`, `api/middleware.py`, `api/response_meta.py`,
`api/errors.py`, `api/routes_system.py`, `api/routes_artifacts.py` (moved from
`routes.py`), `scripts/dump_openapi.py`.

**Files modified:** `main.py`, `core/config.py`, `config_store.py`,
`services/history.py`, `api/routes.py`, `pyproject.toml` (dev extras).

**Tasks**
1. Add `DEPLOYMENT_MODE` (`local`|`hosted`), `LOCAL_PRINCIPAL`, `API_VERSION`,
   `REQUEST_ID_MAX_LEN` to config; `hosted` raises on app startup until auth.
2. `RequestContextMiddleware`: validated/generated request ID, echo on success
   and 500, contextvars, structured JSON log, exception-safe.
3. Fix CORS per §6.1 (methods **and** headers); preflight test asserts both.
4. Add `request_id`, `cache`, `error_code` to `QueryResponse` (**all current
   fields retained**); add response-shape golden test before touching it.
5. `record_action()` + `ui_actions` table/migration; finite action vocabulary;
   `/v1/actions`, `/v1/requests/{id}` principal-scoped with redaction.
6. `/health`, `/ready`, `/geoagent/version`; version from one source.
7. Error-code enum + handlers; each code tested for status, shape, request ID.
8. Attach `@limiter.limit` to query routes; prove 429 at configured cap.
9. Move artifact endpoint to `routes_artifacts.py`; enforce
   `principal_id`/session ownership from context; test cross-principal 403.
10. Check in `scripts/dump_openapi.py` output as `docs/openapi-v1.json`; CI
    diffs against it additively.

**Verification:** `pytest tests/test_api_foundation.py` (preflight, request-ID
echo on success and 500, additive response shape, action log/redaction,
health/ready/version, 429, artifact ownership, hosted fail-fast) — all green.

**Rollback:** `ENABLE_ACTION_LOG=false`; feature flags independent. Middleware
logging wrapped in `try/except` and never breaks a request.

### Phase 1 — Upload/query API parity · ~1–2 weeks

**Files created:** `api/schemas.py`, `api/routes_layers.py`, `api/routes_history.py`,
`api/routes_export.py`, `api/routes_config.py`, `services/layer_registry.py`,
`services/query_cache.py` (translation cache first), `services/object_store.py`
(optional), `tests/test_golden_parity.py`.

**Tasks**
1. Golden parity harness: capture current `app.py` outputs for a fixture set
   (instant, SQL, filter, slash, place query); API must match business fields.
2. Staged upload prepare/commit/cancel; hard byte/feature limits; idempotency
   key; staged expiry + cleanup; per-principal cap.
3. Layer query reproduces the tier order **and** the per-principal translation
   cache (200 cap) and rebuilds `gdf` from durable bytes; measure cost/latency.
4. Durable registry keyed by `(principal_id, layer_id)` with revision; SQLite
   only; Alembic or versioned `schema.sql` from here on.
5. Metadata/stats/geojson/matches from authoritative store; ETags only after
   invalidation tests.
6. History/eval/config/export wrap existing services; config uses an allowlist
   (`models`, highlight only — never keys) and is ownership-scoped.
7. Classify and implement all 19 slash commands per §7.4.
8. One worker; verify upload→query across requests and a restart.

**Verification:** golden parity green; upload in one request + query in a later
request works; restart preserves layers/history; all tracked actions in
`ui_actions`; no client header can read another principal's data.

### Phase 2 — Streamlit thin client (gradual) · ~1 week

**Files created:** `ui/api_client.py`, `ui/error_presenter.py`,
`tests/test_ui_apptest.py` (promote existing harness), golden fixtures.

**Tasks**
1. `GEOAGENT_USE_API=0` keeps in-process path; `=1` uses API. Flip default only
   after golden parity. No simultaneous removal of the old path.
2. Remove `geoagent.services`/`geoagent.graph` imports from the `=1` path.
3. Render canonical response; server request-ID caption; error banner keeps
   last data; map from `map_html` (existing) or returned GeoJSON, explicitly
   documented per response field.
4. Session state keeps only UI concerns: messages, `layer_id`, toggles,
   session correlation ID; no `gdf`.
5. Modal flows M1/M3 (+ opt-in M2), M7 blocking via persistent state; E2E-only
   `?sid=` and stable test IDs.
6. Tab-scoped `layer_id`; shared correlation ID must not let tabs overwrite.

**Verification:** `grep` shows no service imports on the API path; AppTest passes;
killing API shows banner not traceback; M1 cancel preserves, confirm removes
only target; M7 stays blocking after Escape; parity suite passes with the flag
in both positions.

### Phase 3 — React UI · ~1–2 weeks

Same file plan as before, plus: generate types from the **checked-in** spec
(`docs/openapi-v1.json`) so CI never needs a live API; `X-Session-Id` as
correlation + server-returned request ID; idempotency key on uploads;
TanStack Query invalidation; M1/M2/M3/M7 with focus rules; `AbortController`
without claiming backend cancellation.

**Verification:** full upload→query→metadata→export flow in React; no Python
imports; visual design clearly differs; Vitest + browser smoke green.

### Phase 4 — Packaging, cache, backups · ~1 week

Single-worker Compose, optional nginx, `Dockerfile.web`, backup service with
consistent SQLite+DuckDB snapshot, restore drill, Redis only after cache-key
tests, MinIO only if bytes must survive host loss. Rate limits at nginx +
SlowAPI with distinct limiter keys. **Scale gate** per §6.3 is a separate,
explicit decision — not implied by completing this phase.

**Verification:** `docker compose up` single worker; restart preserves data;
backup restores into scratch with identical rows/geometries; chaos spec green.

### Phase 5 — Playwright E2E · ~1 week

Critical journeys only (not one test per click). Projects for `streamlit` and
`react`; contract suite is authoritative pytest + checked-in spec, Playwright
`tests/contract/*` covers transport/trace only. Fresh session per test; seed
via real API; prepare→commit and cancel asserted through `GET /layers`; 429 in
an isolated instance with distinct limiter key; modal specs use real API
outcomes, no `page.route()`; wait on observable states, not sleeps.

**Verification:** critical journeys green in both projects; HTML report with
trace + screenshot on failure.

**Phase 5 — complete.**

- React critical journeys cover upload/commit/query/remove, cancel, trace, and
  an isolated 429 limiter.
- Streamlit runs in `GEOAGENT_USE_API=1` and has real Playwright coverage for
  prepare/commit/query/remove and cancel-without-layer.
- The staged-upload cleanup, history/session, and layer-match ownership bugs
  discovered during review have been fixed and are covered by targeted tests.
- React and Streamlit critical journeys pass with real API-backed servers.

### Phase 6 — Deploy and parity gate · ~2–3 days

CLI commands (`api`, `ui`, `run`, `web`); CI jobs `pytest`, `npm run build`,
OpenAPI diff (additive only), Playwright — all required. Parity gate: change
one backend rule and redeploy; both UIs reflect it without frontend edits.
Trace gate: resolve a request ID end-to-end through action log → log line →
history row.

**Phase 6 — complete.**

- CI runs Python tests, the additive OpenAPI compatibility check, Vitest,
  React production build, Playwright Chromium, and both UI projects.
- The checked-in OpenAPI contract remains additive-compatible.
- Request-ID trace tests verify action and history rows resolve through the
  principal-scoped request trace endpoint.
- React and Streamlit both consume the canonical `/geoagent/v1/query` contract.
- React and Streamlit critical Playwright journeys pass locally. Docker
  Compose live deployment remains a local operator verification when Docker
  Desktop is running.

**Definition of done:** the five rules hold in CI and in a live single-worker
`docker compose up`. Multi-worker fault tolerance is **not** claimed until the
§6.3 gate passes.

---

## 10. MVP and effort

- **MVP = Phases -1 + 0 + 1 + 2.** Delivers "one backend, thin Streamlit" with
  full traceability and client compatibility — useful before React exists.
- **Phase 3** adds the genuinely different UI. **Phases 4–6** harden and ship.
- Estimates above are rough; re-estimate after Phase 0.

## 11. Dependencies

- Python: `httpx` already present; add Alembic in Phase 1; `redis`/`minio` only
  with their optional features; no new runtime deps in Phase 0.
- Node: `react`, `react-dom`, `vite`, `typescript`, `@tanstack/react-query`,
  `leaflet`, `react-leaflet`, `openapi-typescript`, `@playwright/test`, `vitest`.
- Infra: Docker Compose initially; nginx/Redis/MinIO only as needed.

## 12. Remaining owned decisions (each has an owner phase, not "later")

| Decision | Owner | Default until then |
|---|---|---|
| Auth mechanism for `hosted` | Phase 0 design / pre-hosting | `hosted` blocked at startup |
| Shared transactional store for multi-worker | Phase 4 gate | one worker |
| Streaming (SSE) | post-MVP additive | synchronous |
| M2 upload review product call | Phase 1 | off (auto-apply preserved) |
| ETag `Vary` strategy once auth exists | Phase 1/4 | `Vary: X-Session-Id` + private |

---

## 13. Implementation status

**Phase 0 slice 1 — complete.** Context/identity middleware, additive response
metadata, error contract, system + trace endpoints, CORS fix, artifact
ownership, attached rate limits, checked-in OpenAPI dump.

**Phase 0 slice 2 — complete.**

- **Query deadline:** `GEOAGENT_QUERY_TIMEOUT_S` (default 120) is enforced with
  `asyncio.timeout` around both the slash-command and LangGraph awaits.
  Cancellation propagates into the awaited call; a test proves the underlying
  coroutine receives `CancelledError`. Synchronous/threaded DuckDB and
  geopandas work is **not** claimed as interruptible — it must be bounded
  inside that work before a hard deadline can be claimed.
- **Golden baseline:** `tests/golden/query_cases.json` freezes `/query`
  business fields for a place query and a slash command; upload/instant/filter
  cases are explicitly deferred until Phase 1 layer endpoints exist.
- **Dual-run flag:** `GEOAGENT_USE_API=0|shadow|1`, `GEOAGENT_API_URL` for the
  backend base URL. `geoagent/ui/api_client.py` provides the canonical POST,
  an `ApiError` type, and a `shadow_compare` decorator on
  `geoagent/ui/app.py::_handle_query`. Shadow mode keeps in-process rendering,
  calls the API, and logs field mismatches as structured JSON. Upload-layer
  queries are skipped in shadow mode until the layer endpoint exists. `1`
  falls back to in-process with an explicit error log rather than pretending
  the cutover is done.

**Verification:** targeted suites green; full suite re-run required before any
Phase 2 work begins. `1` must not be advertised as working until Phase 2.

**Phase 1 slice 1 — complete.**

- `services/layer_registry.py`: SQLite registry keyed by
  `(principal_id, layer_id)` with revision; staged uploads with hard byte and
  feature caps, per-principal cap, TTL expiry, and a real Cancel that creates
  no layer. Source bytes live under a principal-scoped local directory.
- `services/query_cache.py`: per-principal/layer/revision translation cache
  with the UI's 200-entry cap. Caches translator output only, never results.
- `services/layer_query.py`: pure orchestrator reproducing the UI's instant →
  NL-to-SQL → filter tier order and response fields. Both UIs now share one
  implementation through the API.
- `api/routes_layers.py`: prepare/commit/cancel, list, metadata, stats,
  geojson, matches, layer query, delete. Explicit action events; history is
  preserved on layer removal.
- `tests/test_api_layers.py` includes the real parity gate: the same fixture
  and query through in-process Streamlit and through the API, comparing
  answer and records.

**Deferred to Phase 1 slice 2:** history/config/export endpoints, slash-command
classification/routing, Alembic or versioned schema migration, and an OpenAPI
response-model pass over the new dict endpoints.

**Phase 4 slice — complete.**

- Single-worker Docker Compose packages the API, Streamlit UI, and React UI.
- React production image uses nginx; runtime API proxy uses the Compose
  network instead of browser-side backend assumptions.
- `scripts/backup.py` snapshots SQLite plus persistent DuckDB and layer data,
  with restore verification into a scratch directory.
- `geoagent web` and `geoagent backup` provide local packaging entry points.
- Verification: 4 focused backup/UI tests pass; React Vitest + production build
  pass; `docker compose config --quiet` passes. A live image build requires a
  running Docker Desktop/Linux engine.

**Phase 3 implementation slice — in progress.**

- React UI now calls the `/geoagent/v1` transport for place queries and
  layer-scoped queries, lists/creates/removes owned layers, and presents
  prepare/commit/cancel review flows.
- TanStack Query owns layer invalidation and abortable query mutations.
- The checked-in OpenAPI spec can generate `src/api-types.d.ts`; Vite build
  and a Vitest jsdom smoke test pass.
