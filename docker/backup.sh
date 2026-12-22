#!/usr/bin/env bash
# Backup for the production server: the database, the uploads and a checksum, kept under a written policy.
#
# Run from cron, for example at 2 am (the folder is wherever the project is installed):
#   0 2 * * * cd /opt/fcb-digital-campus && bash docker/backup.sh >> backups/backup.log 2>&1
#
# What one run makes, in backups/daily/<date-time>/:
#   database.dump     pg_dump -Fc (PostgreSQL's compressed custom format; restore it with pg_restore, see docker/restore.sh)
#   uploads.tar.gz    the two upload folders (media and private_media, which also holds the sealed folder)
#   MANIFEST.txt      when it was made and how big each part is. No secrets.
#   SHA256SUMS        a checksum of each part, checked straight after the files are written and again by restore.sh
# On a Sunday the run is also kept under backups/weekly/, on the 1st of a month under backups/monthly/ (hard links, so it costs no extra space).
#
# THE POLICY (each is a setting you can change in .env or in the cron line):
#   KEEP_DAILY=14     daily backups are kept 14 days
#   KEEP_WEEKLY=8     weekly (Sunday) backups are kept 8 weeks
#   KEEP_MONTHLY=12   monthly (the 1st) backups are kept 12 months
# A copy that falls outside its period is MOVED to backups/expired/<kind>/ and nothing is removed. The newest copy of each kind is never expired.
# BACKUP_PRUNE=1 removes such a copy instead of moving it. Whether to prune is the server administrators' decision: a backup holds every person's data
# as it was that night, so how long copies may be kept is a data protection question (DPDP Act 2023), and keeping them for ever is not free of risk.
# Nothing in backups/expired/ is ever touched by this script; whoever decides to purge it does that by hand.
#
# SESSIONS ARE NOT BACKED UP. The database dump leaves out the rows of django_session (the table stays, empty): a session row is a key to somebody's
# signed-in browser, so a stolen or old backup must never be able to sign anyone in. After a restore everybody signs in again, which costs a minute.
#
# ENCRYPTION (optional, off unless you set one of these). A backup holds personal data and is usually copied to another machine.
#   BACKUP_AGE_RECIPIENT=age1...      encrypt with age (https://age-encryption.org): only the owner of the matching private key can open it
#   BACKUP_GPG_RECIPIENT=name@mail    encrypt with gpg for that key in this server's keyring
# Only the PUBLIC key goes on the server. Keep the private key somewhere else (a password manager, a key store): a backup
# nobody can decrypt is no backup. The files become database.dump.age and uploads.tar.gz.age (or .gpg); checksums are of the encrypted files.
# The data is encrypted AS IT IS MADE: pg_dump and tar write straight into age or gpg through a pipe, so the plain dump and the plain archive never exist
# on the server's disk, not even for a moment. The price: an encrypted backup cannot be read back by this script (that needs the private key, which is not
# here), so it checks only that the tools succeeded and the files are not empty. Prove such a backup with a restore drill.
#
# NOT in a backup: .env and the two keys in it (keep them in a password manager), Redis, the logs (journald), and the erasure ledger. The ledger
# lives in its own volume so that a restore cannot roll it back; this script keeps a dated COPY of it in backups/ledger/ whenever it has changed
# Copy the whole backups folder to a second machine every day as well.
#
# The settings are read from the environment first, then from .env in the project folder (cron has almost no environment of its own), then the
# defaults above. For tests only: COMPOSE (the docker compose command), BACKUP_ROOT (the folder), BACKUP_STAMP (the date and time of the run) and
# ENV_FILE (instead of .env) can be overridden.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077  # the backup holds personal data: only the user who runs this may read it

COMPOSE="${COMPOSE:-docker compose -f compose.prod.yaml}"
ROOT="${BACKUP_ROOT:-backups}"
ENV_FILE="${ENV_FILE:-.env}"
# setting NAME DEFAULT: the environment variable NAME, else the line NAME=value in .env (comment and quotes removed), else DEFAULT. Nothing in .env is run.
setting() {
  value="${!1:-}"
  if [ -z "$value" ] && [ -f "$ENV_FILE" ]; then
    value=$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -1 | sed 's/[[:space:]]*#.*$//; s/^"\(.*\)"$/\1/; s/^'"'"'\(.*\)'"'"'$/\1/')
  fi
  echo "${value:-$2}"
}
KEEP_DAILY=$(setting KEEP_DAILY 14)
KEEP_WEEKLY=$(setting KEEP_WEEKLY 8)
KEEP_MONTHLY=$(setting KEEP_MONTHLY 12)
BACKUP_PRUNE=$(setting BACKUP_PRUNE 0)
AGE_RECIPIENT=$(setting BACKUP_AGE_RECIPIENT "")
GPG_RECIPIENT=$(setting BACKUP_GPG_RECIPIENT "")
STAMP="${BACKUP_STAMP:-$(date +%Y-%m-%d-%H%M)}"
TODAY="${STAMP:0:10}"
SHAPE='^[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{4}$'

say() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"; }
fail() { say "FAILED: $*"; exit 1; }

for number in "$KEEP_DAILY" "$KEEP_WEEKLY" "$KEEP_MONTHLY"; do
  case "$number" in ''|*[!0-9]*) fail "KEEP_DAILY, KEEP_WEEKLY and KEEP_MONTHLY must be whole numbers (days, weeks, months).";; esac
done
if [ -n "$AGE_RECIPIENT" ] && [ -n "$GPG_RECIPIENT" ]; then fail "Set BACKUP_AGE_RECIPIENT or BACKUP_GPG_RECIPIENT, not both."; fi
if [ -n "$AGE_RECIPIENT" ] && ! command -v age >/dev/null 2>&1; then fail "BACKUP_AGE_RECIPIENT is set but the age program is not installed (sudo apt install age)."; fi
if [ -n "$GPG_RECIPIENT" ] && ! command -v gpg >/dev/null 2>&1; then fail "BACKUP_GPG_RECIPIENT is set but gpg is not installed (sudo apt install gnupg)."; fi

mkdir -p "$ROOT/daily" "$ROOT/weekly" "$ROOT/monthly" "$ROOT/ledger"

# One backup at a time: a second run that starts while the first is still going stops at once.
exec 9>"$ROOT/.backup.lock"
flock -n 9 || fail "Another backup is running."

DEST="$ROOT/daily/$STAMP"
PARTIAL="$DEST.partial"
[ ! -e "$DEST" ] && [ ! -e "$PARTIAL" ] || fail "A backup named $STAMP already exists. Nothing was changed."
mkdir -p "$PARTIAL"
# emit NAME: copy standard input into the backup folder as NAME, encrypted on the way in when a recipient is set (then the file is NAME.age or NAME.gpg).
# The plain data is never written to a file: it only travels through the pipe.
SUFFIX=""
[ -z "$AGE_RECIPIENT" ] || SUFFIX=".age"
[ -z "$GPG_RECIPIENT" ] || SUFFIX=".gpg"
emit() {
  if [ -n "$AGE_RECIPIENT" ]; then
    age -r "$AGE_RECIPIENT" -o "$PARTIAL/$1.age"
  elif [ -n "$GPG_RECIPIENT" ]; then
    gpg --batch --yes --trust-model always --encrypt --recipient "$GPG_RECIPIENT" -o "$PARTIAL/$1.gpg"
  else
    cat > "$PARTIAL/$1"
  fi
}
DUMP_FILE="database.dump$SUFFIX"
UPLOADS_FILE="uploads.tar.gz$SUFFIX"

say "Backing up the database"
# --exclude-table-data=django_session: the structure of the session table is dumped, its rows are not (see SESSIONS ARE NOT BACKED UP above).
# The login is the database's own administrator (the container's POSTGRES_USER, fcb), never the application's login: it needs to read every table.
$COMPOSE exec -T db pg_dump -U fcb -d fcb -Fc --no-owner --exclude-table-data=django_session | emit database.dump || fail "pg_dump did not finish (or the encryption failed). The unfinished files are in $PARTIAL"
[ -s "$PARTIAL/$DUMP_FILE" ] || fail "The database dump is empty. The unfinished files are in $PARTIAL"
if [ -z "$SUFFIX" ]; then
  $COMPOSE exec -T db pg_restore --list < "$PARTIAL/database.dump" > /dev/null || fail "The database dump cannot be read back. The unfinished files are in $PARTIAL"
fi

say "Backing up the uploaded files"
set +e
$COMPOSE exec -T web tar -C /data -czf - media private_media | emit uploads.tar.gz
codes=("${PIPESTATUS[@]}")
set -e
# tar exits 1 when a file changed while it was read (an upload during the backup): the archive is still good. Anything above 1 is a real failure.
[ "${codes[0]}" -le 1 ] || fail "tar of the uploads failed (exit ${codes[0]}). The unfinished files are in $PARTIAL"
[ "${codes[1]}" -eq 0 ] || fail "The uploads could not be written or encrypted (exit ${codes[1]}). The unfinished files are in $PARTIAL"
[ -s "$PARTIAL/$UPLOADS_FILE" ] || fail "The uploads archive is empty. Is the web container running? The unfinished files are in $PARTIAL"
if [ -z "$SUFFIX" ]; then
  gzip -t "$PARTIAL/uploads.tar.gz" || fail "The uploads archive is damaged. The unfinished files are in $PARTIAL"
