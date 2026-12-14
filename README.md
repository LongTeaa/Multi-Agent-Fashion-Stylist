# Trợ Lý Phối Đồ Thông Minh Đa Tác Tử (Multi-Agent Fashion Stylist)

Stylora is a wardrobe assistant built as a Data Science graduation thesis (KLTN, IUH). A user photographs the clothes they own, confirms what the system extracted, and then asks for outfits in Vietnamese, for example *"Mai đi đám cưới ở Đà Lạt, mặc gì?"*. A five-agent LangGraph workflow reads the request, the date, the place and the weather, and recommends one to three outfits built only from that user's own wardrobe.

Production: <https://stylora.com.de> (invite-only pilot).

## Features

- **Wardrobe digitization.** Upload one item, several items, or a photo of a worn outfit. The system detects and crops each garment, describes it (category, color, material, pattern, formality), and saves it only after the user confirms.
- **Contextual recommendations.** Vietnamese requests are turned into structured context: occasion, event time, location, weather forecast, formality and explicit constraints.
- **Deterministic scoring.** Outfits are ranked with a three-tier fashion model (`docs/03_domain/FASHION_KNOWLEDGE_BASE.md`). The LLM extracts context and writes explanations; it never picks items or invents them.
- **Personalization.** Option-based onboarding, 1–5 ratings asked every 5–10 eligible outfits, wear history and anti-repetition.
- **Try-on lookbook.** An illustrative 2D virtual try-on on a preset model or a consented avatar, with a moodboard fallback. It does not claim body-fit accuracy.
- **Accounts.** Email and password sign-in, invite codes, email verification, password reset, data export and self-service account deletion, with daily quotas on paid provider calls.

Shopping, affiliate links, social features and 3D body scanning are out of scope.

## Architecture

```text
Next.js web client
    |
FastAPI REST API
    |-- Wardrobe ingestion ---- detector (Gemini, YOLO-World fallback) + vision model
    |-- Stylist workflow ------ LangGraph: context -> wardrobe <-> fashion
    |                                      -> personalization -> coordinator
    |-- Try-on ---------------- FLUX VTO (fal.ai), moodboard fallback
    |-- ObjectStorage --------- MinIO or local filesystem
    |-- SQLModel -------------- PostgreSQL 16 (SQLite for tests and offline tools)
```

The workflow has two bounded feedback loops: `fashion <-> wardrobe` relaxes filters for up to two rounds when too few outfits qualify, and the coordinator's critic can send the result back to `fashion` once. The coordinator checks that every item belongs to the requesting user's active wardrobe before it persists the outfits.

| Layer | Stack |
| :--- | :--- |
| Frontend | Next.js 16 (App Router), React 19, TypeScript strict, Tailwind CSS 4 |
| Backend | Python 3.11+, FastAPI, Pydantic v2, SQLModel, Alembic, LangGraph |
| Providers | Google Gemini (vision, context, explanations), YOLO-World ONNX, fal.ai FLUX VTO, Open-Meteo |
| Storage | PostgreSQL 16, MinIO |
| Deployment | Docker Compose, Caddy, one Linux VPS |

Details: [System architecture](docs/02_architecture/SYSTEM_ARCHITECTURE.md) and [multi-agent specification](docs/02_architecture/MULTI_AGENT_SPEC.md).

## Repository Layout

```text
backend/            FastAPI app, agents, services, Alembic migrations, scripts, tests
  app/agents/       context, wardrobe, fashion, personalization, coordinator nodes
  app/services/     ingestion, providers, scoring support, persistence, accounts
  scripts/          seeding, evaluation, benchmarks, account and backup tools
frontend/           Next.js client (chat, wardrobe, saved outfits, profile, account)
deploy/             production Caddyfile, backup, restore and update scripts
docs/               product, architecture, domain, data, API and feature specifications
thesis/             thesis outline and report-figure verification guide
data/fixtures/      committed evaluation datasets and results
compose.yaml        local PostgreSQL and MinIO
compose.prod.yaml   production stack
```

## Running Locally

Requirements: Python 3.11+, Node.js 22, and Docker (optional; only for PostgreSQL and MinIO).

### 1. Settings

```sh
cp .env.example .env
```

