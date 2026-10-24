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
BACKUP_UID="${BACKUP_UID:-}"
BACKUP_GID="${BACKUP_GID:-}"
case "$BACKUP_UID" in ''|*[!0-9]*) BACKUP_UID="" ;; esac
case "$BACKUP_GID" in ''|*[!0-9]*) BACKUP_GID="" ;; esac

case "$KEEP_DAYS" in
    ''|*[!0-9]*) KEEP_DAYS=14 ;;
esac
case "$INTERVAL_HOURS" in
    ''|*[!0-9]*) INTERVAL_HOURS=24 ;;
esac
[ "$KEEP_DAYS" -ge 1 ] || KEEP_DAYS=14
[ "$INTERVAL_HOURS" -ge 1 ] || INTERVAL_HOURS=24

mkdir -p "$BACKUP_DIR"

# The Compose sidecar runs as root so it can read 0600 media files owned by
# the app user. Hand the finished files back to the host UID/GID. Native runs
# as a normal user simply skip this.
fix_owner() {
    [ "$(id -u)" = "0" ] || return 0
    [ -n "$BACKUP_UID" ] && [ -n "$BACKUP_GID" ] || return 0
    chown "$BACKUP_UID:$BACKUP_GID" "$1" 2>/dev/null || \
        echo "[backup] WARN: could not chown $1 to $BACKUP_UID:$BACKUP_GID" >&2
}

fix_owner "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR" 2>/dev/null || true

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
    fix_owner "$dump"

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
        fix_owner "$media"
    fi

    # Only after a complete run: delete old files owned by this script, then
    # record success for the healthcheck. A media failure therefore makes the
    # container unhealthy instead of leaving a fresh DB dump that hides it.
    find "$BACKUP_DIR" -maxdepth 1 -type f -name 'insta-crm-*' \
        -mtime +"$KEEP_DAYS" -delete
    printf '%s\n' "$stamp" > "$BACKUP_DIR/.last-success"
    fix_owner "$BACKUP_DIR/.last-success"

    echo "[backup] $(date -u +%Y-%m-%dT%H:%M:%SZ) done: $dump"
}

if [ "${1:-}" = "--loop" ]; then
    while true; do
        backup_once || echo "[backup] backup failed; retrying next interval" >&2
        sleep "$((INTERVAL_HOURS * 3600))"
    done
fi

backup_once
