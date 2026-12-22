#!/usr/bin/env bash
# Gets this folder working, wherever it is and whatever happened to it (macOS or Linux).
#
#   bash scripts/setup.sh            first install; or repair after the folder was moved, renamed or copied from
#                                    another computer; or after reinstalling the Mac
#   bash scripts/setup.sh --fresh    the same, but start from an empty database (the old one is renamed, never deleted)
#   bash scripts/setup.sh --quiet    say only what matters (scripts/start.sh uses this)
#
# Exit codes: 0 fine, 3 no suitable Python on this computer, anything else a failure (the message above it says what).
# Safe to run at any time. It changes only what is out of place and deletes nothing: a broken .venv is renamed
# to .venv.old-<date>, a database is never touched except to add missing tables (after a safety copy).
# Then start the site with:  bash scripts/start.sh
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
# shellcheck source=lib/common.sh
. "$ROOT/scripts/lib/common.sh"

FRESH=0
QUIET=0
for arg in "$@"; do
  case "$arg" in
    --fresh) FRESH=1 ;;
    --quiet) QUIET=1 ;;
    -h|--help) sed -n '2,12p' "$ROOT/scripts/setup.sh"; exit 0 ;;
    *) echo "Unknown option: $arg (see: bash scripts/setup.sh --help)"; exit 2 ;;
  esac
done

VENV="$ROOT/.venv"
STAMP=$(date +%Y%m%d-%H%M%S)

# --- 1. The Python environment (.venv) ----------------------------------------------------------------------
# A .venv only works with the Python it was made from. After a Mac reinstall that Python is gone, so the old
# .venv is set aside (kept, never deleted) and a fresh one is made.
venv_works() { [ -x "$VENV/bin/python" ] && python_ok "$VENV/bin/python"; }

if [ -e "$VENV" ] && ! venv_works; then
  say "The Python environment in this folder (.venv) cannot run here. Setting it aside as .venv.old-$STAMP and making a new one."
  mv "$VENV" "$ROOT/.venv.old-$STAMP"
fi

NEW_VENV=0
if [ ! -e "$VENV" ]; then
  PY=${PYTHON:-}
  if [ -z "$PY" ]; then
    for candidate in python3.12 python3.13 python3.11 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 python3; do
      if command -v "$candidate" >/dev/null 2>&1 && python_ok "$candidate"; then PY=$(command -v "$candidate"); break; fi
    done
  fi
  if [ -z "$PY" ] || ! python_ok "$PY"; then
    echo "No suitable Python found (this project is tested with Python 3.11 to 3.13)."
    python_help
    exit 3   # 3 means "Python is missing"
  fi
  say "Using $("$PY" --version) ($PY)"
  "$PY" -m venv "$VENV"
  NEW_VENV=1
fi
PYV="$VENV/bin/python"

# Make the environment independent of where this folder is (so moving or renaming it later breaks nothing).
"$PYV" "$ROOT/scripts/lib/relocatable_venv.py" "$VENV" --quiet

# --- 2. Packages ---------------------------------------------------------------------------------------------
# requirements.lock holds the exact versions this project was tested with; installing "constrained" by it means a
# rebuild gets the same versions as before, not newer ones.
export_mac_libraries
WANT=$(cat requirements.txt requirements.lock 2>/dev/null | hash_stdin)
HAVE=$(cat "$VENV/.fcb-requirements-stamp" 2>/dev/null || true)
if [ "$NEW_VENV" = 1 ] || [ "$WANT" != "$HAVE" ] || ! "$PYV" -c "import django, wagtail" >/dev/null 2>&1; then
  say "Installing packages (needs an internet connection; a minute or two the first time)..."
  "$PYV" -m pip install --quiet --upgrade pip
  if [ -f requirements.lock ] && "$PYV" -m pip install --quiet -r requirements.txt -c requirements.lock; then
    :
  else
    [ ! -f requirements.lock ] || echo "Note: the tested package versions (requirements.lock) could not be used, so the newest allowed ones were installed."
    "$PYV" -m pip install --quiet -r requirements.txt
  fi
  echo "$WANT" > "$VENV/.fcb-requirements-stamp"
  "$PYV" "$ROOT/scripts/lib/relocatable_venv.py" "$VENV" --quiet   # the packages just installed brought new commands
fi

if [ "$(uname)" = "Darwin" ] && [ ! -e /opt/homebrew/lib/libpango-1.0.dylib ] && [ ! -e /usr/local/lib/libpango-1.0.dylib ]; then
  echo "Note: PDF letters need Pango. Install it once with:  brew install pango"
fi

# --- 3. The database -----------------------------------------------------------------------------------------
if [ "$FRESH" = 1 ] && [ -f db.sqlite3 ]; then
  mv db.sqlite3 "db.sqlite3.old-$STAMP"
  say "Old database kept as db.sqlite3.old-$STAMP"
fi

# New tables are only ever added, but a copy first costs nothing: if the code is newer than the database, keep the
# database as it was before it changes.
if [ -z "${DATABASE_URL:-}" ] && [ -s db.sqlite3 ] && ! "$PYV" manage.py migrate --check >/dev/null 2>&1; then
  mkdir -p "backups/before-migrate-$STAMP"
  sqlite_copy db.sqlite3 "backups/before-migrate-$STAMP/db.sqlite3"
  say "The database needs new tables. A copy of it as it was is in backups/before-migrate-$STAMP/"
fi
"$PYV" manage.py migrate --noinput -v 0

# Demo people and classes only go into an empty database. A database that already has people (your real data,
# or a restored copy) is never given demo accounts.
HAS_PEOPLE=$("$PYV" "$ROOT/scripts/lib/has_people.py")
if [ "$HAS_PEOPLE" = "no" ]; then
  "$PYV" manage.py seed_demo
else
  say "The database already has people in it, so no demo data was added. (To add newer demo data by hand: python manage.py seed_demo)"
fi

if [ "$QUIET" = 1 ]; then
  "$PYV" manage.py check >/dev/null
else
  "$PYV" manage.py check
  echo
  echo "Ready. Start the site with:"
  echo "  bash scripts/start.sh"
  echo "Then open http://127.0.0.1:8000  (demo password: fcb-demo-2026)"
fi
