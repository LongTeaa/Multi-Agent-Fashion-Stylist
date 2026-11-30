# System Architecture Specification — MVP

## 1. Architecture Decision

The application is a monorepo containing a Next.js frontend, a FastAPI backend, a five-node LangGraph workflow with bounded feedback loops, PostgreSQL, and private object storage. External AI and weather providers MUST be accessed through service interfaces so that implementations can be replaced and tested independently.

Orchestration MUST keep the five-node graph defined in `MULTI_AGENT_SPEC.md` (`context`, `wardrobe`, `fashion`, `personalization`, `coordinator`) with bounded conditional feedback edges (`fashion <-> wardrobe` targeted relaxation up to 2 rounds and `coordinator critic -> fashion` critique reroute up to 1 round). The Coordinator validates grounding, executes final persistence once, and synthesizes the response; open-ended or unbounded dynamic routing remains outside scope.

## 2. Components

```text
Next.js Web Client
    |
FastAPI REST API
    |-- Wardrobe ingestion service -- Detector + Vision provider
    |-- Context/weather service ----- Context (LLM) + Weather provider
    |-- Stylist LangGraph workflow
    |-- Try-on service -------------- Try-on (VTON) provider, Image provider, moodboard
    |-- ObjectStorage --------------- MinIO / local adapter
    |-- SQLModel -------------------- PostgreSQL (SQLite for tests and offline tools)
```

ChromaDB MUST NOT be a default MVP dependency. A semantic index MAY be introduced only when the retrieval benchmark in `../03_domain/INGESTION_AND_RETRIEVAL_SPEC.md` demonstrates a measurable need.

## 3. Technology Stack

| Component | Normative choice |
| :--- | :--- |
| Frontend | Next.js App Router, TypeScript strict mode, Tailwind CSS |
| Backend | Python 3.11+, FastAPI, Pydantic v2, SQLModel |
| Workflow | LangGraph five-node state graph with bounded feedback loops (`MULTI_AGENT_SPEC.md`) |
| Relational database | PostgreSQL 16 for the application and deployment (owner decision 2026-11-30). SQLite remains supported for the default offline test suite, the isolated evaluation runners, and the browser end-to-end fixture. One Alembic migration chain serves both. |
| Object storage | MinIO; local-filesystem adapter for tests/offline demonstrations |
| Item detection | `DETECTOR_BACKEND`: `auto` (follows `VISION_PROVIDER`), `fake`, `gemini`, or `yolo_world` (local ONNX model); `DETECTOR_FALLBACK_BACKEND=yolo_world` adds YOLO-World as a fallback when the Gemini detector fails |
| Vision and LLM | Provider abstraction (`fake` or `gemini`; context also `fallback` rules); model identifiers and an optional Vision fallback model from environment settings; multiple Gemini keys MAY be rotated |
| Image generation | Provider abstraction (`disabled`, `fake`, `gemini`) with a dedicated image model from environment settings |
| 2D virtual try-on | Provider abstraction (`disabled`, `fake`, `fashn`, `flux`); FLUX VTO on fal.ai is the selected provider (`../06_features/VIRTUAL_TRYON_SPEC.md`), FASHN VTON through a configurable Hugging Face Space remains available |
| Weather | Open-Meteo or OpenWeather, or `disabled`, with a deterministic fallback |

Preview model identifiers MUST NOT be hardcoded in business logic. Model identifiers MUST be configurable to avoid coupling implementation to a short-lived provider version.

## 4. Primary Data Flows

### 4.1 Wardrobe Ingestion

`upload -> validate -> detect/crop -> analyze -> user confirmation -> database + object storage -> retrieval document`

### 4.2 Recommendation

`context -> wardrobe retrieval <-> fashion scoring (bounded relaxation <= 2) -> personalization -> coordinator critic (-> fashion reroute <= 1) -> persistence -> response`

### 4.3 Try-On

Try-on is a separate on-demand API operation that accepts a persisted `outfit_id`. It MUST NOT block the recommendation pipeline.

## 5. Data Boundaries

- The relational database (PostgreSQL; SQLite in tests and offline tools) MUST store entities, relationships, ratings, and wear history.
- Object storage (MinIO, or the local-filesystem adapter) MUST store original uploads, item crops, thumbnails, avatars, try-on renders, generated lookbooks, and moodboards.
- The API MUST NOT expose raw object keys. It MUST return a short-lived signed URL or an authenticated media-proxy URL.
- LLM calls SHOULD receive only the minimum data required for the active operation.
- Every database and object-storage operation MUST be scoped to `user_id`.

## 6. Target Source Tree

```text
frontend/
  src/app/{chat,wardrobe,profile,saved}/
  src/components/
  src/hooks/
  src/lib/
  src/types/
backend/
  app/api/
  app/agents/
  app/core/
  app/models/
  app/schemas/
  app/services/
  app/repositories/
  tests/{unit,contract,integration,e2e}/
  scripts/
data/fixtures/
docs/
thesis/
```

`services` integrate external providers and hold the database queries of the API operations; there is no separate database repository layer. `repositories` contains the `ObjectStorage` adapters only. Agents MUST receive dependencies, including the request's database `Session`, explicitly and MUST NOT create arbitrary database or provider clients. Wardrobe, Personalization, and Coordinator read through that `Session` with ownership-scoped queries; only the Coordinator writes, through `services/outfit_persistence.py`.

## 7. Environment Contract

