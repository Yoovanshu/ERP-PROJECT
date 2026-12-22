#!/bin/bash
# The two limited database logins. Runs in the db container in two ways:
#   * by itself, once, the first time PostgreSQL starts on an empty data folder (the postgres image runs every file in /docker-entrypoint-initdb.d/);
#   * by hand, on a server that already holds data:
#       docker compose -f compose.prod.yaml exec -T db bash /docker-entrypoint-initdb.d/10-app-roles.sh [DATABASE]
#     and by docker/restore.sh for the database it has just restored. DATABASE defaults to the one the container was made with (POSTGRES_DB).
#
# What it makes, in the database (nothing is dropped, nothing is deleted, and it is safe to run again):
#   fcb_owner   owns the tables. Used only by `migrate` (DIRECT_DATABASE_URL), which makes and changes tables. Not a superuser.
#   fcb_app     what the running site (web, worker, jobs, through PgBouncer) logs in as. It can read and write rows and use the number sequences, and nothing
#               else: it cannot make, change or drop a table, switch a trigger off, or read another database. On the audit log (core_auditevent) it can only
#               read and add rows, not change, delete or empty it, whatever a flaw in the application tried.
# Both passwords come from the container's environment (FCB_OWNER_PASSWORD, FCB_APP_PASSWORD, set from .env by compose.prod.yaml). If either is empty this
# does nothing and the application keeps using the administrator login (POSTGRES_USER), as before: so existing servers are not changed by an update.
# The administrator login (POSTGRES_USER, fcb) still exists. Only the backup, the restore and a person at a console use it.
set -euo pipefail

if [ -z "${FCB_OWNER_PASSWORD:-}" ] || [ -z "${FCB_APP_PASSWORD:-}" ]; then
  echo "app-roles: FCB_OWNER_PASSWORD and FCB_APP_PASSWORD are not both set, so no limited logins are made. The site keeps using ${POSTGRES_USER:-the administrator}."
  exit 0
fi
case "$FCB_OWNER_PASSWORD$FCB_APP_PASSWORD" in
  *change-me*) echo "app-roles: a password is still the placeholder from .env.example. Nothing was changed."; exit 1;;
esac

DB="${1:-${POSTGRES_DB:-fcb}}"
psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname "$DB" <<'SQL'
\getenv owner_pw FCB_OWNER_PASSWORD
\getenv app_pw FCB_APP_PASSWORD

-- The two logins. Neither may make databases or roles, and neither is a superuser. A second run only sets the passwords again.
SELECT 'CREATE ROLE fcb_owner LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fcb_owner') \gexec
SELECT 'CREATE ROLE fcb_app LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fcb_app') \gexec
ALTER ROLE fcb_owner LOGIN PASSWORD :'owner_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE fcb_app LOGIN PASSWORD :'app_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

-- Whoever may connect: the two logins and the administrator, nobody else (PostgreSQL lets everyone connect unless told not to).
SELECT format('ALTER DATABASE %I OWNER TO fcb_owner', current_database()) \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO fcb_owner, fcb_app', current_database()) \gexec

-- The hall booking rule needs the btree_gist extension. Made here, by the administrator, so that `migrate` (not a superuser) only finds it there.
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- The tables (none on a new server; all of them on one that already holds data) belong to fcb_owner, so `migrate` can change them.
-- ALTER TABLE ... OWNER also moves the table's indexes and its number sequences. Functions (the audit log's guard) move too.
DO $$
DECLARE item record;
BEGIN
  FOR item IN
    SELECT format('ALTER TABLE %I.%I OWNER TO fcb_owner', n.nspname, c.relname) AS statement
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND pg_get_userbyid(c.relowner) <> 'fcb_owner'
    UNION ALL
    SELECT format('ALTER FUNCTION %I.%I(%s) OWNER TO fcb_owner', n.nspname, p.proname, pg_get_function_identity_arguments(p.oid))
      FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
     WHERE n.nspname = 'public' AND pg_get_userbyid(p.proowner) <> 'fcb_owner'
       AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')
  LOOP
    EXECUTE item.statement;
  END LOOP;
END
$$;
ALTER SCHEMA public OWNER TO fcb_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO fcb_app;

-- What the running site may do: read and write rows, and use the number sequences (a new row's id). Nothing else.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO fcb_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO fcb_app;
-- Tables and sequences that `migrate` makes later (as fcb_owner) get the same rights at once.
ALTER DEFAULT PRIVILEGES FOR ROLE fcb_owner IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO fcb_app;
ALTER DEFAULT PRIVILEGES FOR ROLE fcb_owner IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO fcb_app;

-- The audit log: the site may read it and add to it, never change, delete or empty it. (The database also has a trigger that refuses those, which only
-- an owner or an administrator could switch off. The migration core.0014 does this step again for a table that was made after this script ran.)
DO $$
BEGIN
  IF to_regclass('public.core_auditevent') IS NOT NULL THEN
    REVOKE UPDATE, DELETE, TRUNCATE ON public.core_auditevent FROM fcb_app;
  END IF;
END
$$;
SQL
echo "app-roles: fcb_owner (for migrate) and fcb_app (for the site) are ready in database $DB."
