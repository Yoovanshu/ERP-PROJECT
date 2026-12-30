# Running it on a server

The site is made to run on one Linux server with Docker. People open it in a browser, so nothing is installed on their computers.

## What runs

| Service | Its job |
|---|---|
| `caddy` | The front door. Gets the HTTPS certificate and passes requests on |
| `web` | The Django application, run by Gunicorn |
| `worker` | Sends email and makes PDFs in the background |
| `jobs` | Every five minutes: reminders, expired holds, scheduled notices |
| `migrate` | Updates the database tables once, then stops |
| `pgbouncer` | Shares database connections |
| `db` | PostgreSQL 16 |
| `redis` | Cache and sign-in limits |

The database, Redis and PgBouncer sit on a network with no route to the internet.

## Setting it up

1. Install Docker on an Ubuntu 24.04 server.
2. Copy `.env.example` to `.env` and fill it in. The comments explain each line.
3. Start it:

   ```bash
   docker compose -f compose.prod.yaml up -d --build
   ```

4. Create the first administrator:

   ```bash
   docker compose -f compose.prod.yaml exec web python manage.py createsuperuser
   ```

The site refuses to start with an example password or without its own encryption key. A mistake shows up on the first day, not after a break-in.

**Keep `DEMO_MODE=false` on a real server.** Demo accounts have a public password.

## The settings that matter most

| Setting | Why |
|---|---|
| `SECRET_KEY` | Signs sessions and links |
| `FIELD_ENCRYPTION_KEY` | Locks the sensitive answers. If it is lost, they cannot be read again. Keep a copy away from the server |
| `SITE_DOMAIN`, `ALLOWED_HOSTS`, `SITE_URL` | The address of the site |
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | Database and cache passwords |
| `EMAIL_HOST` and the lines after it | The mail server, for invitations and reminders |

## Backups

```bash
bash docker/backup.sh
```

This saves the database and the uploads, with a checksum for each part. Run it every night. By default it keeps 14 daily, 8 weekly and 12 monthly copies, and it can encrypt them.

```bash
bash docker/restore.sh backups/daily/2026-10-19-0200
```

A restore goes into a **new** database first, and is checked there. The live site changes only when you run the command again with `--switch`. Anyone who was erased after the backup was made is erased again.

## More visitors

Set `WEB_REPLICAS` to run more copies of the web app. They share nothing but the database and Redis, so any copy can answer any request. The [load test](testing.md#the-load-test) shows what one 4-processor machine can do.

## Hardening the server

`deploy/server/` has files for the machine itself: firewall, SSH, automatic updates, and blocking repeated attacks. See [its page](../deploy/README.md).

## What has been tried

The stack has been built and run on a test machine, with a backup, a restore and the load test. It has not run on a university server.
