#!/bin/sh
# DESTRUCTIVE restore of a pg_dump custom-format backup into the Compose DB.
#
# Usage: deploy/restore.sh backups/insta-crm-db-YYYYmmddTHHMMSSZ.dump
#
# Safety:
# - refuses while a scraping cycle is active (no half-finished cycle);
# - requires typing RESTORE;
# - stops the API first so no client reconnects and re-locks tables;
# - restores in one transaction, then re-applies grants/triggers;
# - starts the API again only after a successful restore.
#
# If the restore fails, the API stays stopped on purpose: inspect the error,
# fix it, and run `docker compose start backend` yourself.
set -eu

[ $# -eq 1 ] || {
    echo "usage: deploy/restore.sh <insta-crm-db-*.dump>" >&2
    exit 1
}
FILE="$1"
[ -f "$FILE" ] || {
    echo "error: $FILE not found" >&2
    exit 1
}

BASENAME="$(basename "$FILE")"
case "$BASENAME" in
    insta-crm-db-*.dump) ;;
    *)
        echo "error: expected a file named insta-crm-db-*.dump" >&2
        exit 1
        ;;
esac

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Read only POSTGRES_DB from .env; never source the file (passwords may contain
# characters the shell would interpret).
DB="$(sed -n 's/^POSTGRES_DB=//p' .env 2>/dev/null | tail -1 | tr -d '\r')"
DB="${DB:-insta_crm}"
case "$DB" in
    ''|*[!A-Za-z0-9_]*)
        echo "error: POSTGRES_DB must be a simple identifier" >&2
        exit 1
        ;;
esac

command -v docker >/dev/null 2>&1 || {
    echo "error: docker is required" >&2
    exit 1
}

if docker compose ps --status running backend >/dev/null 2>&1; then
    if docker compose exec -T backend curl -fsS http://127.0.0.1:8000/ready 2>/dev/null \
        | grep -q '"cycle_active":true'; then
        echo "error: a scraping cycle is active; wait for it to finish." >&2
        exit 1
    fi
fi

echo "About to REPLACE database '$DB' with $BASENAME."
echo "The API will be stopped during the restore."
printf "Type RESTORE to continue: "
read -r answer || answer=""
[ "$answer" = "RESTORE" ] || {
    echo "Aborted."
    exit 1
}

mkdir -p "$ROOT/backups"
DEST="$ROOT/backups/$BASENAME"
SRC_DIR="$(cd "$(dirname "$FILE")" && pwd)"
if [ "$SRC_DIR/$BASENAME" != "$DEST" ]; then
    cp -f "$FILE" "$DEST"
fi
chmod 600 "$DEST"

echo "[restore] verifying dump integrity"
# The dump is mode 0600 on the host; the db container's postgres user is a
# different UID, so read the file as container root. pg_restore still connects
# to Postgres as insta_migrator via the local socket.
docker compose exec -T -u 0 db pg_restore --list "/backups/$BASENAME" >/dev/null

echo "[restore] stopping the API and the backup sidecar"
docker compose stop backend
# The sidecar is stopped best-effort: it may not exist on an older stack.
# Leaving it running could dump a half-restored state or hold ACCESS SHARE
# locks while objects are dropped/recreated.
docker compose stop backup >/dev/null 2>&1 || true

echo "[restore] terminating remaining database sessions"
docker compose exec -T db psql -U insta_migrator -d postgres \
    -v ON_ERROR_STOP=1 \
    -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity
        WHERE datname = '$DB' AND pid <> pg_backend_pid();" >/dev/null

echo "[restore] restoring $BASENAME"
docker compose exec -T -u 0 db pg_restore -U insta_migrator -d "$DB" \
    --clean --if-exists --no-owner --no-privileges --single-transaction \
    "/backups/$BASENAME"

echo "[restore] applying any newer schema migrations"
docker compose run --rm --no-deps migrate

echo "[restore] re-applying grants and lock triggers"
docker compose run --rm --no-deps db-finalize

echo "[restore] starting the API and the backup sidecar"
docker compose start backend
docker compose start backup >/dev/null 2>&1 || true

echo "[restore] done. Verify /ready and the login page before handing it over."
