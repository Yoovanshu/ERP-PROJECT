# Helpers shared by the scripts in this folder. This file is sourced, never run on its own.
# shellcheck shell=bash

# Print a line unless the script was started with --quiet.
say() { [ "${QUIET:-0}" = 1 ] || echo "$@"; }

# SHA-256 of whatever is piped in (macOS has shasum; most Linux machines have sha256sum).
hash_stdin() {
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 | cut -d' ' -f1
  elif command -v sha256sum >/dev/null 2>&1; then sha256sum | cut -d' ' -f1
  else cksum | cut -d' ' -f1
  fi
}

# Is this interpreter a Python this project supports (3.11 to 3.13)?
python_ok() {
  "$1" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] <= (3, 13) else 1)' >/dev/null 2>&1
}

# On a Mac, Homebrew keeps its libraries (Pango, which draws PDF letters) outside the default search path.
export_mac_libraries() {
  [ "$(uname)" = "Darwin" ] || return 0
  local lib
  for lib in /opt/homebrew/lib /usr/local/lib; do
    if [ -d "$lib" ]; then
      case ":${DYLD_FALLBACK_LIBRARY_PATH:-}:" in
        *":$lib:"*) ;;
        *) export DYLD_FALLBACK_LIBRARY_PATH="$lib:${DYLD_FALLBACK_LIBRARY_PATH:-}" ;;
      esac
    fi
  done
}

# A consistent copy of an SQLite database, even if something is using it right now.
#   sqlite_copy FROM TO
sqlite_copy() {
  if command -v sqlite3 >/dev/null 2>&1; then
    local target=${2//\'/\'\'}
    sqlite3 "$1" ".backup '$target'"
  else
    python3 - "$1" "$2" <<'PY'
import sqlite3, sys
source, target = sqlite3.connect(sys.argv[1]), sqlite3.connect(sys.argv[2])
source.backup(target)
target.close()
source.close()
PY
  fi
}

# What to tell someone whose Mac has no suitable Python yet.
python_help() {
  cat <<'EOF'

This project needs Python 3.11, 3.12 or 3.13, and none was found.
On a Mac, in Terminal (each line once; the first needs an internet connection and your Mac password):

  xcode-select --install
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  brew install python@3.12 pango

Then run this script again.
EOF
}
