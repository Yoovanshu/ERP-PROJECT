#!/usr/bin/env bash
# Restore a backup made by docker/backup.sh into a NEW database, check it, and switch to it only when you say so.
#
#   bash docker/restore.sh backups/daily/2026-10-19-0200                      restore into a new database fcb_restore_<date>, check it
#   bash docker/restore.sh backups/daily/2026-10-19-0200 --into fcb_drill     the same, with a name of your choice
#   bash docker/restore.sh backups/daily/2026-10-19-0200 --uploads            also put the uploaded files back (see below)
#   bash docker/restore.sh --switch fcb_restore_2026-10-19                    make that database the live one (stops the site for a minute)
#
# Nothing is ever deleted and nothing live is touched until --switch. A restore, in order:
#   1. the checksums are checked (SHA256SUMS); an encrypted backup is decrypted first with the private key in BACKUP_AGE_IDENTITY (a file) or
#      the gpg key in this server's keyring;
#   2. a new database is made (it refuses a name that exists) and database.dump is loaded into it with pg_restore. On a server that uses the limited
#      database logins the new database belongs to fcb_owner, everything in it is made as fcb_owner, and
#      docker/db-init/10-app-roles.sh is run on it afterwards, so the site's login (fcb_app) has exactly the rights it has on the live database;
#   3. `migrate` brings it up to the version of the program that is installed now (a backup from an older release needs this; a current one does nothing);
#   4. `reapply_erasures` anonymises again everyone in the erasure ledger who the restored database still holds in full: the ledger lives outside
#      the backups, so it remembers people who were anonymised after the backup was made (core/erasure_ledger.py);
#   5. `verify_audit_log` checks the audit chain, and the number of accounts and audit events is printed for you to compare with what you expect.
# --uploads extracts uploads.tar.gz into the media volumes. It only ADDS files: one that already exists is left as it is. Use it after losing the
# volumes, not for the monthly test of a restore (the test needs the database only). It runs before step 4, so the files of an erased person, which
# come back in their old place from the archive, are sealed again by step 4.
# --switch NAME stops pgbouncer, web, worker and jobs, closes the last connections, renames the live database fcb to fcb_before_<time> (KEPT:
# look at it, drop it by hand when you are sure) and NAME to fcb, then starts everything again. Run the restore first, and compare the numbers.
#
# Do the restore into a new name first, always; never over the live database. The audit log refuses to be emptied.
# For tests only: COMPOSE (the docker compose command) and MANAGE (the command that runs manage.py against the restored database, given the name
# in RESTORE_DB) can be overridden.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

COMPOSE="${COMPOSE:-docker compose -f compose.prod.yaml}"
say() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }
fail() { say "FAILED: $*"; exit 1; }
# The administrator login (POSTGRES_USER, fcb): it makes databases, which the two limited logins may not.
sql() { $COMPOSE exec -T db psql -U fcb -d postgres -v ON_ERROR_STOP=1 -tAc "$1"; }
valid_name() { [[ "$1" =~ ^[a-z][a-z0-9_]{0,40}$ ]] || fail "A database name uses lower-case letters, digits and underscores only, starting with a letter (got: $1)."; }

# Runs manage.py inside the web image against the database RESTORE_DB, straight to PostgreSQL (not through PgBouncer, which only knows the live
# database). DIRECT_DATABASE_URL already holds the password; its last part, the database name, is swapped.
manage() {
  if [ -n "${MANAGE:-}" ]; then $MANAGE "$@"; return; fi
  $COMPOSE run --rm --no-deps -T -e RESTORE_DB="$RESTORE_DB" -e RUN_MIGRATIONS=0 web sh -c 'DATABASE_URL="${DIRECT_DATABASE_URL%/*}/$RESTORE_DB" exec python manage.py "$@"' sh "$@"
}

# --- switch ---------------------------------------------------------------------------------------------------------------------------
if [ "${1:-}" = "--switch" ]; then
  NEW="${2:-}"
  [ -n "$NEW" ] || fail "Say which database to switch to: bash docker/restore.sh --switch NAME"
  valid_name "$NEW"
  [ "$(sql "SELECT count(*) FROM pg_database WHERE datname = '$NEW'")" = "1" ] || fail "There is no database called $NEW."
  OLD="fcb_before_$(date +%Y%m%d_%H%M%S)"
  say "Stopping the site (pgbouncer, web, worker, jobs)"
  $COMPOSE stop jobs worker web pgbouncer
  sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('fcb', '$NEW') AND pid <> pg_backend_pid()" > /dev/null
  sql "ALTER DATABASE fcb RENAME TO $OLD"
  sql "ALTER DATABASE $NEW RENAME TO fcb"
  say "The live database is now the restored one. The old one is kept as $OLD (nothing was deleted)."
  $COMPOSE start pgbouncer web worker jobs
  say "The site is starting. Open it, check recent records and one letter PDF."
  exit 0
fi

