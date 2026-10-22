#!/bin/sh
# Postgres + media backup for the Compose stack.
#
# Runs inside the `backup` sidecar (postgres:16-alpine already ships pg_dump)
# or directly on a host with the libpq tools installed.
#
# Required env: PGHOST, PGUSER, PGDATABASE, PGPASSWORD (unless peer auth).
# Optional: BACKUP_DIR (/backups), BACKUP_KEEP_DAYS (14),
#           BACKUP_INTERVAL_HOURS (24), MEDIA_DIR (/media).
#
# Usage:
#   backup.sh          one backup, then exit
#   backup.sh --loop   backup every BACKUP_INTERVAL_HOURS (sidecar mode)
#
# Design notes:
# - umask 077: dumps contain password hashes and private messages.
# - A dump is integrity-checked with `pg_restore --list` before retention
#   runs, so a truncated file is not mistaken for a good backup.
# - Retention only touches files matching our own prefix.
set -eu

umask 077

: "${PGHOST:?PGHOST is required}"
: "${PGUSER:?PGUSER is required}"
: "${PGDATABASE:?PGDATABASE is required}"

BACKUP_DIR="${BACKUP_DIR:-/backups}"
MEDIA_DIR="${MEDIA_DIR:-/media}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
INTERVAL_HOURS="${BACKUP_INTERVAL_HOURS:-24}"

case "$KEEP_DAYS" in
    ''|*[!0-9]*) KEEP_DAYS=14 ;;
esac
case "$INTERVAL_HOURS" in
    ''|*[!0-9]*) INTERVAL_HOURS=24 ;;
esac
[ "$KEEP_DAYS" -ge 1 ] || KEEP_DAYS=14
[ "$INTERVAL_HOURS" -ge 1 ] || INTERVAL_HOURS=24

mkdir -p "$BACKUP_DIR"

backup_once() {
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    dump="$BACKUP_DIR/insta-crm-db-$stamp.dump"
    media="$BACKUP_DIR/insta-crm-media-$stamp.tar.gz"

    echo "[backup] $(date -u +%Y-%m-%dT%H:%M:%SZ) dumping database $PGDATABASE"
    if ! pg_dump --format=custom --no-owner --no-privileges --file="$dump"; then
        echo "[backup] ERROR: pg_dump failed" >&2
        rm -f "$dump"
        return 1
    fi
    if ! pg_restore --list "$dump" >/dev/null; then
        echo "[backup] ERROR: dump failed integrity check" >&2
        rm -f "$dump"
        return 1
    fi

    # Media is optional: a fresh install may not have avatars/screenshots yet.
    if [ -d "$MEDIA_DIR" ] && [ -n "$(ls -A "$MEDIA_DIR" 2>/dev/null)" ]; then
        echo "[backup] archiving media from $MEDIA_DIR"
        if ! tar -czf "$media" -C "$MEDIA_DIR" .; then
            echo "[backup] ERROR: media archive failed" >&2
            rm -f "$media"
            return 1
        fi
        if ! tar -tzf "$media" >/dev/null; then
            echo "[backup] ERROR: media archive failed integrity check" >&2
            rm -f "$media"
            return 1
        fi
    fi

    # Only after a complete run: delete old files owned by this script.
    find "$BACKUP_DIR" -maxdepth 1 -type f -name 'insta-crm-*' \
        -mtime +"$KEEP_DAYS" -delete

    echo "[backup] $(date -u +%Y-%m-%dT%H:%M:%SZ) done: $dump"
}

if [ "${1:-}" = "--loop" ]; then
    while true; do
        backup_once || echo "[backup] backup failed; retrying next interval" >&2
        sleep "$((INTERVAL_HOURS * 3600))"
    done
fi

backup_once
