#!/usr/bin/env bash
# Back up what can't be rebuilt: the collection database, the photos, and the keys.
# The Discogs database isn't backed up: `make build` / `make thin` remake it from the dump.
#
#   make backup                         # reads .env; or run this from the repo root
#
# Settings (.env or the environment):
#   BACKUP_DEST       where copies go: a directory (an external drive, a mounted share)
#                     or an rsync-over-ssh target, user@host:/path. Required: a copy on
#                     the same disk as the app isn't a backup.
#   BACKUP_KEEP_DAYS  database dumps older than this are deleted (default 14). Photos
#                     are a mirror: a photo removed here (account deletion) goes there too.
#
# Layout at BACKUP_DEST:
#   db/collection-YYYYMMDD-HHMM.sql.gz     (Postgres)  or  .sqlite.gz  (SQLite)
#   photos/                                 mirror of data/photos (group photos included)
#   keys/secret.key, keys/env               decrypts stored Discogs tokens; the settings
#
# Restore: docs/deploy-laptop.md, "Restoring".
set -euo pipefail

DATA="${DEADWAX_DATA:-data}"
STAGE="$DATA/backup" # dumps are made here first, then copied (gitignored with data/)
KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
STAMP="$(date +%Y%m%d-%H%M)"

log() { echo "$(date '+%F %T') backup: $*"; }

mkdir -p "$STAGE"
umask 077 # dumps and keys: readable by this user only

# --- 1. the collection database (a consistent copy while the app runs) ---------------
URL="${DEADWAX_DATABASE_URL:-}"
case "$URL" in
"")
  out="$STAGE/collection-$STAMP.sqlite"
  log "SQLite $DATA/collection.sqlite -> $out.gz"
  # The online backup API: safe while the app is writing (a plain cp isn't).
  uv run python - "$DATA/collection.sqlite" "$out.tmp" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
PY
  gzip -c "$out.tmp" >"$out.gz.tmp" && rm "$out.tmp"
  mv "$out.gz.tmp" "$out.gz"
  ;;
*:55432/*)
  out="$STAGE/collection-$STAMP.sql.gz"
  log "Postgres (docker compose) -> $out"
  docker compose exec -T postgres pg_dump -U deadwax --no-owner deadwax | gzip >"$out.tmp"
  mv "$out.tmp" "$out"
  ;;
postgres*)
  out="$STAGE/collection-$STAMP.sql.gz"
  log "Postgres -> $out"
  pg_dump --no-owner "$URL" | gzip >"$out.tmp"
  mv "$out.tmp" "$out"
  ;;
*)
  log "don't know how to back up DEADWAX_DATABASE_URL=$URL" >&2
  exit 1
  ;;
esac

# Keep the last KEEP_DAYS days of dumps (only ours: other files in data/backup stay).
find "$STAGE" -maxdepth 1 -name 'collection-*' -mtime +"$KEEP_DAYS" -print -delete

# --- 2. copy off the machine ----------------------------------------------------------
DEST="${BACKUP_DEST:-}"
if [ -z "$DEST" ]; then
  log "BACKUP_DEST is not set: the dump is only in $STAGE, on this disk. Set it in .env." >&2
  exit 2
fi

case "$DEST" in
*:*) remote=1 ;; # user@host:/path
*) remote= ;;
esac
if [ -n "$remote" ]; then
  host="${DEST%%:*}" path="${DEST#*:}"
  ssh "$host" "mkdir -p '$path/db' '$path/photos' '$path/keys'"
else
  mkdir -p "$DEST/db" "$DEST/photos" "$DEST/keys"
fi

log "dumps -> $DEST/db"
rsync -a --delete --include='collection-*' --exclude='*' "$STAGE/" "$DEST/db/"

log "photos -> $DEST/photos"
rsync -a --delete "$DATA/photos/" "$DEST/photos/"

log "keys -> $DEST/keys"
keys=()
[ -f "$DATA/secret.key" ] && keys+=("$DATA/secret.key")
[ -f .env ] && cp .env "$STAGE/env" && keys+=("$STAGE/env")
if [ ${#keys[@]} -gt 0 ]; then
  rsync -a "${keys[@]}" "$DEST/keys/"
fi
rm -f "$STAGE/env"

log "done"
