# Containers

The files that build and run the site on a server. The steps are in [Running it on a server](../docs/deployment.md).

| File | What it does |
|---|---|
| `Dockerfile` | Builds one image, used by the web app, the worker and the jobs. Ubuntu 24.04, with exact package versions |
| `entrypoint.sh` | Waits for the database before starting |
| `gunicorn.conf.py` | How many web processes run |
| `Caddyfile` | HTTPS, size limits, and which files may be served |
| `backup.sh`, `restore.sh` | Nightly backup, and a restore that is checked before it goes live |
| `db-init/10-app-roles.sh` | Makes two limited database logins |
| `../compose.prod.yaml` | The whole production stack |
| `../compose.yaml` | A small stack for development |

## Choices made for safety

- **Nothing runs as the administrator of the machine,** and containers give up the special rights they do not need.
- **The app has two database logins.** One owns the tables and is used only for updates. The other reads and writes rows, and cannot change an audit entry.
- **Backups leave out sign-in sessions,** so a stolen backup signs nobody in.
