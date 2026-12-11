#!/usr/bin/env bash
# Copy the Discogs serving database and your collection from this machine to the server
# (docs/deploy-laptop.md, step 3). Run on the PC, from the repo root:
#
#   make push-to-server HOST=you@laptop                 # REMOTE_DIR defaults to ~/deadwax
#   make push-to-server HOST=you@laptop SKIP_COLLECTION=1   # a new Discogs month only
#
# The repo must already be cloned on the server (`make install` done) and the app stopped
# there (`sudo systemctl stop deadwax`): the collection is replaced underneath it.
#
# Copies:
#   1. the serving DB: the file data/db/serving.sqlite points to (DISCOGS_DB to pick
#      another), into data/db/ there, with the serving.sqlite symlink. Resumable: rsync
#      keeps a partial file if the connection drops, so run it again.
#   2. the collection: a Postgres dump restored into the server's Postgres (Docker), or
#      the SQLite file, whichever this machine uses (DEADWAX_DATABASE_URL). Refuses if
#      the server already has records, unless FORCE=1.
#   3. data/photos/ (added to, never deleted from) and data/secret.key (decrypts the
#      Discogs tokens; a different key there is kept unless FORCE=1).
#   4. .env, if the server has none, with DEADWAX_DISCOGS pointed at the copied file.
#      If it has one, only checks DEADWAX_DISCOGS and says what to change.
set -euo pipefail

HOST="${HOST:-${1:-}}"
REMOTE_DIR="${REMOTE_DIR:-${2:-deadwax}}" # relative = in the remote home directory
DATA="${DEADWAX_DATA:-data}"
FORCE="${FORCE:-}"

if [ -z "$HOST" ]; then
  echo "usage: make push-to-server HOST=user@host [REMOTE_DIR=deadwax] [FORCE=1]" >&2
  exit 1
fi
# Run directly (not through make): read the settings the Makefile would export.
if [ -z "${DEADWAX_DATABASE_URL+x}" ] && [ -f .env ]; then
  set -a && . ./.env && set +a
fi

log() { echo "$(date '+%T') push: $*"; }
die() {
  echo "push: $*" >&2
  exit 1
}
on_server() { ssh "$HOST" "cd '$REMOTE_DIR' && $1"; }
RSYNC=(rsync -a --partial --info=progress2)

# --- checks --------------------------------------------------------------------------
log "checking $HOST:$REMOTE_DIR"
ssh "$HOST" true || die "can't ssh to $HOST"
on_server "test -f Makefile" || die "no repo at $HOST:$REMOTE_DIR: clone it there first"
ABS_DIR="$(on_server pwd)"
if on_server "systemctl is-active --quiet deadwax 2>/dev/null"; then
  die "the app is running on $HOST: 'sudo systemctl stop deadwax' there first"
fi

# --- 1. the Discogs serving database -------------------------------------------------
if [ -z "${SKIP_DISCOGS:-}" ]; then
  src="$(readlink -f "${DISCOGS_DB:-$DATA/db/serving.sqlite}")"
  [ -f "$src" ] || die "no Discogs serving DB at ${DISCOGS_DB:-$DATA/db/serving.sqlite} ('make thin')"
  case "$(basename "$src")" in
  discogs_*) die "$src is the full ~50 GB build; copy the serving copy instead ('make thin')" ;;
  esac
  name="$(basename "$src")"
  log "Discogs DB $src ($(du -h "$src" | cut -f1)) -> $HOST:$REMOTE_DIR/$DATA/db/$name"
  on_server "mkdir -p '$DATA/db'"
  "${RSYNC[@]}" "$src" "$HOST:$REMOTE_DIR/$DATA/db/$name"
  on_server "ln -sfn '$name' '$DATA/db/serving.sqlite'"
fi

# --- 2. the collection ---------------------------------------------------------------
if [ -z "${SKIP_COLLECTION:-}" ]; then
  stage="$(mktemp -d)"
  trap 'rm -rf "$stage"' EXIT
  URL="${DEADWAX_DATABASE_URL:-}"
  case "$URL" in
  "")
    log "SQLite collection -> $HOST:$REMOTE_DIR/$DATA/collection.sqlite"
    if on_server "test -s '$DATA/collection.sqlite'" && [ -z "$FORCE" ]; then
      die "the server already has $DATA/collection.sqlite; FORCE=1 replaces it"
    fi
    uv run python - "$DATA/collection.sqlite" "$stage/collection.sqlite" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)  # consistent even if the app is writing