# --- restore --------------------------------------------------------------------------------------------------------------------------
DIR="${1:-}"
[ -n "$DIR" ] && [ -d "$DIR" ] || fail "Say which backup to restore, for example: bash docker/restore.sh backups/daily/2026-10-19-0200"
shift
RESTORE_DB="fcb_restore_$(basename "$DIR" | cut -c1-10 | tr '-' '_')"
UPLOADS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --into) RESTORE_DB="${2:-}"; shift 2;;
    --uploads) UPLOADS=1; shift;;
    *) fail "Unknown option $1";;
  esac
done
valid_name "$RESTORE_DB"
export RESTORE_DB

WORK=""
if [ -f "$DIR/database.dump" ]; then
  DUMP="$DIR/database.dump"; FILES="$DIR/uploads.tar.gz"
elif [ -f "$DIR/database.dump.age" ] || [ -f "$DIR/database.dump.gpg" ]; then
  WORK="$(mktemp -d)"  # holds the decrypted copies for the length of this run: they are removed at the end
  trap 'rm -rf -- "${WORK:?}"' EXIT
  for part in database.dump uploads.tar.gz; do
    if [ -f "$DIR/$part.age" ]; then
      [ -n "${BACKUP_AGE_IDENTITY:-}" ] && [ -f "$BACKUP_AGE_IDENTITY" ] || fail "This backup is encrypted with age. Set BACKUP_AGE_IDENTITY to the file that holds the private key."
      age -d -i "$BACKUP_AGE_IDENTITY" -o "$WORK/$part" "$DIR/$part.age" || fail "age could not decrypt $part."
    else
      gpg --batch --yes --decrypt -o "$WORK/$part" "$DIR/$part.gpg" || fail "gpg could not decrypt $part."
    fi
  done
  DUMP="$WORK/database.dump"; FILES="$WORK/uploads.tar.gz"
else
  fail "$DIR holds no database.dump (or database.dump.age or .gpg). Is it a backup folder?"
fi

say "1. Checking the checksums"
(cd "$DIR" && sha256sum --check --quiet SHA256SUMS) || fail "A checksum does not match: the backup is damaged or was changed. Try an older one."

say "2. Making the new database $RESTORE_DB and loading the dump"
[ "$(sql "SELECT count(*) FROM pg_database WHERE datname = '$RESTORE_DB'")" = "0" ] || fail "A database called $RESTORE_DB exists already. Choose another name with --into (nothing was changed)."
# With the limited logins in use (fcb_owner exists) the restored database must belong to fcb_owner and so must its tables, or `migrate` (which runs as
# fcb_owner) could not change them. --role makes pg_restore do everything as fcb_owner although the administrator connects.
if [ "$(sql "SELECT count(*) FROM pg_roles WHERE rolname = 'fcb_owner'")" = "1" ]; then
  LIMITED=1; OWNER_NAME=fcb_owner; ROLE_OPTION="--role=fcb_owner"
else
  LIMITED=0; OWNER_NAME=fcb; ROLE_OPTION=""
fi
sql "CREATE DATABASE $RESTORE_DB OWNER $OWNER_NAME" > /dev/null
# shellcheck disable=SC2086  # ROLE_OPTION is empty or one option
$COMPOSE exec -T db pg_restore -U fcb -d "$RESTORE_DB" --no-owner $ROLE_OPTION --exit-on-error < "$DUMP" || fail "pg_restore stopped. The database $RESTORE_DB is incomplete: leave it for the server team to look at, and try another backup."
if [ "$LIMITED" = "1" ]; then
  say "Giving the site's login its rights on $RESTORE_DB (docker/db-init/10-app-roles.sh)"
  $COMPOSE exec -T db bash /docker-entrypoint-initdb.d/10-app-roles.sh "$RESTORE_DB" > /dev/null || fail "The limited logins could not be set up on $RESTORE_DB. Nothing live was changed."
fi

if [ "$UPLOADS" = "1" ]; then
  say "Putting the uploaded files back (existing files are kept)"
  # The archive is sent through standard input, not mounted: a backup is readable only by the user who made it (mode 600), and the web container
  # runs as another user (fcb, uid 1000), so a mounted file would be refused ("Permission denied").
  $COMPOSE run --rm --no-deps -T web tar -C /data --skip-old-files -xzf - < "$FILES"
fi

say "3. Bringing the restored database up to this version of the program"
manage migrate --noinput

say "4. Anonymising again the people in the erasure ledger"
manage reapply_erasures

say "5. Checking the audit log, and the numbers to compare"
manage verify_audit_log || fail "The audit log of the restored database is not intact. Do not switch to it; try an older backup and tell the server team."
$COMPOSE exec -T db psql -U fcb -d "$RESTORE_DB" -tAc "SELECT 'accounts: ' || count(*) FROM core_user"
$COMPOSE exec -T db psql -U fcb -d "$RESTORE_DB" -tAc "SELECT 'audit events: ' || count(*) || ', last id ' || coalesce(max(id), 0) FROM core_auditevent"

say "Done. Nothing live was changed. To make $RESTORE_DB the live database: bash docker/restore.sh --switch $RESTORE_DB"
