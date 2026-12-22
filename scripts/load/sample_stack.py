"""Sample the load-test stack every few seconds while Locust runs: CPU and memory of every container, PostgreSQL connections, PgBouncer pools, Redis.

LOAD-TEST STACK ONLY. It talks to Docker with the `docker` command and writes one JSON object per sample:

    .venv/bin/python scripts/load/sample_stack.py --project fcb-phase5-load --out load-results/samples.jsonl [--interval 10]

Stop it with Ctrl+C or `kill` (SIGTERM). `scripts/load/analyse.py` reads the file together with Locust's requests.csv and steps.json.
What it records, per sample:
    host        CPU busy cores over the interval (all processes on the machine), memory used (MiB), CPU cores used by the Locust process itself
    containers  {service-number: {"cpu": cores, "mem_mib": MiB}} from `docker stats` for the containers of the project
    postgres    connections to the database `fcb` (all, and the ones running a query now)
    pgbouncer   SHOW POOLS for the database `fcb`: clients active and waiting, server connections active and idle, longest wait (needs ADMIN_USERS=fcb)
    redis       memory used (MiB), keys, evicted keys so far, hits and misses so far
Any part that cannot be read is left out of that sample; the sampler never stops because of one failed call.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

UNITS = {"B": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3, "kB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3}


def run(command, timeout=30):
    """The output of a command as text, or "" when it fails."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, encoding="utf-8", check=False)
        return done.stdout if done.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def containers(project):
    """{service: container name} for the running containers of a compose project (when a service has several, name-1, name-2...)."""
    out = run(["docker", "ps", "--filter", f"label=com.docker.compose.project={project}", "--format", '{{.Names}}\t{{.Label "com.docker.compose.service"}}'])
    return {name: service for name, service in (line.split("\t") for line in out.splitlines() if "\t" in line)}


def megabytes(text):
    """'123.4MiB' -> 123.4 (MiB)."""
    found = re.match(r"([\d.]+)\s*([A-Za-z]+)", text.strip())
    return float(found.group(1)) * UNITS.get(found.group(2), 1) / 1024 ** 2 if found else 0.0


def cpu_times():
    fields = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0].split()[1:]
    values = [int(value) for value in fields]
    return sum(values) - values[3] - values[4], sum(values)  # busy (not idle, not waiting for disk), total, in clock ticks


def host_memory_mib():
    info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines())
    kib = lambda key: int(info[key].split()[0])  # noqa: E731
    return (kib("MemTotal") - kib("MemAvailable")) / 1024


def locust_cores(previous):
    """CPU cores used by processes named locust since the last call. `previous` holds the last total and time."""
    total = 0.0
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            if "locust" not in command or "sample_stack" in command:
                continue
            parts = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
            total += (int(parts[11]) + int(parts[12])) / os.sysconf("SC_CLK_TCK")
        except (OSError, IndexError, ValueError):
            continue
    now = time.time()
    cores = (total - previous["cpu"]) / (now - previous["at"]) if previous.get("at") else 0.0
    previous.update(cpu=total, at=now)
    return max(cores, 0.0)


def sample(names, host_before, locust_state):
    row = {"ts": time.time()}
    busy, total = cpu_times()
    row["host"] = {"cpu_cores": round((busy - host_before[0]) / max(total - host_before[1], 1) * (os.cpu_count() or 1), 2),
                   "mem_mib": round(host_memory_mib()), "locust_cores": round(locust_cores(locust_state), 2)}
    host_before[:] = [busy, total]
    stats = run(["docker", "stats", "--no-stream", "--format", "{{json .}}"] + list(names), timeout=60)
    row["containers"] = {}
    for line in stats.splitlines():
        try:
            item = json.loads(line)
            row["containers"][item["Name"]] = {"cpu": round(float(item["CPUPerc"].rstrip("%")) / 100, 3), "mem_mib": round(megabytes(item["MemUsage"].split("/")[0]), 1)}
        except (ValueError, KeyError):
            continue
    by_service = {}
    for name, service in names.items():
        by_service.setdefault(service, []).append(name)
    db = by_service.get("db", [None])[0]
    if db:
        out = run(["docker", "exec", db, "psql", "-U", "fcb", "-d", "fcb", "-tAF,", "-c",
                   "select count(*), count(*) filter (where state = 'active') from pg_stat_activity where datname = 'fcb'"])
        if out.strip():
            allc, active = out.strip().split(",")
            row["postgres"] = {"connections": int(allc), "active": int(active)}
    bouncer = by_service.get("pgbouncer", [None])[0]
    if bouncer:
        out = run(["docker", "exec", bouncer, "psql", "-h", "127.0.0.1", "-p", "6432", "-U", "fcb", "-d", "pgbouncer", "-tAF,", "-c", "SHOW POOLS"])
        for line in out.splitlines():
            cells = line.split(",")
            if cells and cells[0] == "fcb" and len(cells) >= 13:
                row["pgbouncer"] = {"cl_active": int(cells[2]), "cl_waiting": int(cells[3]), "sv_active": int(cells[6]), "sv_idle": int(cells[9]),
                                    "maxwait_s": int(cells[12])}
    redis = by_service.get("redis", [None])[0]
    if redis:
        memory = run(["docker", "exec", redis, "redis-cli", "info", "memory"])
        stats_text = run(["docker", "exec", redis, "redis-cli", "info", "stats"])
        keys = run(["docker", "exec", redis, "redis-cli", "dbsize"])
        grab = lambda text, key: int(re.search(rf"^{key}:(\d+)", text, re.M).group(1))  # noqa: E731
        try:
            row["redis"] = {"mem_mib": round(grab(memory, "used_memory") / 1024 ** 2, 1), "keys": int(keys.strip()), "evicted": grab(stats_text, "evicted_keys"),
                            "hits": grab(stats_text, "keyspace_hits"), "misses": grab(stats_text, "keyspace_misses")}
        except (AttributeError, ValueError):
            pass
    return row


def main():
    parser = argparse.ArgumentParser(description="Sample the load-test stack while Locust runs.")
    parser.add_argument("--project", required=True, help="the docker compose project name, for example fcb-phase5-load")
    parser.add_argument("--out", required=True, help="the file to write, one JSON object per line")
    parser.add_argument("--interval", type=float, default=10.0, help="seconds between samples (10)")
    args = parser.parse_args()
    stop = {"now": False}
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: stop.update(now=True))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    names = containers(args.project)
    if not names:
        raise SystemExit(f"No running containers for the compose project {args.project}.")
    host_before, locust_state = list(cpu_times()), {}
    locust_cores(locust_state)
    with open(args.out, "a", encoding="utf-8") as handle:
        while not stop["now"]:
            started = time.time()
            names = containers(args.project) or names
            handle.write(json.dumps(sample(names, host_before, locust_state)) + "\n")
            handle.flush()
            while not stop["now"] and time.time() - started < args.interval:
                time.sleep(0.5)


if __name__ == "__main__":
    main()
