# Test Strategy

## 1. Purpose and Test Stack

Every implementation phase MUST end with executable automated verification. Default automated tests MUST NOT call billable or nondeterministic external AI services.

| Layer | Required tooling | Scope |
| :--- | :--- | :--- |
| Backend unit/contract/integration | `pytest`, `pytest-asyncio`, FastAPI `TestClient`/`httpx` | Domain logic, schemas, repositories, API, agent graph |
| HTTP provider mocking | `respx` or provider-interface fakes | Weather and remote service failure behavior |
| Frontend unit/component | Vitest + React Testing Library | Hooks, components, cadence UI, accessibility |
| Browser E2E | Playwright | Golden user journeys and responsive behavior |
| Evaluation | `pytest`-driven fixed fixtures | Vision, context, retrieval, ranking metrics |

## 2. Required Test Layout

```text
backend/tests/
├── conftest.py
├── unit/
├── contract/
├── integration/
├── e2e/
└── evaluation/
frontend/src/**/*.test.ts(x)
frontend/e2e/
data/fixtures/
```

Shared fixtures MUST include an isolated temporary SQLite database, a temporary local object store, two distinct users, the eight-item golden wardrobe, and deterministic provider fakes.

The application database is PostgreSQL; the default suite runs on SQLite so that it needs neither Docker nor network access. The `migrated_database` fixture switches to PostgreSQL when `TEST_POSTGRES_URL` names a server with permission to create databases: the schema is migrated once into a template database and every test receives its own copy. Before a release, and after any change to models, migrations or queries, the full backend suite MUST also pass in this mode:

```powershell
docker run -d --name stylist-pg-test -e POSTGRES_USER=stylist -e POSTGRES_PASSWORD=<password> -p 127.0.0.1:55432:5432 postgres:16.15-bookworm
cd backend; $env:TEST_POSTGRES_URL = "postgresql+psycopg://stylist:<password>@127.0.0.1:55432/postgres"; python -m pytest -q
```

Tests marked `sqlite_only` cover data migrations for SQLite databases created before PostgreSQL support and the SQLite merge tool; they are skipped in this mode.

