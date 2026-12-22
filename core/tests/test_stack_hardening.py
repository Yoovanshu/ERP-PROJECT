"""The production stack files: Redis wants a password, the services sit on two networks of which one has
no way out, every container drops what it does not need, and the repository never takes in copies of secrets or data.

Docker is not needed here: the files are read and held to what the design promises."""
import re
from pathlib import Path

import yaml
from django.conf import settings

ROOT = Path(settings.BASE_DIR)


def compose():
    return yaml.safe_load((ROOT / "compose.prod.yaml").read_text(encoding="utf-8"))


def services():
    return compose()["services"]


# --- Redis -------------------------------------------------------------------------------------------------------------

def test_redis_wants_a_password_and_the_application_address_carries_it():
    data = compose()
    redis = data["services"]["redis"]
    assert "--requirepass" in redis["command"] and '"$$REDIS_PASSWORD"' in redis["command"]
    assert "${REDIS_PASSWORD:?" in redis["environment"]["REDIS_PASSWORD"]  # no password, no start: a blank one is refused
    for name in ("web", "worker", "jobs", "migrate"):
        address = data["services"][name]["environment"]["REDIS_URL"]
        assert re.fullmatch(r"redis://:\$\{REDIS_PASSWORD:\?[^}]+\}@redis:6379/0", address), name


def test_the_redis_password_is_not_in_the_command_line_or_the_health_check_arguments():
    redis = services()["redis"]
    assert not re.search(r"requirepass\s+\$\{", redis["command"])  # read by the shell inside the container, not written into the file's command
    check = " ".join(redis["healthcheck"]["test"])
    assert "REDISCLI_AUTH" in check and "redis-cli -a" not in check and "--pass" not in check


def test_redis_runs_as_its_own_user_from_the_start_with_no_capability():
    redis = services()["redis"]
    assert redis["user"] == "redis" and redis["cap_drop"] == ["ALL"] and "cap_add" not in redis


def test_the_environment_example_asks_for_the_redis_password():
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^REDIS_PASSWORD=", text, flags=re.M)
    assert not re.search(r"^REDIS_URL=redis://redis", text, flags=re.M)  # a passwordless address must not be the example


# --- networks ----------------------------------------------------------------------------------------------------------

def test_there_is_an_edge_network_and_an_internal_backend_network_with_no_way_out():
    networks = compose()["networks"]
    assert set(networks) == {"edge", "backend"}
    assert networks["backend"] == {"internal": True} and not (networks["edge"] or {}).get("internal")


def test_caddy_is_only_on_the_edge_so_it_reaches_web_and_nothing_else():
    assert services()["caddy"]["networks"] == ["edge"]
    assert "edge" in services()["web"]["networks"]  # the one thing Caddy must reach is on the same network


def test_only_web_and_worker_are_on_both_networks_and_everything_else_is_on_the_internal_one_alone():
    both = {name for name, service in services().items() if set(service["networks"]) == {"edge", "backend"}}
    assert both == {"web", "worker"}  # web: Caddy and Google sign-in. worker: the mail relay
    for name in ("db", "pgbouncer", "redis", "migrate", "jobs"):
        assert services()[name]["networks"] == ["backend"], name


def test_every_service_names_its_networks_so_none_falls_onto_a_default_network_with_a_way_out():
    for name, service in services().items():
        assert service.get("networks"), name


# --- containers --------------------------------------------------------------------------------------------------------

def test_every_application_container_has_no_capability_no_new_privilege_and_a_read_only_disk_with_one_scratch_folder():
    app = compose()["x-app"]
    assert app["cap_drop"] == ["ALL"] and app["security_opt"] == ["no-new-privileges:true"] and app["read_only"] is True
    assert [entry.split(":")[0] for entry in app["tmpfs"]] == ["/tmp"]  # one scratch folder, in memory
    assert compose()["x-app-environment"]["XDG_CACHE_HOME"].startswith("/tmp/")  # so the fonts library's cache goes there, not to the read-only disk
    for name in ("web", "worker", "jobs", "migrate"):
        service = services()[name]
        assert service["image"] == "fcb-digital-campus:latest"
        # the shared block reaches each service (YAML merge), and no service adds a capability or switches the protection off
        assert service["read_only"] is True and service["cap_drop"] == ["ALL"] and not ({"privileged", "cap_add"} & set(service)), name


def test_the_application_containers_may_write_only_to_the_volumes_they_already_had_and_the_scratch_folders():
    for name in ("web", "worker", "jobs"):
        mounts = services()[name]["volumes"]
        assert all(mount.split(":")[0] in ("media", "private_media", "ledger") for mount in mounts), name
    assert services()["worker"]["environment"]["FCB_WORKER_HEARTBEAT"].startswith("/tmp/")  # the heartbeat file is inside the scratch folder


def test_postgres_pgbouncer_and_redis_drop_every_capability_they_do_not_need():
    for name, kept in (("db", {"CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"}), ("pgbouncer", set()), ("redis", set())):
        service = services()[name]
        assert service["cap_drop"] == ["ALL"] and set(service.get("cap_add", [])) == kept, name
        assert service["security_opt"] == ["no-new-privileges:true"], name


def test_caddy_drops_every_capability_except_the_one_that_lets_it_open_ports_80_and_443():
    caddy = services()["caddy"]
    assert caddy["cap_drop"] == ["ALL"] and caddy["cap_add"] == ["NET_BIND_SERVICE"]
    assert caddy["security_opt"] == ["no-new-privileges:true"]
    assert caddy["ports"] == ["80:80", "443:443"]


def test_no_service_runs_privileged_or_shares_the_host_network_or_mounts_the_docker_socket():
    for name, service in services().items():
        assert not service.get("privileged") and service.get("network_mode") is None and service.get("pid") is None, name
        assert not any("docker.sock" in str(volume) for volume in service.get("volumes", [])), name


# --- what git keeps out ---------------------------------------------------------------------------------------

def test_the_repository_ignores_copies_of_secrets_dumps_encrypted_backups_and_ledger_copies_but_not_the_example():
    lines = {line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    for pattern in (".env", ".env.*", "!.env.example", "*.dump", "*.age", "*.gpg", "erasures-*.jsonl"):
        assert pattern in lines, pattern
    assert (ROOT / ".env.example").exists()
    assert ".env.example" not in lines  # the example itself is committed
