#!/usr/bin/env bash
# Starts the site on this computer.
#
#   bash scripts/start.sh            run it at http://127.0.0.1:8000  (stop with Control-C)
#   bash scripts/start.sh 8001       use another port
#   bash scripts/start.sh --check    do every check and repair, then stop without starting the site
#
# It runs scripts/setup.sh quietly first, so a folder that was moved or renamed, or a Mac that was reinstalled,
# is put right by itself. Your data is never touched: see scripts/setup.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
# shellcheck source=lib/common.sh
. "$ROOT/scripts/lib/common.sh"

CHECK=0
PORT=8000
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1 ;;
    -h|--help) sed -n '2,9p' "$ROOT/scripts/start.sh"; exit 0 ;;
    ''|*[!0-9]*) echo "Use: bash scripts/start.sh [port] [--check]"; exit 2 ;;
    *) PORT="$arg" ;;
  esac
done

bash "$ROOT/scripts/setup.sh" --quiet
export_mac_libraries

if [ "$CHECK" = 1 ]; then
  echo "Everything is in place in: $ROOT"
  exit 0
fi

echo "Starting the site. Open http://127.0.0.1:$PORT in your browser. Press Control-C here to stop it."
exec "$ROOT/.venv/bin/python" manage.py runserver "127.0.0.1:$PORT"
