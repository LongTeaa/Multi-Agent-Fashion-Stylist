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

The stack runs with `APP_ENV=production` and `AUTH_MODE=session`: people sign in with an email and password, and new accounts need an invite code. Daily quotas from `.env.production` cap paid provider work per person and for the whole service. Schedule the nightly backup below before inviting the pilot group.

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

## Privacy notice

The public page `/privacy` (`frontend/src/app/privacy/page.tsx`) names the services that receive data (Google Gemini, fal.ai FLUX VTO, Open-Meteo) and the 14-archive backup retention. Update it, and rebuild the `web` image, whenever `VISION_PROVIDER`, `CONTEXT_PROVIDER`, `TRYON_PROVIDER`, `WEATHER_PROVIDER` or `BACKUP_KEEP` changes.

## Email

Account emails (verification and password reset) go through any SMTP provider: set `EMAIL_BACKEND=smtp`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD` and `EMAIL_FROM` in `.env.production`. Port 587 uses `SMTP_STARTTLS=true`; port 465 uses `SMTP_SSL=true` with `SMTP_STARTTLS=false`. Production refuses to start without SMTP. Use a sender address on your own domain and publish the provider's SPF and DKIM records, or messages land in spam.

`REGISTRATION_MODE=invite` keeps sign-up behind invite codes; `open` lets anyone register with a verified email.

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

## Backups

`deploy/backup.sh` writes `backups/fashion-stylist-<UTC time>.tar` (git-ignored) with:

- `database.dump`: `pg_dump` in custom format;
- `media.tar`: every object referenced by a live `media_assets` row, read through the API's storage adapter, with a SHA-256 index (`backend/scripts/media_backup.py`);
- `manifest.txt`: time, Alembic revision and row counts; `SHA256SUMS` for the two data files.

By default it stops the `api` service for the few seconds the dump and media export take, so both describe the same moment; `--online` skips the stop. It fails, and writes no archive, if a referenced object is missing. It keeps the newest `BACKUP_KEEP` archives (default 14).

Run it nightly and copy each archive off the server, since a backup on the same disk does not survive the loss of the VPS:

```cron
30 3 * * * cd /opt/fashion-stylist && deploy/backup.sh >> backups/backup.log 2>&1 && rclone copy backups remote:fashion-stylist-backups --include "*.tar"
```

`rclone` is one option (any S3, Google Drive or SFTP remote); `scp` to another machine also works. The archives contain personal photos and password hashes: keep the remote private.

## Restore

On a clean environment (a new server, or after `down -v`), with `.env.production` in place:

```sh
deploy/restore.sh backups/fashion-stylist-<time>.tar
```

The script verifies the checksums, starts PostgreSQL and MinIO, refuses to continue if the database already has users (pass `--force` to replace them), restores the dump with `pg_restore --clean --single-transaction`, writes the media back, starts the whole stack (`migrate` upgrades an older backup to the current schema) and compares the row counts with the manifest. Sessions in the backup stay valid, so people remain signed in.

## Routine operations

| Task | Command (prefix `docker compose --env-file .env.production -f compose.prod.yaml`) |
| :--- | :--- |
| Deploy a new revision | `git pull`, then `up -d --build` |
| Follow logs | `logs -f api web caddy` |
| Status and health | `ps` |
| PostgreSQL shell | `exec postgres psql -U "$POSTGRES_USER" "$POSTGRES_DB"` |
| Back up now | `deploy/backup.sh` (run from the repository root, not through compose) |

Logs rotate at 10 MB, five files per service. Memory limits: API 3 GB, PostgreSQL and MinIO 1 GB each, frontend 768 MB, Caddy 256 MB.

## Local rehearsal

Set `SITE_DOMAIN=localhost` in `.env.production` and run the same `up -d --build`. Caddy serves `https://localhost` with a certificate from its own local CA, so the browser shows a warning unless that CA is trusted.

## Images

- `backend/Dockerfile`: Python 3.11, non-root user `app`, dependencies from `pyproject.toml` pinned by `backend/constraints.txt` (the versions the backend suite passed with). Regenerate the constraints after any dependency change.
- `frontend/Dockerfile`: Node 22 multi-stage build of the Next.js standalone server, non-root user `node`. `NEXT_PUBLIC_API_URL` defaults to empty, so the browser calls `/api` on the same origin.

Both build from the repository root; each `Dockerfile.dockerignore` limits what enters the build context.
