#!/bin/sh
# Runs before the web server, the worker or the jobs loop: wait for the database and, when asked, apply migrations.
# (The static files are collected when the image is built, so nothing is collected here and a container writes nothing to its own disk.)
#
# DATABASE_URL points at PgBouncer, the pooler in front of PostgreSQL. `migrate` needs a plain PostgreSQL session (its triggers and table
# locks do not belong in a transaction pool), so it uses DIRECT_DATABASE_URL, which points at PostgreSQL itself. When that is empty (a
# laptop, or a database with no pooler) both are the same address.
set -e

DIRECT_URL="${DIRECT_DATABASE_URL:-$DATABASE_URL}"

if [ -n "$DIRECT_URL" ]; then
  echo "Waiting for the database..."
  DB_WAIT_URL="$DIRECT_URL" python - <<'PY'
import os, sys, time
import dj_database_url, psycopg
cfg = dj_database_url.parse(os.environ["DB_WAIT_URL"])
if cfg["ENGINE"].endswith("postgresql"):
    for attempt in range(60):
        try:
            psycopg.connect(dbname=cfg["NAME"], user=cfg["USER"], password=cfg["PASSWORD"], host=cfg["HOST"], port=cfg["PORT"] or 5432).close()
            break
        except Exception:
            time.sleep(1)
    else:
        sys.exit("The database did not answer within a minute.")
PY
fi

if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
  if [ -n "$DIRECT_URL" ]; then
    DATABASE_URL="$DIRECT_URL" python manage.py migrate --noinput
  else
    python manage.py migrate --noinput
  fi
fi

# Gunicorn 26 reads WEB_CONCURRENCY itself, when it is imported, and stops with "invalid literal for int()" on an empty value (which is what
# .env.example holds: "WEB_CONCURRENCY=" means "use the default"). Drop an empty or non-numeric value here, so docker/gunicorn.conf.py picks the default.
case "${WEB_CONCURRENCY:-}" in
  ''|*[!0-9]*) unset WEB_CONCURRENCY ;;
esac

exec "$@"
