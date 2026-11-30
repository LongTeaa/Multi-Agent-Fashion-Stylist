# Pre-deployment review, 2026-11-27

**Decision: hold the public pilot.** The MVP passes its local regression suites on `main` at `4bdb8c9`. The current API accepts client-supplied identity, paid requests have no application spending cap, and the repository does not yet provide the production stack or a verified restore. Phase 2 records these as open release requirements.

## Public release blockers

| Priority | Evidence and impact | Acceptance before release |
| --- | --- | --- |
| P0 · Account isolation | `backend/app/core/dependencies.py:55` accepts a UUID supplied in `X-User-Id`. The browser generates and stores it in `frontend/src/lib/api.ts:59`. Ownership checks on outfits and private media therefore rely on an identity the caller controls. | Implement invite-only accounts and server-side sessions. Reject the development identity mode in production. Verify two independent accounts, expired sessions, logout, cross-account media access and CSRF protection. |
| P1 · Provider spending | Chat, ingestion and try-on can dispatch paid work without reserving a daily allowance. The Gemini key pool reacts to upstream throttling. It provides no spending ceiling for an account or for the service. See `backend/app/api/v1/endpoints/{stylist,ingestion,tryons}.py`. | Record per-user and global limits with the owner. Account for paid work atomically, including concurrent requests. Over-budget requests must return 429 before any provider call. |
| P1 · Production runtime | `docker compose config --services` listed only `minio` and `minio-init`. There are no tracked application Dockerfiles or production Compose file. The default production frontend build contained `http://localhost:8000` in its client chunks (`frontend/src/lib/api.ts:41`), which points a pilot browser at its own machine. | Build and start the API, frontend and HTTPS proxy in a clean environment. Configure the deployed API origin at frontend build time or use a same-origin path. Verify private media from a second device, restrict CORS, docs and operational routes, and check health on that deployment. |
| P1 · Recovery | `compose.yaml` declares a MinIO volume. The repository has no production DB volume or coordinated SQLite and object-storage backup/restore procedure. `backend/app/core/database.py` enables foreign keys but does not configure WAL. | Start with persistent volumes and the planned single writer. Restore a consistent backup into an empty environment, restart the stack and verify the same wardrobe, outfit and private image can still be read. |

## Application findings

| Priority | Location | Finding and correction |
| --- | --- | --- |
| P1 | `backend/app/services/tryon_service.py:974`, `backend/app/services/cleanup_service.py:282` | A successful render checks that the avatar is active, then commits a cleanup record, writes the object and later commits the render. A deletion between the check and final commit can miss that new image of the user. The fallback path also creates a render without rechecking the avatar. Serialize the final active-avatar check and render insertion with deletion. Roll back or queue any staged output on rejection. The existing deletion test covers deletion inside the provider call. |
| P1 | `backend/app/api/v1/endpoints/tryons.py:71`, `backend/app/services/tryon_service.py:200` | Avatar upload reads the entire file into memory before enforcing the 10 MB limit. Separately, a detector exception is logged and persistence continues without the person check required by API contract §8.4. Bound the read and require successful detection before storing a personal avatar. |
| P1 when FASHN is enabled | `backend/app/services/fashn_tryon_provider.py:94` | The Gradio client downloads the generated image to disk. The adapter reads it and deletes only its input files. Deleting the avatar and its object-storage renders leaves the downloaded likeness outside that cleanup. Give the adapter ownership of its temporary outputs and verify cleanup on success and failure. |
| P1 | `backend/app/services/gemini_provider.py:282` and `:635`, `backend/app/api/v1/endpoints/stylist.py:303` | The Gemini detector and vision adapter log raw error bodies. On a grounding failure the chat endpoint returns internal graph errors and recommendation IDs in the public error details. Limit logs to safe operational fields and return a stable error code and correlation ID. Check the deployed logs and response using synthetic provider errors. |
| P2 | `backend/app/services/tryon_service.py:915` and `:933` | Two saved recommendations can reference the same clothes. A cache hit returns the earlier render ID with the newly requested outfit ID. Reading that render returns the earlier outfit ID. Confirmed against the create/read service functions with a fake provider and two persisted outfits owned by one user. Keep the render-to-outfit association stable while reusing the image, or scope the cache by outfit. |
| P2 | `backend/app/api/v1/endpoints/ingestion.py:166`, `backend/app/services/ingestion_service.py:217` | Accepted uploads are processed by an in-process background task. A process restart can lose that task while the persisted batch still says `processing`, until cancellation or expiry. Recover interrupted batches at startup or transition them to an actionable retry state. |
| P2 | `backend/pyproject.toml:29` and `:38` | An offline wheel built from the tracked backend sources contained zero preset images, bundled fonts, migration files or Alembic configuration. Alembic is a development extra. A wheel-only image cannot run the provided migrations or load built-in avatars by itself. Include these resources and a migration executable in the release image, then exercise a preset and a migration from that image. |
| P2 | `backend/scripts/run_browser_e2e.py:78`, `frontend/src/components/tryon/TryOnModal.tsx:230` | The browser fixture overrides vision and lookbook settings but inherits the try-on and detector choices from the environment. A developer's live configuration can change the suite's behavior or incur charges. Pin offline providers in the fixture. ESLint also flags the synchronous state update reached through `fetchAvatars()` in the modal effect. |

