# Pre-deployment review addendum, 2026-11-30

**Decision: the public pilot stays on hold.** `main` is still at `4bdb8c9`, the revision reviewed on 2026-11-27, so every blocker and application finding in `PRE_DEPLOYMENT_REVIEW_2026-11-27.md` still applies at the cited lines. This addendum records what that review did not cover and the owner question on SQLite versus PostgreSQL.

## New findings

| Priority | Location | Finding and correction |
| --- | --- | --- |
| P1 | `backend/app/api/v1/endpoints/tryons.py:56`, `backend/app/services/tryon_service.py:184` | `upload_user_avatar` is `async def` but calls the synchronous `create_user_avatar`, which runs `detector.detect()` on the event loop. With the Gemini detector that is an HTTP call of up to `VISION_TIMEOUT_SECONDS` (30 s); with YOLO-World it is CPU inference. Every other request, for every user, waits until it returns. Declare the endpoint `def` so FastAPI runs it in the thread pool, and read the upload with a bounded read (this also closes the 11-27 memory finding on the same line). |
| P1 | `backend/app/api/v1/endpoints/ingestion.py:103`, `backend/app/services/ingestion_service.py:181` | `upload_ingestion_images` is also `async def` and calls `create_ingestion_batch` inline: Pillow decoding and re-encoding of up to ten 10 MB images, MinIO writes and SQLite commits. The stall is shorter than the avatar case but grows with the batch. Apply the same correction. |
| P1 | `backend/pyproject.toml:10` | The backend has no lock or constraints file. `langgraph`, `langchain-core`, `onnxruntime`, `numpy`, `pillow`, `httpx`, `gradio_client` and `uvicorn` use `>=`, so an image built on the VPS resolves whatever is newest rather than the versions the 985 tests passed with (for example langgraph 1.2.11, langchain-core 1.6.3, onnxruntime 1.32.0, starlette 1.6.0). Generate a constraints file from the tested environment and install the release image with it. |
| P1 | `frontend/src/lib/api.ts:41` | Refines the 11-27 runtime blocker. `NEXT_PUBLIC_API_URL || 'http://localhost:8000'` treats an empty value as unset, so the same-origin layout (`/api` behind the reverse proxy) cannot be configured. Use an explicit same-origin default for production builds. `PrivateMediaImage` sends its own `fetch` without `credentials`, which works only when the API is same-origin; a split-origin deployment would also need `credentials: 'include'` there and in `apiFetch`. |
| P1 | `CURRENT_STATE.md`, `backend/app/core/seed.py:16` | The GitHub repository is public. The two demo wardrobe owner IDs are written in `CURRENT_STATE.md`, and the golden user ID is a `uuid5` derivable from the source. In `header` mode anyone who reads the repository can read and modify those wardrobes. This makes the P0 session requirement non-negotiable even for a short preview before authentication exists. |
| P2 | `backend/app/main.py:31`, `backend/app/core/dependencies.py:181` | Startup validates only the vision and image providers. Context, detector and weather settings are validated lazily inside request dependencies, so a missing `LLM_MODEL` or key surfaces as a 500 on the first chat. A missing ONNX file makes `get_detector` switch silently to Gemini. Validate every enabled provider and the detector model file at startup in the production profile. |
| P2 | `backend/app/services/upload_validation.py:14` | The upload limit is 10,000 px per side (100 MP). A decoded RGB image of that size needs about 300 MB, and the original is decoded more than once during ingestion. Concurrent uploads can exhaust a 2–4 GB VPS. Cap the total pixel count (for example 40 MP) or downscale originals on upload. |
| P2 | `backend/app/api/v1/endpoints/media.py:50` | Private media is served with `Cache-Control: private, max-age=3600`. After an avatar or try-on render is deleted, or after sign-out on a shared device, the browser can keep serving that likeness from its cache for up to an hour. Serve avatar and try-on media with `no-store`, or with a short lifetime, in `session` mode. |
| P2 | `backend/app/api/v1/endpoints/system.py:10`, `backend/app/main.py:45` | `/api/v1/system/cleanup-metrics` requires no identity, and `/docs`, `/redoc` and `/openapi.json` are enabled. Disable them or restrict them to the proxy in production, as Phase 2 already requires for the API docs. |

## Deployment configuration notes

- The reverse proxy must accept request bodies of about 100 MB (ten 10 MB images per ingestion request). Nginx rejects anything above 1 MB by default.
- The proxy read timeout must exceed `TRYON_TIMEOUT_SECONDS` (90 s). The Nginx default is 60 s; a Cloudflare-proxied hostname stops at 100 s.
- `REPOSITORY_ROOT` is `parents[3]` of `backend/app/core/config.py`. It locates `.env`, relative SQLite URLs and the local storage root. A release image that keeps the repository layout (`/app/backend/app/...`) resolves these paths. An image built from an installed wheel resolves them under `site-packages`.
- Run one Uvicorn worker. SQLite has one writer, and the ingestion background task and the cleanup scheduler run inside the API process.

## SQLite or PostgreSQL

**Recommendation: keep SQLite for the pilot and the defense, configured for production. Do not migrate now.**

- The architecture already plans this path: `SYSTEM_ARCHITECTURE.md` states "SQLite for development/MVP; migration path to PostgreSQL", and `DATA_SCHEMA.md` requires an explicit migration script for PostgreSQL.
- The write pattern suits SQLite. No write transaction stays open across a provider call. `bind_request` commits before the graph runs, `stage_object_upload` commits each manifest immediately, and outfit persistence flushes and commits together. A pilot of a few dozen invited users produces a few writes per minute.
- The constraint on scaling out is the in-process work (background ingestion and cleanup scheduler), not the database. PostgreSQL alone would not allow a second API process.
- Migration has a real cost before the defense. Migration `0011` uses `BEGIN IMMEDIATE`, `PRAGMA defer_foreign_keys` and `PRAGMA foreign_key_check`. Migration `0013` sets Boolean server defaults with `sa.text("0")`, which PostgreSQL rejects. `recommendation_replay.py` imports `insert` from `sqlalchemy.dialects.sqlite`. All 985 backend tests run on SQLite, and the demo wardrobes would need a data transfer. None of the P0 and P1 blockers would be resolved by the switch.
- Required SQLite settings: `journal_mode=WAL`, `busy_timeout` of at least 5 s, `synchronous=NORMAL`, foreign keys on (already enabled), the database file on a local volume rather than a network file system, and a backup through the SQLite online backup API taken together with the object-storage snapshot.

Reconsider PostgreSQL when the service needs more than one API process or host, sustained concurrent writes, or managed point-in-time recovery.

**Owner decision, same day:** the owner chose to move to PostgreSQL before deployment. Phase 2 in `docs/07_implementation/ROADMAP.md` records the decision and the migration task. Running the suite on PostgreSQL exposed one defect that SQLite had hidden: `outfit_recommendations.request_id` and `feedback_delivered_outfits.request_id` were `VARCHAR(36)`, while the contract accepts 64-character idempotency keys. Revision `0015` widens both columns.

## Verification on this revision

| Check | Result |
| --- | --- |
| Backend `python -m pytest -q` from `backend` | 985 passed, 32 warnings, in 5 min 7 s. |
| `scripts/verify_documentation.ps1` | Passed after removing stale references to deleted thesis drafts from `CURRENT_STATE.md`. |
| `npm audit --omit=dev` from `frontend` | Not completed: the npm registry reset the connection. Run it again before building the release image. |
| Tracked secrets | No real `.env` file in git history; provider keys are sent in headers (`x-goog-api-key`, `Authorization`), not in URLs. |