dst.close()
PY
    "${RSYNC[@]}" "$stage/collection.sqlite" "$HOST:$REMOTE_DIR/$DATA/collection.sqlite.tmp"
    on_server "rm -f '$DATA'/collection.sqlite-* && mv '$DATA/collection.sqlite.tmp' '$DATA/collection.sqlite'"
    ;;
  postgres*)
    log "Postgres collection: dumping"
    case "$URL" in
    *:55432/*) docker compose exec -T postgres pg_dump -U deadwax --no-owner deadwax ;;
    *) pg_dump --no-owner "$URL" ;;
    esac | gzip >"$stage/collection.sql.gz"
    "${RSYNC[@]}" "$stage/collection.sql.gz" "$HOST:/tmp/deadwax-collection.sql.gz"
    log "restoring into the server's Postgres (Docker)"
    on_server "FORCE='$FORCE' bash -s" <<'SH'
set -euo pipefail
dump=/tmp/deadwax-collection.sql.gz
trap 'rm -f "$dump"' EXIT
# </dev/null: exec -T reads stdin, which is this script (bash -s), and would swallow it.
pg() { docker compose exec -T postgres "$@" </dev/null; }
docker compose up -d postgres >/dev/null </dev/null
for i in $(seq 1 30); do pg pg_isready -q -U deadwax -d deadwax && break; sleep 1; done
pg pg_isready -q -U deadwax -d deadwax || { echo "Postgres didn't start on the server" >&2; exit 1; }
n=0 # a fresh Postgres has no tables yet (Postgres checks the table exists even in a CASE)
if [ "$(pg psql -U deadwax -tA deadwax -c "SELECT to_regclass('items') IS NOT NULL")" = t ]; then
  n=$(pg psql -U deadwax -tA deadwax -c "SELECT count(*) FROM items")
fi
if [ "$n" != 0 ] && [ -z "$FORCE" ]; then
  echo "the server's Postgres already has $n records; FORCE=1 replaces them" >&2
  exit 1
fi
pg dropdb -U deadwax deadwax
pg createdb -U deadwax deadwax
gunzip -c "$dump" | docker compose exec -T postgres psql -q -v ON_ERROR_STOP=1 -U deadwax deadwax >/dev/null
echo "restored $(pg psql -U deadwax -tA deadwax -c 'SELECT count(*) FROM items WHERE deleted_at IS NULL') records"
SH
    ;;
  *) die "don't know how to copy DEADWAX_DATABASE_URL=$URL" ;;
  esac

  log "photos -> $HOST:$REMOTE_DIR/$DATA/photos"
  on_server "mkdir -p '$DATA/photos'"
  "${RSYNC[@]}" "$DATA/photos/" "$HOST:$REMOTE_DIR/$DATA/photos/"

  if [ -f "$DATA/secret.key" ]; then
    if on_server "test -f '$DATA/secret.key'" && [ -z "$FORCE" ] &&
      ! ssh "$HOST" "cat '$REMOTE_DIR/$DATA/secret.key'" | cmp -s - "$DATA/secret.key"; then
      log "the server has a different secret.key: kept (FORCE=1 replaces it; without this" \
        "machine's key, connect Discogs again there)"
    else
      log "secret.key -> server"
      rsync -a --chmod=F600 "$DATA/secret.key" "$HOST:$REMOTE_DIR/$DATA/secret.key"
    fi
  fi
fi

# --- 3. settings ---------------------------------------------------------------------
want="$ABS_DIR/$DATA/db/serving.sqlite"
if on_server "test -f .env"; then
  have="$(on_server "sed -n 's/^DEADWAX_DISCOGS=//p' .env")"
  if [ "$have" != "$want" ]; then
    log "the server's .env has DEADWAX_DISCOGS=${have:-(unset)}; set it to $want"
  fi
  have_db="$(on_server "sed -n 's/^DEADWAX_DATABASE_URL=//p' .env")"
  if [ -z "${SKIP_COLLECTION:-}" ] && [ "$have_db" != "${DEADWAX_DATABASE_URL:-}" ]; then
    log "the server's .env has DEADWAX_DATABASE_URL=${have_db:-(unset)}, this machine" \
      "${DEADWAX_DATABASE_URL:-(unset)}: set it the same, or the copied collection isn't used"
  fi
elif [ -f .env ]; then
  log ".env -> server (DEADWAX_DISCOGS=$want)"
  sed -e "/^DEADWAX_DISCOGS=/d" .env | { cat; echo "DEADWAX_DISCOGS=$want"; } |
    ssh "$HOST" "umask 077 && cat > '$REMOTE_DIR/.env'"
fi

log "done. On the server: sudo systemctl start deadwax (or make install-service the first time)"
