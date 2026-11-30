#!/usr/bin/env bash
# Restore a backup made by deploy/backup.sh into this environment.
#
#   deploy/restore.sh backups/fashion-stylist-<time>.tar [--force]
#
# Meant for a clean environment (a new server, or after `down -v`). It refuses to
# overwrite a database that already has users unless --force is given. Steps:
# verify checksums, start PostgreSQL and MinIO, stop the API, replace the database
# with the dump, write the media back, start the stack (migrate upgrades an older
# backup to the current head), then compare row counts with the manifest.
set -euo pipefail

archive=${1:?usage: deploy/restore.sh <backup.tar> [--force]}
force=${2:-}
archive=$(cd "$(dirname "$archive")" && pwd)/$(basename "$archive")

cd "$(dirname "$0")/.."
ENV_FILE=${ENV_FILE:-.env.production}
compose() { docker compose --env-file "$ENV_FILE" -f compose.prod.yaml "$@"; }

counts() {
  compose exec -T postgres sh -c 'psql -X -q -A -t -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT 'users=' || count(*) FROM users;
SELECT 'wardrobe_items=' || count(*) FROM wardrobe_items;
SELECT 'live_media_assets=' || count(*) FROM media_assets WHERE deleted_at IS NULL;
SELECT 'outfit_recommendations=' || count(*) FROM outfit_recommendations;
SELECT 'ratings=' || count(*) FROM ratings;
SELECT 'wear_logs=' || count(*) FROM wear_logs;
SQL
}

work=$(mktemp -d "${TMPDIR:-/tmp}/stylist-restore.XXXXXX")
trap 'rm -rf "$work"' EXIT
tar -C "$work" -xf "$archive"
(cd "$work" && sha256sum -c --quiet SHA256SUMS)
echo "Checksums verified for $(grep '^created_at=' "$work/manifest.txt")"

compose up -d --wait postgres minio
compose run --rm --no-deps minio-init >/dev/null

# Check before stopping anything, so a refused restore leaves the site running.
existing_users=$(compose exec -T postgres sh -c \
  'psql -X -q -A -t -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT count(*) FROM users"' 2>/dev/null | tr -d '\r' || true)
if [ -n "$existing_users" ] && [ "$existing_users" != "0" ] && [ "$force" != "--force" ]; then
  echo "The database already has $existing_users users. Re-run with --force to replace it." >&2
  exit 1
fi
compose stop api >/dev/null 2>&1 || true

compose exec -T postgres sh -c \
  'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --single-transaction --exit-on-error' \
  < "$work/database.dump"
compose run --rm --no-deps -T api python scripts/media_backup.py import < "$work/media.tar"
compose up -d --wait

counts > "$work/restored.txt"
expected=$(grep -E '^(users|wardrobe_items|live_media_assets|outfit_recommendations|ratings|wear_logs)=' "$work/manifest.txt")
if [ "$expected" != "$(cat "$work/restored.txt")" ]; then
  echo "Row counts differ from the manifest:" >&2
  diff <(echo "$expected") "$work/restored.txt" >&2 || true
  exit 1
fi
echo "Restore complete; row counts match the manifest:"
cat "$work/restored.txt"
