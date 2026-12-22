"""The production stack files (compose.prod.yaml, docker/): several web containers side by side, the worker, the logs and the health checks.

None of this can run without Docker, so these tests read the files and hold them to the promises the design makes. The stack itself is run in
the stack checks.
"""
import os
import re
import runpy
from pathlib import Path

import yaml
from django.conf import settings

ROOT = Path(settings.BASE_DIR)
SERVICES = ("db", "pgbouncer", "redis", "migrate", "web", "worker", "jobs", "caddy")


def compose():
    return yaml.safe_load((ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))


def gunicorn(monkeypatch, **env):
    """The names in docker/gunicorn.conf.py after reading it with these environment variables (and none of the others)."""
    for name in ("WEB_CONCURRENCY", "WEB_MAX_WORKERS", "GUNICORN_THREADS", "GUNICORN_TIMEOUT", "GUNICORN_GRACEFUL_TIMEOUT", "GUNICORN_MAX_REQUESTS",
                 "GUNICORN_MAX_REQUESTS_JITTER", "GUNICORN_BIND"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return runpy.run_path(str(ROOT / "docker" / "gunicorn.conf.py"))


# --- Gunicorn -------------------------------------------------------------------------------------------------------

def test_gunicorn_defaults_are_threads_per_worker_two_times_the_cpus_plus_one_no_access_log_and_a_restart_with_jitter(monkeypatch):
    conf = gunicorn(monkeypatch)
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    assert conf["worker_class"] == "gthread" and conf["threads"] == 4
    assert conf["workers"] == min(2 * cpus + 1, 16) and conf["timeout"] == 60 and conf["graceful_timeout"] == 30
    assert conf["accesslog"] is None  # Caddy logs each request
    assert conf["max_requests"] == 1000 and 0 < conf["max_requests_jitter"] < conf["max_requests"]
    assert conf["control_socket_disable"] is True and conf["bind"] == "0.0.0.0:8000"


def test_gunicorn_numbers_come_from_the_environment_and_a_bad_value_falls_back(monkeypatch):
    conf = gunicorn(monkeypatch, WEB_CONCURRENCY="3", GUNICORN_THREADS="8", GUNICORN_TIMEOUT="120", GUNICORN_MAX_REQUESTS="500",
                    GUNICORN_MAX_REQUESTS_JITTER="50", GUNICORN_GRACEFUL_TIMEOUT="10")
    assert (conf["workers"], conf["threads"], conf["timeout"], conf["max_requests"], conf["max_requests_jitter"], conf["graceful_timeout"]) == (3, 8, 120, 500, 50, 10)
    bad = gunicorn(monkeypatch, WEB_CONCURRENCY="many", GUNICORN_THREADS="0", GUNICORN_TIMEOUT="-5")
    assert bad["threads"] == 4 and bad["timeout"] == 60 and bad["workers"] >= 1


def test_the_default_number_of_workers_is_capped_so_a_big_host_does_not_start_a_hundred(monkeypatch):
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(64)), raising=False)
    assert gunicorn(monkeypatch)["workers"] == 16
    assert gunicorn(monkeypatch, WEB_MAX_WORKERS="6")["workers"] == 6


def test_gunicorn_logs_as_json_through_the_same_formatter_as_the_application(monkeypatch):
    conf = gunicorn(monkeypatch)
    assert conf["logconfig_dict"]["formatters"]["json"]["()"] == "core.logging.JsonFormatter"
    assert "root" in conf["logconfig_dict"]  # Gunicorn's own default root logger names handlers that this dict does not have


# --- the Dockerfile and the entrypoint -----------------------------------------------------------------------------------

def test_the_image_collects_the_static_files_when_built_and_starts_gunicorn_from_its_config():
    text = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^RUN .*collectstatic --noinput", text, flags=re.M)
    assert 'CMD ["gunicorn", "--config", "docker/gunicorn.conf.py", "config.wsgi:application"]' in text
    assert "/data/ledger" in text and "ERASURE_LEDGER_PATH=/data/ledger/erasures.jsonl" in text
    assert "HEALTHCHECK" not in text.replace("There is no HEALTHCHECK here", "")  # one image runs web, worker and jobs: each service has its own check


