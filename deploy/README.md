# Production deployment

`compose.prod.yaml` runs the whole application on one Linux VPS (4 vCPU, 8 GB RAM):

| Service | Role | Exposure |
| :--- | :--- | :--- |
| `caddy` | HTTPS with automatic certificates, security headers, routing | Ports 80 and 443 |
| `web` | Next.js standalone server | Internal |
| `api` | FastAPI, one Uvicorn worker | Internal, through Caddy at `/api/*` |
| `migrate` | Runs `alembic upgrade head`, then exits | Internal |
| `postgres` | PostgreSQL 16 | Internal |
| `minio`, `minio-init` | Private object storage and its buckets | Internal |

The browser talks to one origin. Caddy sends `/api/*` to the API, answers `/api/v1/system/*` with 404, and sends everything else to the frontend.

The stack runs with `APP_ENV=production` and `AUTH_MODE=session`: people sign in with an email and password, and new accounts need an invite code. Daily quotas from `.env.production` cap paid provider work per person and for the whole service. Before inviting the pilot group, set up and test the backups (Phase 2 of `docs/07_implementation/ROADMAP.md`).

## First start

1. Install Docker Engine with the Compose plugin. Allow only ports 22, 80 and 443 in the firewall.
2. Point the domain's DNS `A` record at the VPS.
3. Clone the repository and create the settings file:

   ```sh
   cp .env.production.example .env.production
   ```

   Fill in `SITE_DOMAIN`, the PostgreSQL and MinIO credentials, and the provider keys. Use letters and digits only for `POSTGRES_PASSWORD` (for example `openssl rand -hex 24`), because it is placed in a connection URL.
4. Build and start:

   ```sh
   docker compose --env-file .env.production -f compose.prod.yaml up -d --build
   ```

   `migrate` brings the empty database to the Alembic head before the API starts. Caddy requests the certificate on the first HTTPS request.
5. Download the YOLO-World fallback detector into its volume once:

   ```sh
   docker compose --env-file .env.production -f compose.prod.yaml run --rm api \
     python /app/scripts/download_yolo_world_model.py --output /models/yolov8s-worldv2.onnx
   docker compose --env-file .env.production -f compose.prod.yaml restart api
   ```

   Without the file the Gemini detector runs with no fallback; the API logs a warning.

## Accounts

Create an invite code (printed once; only its hash is stored):

```sh
docker compose --env-file .env.production -f compose.prod.yaml exec api \
  python scripts/create_invite_code.py --max-uses 10 --days 30 --note "pilot group"
```

Give an existing account, such as a demo wardrobe owner, an email and password. The password is read from the terminal and the account's sessions are revoked:

```sh
docker compose --env-file .env.production -f compose.prod.yaml exec api \
  python scripts/set_user_credentials.py --user-id <uuid> --email demo@example.com
```

## Routine operations

| Task | Command (prefix `docker compose --env-file .env.production -f compose.prod.yaml`) |
| :--- | :--- |
| Deploy a new revision | `git pull`, then `up -d --build` |
| Follow logs | `logs -f api web caddy` |
| Status and health | `ps` |
| PostgreSQL shell | `exec postgres psql -U "$POSTGRES_USER" "$POSTGRES_DB"` |

Logs rotate at 10 MB, five files per service. Memory limits: API 3 GB, PostgreSQL and MinIO 1 GB each, frontend 768 MB, Caddy 256 MB.

## Local rehearsal

Set `SITE_DOMAIN=localhost` in `.env.production` and run the same `up -d --build`. Caddy serves `https://localhost` with a certificate from its own local CA, so the browser shows a warning unless that CA is trusted.

## Images

- `backend/Dockerfile`: Python 3.11, non-root user `app`, dependencies from `pyproject.toml` pinned by `backend/constraints.txt` (the versions the backend suite passed with). Regenerate the constraints after any dependency change.
- `frontend/Dockerfile`: Node 22 multi-stage build of the Next.js standalone server, non-root user `node`. `NEXT_PUBLIC_API_URL` defaults to empty, so the browser calls `/api` on the same origin.

Both build from the repository root; each `Dockerfile.dockerignore` limits what enters the build context.
