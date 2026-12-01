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

   Without the file the Gemini detector runs with no fallback; the API logs a warning at startup.

   The API also refuses to start when a configured provider cannot work, such as a missing API key or a context provider without a model, so a wrong `.env.production` fails at `up` rather than on the first request.

## Starting with the demo data

Production can start empty or with the wardrobes used during development. To carry the local data over, run on the development machine (Docker needed):

```sh
deploy/package_local_data.sh
```

It reads `DATABASE_URL` and the storage settings from `.env`, copies the database into a throwaway PostgreSQL 16, and writes `backups/fashion-stylist-local-<UTC time>.tar` in the backup format below, with `source=local` in its manifest. Copy the archive to the server (`scp`), then, before inviting anyone, load it with `deploy/restore.sh` (see "Restore") and give the demo accounts an email and password with `set_user_credentials.py` (see "Accounts"). The archive holds personal photos: delete the local copy once the server has it.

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

Give an existing account, such as a demo wardrobe owner, an email and password. The password is read from the terminal twice and must match, and the account's sessions are revoked:

```sh
docker compose --env-file .env.production -f compose.prod.yaml exec api \
  python scripts/set_user_credentials.py --user-id <uuid> --email demo@example.com
```

Delete an account that cannot sign in, such as development test data that came with a restore. The script prints what the account holds and asks for its id again; it removes the account's images first and deletes no row if any image cannot be removed. People delete their own account from the account page instead.

```sh
docker compose --env-file .env.production -f compose.prod.yaml exec api \
  python scripts/delete_user.py --user-id <uuid>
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
| Deploy a new revision | `deploy/update.sh [revision]` (see "Continuous deployment") |
| Follow logs | `logs -f api web caddy` |
| Status and health | `ps` |
| PostgreSQL shell | `exec postgres psql -U "$POSTGRES_USER" "$POSTGRES_DB"` |
| Back up now | `deploy/backup.sh` (run from the repository root, not through compose) |

Logs rotate at 10 MB, five files per service. Memory limits: API 3 GB, PostgreSQL and MinIO 1 GB each, frontend 768 MB, Caddy 256 MB.

## Continuous integration and deployment

`.github/workflows/ci.yml` runs on every push to `main` and every pull request: the backend suite on SQLite and on PostgreSQL 16, the frontend lint, tests, type check and build, the documentation check, and a build of both images with the compose files validated.

`.github/workflows/deploy.yml` deploys by hand from the Actions tab ("Run workflow", with a branch, tag or commit). It connects over SSH and runs `deploy/update.sh` on the server, which refuses a checkout with local changes, fetches, takes a backup if the database is running, checks out the revision, runs `up -d --build --wait`, and fails unless `https://$SITE_DOMAIN/api/v1/auth/config` and `/welcome` answer. Run CI on the revision first; a failed update is undone by deploying the previous revision, or by restoring the backup it took when a migration went wrong.

Set it up once:

1. On the server, create a deploy user in the `docker` group that owns the repository checkout, and add a dedicated SSH public key to its `~/.ssh/authorized_keys`.
2. In the GitHub repository, create the environment `production` (Settings, Environments). Adding yourself as a required reviewer makes every deployment wait for approval.
3. Add these environment secrets:

| Secret | Value |
| :--- | :--- |
| `DEPLOY_HOST` | Server address |
| `DEPLOY_USER` | The deploy user |
| `DEPLOY_SSH_KEY` | The private key matching step 1 |
| `DEPLOY_KNOWN_HOSTS` | Output of `ssh-keyscan -t ed25519 <host>`, checked against the server's own fingerprint |
| `DEPLOY_PATH` | Absolute path of the checkout, for example `/opt/fashion-stylist` |

Until all five exist the workflow only reports that deployment is not configured.

## Local rehearsal

Set `SITE_DOMAIN=localhost` in `.env.production` and run the same `up -d --build`. Caddy serves `https://localhost` with a certificate from its own local CA, so the browser shows a warning unless that CA is trusted.

To see the account emails, add `deploy/compose.rehearsal.yaml`. It starts a Mailpit test inbox and points the API's SMTP settings at it; open `http://127.0.0.1:8025` to read the messages:

```sh
docker compose --env-file .env.production -f compose.prod.yaml -f deploy/compose.rehearsal.yaml up -d --build
```

`deploy/restore.sh` starts the stack from `compose.prod.yaml` alone; run the command above again after a restore to point the API back at Mailpit.

## Images

- `backend/Dockerfile`: Python 3.11, non-root user `app`, dependencies from `pyproject.toml` pinned by `backend/constraints.txt` (the versions the backend suite passed with). Regenerate the constraints after any dependency change.
- `frontend/Dockerfile`: Node 22 multi-stage build of the Next.js standalone server, non-root user `node`. `NEXT_PUBLIC_API_URL` defaults to empty, so the browser calls `/api` on the same origin.

Both build from the repository root; each `Dockerfile.dockerignore` limits what enters the build context.
