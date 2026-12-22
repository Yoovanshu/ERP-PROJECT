# FCB Digital Campus: one image for the web server, the background worker, the scheduled jobs and the migration step.
# Build from the project folder:  docker build -f docker/Dockerfile -t fcb-digital-campus .
#
# Why Ubuntu 24.04 LTS and not a "python:3.12-slim" image: the University of Delhi Computer Centre runs Ubuntu servers, so the
# image is the same operating system family as the machine it runs on. The people who look after it meet the same package names,
# the same security-update routine and the same commands inside the container as outside it. Canonical publishes security updates
# for 24.04 LTS until April 2029 (standard support). Its Python is 3.12, the version the tests run on. This is the image that was
# built and run in the container checks.
FROM ubuntu:24.04

# DEBIAN_FRONTEND stops apt from stopping to ask questions during the build (there is nobody to answer).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DEBIAN_FRONTEND=noninteractive \
    DJANGO_SETTINGS_MODULE=config.settings.prod

# Python itself, and what the packages need. WeasyPrint (PDF letters and ID cards) needs Pango and HarfBuzz; Pillow needs
# libjpeg; libpq is for PostgreSQL; shared-mime-info and the DejaVu font are for file types and PDF text; ca-certificates lets
# pip and the application make HTTPS calls (the Ubuntu base image has none); curl is used by the health check in compose.prod.yaml.
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 python3-venv python3-pip \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 libffi8 libjpeg-turbo8 \
        shared-mime-info fonts-dejavu-core libpq5 curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Ubuntu 24.04 does not let pip install into its own Python (PEP 668), so the packages go into a virtual environment that comes
# first on PATH. The python, pip and gunicorn commands below, in the entrypoint and in compose.prod.yaml all come from it.
RUN python3 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

WORKDIR /app
COPY requirements.txt requirements.lock ./
# "-c requirements.lock" makes the image install exactly the versions the tests passed with. requirements.txt alone only says
# "5.2.x" or "70.x", and it does not name the packages those need, so a rebuild next month could pull newer code that nobody
# tested. The lock is a constraint, not a list to install: it caps every package, including the ones requirements.txt does not
# mention, and its Windows-only lines are skipped here. To change a version: edit requirements.txt, run the tests, then refresh
# requirements.lock (the command is at the top of that file).
RUN pip install -r requirements.txt -c requirements.lock

COPY . .
# The Ubuntu base image already has a user called "ubuntu" with uid 1000. Remove it, so the site's own user "fcb" can have uid 1000
# (the owner of /app and /data below, and of the files written into the media volumes and the erasure ledger volume).
RUN userdel -r ubuntu 2>/dev/null; useradd --create-home --uid 1000 fcb \
    && mkdir -p /app/staticfiles /data/media /data/private_media /data/ledger \
    && chown -R fcb:fcb /app /data \
    && chmod +x docker/entrypoint.sh
USER fcb

# The static files (style sheets, scripts, fonts) are collected when the image is BUILT, not when a container starts, so every web container is
# identical, starts at once and writes nothing to its own disk: that is what lets several of them run side by side. The key below is only to let
# the settings load; collectstatic reads no secret and touches no database. The two keys are throwaway values that exist only for this one command (the
# second is a valid encryption key, which production settings insist on): they are not in the final environment and encrypt nothing.
RUN SECRET_KEY=build-only-not-a-secret-used-for-collectstatic FIELD_ENCRYPTION_KEY=YnVpbGQtb25seS1ub3QtYS1zZWNyZXQta2V5LTAwMDA= python manage.py collectstatic --noinput --verbosity 0

ENV MEDIA_ROOT=/data/media \
    PRIVATE_MEDIA_ROOT=/data/private_media \
    ERASURE_LEDGER_PATH=/data/ledger/erasures.jsonl

# There is no HEALTHCHECK here on purpose: one image runs as the web server, the worker and the jobs loop, and only the web server answers HTTP.
# compose.prod.yaml gives each service its own check (web: /readyz; worker: its heartbeat file).
EXPOSE 8000
ENTRYPOINT ["docker/entrypoint.sh"]
# Workers, threads and timeouts come from docker/gunicorn.conf.py (set WEB_CONCURRENCY, GUNICORN_THREADS and the others in .env).
CMD ["gunicorn", "--config", "docker/gunicorn.conf.py", "config.wsgi:application"]