The eight-item golden wardrobe is for deterministic tests only. Demonstrations and recommendation evaluation SHOULD use the demo wardrobe `data/fixtures/demo_wardrobe_v1.json`: 58 real single-garment photos from the CC0 [Clothing dataset](https://github.com/alexeygrigorev/clothing-dataset), split into a female persona (31 items, including dresses) and a male persona (27 items). `backend/scripts/build_demo_wardrobe.py` downloads the images into the git-ignored `data/demo-wardrobe/`, verifies their SHA-256, and uploads them through the real ingestion pipeline for one deterministic demo user per persona. Batches stop at `needs_review`; a person MUST confirm each item. Each item's `expected_category` is the reference label for category-accuracy measurement. The dataset has no bags or non-hat accessories, and contains no multi-item or worn-outfit photos.

## 3. Provider Mock Strategy

### 3.1 LLM and Context Extraction

Non-live backend regression pins `CONTEXT_PROVIDER=fallback` and `WEATHER_PROVIDER=disabled` before reading local settings. Tests can explicitly inject HTTP mocks/fakes or override configuration. This prevents local live-provider setup from silently invoking remote services. Weather integration regressions are `test_weather_integration.py` and `test_weather_recommendations.py`; they cover city resolution, local event-time forecast selection, provider failures, explicit-fact priority, actual weather-driven graph selection/persistence, and faithful replay.

For explicitly opted-in live acceptance, run `backend/scripts/evaluate_weather_context.py --live-weather --live-context --report <output.json>` using the backend venv. The runner migrates/seeds an isolated temporary database, records provider failure types/status codes without secrets, and never modifies the configured wardrobe. Live results are diagnostic and do not replace the fixed context fixture or mock-based regressions.

- Default tests MUST inject `FakeLLMProvider`; they MUST NOT patch SDK internals.
- The fake MUST support: valid structured response, malformed response, timeout, provider error, and low-confidence/clarification response.
- Fixed mappings MUST include Vietnamese queries such as `Tối nay tôi đi cafe với bạn, trời mát, nên mặc gì?` and `Mặc gì?`.
- A small opt-in live smoke test MAY exist under `@pytest.mark.live_provider`; CI and phase verification MUST exclude it.

### 3.2 Vision and Detection

Real-image review retains historical `data/fixtures/vision_real_review_v1.json`
and current `data/fixtures/vision_real_review_v2.json` digest-pinned manifests.
Private source files are excluded from Git. Run
`python backend/scripts/evaluate_real_ingestion.py` for an isolated annotation
replay over real pixels; this tests source association, exact crop bytes, later-photo
crop edits, reload, explicit confirmation, and idempotency. It does not measure AI accuracy.
Add `--live` to send the same images to the configured Gemini detector. Live
localization uses one-to-one matching at IoU >= 0.5 and annotated-region retention
>= 0.9, with a separate exact-count check for isolated items and a footwear pair.
Coarse rectangles are not segmentation ground truth. Semantic attribute accuracy
is not measured by this runner. Provider failures and skipped cases remain explicit;
two consecutive failures stop further external calls. Incomplete live runs return
a nonzero exit code and MUST NOT be reported as passing model-quality evidence.
Repeat `--case <manifest-id>` to retry a specific subset without calling other
images. Offline replay still covers all sources; live denominators and selected IDs
refer only to that subset. Successful live cases save the actual PNG crops, sizes,
and digests for visual inspection. Each live report pins the adapter contract and
manifest digest. `complete` denotes response availability, not passing crop quality;
inspect per-case localization/count metrics separately. Results pooled across
retries MUST NOT be described as a single successful full-corpus run.

Attribute accuracy is measured by `backend/scripts/evaluate_live_ingestion.py`
against `data/fixtures/vision_attribute_gold_v1.json` (the 58 demo photos). Category
labels come from the source dataset. Other fields were drafted by an AI assistant
and are reviewed by the project owner with `scripts/annotation_tool.html`; each field
records its provenance (`source_dataset`, `ai_draft`, `owner_reviewed`,
`owner_labelled`). Item confirmations stored in the app MUST NOT be used as gold
labels, because they equal the provider proposal on 59 of 60 demo items. Each field
lists every accepted value; free-text provider output is normalized onto taxonomy
colors, nine pattern classes and eight fiber families before comparison. Material is
reported as visual plausibility only. Formality is scored exact, within one level,
and as mean absolute error.

`data/fixtures/vision_attribute_gold_v2.json` is the formality reference from
2026-11-26. It is identical to v1 except for 11 formality labels relabelled from 1 to 2
against the scale of `../03_domain/FASHION_KNOWLEDGE_BASE.md` section 2.1 (v1 followed
the vision prompt's end-point scale, which rated everyday wear as at-home wear). Those
labels carry provenance `kb_scale_proposed` until the owner confirms them. v1 stays
frozen because archived reports pin its digest, and it remains the script default so
their commands still reproduce; new attribute runs pass `--gold` with v2.

`--live --detector yolo_world|gemini --out <raw.json>` runs every gold photo
through the real ingestion service in an isolated temporary database and store,
wrapping the providers to record each call's output, latency and exception, plus
model-fallback and rate-limit log events. `--localization` also runs the annotated
localization manifest; photos are oriented and stripped exactly as uploads are
before detection. `--score <raw.json>...` recomputes every metric offline. A
provider failure counts as wrong in `accuracy`; `accuracy_when_answered` excludes
it, and both are reported. The largest proposed detection is scored. Gold labels
MUST be frozen before the scored live run and MUST NOT be edited afterwards to
improve a score; any later correction is recorded with its reason and both scores.
Hosted vision models vary between runs: the same configuration moved by up to six
of 58 photos between 2026-11-19 and 2026-11-25. A comparison between detectors or
vision models MUST therefore use runs made on the same day, MUST be paired on the
same photos (exact McNemar for per-photo fields, sign test for per-photo region
counts), and MUST NOT present a difference within run-to-run variation as a model
effect (`../archive/reports/LIVE_INGESTION_EVALUATION_2026-11-25.md`).
Live reports retain raw provider boxes/metrics and effective crop boxes/metrics
separately, with scene inference, confidence, and crop-policy version. Changes to
crop policy can also be tested against frozen provider boxes on private real
pixels without making new AI accuracy claims. Any scene/confidence assumptions
missing from archived evidence MUST be declared explicitly in replay results.

The current real-image runner defaults to `vision_real_review_v2.json`; v1 stays
immutable for historical comparisons. V2 changes only the source-reviewed
worn-trousers references. Report annotation revisions separately from prediction
improvements; the same-agent review is not independent human ground truth.
`test_annotation_versions.py` recomputes frozen-prediction results and ±3-pixel
reference sensitivity without changing thresholds.

`python backend/scripts/evaluate_crop_boundaries.py` runs the fixed
`crop_boundary_v1.json` corpus over private real photos and synthetic protected
pixel markers. Guard conformance and known limitations MUST be separate: six
protected-region cases add no protected pixels, two positive controls exercise
margin/edge behavior, while the confidently wrong singleton
negative control exposes a protected-region leak. A passing conformance command
does not certify universal scene/face safety. CI tests exercise synthetic source
pixels without private images or network access.

- Default tests MUST inject `FakeVisionProvider` and `FakeDetector` fixtures with stored outputs for single-item, multi-item, worn-outfit, cluttered, low-quality, malformed, and timeout cases.
- Assertions MUST use fixture bounding boxes, confidence, and normalized attributes rather than comparing generative prose.
- A live-provider evaluation MAY run manually against the fixed image set, but MUST NOT gate normal development.

### 3.3 Weather

- Tests SHOULD mock HTTP at the service boundary with `respx` or inject `FakeWeatherProvider`.
- Fixtures MUST cover successful lookup, timeout, unknown location, and conflict with user-provided weather.
- User-provided weather MUST win over provider data.

### 3.4 Object Storage and Image Generation

- Fast unit/integration tests MUST use `LocalObjectStorage` rooted in a temporary directory.
- Contract tests MUST run the same behavioral suite against local storage and an ephemeral MinIO instance when available.
- `FakeImageProvider` MUST return deterministic image bytes and MUST support timeout/error modes.
- Moodboard tests SHOULD compare dimensions, format, and included asset identifiers; brittle pixel-perfect snapshots SHOULD NOT be the only assertion.

### 3.5 Time and Randomness

- Feedback cadence and anti-repetition MUST receive an injectable clock and threshold chooser.
- Tests MUST use fixed time and deterministic thresholds. They MUST NOT depend on wall-clock time or unseeded randomness.

## 4. MVP Phase Verification Matrix

This matrix covers the completed MVP phases in `../archive/MVP_ROADMAP.md` and remains the regression baseline. Phases in `ROADMAP.md` define their own executable commands and SHOULD state which rows below they extend. All commands are executed from the repository root.

| Phase | Target test files | Mock/isolation strategy | Core assertions | Executable command |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `backend/tests/contract/test_database_schema.py`; `backend/tests/contract/test_object_storage.py`; `backend/tests/integration/test_seed_data.py` | Temporary SQLite; temporary local storage; optional ephemeral MinIO; no AI providers | Tables/indexes exist; relational invariants reject cross-user links; storage adapters share behavior; private-key convention; seed is idempotent and creates exactly eight golden items | `pytest backend/tests/contract/test_database_schema.py backend/tests/contract/test_object_storage.py backend/tests/integration/test_seed_data.py -q` |
| 2 | `backend/tests/unit/test_upload_validation.py`; `backend/tests/unit/test_vision_normalization.py`; `backend/tests/integration/test_ingestion_flow.py`; `backend/tests/integration/test_ingestion_cleanup.py` | FakeDetector/FakeVisionProvider; temporary storage/DB; fixed clock | MIME/size/pixel rejection; all input kinds classified; low-confidence fields flagged; no item before confirmation; confirmation idempotent; temp assets removed after 24 hours; provider failure permits manual review | `pytest backend/tests/unit/test_upload_validation.py backend/tests/unit/test_vision_normalization.py backend/tests/integration/test_ingestion_flow.py backend/tests/integration/test_ingestion_cleanup.py -q` |
| 3 | `backend/tests/unit/test_retrieval.py`; `backend/tests/integration/test_wardrobe_api.py`; `backend/tests/integration/test_profile_api.py`; `backend/tests/evaluation/test_retrieval_metrics.py` | Two-user SQLite fixture; local storage; fixed 30-query relevance set; no LLM required | CRUD updates retrieval state; soft-deleted/unconfirmed items excluded; cross-user results absent; preference options validate; Recall@10 >= 0.90 and sparse-wardrobe Precision@5 >= 0.75; fixed-denominator Precision@5 reported diagnostically | `pytest backend/tests/unit/test_retrieval.py backend/tests/integration/test_wardrobe_api.py backend/tests/integration/test_profile_api.py backend/tests/evaluation/test_retrieval_metrics.py -q` |
| 4 | `backend/tests/unit/test_context_agent.py`; `backend/tests/unit/test_fashion_scoring.py`; `backend/tests/unit/test_personalization.py`; `backend/tests/unit/test_grounding.py`; `backend/tests/integration/test_stylist_graph.py`; `backend/tests/integration/test_golden_scenario.py` | FakeLLMProvider; FakeWeatherProvider; fixed clock; deterministic wardrobe/profile fixtures | Context fields and precedence correct; `Mặc gì?` clarifies/defaults correctly; both outfit branches valid; scores in `[0,1]`; deterministic tie-break; no invented IDs; coordinator persists atomically; golden outfit is top 3 | `pytest backend/tests/unit/test_context_agent.py backend/tests/unit/test_fashion_scoring.py backend/tests/unit/test_personalization.py backend/tests/unit/test_grounding.py backend/tests/integration/test_stylist_graph.py backend/tests/integration/test_golden_scenario.py -q` |
| 5 | `backend/tests/unit/test_feedback_cadence.py`; `backend/tests/integration/test_outfit_actions_api.py`; `frontend/src/components/OutfitCard.test.tsx`; `frontend/src/components/RatingPrompt.test.tsx`; `frontend/src/hooks/useStylistChat.test.ts` | Injected threshold chooser/clock; API mocks in frontend; two-user fixtures | Rating integer 1–5 only; threshold 5–10; duplicates/errors do not increment; dismissal cooldown; rating target is persisted/unrated/owned; bookmark and worn behavior matches the API contract; no Like/Dislike controls; Vietnamese prompt renders accessibly | Run both Phase 5 commands in `../archive/MVP_ROADMAP.md` |
| 6 | `backend/tests/unit/test_tryon_prompt.py`; `backend/tests/unit/test_moodboard.py`; `backend/tests/integration/test_tryon_api.py`; `backend/tests/contract/test_media_access.py`; `frontend/src/components/TryOnModal.test.tsx` | FakeImageProvider success/timeout/error; temporary storage; deterministic image fixtures; API mocks | Prompt includes only outfit items; timeout triggers fallback; fallback returns 200 and `fallback_used=true`; both failures return 504; cross-user render/media access denied; Vietnamese render-kind labels are correct | Run both Phase 6 commands in `../archive/MVP_ROADMAP.md` |
| 7 | Entire backend suite; entire frontend suite; `frontend/e2e/golden-scenario.spec.ts`; `frontend/e2e/responsive.spec.ts`; evaluation suite | All external providers fake by default; optional live-provider marker executed separately; Playwright uses seeded local environment | All prior assertions; context F1 >= 0.85; vision target >= 0.85 on acceptable fixtures; grounding/isolation 100%; p95 budgets; complete upload-to-rating-to-try-on flow; 375 px usability | Run all Phase 7 commands in `../archive/MVP_ROADMAP.md` |

## 5. Additional Assertion Requirements

### Schema and API Consistency

- Contract tests MUST compare OpenAPI route/method presence with `docs/05_api/API_CONTRACT.md`.
- Response serializers MUST assert exact required fields for stylist context, recommendation, feedback cadence, try-on, and errors.
- `outfit_id` returned by `/stylist/chat` MUST be retrievable immediately through `/outfits/{outfit_id}`.

### Ownership and Grounding

- Every private endpoint MUST include a negative test using User B against User A's entity.
- Grounding tests MUST assert both candidate-pool membership and current database ownership.
- A grounding failure MUST assert transaction rollback and zero persisted recommendations.

### Failure and Fallback

- Each external provider MUST have success, timeout, and error tests.
- Tests MUST distinguish an application error from a successful fallback.
- Vietnamese user-facing error messages MUST match the API contract exactly where marked normative.

## 6. Evaluation Dataset

The minimum fixed evaluation set MUST contain:

- 20 acceptable-quality single-item images.
- 10 multi-item, worn-outfit, cluttered, or low-quality images.
- 30 Vietnamese queries with labeled context and relevant items.
- Five synthetic wardrobes, including a small wardrobe and a wardrobe containing dresses.
- Three distinct onboarding profiles.

Datasets MUST be versioned. Reports MUST record dataset version, rule version, provider/model version for optional live runs, and execution timestamp.

### Multi-Agent Advisory Benchmark (Two-Layer Framework)

End-to-end advisory quality of the five-agent stylist graph MUST be evaluated independently from wardrobe ingestion and virtual try-on using `data/fixtures/multi_agent_benchmark_v1.json`, `data/fixtures/stylist_benchmark_wardrobes_v1.json`, and `data/fixtures/judge_calibration_v1.json`:

- **Layer A (Mandatory Technical Gate):** Grounding against active DB items, outfit structure completeness, `must_avoid` compliance, explanation bracket factuality, and bounded termination (`relaxation_round <= 2`, `critique_round <= 1`, single DB persistence).
- **Layer B (Five-Axis Advisory Quality):** Context accuracy/F1 (`B1`), Cross-Family LLM-as-a-Judge quality `NDCG@3`/`Hit@1`/Unacceptable rate with bidirectional pairwise wins (`B2`), personalization sensitivity & diversity (`B3`), grounded explanation acceptance & usefulness (`B4`), and Net Loop Impact / cost ablations (`B5`) across `RandomValid` (`B0`), `Rule-Only DAG` (`B1`), `Single-Prompt Gemini` (`B2`), `M-Full`, `M-NoLoop1`, `M-NoLoop2`, `M-NoLoops`, and `M-NoPersonalization`.
- Automated CI (`pytest backend/tests/evaluation/test_multi_agent_benchmark.py -v`) MUST stay offline deterministic (`0` external API calls). Opt-in live runs and cross-family Judge calibration are invoked via `backend/scripts/evaluate_multi_agent_chatbot.py` (with `--dry-run-budget` and `--cache-dir`).

## 7. Quality Gates

Repository review closure regressions live in `test_review_hardening.py`, `test_review_closure.py`, `test_review_migrations.py`, `test_multi_upload_acceptance.py`, and `test_review_ranking.py`. Cover full response replay and content binding, stale active-item checks, serialized persistence/cleanup, fit and combination-budget behavior, explicit-null validation, preserved UUID references, and source ownership after partial failures. Browser acceptance covers 1/2/10 photos, selected-source reload, crop raw restoration, actual item editing, Vietnamese search, and recommendation display at desktop/mobile widths. Keep these deterministic and independent of live provider availability. See `REVIEW_CLOSURE_2026-11-03.md` for the final execution record.

- **INVARIANT:** Phase completion requires its executable command to pass.
- **INVARIANT:** Normal CI never requires external API credentials.
- **INVARIANT:** A test cannot pass by weakening ownership, grounding, or schema assertions.
- **INVARIANT:** A live-provider smoke test is informative and MUST NOT replace deterministic tests.