The defaults keep every external provider fake or disabled, so a fresh checkout runs without API keys. To use real providers, set `VISION_PROVIDER=gemini`, `CONTEXT_PROVIDER=gemini`, `TRYON_PROVIDER=flux` and the matching keys. Every variable is described in `.env.example`.

For a setup without Docker, use SQLite and the local storage adapter:

```sh
DATABASE_URL=sqlite:///./data/fashion_stylist.db
OBJECT_STORAGE_BACKEND=local
```

Otherwise start PostgreSQL and MinIO:

```sh
docker compose up -d
```

### 2. Backend

```sh
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
python -m pip install -c constraints.txt -e ".[dev]"
alembic upgrade head
python scripts/seed_data.py          # optional: golden demo wardrobe
uvicorn app.main:app --reload --port 8000
```

The backend reads `.env` from the repository root. For the YOLO-World fallback detector, run `python scripts/download_yolo_world_model.py` once.

### 3. Frontend

```sh
cd frontend
npm ci
npm run dev
```

Open <http://localhost:3000>. The client calls `http://localhost:8000` unless `NEXT_PUBLIC_API_URL` is set. With the default `AUTH_MODE=header`, the browser gets a generated user ID and no sign-in is needed; to test accounts, set `AUTH_MODE=session` in `.env` and `NEXT_PUBLIC_AUTH_MODE=session` for the frontend.

## Testing

```sh
# Backend (SQLite by default; set TEST_POSTGRES_URL to run against PostgreSQL)
cd backend && python -m pytest -q

# Frontend
cd frontend
npm run lint
npm run type-check
npx vitest run
npm run test:e2e        # Playwright golden scenario

# Documentation references and roadmap structure (PowerShell)
./scripts/verify_documentation.ps1
```

On Windows, run the frontend tests from a path with an uppercase drive letter (`D:\...`); a lowercase `d:\` breaks Vitest module resolution.

GitHub Actions (`.github/workflows/ci.yml`) runs the backend suite on SQLite and PostgreSQL, the frontend checks and build, the documentation check, and both Docker image builds.

## Thesis Evaluation

The figures in Chapter 6 of the thesis report can be recomputed from committed data, without API keys:

```sh
backend/.venv/Scripts/python backend/scripts/verify_report_figures.py                  # about 2 seconds
backend/.venv/Scripts/python backend/scripts/verify_report_figures.py --rerun-offline  # reruns the ablation benchmark
```

Each line prints the published value beside the computed one. See [thesis/KIEM_CHUNG_SO_LIEU.md](thesis/KIEM_CHUNG_SO_LIEU.md) for the data and code behind each table, and [docs/07_implementation/TEST_STRATEGY.md](docs/07_implementation/TEST_STRATEGY.md) for the benchmark design.

## Deployment

Production runs `compose.prod.yaml` on one VPS: Caddy (HTTPS), the Next.js server, the FastAPI API, a one-shot migration job, PostgreSQL and MinIO. First start, invite codes, email, backups, restore and updates are covered in the [deployment runbook](deploy/README.md).

## Documentation

| Topic | Document |
| :--- | :--- |
| Thesis scope (Vietnamese) | [thesis/tro_ly_phoi_do_thong_minh_multi_agent.md](thesis/tro_ly_phoi_do_thong_minh_multi_agent.md) |
| Documentation index and reading order | [docs/README.md](docs/README.md) |
| Product requirements | [docs/01_product/PRD_MVP.md](docs/01_product/PRD_MVP.md) |
| HTTP API contract | [docs/05_api/API_CONTRACT.md](docs/05_api/API_CONTRACT.md) |
| Data schema | [docs/04_data/DATA_SCHEMA.md](docs/04_data/DATA_SCHEMA.md) |
| Fashion knowledge and scoring | [docs/03_domain/FASHION_KNOWLEDGE_BASE.md](docs/03_domain/FASHION_KNOWLEDGE_BASE.md) |
| Roadmap | [docs/07_implementation/ROADMAP.md](docs/07_implementation/ROADMAP.md) |
| Rules for coding agents | [AGENTS.md](AGENTS.md) |

Historical reviews, audits and live-test reports are kept in [docs/archive/](docs/archive/README.md). They record why decisions were made and are not a source of truth.