The documented avatar DELETE response also differs from the API and frontend (204 versus 200 with a JSON body). The owner decision is tracked as A-1 in `docs/07_implementation/ALIGNMENT_BACKLOG.md`. The avatar consent checkbox exists. Phase 2 still calls for a Vietnamese pilot notice covering wardrobe photos, avatars, ratings, external recipients and deletion.

## Verification on this revision

| Check | Result |
| --- | --- |
| Backend virtual environment, `python -m pytest -q` from `backend` | 985 passed, 32 deprecation warnings. Includes parsing, retrieval, scoring, grounding, feedback cadence, golden scenario, media isolation and try-on fallback. |
| `npm test`, `npm run type-check`, `npm run build` from `frontend` | 140 Vitest tests across 20 files passed. Strict TypeScript and the optimized Next.js build passed. |
| `npm run test:e2e -- --workers=1 --retries=0` | 11 Chromium tests passed on loopback, including real HTTP API flows for upload, corrected crops, saved outfits, rating, private images and moodboard fallback. SQLite migrated from empty to 0014. Used the backend virtual environment on PATH, fake detector, disabled try-on provider and local fixture storage. Windows reported connection resets during the run. |
| `npm run lint` | Failed with one `react-hooks/set-state-in-effect` error at `TryOnModal.tsx:230`. |
| `docker compose config --quiet`, `scripts/verify_documentation.ps1`, backend `python -m pip check` | Passed. Compose validation covers configuration only. The MinIO adapter contract tests use a fake MinIO client. |
| Offline re-score of the 26 November Gemini run using the v2 attribute gold file | Of 58 images, category was correct on 56, primary color on 54 and exact formality on 50. One image had a vision error. The scorer flagged a different gold digest and 11 revised formality labels still await owner confirmation. |

## Release sequence

1. Record VPS, domain and daily quota values in Phase 2. Implement session identity and metering before exposing the service.
2. Fix the pilot-facing photo handling and error disclosure. Package the app and its runtime assets and run the regression suites against the deployment configuration.
3. Exercise backup and restore on staging. Run the golden scenario over HTTPS with two accounts, verify account isolation, and measure chat p95 against the PRD target of five seconds. The 25 November measurement recorded in the roadmap was 4.2 seconds with LLM explanations off and 8.7 seconds with them on.

This review used the local checkout and stored evaluation outputs. Public TLS, provider connectivity from the VPS, production latency, real MinIO recovery and the two-account session flow still require deployment evidence.