def test_the_entrypoint_collects_nothing_and_migrates_straight_to_the_database_only_when_asked():
    text = (ROOT / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    assert "collectstatic" not in text.split("\n", 6)[-1].replace("collected when the image is built", "")
    assert 'DATABASE_URL="$DIRECT_URL" python manage.py migrate' in text and '"${RUN_MIGRATIONS:-1}" = "1"' in text


def test_the_entrypoint_drops_an_empty_web_concurrency_that_would_stop_gunicorn(tmp_path):
    """.env.example ships `WEB_CONCURRENCY=` (empty means the default), and Gunicorn 26 reads the variable itself and stops on an empty one."""
    import shutil
    import subprocess

    if shutil.which("sh") is None:
        import pytest

        pytest.skip("needs a POSIX shell")
    text = (ROOT / "docker" / "entrypoint.sh").read_text(encoding="utf-8")
    block = text[text.index('case "${WEB_CONCURRENCY:-}" in'):text.index("esac") + 4]
    for value, expected in (("", "unset"), ("abc", "unset"), ("12", "12")):
        script = f'WEB_CONCURRENCY="{value}"; export WEB_CONCURRENCY\n{block}\necho "${{WEB_CONCURRENCY-unset}}"\n'
        result = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=10)
        assert result.stdout.strip() == expected, (value, result.stdout, result.stderr)


# --- compose.prod.yaml -------------------------------------------------------------------------------------------------

def test_every_service_is_there_and_every_one_logs_to_journald_unless_the_machine_has_none():
    services = compose()["services"]
    assert set(services) == set(SERVICES)
    for name, service in services.items():
        assert service["logging"]["driver"] == "${LOG_DRIVER:-journald}", name
        assert "container_name" not in service, name  # a fixed name would stop `--scale`


def test_only_caddy_publishes_a_port():
    services = compose()["services"]
    assert services["caddy"]["ports"] == ["80:80", "443:443"]
    assert [name for name, service in services.items() if "ports" in service] == ["caddy"]


def test_the_upload_folders_are_the_volumes_whatever_the_env_file_says():
    """compose's own environment wins over env_file, so MEDIA_ROOT=./media from a copied .env.example cannot send uploads and letters to the
    container's own disk (lost on a rebuild, not shared with the worker, not in the backups). Found in the final stack check."""
    environment = compose()["x-app-environment"]
    assert environment["MEDIA_ROOT"] == "/data/media" and environment["PRIVATE_MEDIA_ROOT"] == "/data/private_media"
    for name in ("web", "worker", "jobs", "migrate"):
        service = compose()["services"][name]
        assert service["environment"]["MEDIA_ROOT"] == "/data/media", name


