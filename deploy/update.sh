#!/usr/bin/env bash
# Update the running production stack to a git revision, with a backup first.
#
#   deploy/update.sh            deploy origin/main
#   deploy/update.sh v1.2.0     deploy a tag or commit
#
# Run on the VPS from the repository root (the GitHub "Deploy" workflow calls it over
# SSH). Steps: fetch, back up, check out the revision, rebuild and restart, wait until
# every service is healthy, then check the public site. Any failure stops the script
# with a non-zero exit; the backup taken in step 2 is the way back.
set -euo pipefail

cd "$(dirname "$0")/.."
ENV_FILE=${ENV_FILE:-.env.production}
REVISION=${1:-origin/main}
compose() { docker compose --env-file "$ENV_FILE" -f compose.prod.yaml "$@"; }

[ -f "$ENV_FILE" ] || { echo "$ENV_FILE is missing" >&2; exit 1; }
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "The checkout has local changes; commit or discard them before deploying." >&2
  exit 1
fi

echo "1/5 Fetching"
git fetch --quiet --tags origin
target=$(git rev-parse --verify "$REVISION^{commit}")

echo "2/5 Backing up before the update"
if compose ps --status running --services 2>/dev/null | grep -qx postgres; then
  deploy/backup.sh
else
  echo "    no running database yet; skipping the backup"
fi

echo "3/5 Checking out $(git rev-parse --short "$target")"
git checkout --quiet --detach "$target"

echo "4/5 Building and restarting"
compose up -d --build --wait

echo "5/5 Checking the public site"
domain=$(grep -E '^SITE_DOMAIN=' "$ENV_FILE" | tail -1 | cut -d= -f2-)
curl --fail --silent --show-error --max-time 20 "https://${domain}/api/v1/auth/config" > /dev/null
curl --fail --silent --show-error --max-time 20 --output /dev/null "https://${domain}/welcome"

echo "Deployed $(git rev-parse --short HEAD) to https://${domain}"