fi

cat > "$PARTIAL/MANIFEST.txt" <<MANIFEST
FCB Digital Campus backup $STAMP
$DUMP_FILE    pg_dump -Fc of the database fcb, without the rows of django_session ($(wc -c < "$PARTIAL/$DUMP_FILE") bytes)
$UPLOADS_FILE   media and private_media ($(wc -c < "$PARTIAL/$UPLOADS_FILE") bytes)
Not included: .env and its keys, Redis, the logs, the erasure ledger, signed-in sessions (see docker/backup.sh).
Restore with docker/restore.sh. A restore brings people anonymised after $TODAY back until reapply_erasures runs (restore.sh runs it). Everybody signs in again after a restore.
MANIFEST

(cd "$PARTIAL" && sha256sum -- * > SHA256SUMS.new && mv SHA256SUMS.new SHA256SUMS)
(cd "$PARTIAL" && sha256sum --check --quiet SHA256SUMS) || fail "The checksums do not match what was just written. The files are in $PARTIAL"
mv "$PARTIAL" "$DEST"
say "Saved $DEST ($(du -sh "$DEST" | cut -f1))"

# Weekly (Sunday) and monthly (the 1st) copies are hard links to the same files: no extra space, and each kind is expired on its own.
link() {
  kind=$1
  if [ -e "$ROOT/$kind/$STAMP" ]; then return; fi
  cp -al "$DEST" "$ROOT/$kind/$STAMP" 2>/dev/null || cp -a "$DEST" "$ROOT/$kind/$STAMP"
  say "Also kept as a $kind backup"
}
[ "$(date -d "$TODAY" +%u)" = "7" ] && link weekly
[ "$(date -d "$TODAY" +%d)" = "01" ] && link monthly

# The erasure ledger (account numbers of anonymised people): a dated copy next to the backups, not inside them, when it has changed.
if $COMPOSE exec -T web sh -c 'test -s /data/ledger/erasures.jsonl && cat /data/ledger/erasures.jsonl' > "$ROOT/ledger/.copy.tmp" 2>/dev/null && [ -s "$ROOT/ledger/.copy.tmp" ]; then
  latest=$(ls -1 "$ROOT/ledger" | grep -E '^erasures-.*\.jsonl$' | sort | tail -1 || true)
  if [ -z "$latest" ] || ! cmp -s "$ROOT/ledger/.copy.tmp" "$ROOT/ledger/$latest"; then
    mv "$ROOT/ledger/.copy.tmp" "$ROOT/ledger/erasures-$STAMP.jsonl"
    say "Kept a copy of the erasure ledger"
  else
    rm -f -- "${ROOT:?}/ledger/.copy.tmp"
  fi
else
  rm -f -- "${ROOT:?}/ledger/.copy.tmp"
fi

# Expire what is outside the policy. A copy is outside when its date is on or before the cutoff. The newest of each kind always stays.
expire() {
  kind=$1
  cutoff=$2
  newest=$(ls -1 "$ROOT/$kind" | grep -E "$SHAPE" | sort | tail -1 || true)
  for name in $(ls -1 "$ROOT/$kind" | grep -E "$SHAPE" | sort || true); do
    [ "$name" = "$newest" ] && continue
    day="${name:0:10}"
    if [[ ! "$day" > "$cutoff" ]]; then
      if [ "$BACKUP_PRUNE" = "1" ]; then
        rm -rf -- "${ROOT:?}/$kind/$name"
        say "Removed the $kind backup $name (older than the policy; BACKUP_PRUNE=1)"
      else
        mkdir -p "$ROOT/expired/$kind"
        mv "$ROOT/$kind/$name" "$ROOT/expired/$kind/$name"
        say "Moved the $kind backup $name to $ROOT/expired/$kind/ (older than the policy)"
      fi
    fi
  done
}
expire daily "$(date -d "$TODAY -$KEEP_DAILY days" +%Y-%m-%d)"
expire weekly "$(date -d "$TODAY -$((KEEP_WEEKLY * 7)) days" +%Y-%m-%d)"
expire monthly "$(date -d "$TODAY -$KEEP_MONTHLY months" +%Y-%m-%d)"

say "Done. Copy $ROOT to a second machine too: a backup on the same disk does not survive the disk."