The complete, placeholder-only variable list is `.env.example` at the repository root, validated by `backend/app/core/config.py`. Variables fall into these groups:

| Group | Examples |
| :--- | :--- |
| Application | `DATABASE_URL`, `FRONTEND_URL` |
| Provider selection | `VISION_PROVIDER`, `DETECTOR_BACKEND`, `DETECTOR_FALLBACK_BACKEND`, `CONTEXT_PROVIDER`, `ENABLE_LLM_EXPLANATIONS`, `WEATHER_PROVIDER`, `IMAGE_PROVIDER`, `TRYON_PROVIDER` |
| Model identifiers | `LLM_MODEL`, `VISION_MODEL`, `VISION_FALLBACK_MODEL`, `DETECTOR_MODEL`, `IMAGE_MODEL`, `YOLO_WORLD_MODEL_PATH`, `FASHN_TRYON_SPACE`, `FLUX_VTO_MODEL` |
| Timeouts and limits | `*_TIMEOUT_SECONDS`, `INGESTION_MAX_CONCURRENCY`, `GEMINI_KEY_COOLDOWN_SECONDS` |
| Credentials | `GEMINI_API_KEY`, `GEMINI_API_KEYS`, `WEATHER_API_KEY`, `HF_TOKEN`, `FAL_KEY` |
| Object storage | `OBJECT_STORAGE_BACKEND`, `MINIO_*`, `SIGNED_URL_TTL_SECONDS` |
| Identity | `APP_ENV`, `AUTH_MODE`, `SESSION_*`, `LOGIN_*` |
| Daily quotas | `QUOTA_TIMEZONE`, `QUOTA_*_PER_USER`, `QUOTA_*_GLOBAL` |

Defaults MUST keep every external provider fake or disabled, so that a fresh checkout runs without credentials.

The complete object-storage contract is defined in `../04_data/OBJECT_STORAGE_SPEC.md`.

### 7.1 Deployment Topology

Production runs on one Linux VPS (4 vCPU, 8 GB RAM; owner decision 2026-11-30) with `compose.prod.yaml`, whose settings come from the untracked `.env.production` (template `.env.production.example`). The operator runbook is `../../deploy/README.md`.

```text
Internet --HTTPS--> Caddy (automatic TLS, security headers, 110 MB request bodies)
                      |-- /api/*  --> api: FastAPI, one Uvicorn worker --> postgres, minio
                      |-- /*      --> web: Next.js standalone server
migrate: one-shot `alembic upgrade head` before the API starts
```

- The browser uses one origin. The frontend image is built with an empty `NEXT_PUBLIC_API_URL`, so it calls `/api` on its own domain; private media requests carry same-origin credentials.
- Only Caddy publishes ports. PostgreSQL, MinIO, the API and the frontend are reachable only on the internal Compose network. Caddy answers `/api/v1/system/*` with 404.
- Identity: the production profile (`APP_ENV=production`) runs with `AUTH_MODE=session` and refuses to start otherwise. The API resolves the user from a server-side session cookie and rejects state-changing requests from other origins; the frontend image is built with `NEXT_PUBLIC_AUTH_MODE=session` and shows sign-in and invite-code registration pages. Work that calls paid providers is metered against daily per-user and service-wide quotas before the call.
- Backups: `deploy/backup.sh` archives a `pg_dump` and the objects referenced by live `media_assets` rows, with checksums and a row-count manifest; `deploy/restore.sh` restores into a clean environment and checks the counts. Archives are copied off the server (`../../deploy/README.md`).
- The API MUST run as a single process: ingestion runs as an in-process background task and the cleanup scheduler runs inside the API.
- Named volumes hold the database, object storage, the detector model and Caddy's certificates. Images run as non-root users, and the backend image installs dependencies pinned by `backend/constraints.txt`.

## 8. Reliability Behavior

| Failure | Required behavior |
| :--- | :--- |
| LLM context extraction fails | Use the rule-based fallback; request clarification if required fields remain ambiguous |
| Weather provider fails | Preserve weather explicitly supplied by the user; otherwise use a documented default and warning |
| Vision provider fails | Preserve the ingestion batch and allow manual metadata entry/correction |
| Image generation fails or exceeds 8 seconds | Generate a moodboard; return HTTP 200 when fallback succeeds |
| 2D try-on provider fails, times out, or exhausts quota | Follow the fallback rules in `../06_features/VIRTUAL_TRYON_SPEC.md`; a successful moodboard fallback reports `fallback_used=true` |
| Object storage fails | MUST NOT commit a database record that references a missing object |
| Grounding validation fails | MUST NOT persist recommendations; return a normalized safe error |

## 9. Architecture Invariants

- **INVARIANT:** Provider-specific SDK objects do not cross service boundaries.
- **INVARIANT:** Error responses of status 500 or above contain only a request id; provider error bodies, API keys and internal identifiers are not returned, and logs record provider failures by status name and code and API keys by a SHA-256 fingerprint.
- **INVARIANT:** Agents access the database only through the `Session` passed into the graph, and only the Coordinator persists data.
- **INVARIANT:** Heavy try-on work is isolated from the recommendation request.
- **INVARIANT:** Endpoints that do blocking work (database sessions, image decoding, storage, provider calls) are plain `def` functions run in the thread pool, never `async def` on the event loop.
- **INVARIANT:** Storage and database ownership checks use the same authenticated user identity.
- **INVARIANT:** In session mode the user identity comes only from a valid server-side session, never from a client-supplied header.
