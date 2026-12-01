#!/usr/bin/env bash
# Package the local development data (database and images) for the server.
#
#   deploy/package_local_data.sh
#
# Reads DATABASE_URL and the object storage settings from .env, as the app does, so
# it works with the SQLite file and the local image folder. Writes
# backups/fashion-stylist-local-<UTC time>.tar in the format of deploy/backup.sh:
# copy it to the server and load it with deploy/restore.sh. Needs Docker for a
# throwaway PostgreSQL 16 that turns the data into a pg_dump.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT=$(pwd)
BACKUP_DIR=${BACKUP_DIR:-backups}
PYTHON=${PYTHON:-backend/.venv/Scripts/python.exe}
[ -x "$PYTHON" ] || PYTHON=backend/.venv/bin/python
CONTAINER=stylist-package-$$
PASSWORD=$("$PYTHON" -c "import secrets; print(secrets.token_hex(16))")
PORT=${PACKAGE_PG_PORT:-55433}
work=$(mktemp -d "${TMPDIR:-/tmp}/stylist-package.XXXXXX")
cleanup() {
  rm -rf "$work"
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "1/5 Starting a temporary PostgreSQL"
docker run -d --name "$CONTAINER" -e POSTGRES_USER=stylist -e POSTGRES_PASSWORD="$PASSWORD" \
  -e POSTGRES_DB=fashion_stylist -p "127.0.0.1:$PORT:5432" postgres:16.15-bookworm >/dev/null
for _ in $(seq 1 60); do
  docker exec "$CONTAINER" pg_isready -U stylist -d fashion_stylist >/dev/null 2>&1 && break
  sleep 1
done
TARGET="postgresql+psycopg://stylist:$PASSWORD@127.0.0.1:$PORT/fashion_stylist"
SOURCE=$(cd backend && "$ROOT/$PYTHON" -c "from app.core.config import get_settings; print(get_settings().database_url)")

echo "2/5 Copying the database into it"
(cd backend && DATABASE_URL="$TARGET" "$ROOT/$PYTHON" -m alembic upgrade head >/dev/null 2>&1)
(cd backend && "$ROOT/$PYTHON" scripts/copy_database.py --source "$SOURCE" --target "$TARGET" | tail -1)

echo "3/5 Dumping it"
docker exec "$CONTAINER" pg_dump -U stylist -d fashion_stylist --format=custom --no-owner > "$work/database.dump"

echo "4/5 Exporting the images the database references"
(cd backend && "$ROOT/$PYTHON" scripts/media_backup.py export > "$work/media.tar")

echo "5/5 Writing the archive"
{
  echo "created_at=$(date -u +%Y%m%dT%H%M%SZ)"
  echo "online=0"
  echo "source=local"
  docker exec -i "$CONTAINER" psql -X -q -A -t -v ON_ERROR_STOP=1 -U stylist -d fashion_stylist <<'SQL'
SELECT 'alembic_revision=' || version_num FROM alembic_version;
SELECT 'users=' || count(*) FROM users;
SELECT 'wardrobe_items=' || count(*) FROM wardrobe_items;
SELECT 'live_media_assets=' || count(*) FROM media_assets WHERE deleted_at IS NULL;
SELECT 'outfit_recommendations=' || count(*) FROM outfit_recommendations;
SELECT 'ratings=' || count(*) FROM ratings;
SELECT 'wear_logs=' || count(*) FROM wear_logs;
SQL
} | tr -d '\r' > "$work/manifest.txt"
(cd "$work" && sha256sum database.dump media.tar > SHA256SUMS)
mkdir -p "$BACKUP_DIR"
archive="$BACKUP_DIR/fashion-stylist-local-$(date -u +%Y%m%dT%H%M%SZ).tar"
tar -C "$work" -cf "$archive" manifest.txt SHA256SUMS database.dump media.tar
chmod 600 "$archive"
cat "$work/manifest.txt"
echo "$archive"
