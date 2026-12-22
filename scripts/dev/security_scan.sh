#!/usr/bin/env bash
cd "$(dirname "$0")/../.." || exit 2
# Security scan: known weaknesses in the pinned packages (pip-audit) and risky patterns in our own code (bandit).
#
#   bash scripts/dev/security_scan.sh
#
# Exit code 0 means nothing was found, 1 means something needs a look, 2 means a tool is missing.
# Needs the development tools (requirements-dev.txt) and an internet connection: pip-audit asks pypi.org about each package.
#
# To use another Python than the project's own, set PYTHON, for example: PYTHON=python3 bash scripts/dev/security_scan.sh
PY="${PYTHON:-.venv/bin/python}"

if ! "$PY" -c "import pip_audit, bandit" 2>/dev/null; then
  echo "pip-audit or bandit is not installed. Run: $PY -m pip install -r requirements-dev.txt" >&2
  exit 2
fi

status=0

echo "== 1. Known weaknesses in the packages pinned in requirements.lock (pip-audit)"
# Skips only the weaknesses listed, with a reason and an end date, in scripts/dev/audit_exceptions.py. Unquoted on purpose: it is several words.
"$PY" -m pip_audit -r requirements.lock --progress-spinner off $("$PY" scripts/dev/audit_exceptions.py) || status=1

echo
echo "== 2. Risky patterns in our own code (bandit, medium and high severity; tests and migrations are left out)"
"$PY" -m bandit -q -r core config portals ui modules -x '*/tests/*,*/migrations/*' -ll || status=1

echo
if [ "$status" -eq 0 ]; then
  echo "Security scan: nothing found."
else
  echo "Security scan: something was found, see above."
fi
exit "$status"
