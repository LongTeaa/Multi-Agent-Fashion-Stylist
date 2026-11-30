#!/usr/bin/env bash
# Back up the production database and the private media it references.
#
#   deploy/backup.sh            stop the API briefly so database and media match
#   deploy/backup.sh --online   keep the API running (media may lag the database)
#
# Writes $BACKUP_DIR/fashion-stylist-<UTC time>.tar containing:
#   database.dump  pg_dump custom format
#   media.tar      objects referenced by live media_assets rows (scripts/media_backup.py)
#   manifest.txt   time, Alembic revision and row counts, checked after a restore
#   SHA256SUMS     checksums of the two data files
# Keeps the newest $BACKUP_KEEP archives. Copy them off the server (see deploy/README.md).
set -euo pipefail

cd "$(dirname "$0")/.."
ENV_FILE=${ENV_FILE:-.env.production}
BACKUP_DIR=${BACKUP_DIR:-backups}
BACKUP_KEEP=${BACKUP_KEEP:-14}
ONLINE=0
[ "${1:-}" = "--online" ] && ONLINE=1

compose() { docker compose --env-file "$ENV_FILE" -f compose.prod.yaml "$@"; }

counts() {
  compose exec -T postgres sh -c 'psql -X -q -A -t -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT 'alembic_revision=' || version_num FROM alembic_version;
SELECT 'users=' || count(*) FROM users;
SELECT 'wardrobe_items=' || count(*) FROM wardrobe_items;
SELECT 'live_media_assets=' || count(*) FROM media_assets WHERE deleted_at IS NULL;
SELECT 'outfit_recommendations=' || count(*) FROM outfit_recommendations;
SELECT 'ratings=' || count(*) FROM ratings;
SELECT 'wear_logs=' || count(*) FROM wear_logs;
SQL
}

stamp=$(date -u +%Y%m%dT%H%M%SZ)
work=$(mktemp -d "${TMPDIR:-/tmp}/stylist-backup.XXXXXX")
api_stopped=0
cleanup() {
  rm -rf "$work"
  if [ "$api_stopped" = 1 ]; then compose start api >/dev/null; fi
}
trap cleanup EXIT

mkdir -p "$BACKUP_DIR"
if [ "$ONLINE" = 0 ]; then
  compose stop api >/dev/null
  api_stopped=1
fi

compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner' \
  > "$work/database.dump"
compose run --rm --no-deps -T api python scripts/media_backup.py export > "$work/media.tar"
{
  echo "created_at=$stamp"
  echo "online=$ONLINE"
  counts
} > "$work/manifest.txt"

if [ "$api_stopped" = 1 ]; then
  compose start api >/dev/null
  api_stopped=0
fi

(cd "$work" && sha256sum database.dump media.tar > SHA256SUMS)
archive="$BACKUP_DIR/fashion-stylist-$stamp.tar"
tar -C "$work" -cf "$archive" manifest.txt SHA256SUMS database.dump media.tar
chmod 600 "$archive"

# Retention: keep the newest $BACKUP_KEEP archives.
ls -1t "$BACKUP_DIR"/fashion-stylist-*.tar 2>/dev/null | tail -n +"$((BACKUP_KEEP + 1))" | while read -r old; do
  rm -f -- "$old"
done

echo "$archive"