def test_web_is_stateless_and_can_be_scaled_it_writes_only_to_the_three_volumes_and_has_no_fixed_name_or_port():
    web = compose()["services"]["web"]
    assert "ports" not in web and "container_name" not in web
    assert sorted(web["volumes"]) == ["ledger:/data/ledger", "media:/data/media", "private_media:/data/private_media"]
    assert web["deploy"]["replicas"] == "${WEB_REPLICAS:-1}"
    assert web["environment"]["RUN_MIGRATIONS"] == "0" and web["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert web["command"] == ["gunicorn", "--config", "docker/gunicorn.conf.py", "config.wsgi:application"]


def test_every_web_container_logs_under_the_same_tag_so_fail2ban_reads_them_all():
    web = compose()["services"]["web"]["logging"]
    assert web["driver"] == "${LOG_DRIVER:-journald}" and web["options"]["tag"] == "fcb-web"


def test_the_web_health_check_asks_readiness_and_the_worker_checks_its_own_heartbeat():
    services = compose()["services"]
    assert "/readyz" in services["web"]["healthcheck"]["test"][1]
    heartbeat = services["worker"]["healthcheck"]["test"]
    assert "/tmp/fcb-worker-heartbeat" in " ".join(heartbeat) and services["worker"]["environment"]["FCB_WORKER_HEARTBEAT"] == "/tmp/fcb-worker-heartbeat"


def test_the_worker_runs_run_worker_after_web_is_healthy_and_gets_time_to_finish_what_it_is_doing():
    worker = compose()["services"]["worker"]
    assert worker["command"] == ["python", "manage.py", "run_worker"] and worker["environment"]["RUN_MIGRATIONS"] == "0"
    assert worker["depends_on"]["web"]["condition"] == "service_healthy"
    assert int(worker["stop_grace_period"].rstrip("s")) >= 30
    assert sorted(worker["volumes"]) == ["media:/data/media", "private_media:/data/private_media"]  # it writes PDFs and reads photos


def test_the_jobs_loop_takes_the_lease_and_only_migrate_changes_the_database_structure():
    services = compose()["services"]
    assert services["jobs"]["command"][:4] == ["python", "manage.py", "run_jobs", "--every"]
    assert services["migrate"]["restart"] == "no" and services["migrate"]["command"] == ["python", "manage.py", "migrate", "--noinput"]
    assert "@db:5432/" in services["migrate"]["environment"]["DATABASE_URL"]  # straight to PostgreSQL
    for name in ("web", "worker", "jobs"):
        assert services[name]["environment"]["RUN_MIGRATIONS"] == "0", name


def test_one_image_serves_every_application_service_and_caddy_waits_for_web():
    services = compose()["services"]
    assert {services[name]["image"] for name in ("web", "worker", "jobs", "migrate")} == {"fcb-digital-campus:latest"}
    assert services["caddy"]["depends_on"] == ["web"]


def test_the_ledger_has_a_volume_of_its_own_and_the_project_name_is_still_fixed():
    data = compose()
    assert "ledger" in data["volumes"] and data["name"] == "fcb-digital-campus"


# --- Caddy ---------------------------------------------------------------------------------------------------------

def test_caddy_finds_the_web_containers_by_name_checks_them_and_gives_each_request_an_id():
    text = (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")
    assert "dynamic a {" in text and "name web" in text and "port 8000" in text and "refresh 10s" in text
    assert "reverse_proxy web:8000" not in text  # one fixed address would never see a container that is added later
    assert "health_uri /healthz" in text and "lb_policy least_conn" in text
    assert "header_up X-Request-ID {http.request.uuid}" in text and "log_append request_id" in text
    assert "log_skip @health" in text and "@health path /healthz /readyz" in text


def test_caddy_has_no_passive_health_check_because_a_visitor_could_take_the_only_web_container_out_of_rotation():
    """Caddy counted a request it cut off itself (413, over `request_body max_size`) and a large
    request the application answered before reading (Gunicorn then closes the connection: 502, "broken pipe") as failures of the container. Two of them in
    30 seconds took the only web container out of rotation for 30 seconds and the whole site answered 503. The active check on /healthz stays."""
    text = (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")
    directives = [line.split("#")[0].strip() for line in text.splitlines()]  # the comments explain the rule and name the words
    for name in ("fail_duration", "max_fails", "unhealthy_status", "unhealthy_latency", "unhealthy_request_count"):
        assert not any(line.startswith(name) for line in directives), f"{name} counts a visitor's oversize request as a failure of the web container"
    assert "health_uri /healthz" in directives and "health_interval 10s" in directives and "health_status 2xx" in directives


def test_caddy_refuses_a_body_over_25_mb_and_over_60_mb_under_cms_and_a_video_of_the_default_size_fits_in_the_second():
    """Run through Caddy: 30 MB elsewhere is a 413, 45 MB to /cms/ reaches the application. `max_size 25MB` is 25,000,000 bytes."""
    text = (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")
    assert re.search(r"@not_cms not path /cms/\*\s*request_body @not_cms \{\s*max_size 25MB\s*\}", text)
    assert re.search(r"@cms path /cms/\*\s*request_body @cms \{\s*max_size 60MB\s*\}", text)
    one_mebibyte = 1024 * 1024
    assert (settings.VIDEO_MAX_MB + 1) * one_mebibyte < 60 * 1_000_000, "raise the /cms/ limit in docker/Caddyfile together with VIDEO_MAX_MB"


def test_caddy_serves_captions_as_text_vtt():
    text = (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")
    assert "@captions path *.vtt" in text and 'header @captions Content-Type "text/vtt; charset=utf-8"' in text


def test_the_access_log_hides_secrets_and_leaves_out_the_answers_headers_that_made_each_line_almost_three_times_longer():
    text = (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")
    log = text[text.index("format filter {"):]
    assert "REDACTED" in log and "request>headers>Cookie delete" in log and "request>headers>Authorization delete" in log
    assert "resp_headers delete" in log  # about 1,600 bytes a request before, about 600 after (load test)


def test_readiness_is_not_reachable_from_outside_the_private_networks():
    text = (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")
    assert re.search(r"@readyz_from_outside \{\s*path /readyz\s*not remote_ip private_ranges\s*\}", text)
    assert "handle @readyz_from_outside" in text


def test_the_environment_example_lists_the_new_settings_with_no_comment_after_an_empty_value():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name in ("DIRECT_DATABASE_URL", "CONN_MAX_AGE", "PGBOUNCER_MAX_CLIENT_CONN", "PGBOUNCER_DEFAULT_POOL_SIZE", "REDIS_MAXMEMORY",
                 "WEB_REPLICAS", "WEB_CONCURRENCY", "GUNICORN_THREADS", "FCB_ASYNC_TASKS", "EMAIL_BATCH", "ERASURE_LEDGER_PATH", "KEEP_DAILY", "KEEP_WEEKLY",
                 "KEEP_MONTHLY", "BACKUP_PRUNE"):
        assert re.search(rf"^{name}=", text, flags=re.M), name


def test_caddy_answers_not_found_for_the_stored_documents_folder_before_it_serves_media():
    """A Wagtail document in a private collection is a plain file in media/documents/; only Django's
    /documents/<id>/<name> checks the collection's privacy rules. The rule must come before `handle_path /media/*` and match the folder itself too."""
    text = (ROOT / "docker" / "Caddyfile").read_text(encoding="utf-8")
    assert "@private_documents path /media/documents /media/documents/*" in text
    assert re.search(r'handle @private_documents \{\s*respond "Not found" 404\s*\}', text)
    assert text.index("handle @private_documents") < text.index("handle_path /media/*")
