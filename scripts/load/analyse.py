"""Turn a Locust run into the tables.

    .venv/bin/python scripts/load/analyse.py load-results [--settle 20] [--json load-results/summary.json]

Reads, from the folder, requests.csv and steps.json (written by scripts/load/locustfile.py) and samples.jsonl (scripts/load/sample_stack.py).
For every step it measures the HOLD only, after `--settle` seconds (20), so the ramp (people signing in, each sign-in costing about 0.6 of a CPU core)
is not mixed into the browsing numbers. "Page" requests are everything except the sign-in page, the sign-in POST and the style sheets and scripts
fetched at sign-in; sign-ins are reported on their own, for the ramp that led to the step. Percentiles are exact (every request is in the log).
"""
import argparse
import csv
import json
import statistics
from pathlib import Path

NOT_A_PAGE = ("sign-in page (GET)", "sign in (POST)", "static file (first visit only)")


def percentile(values, share):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(share * (len(ordered) - 1))))]


def load(folder):
    rows = []
    with open(folder / "requests.csv", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows.append((float(row["start"]), row["name"], float(row["ms"]), row["ok"] == "1" and row["status"] in ("200", "0", ""), row["status"], row["error"]))
    steps = json.loads((folder / "steps.json").read_text(encoding="utf-8"))
    samples = []
    if (folder / "samples.jsonl").exists():
        for line in (folder / "samples.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                samples.append(json.loads(line))
    return rows, steps, samples


def summarise(rows, steps, samples, settle):
    out = []
    for step in steps:
        begin, end = step["hold_start"] + settle, step["hold_end"]
        window = [row for row in rows if begin <= row[0] < end]
        pages = [row for row in window if row[1] not in NOT_A_PAGE]
        times = [row[2] for row in pages]
        failures = [row for row in pages if not row[3]]
        by_kind = {}
        for kind in ("student", "faculty", "office", "visitor"):
            kind_times = [row[2] for row in pages if row[1].startswith(kind + ":")]
            if kind_times:
                by_kind[kind] = {"requests": len(kind_times), "median_ms": round(statistics.median(kind_times)), "p95_ms": round(percentile(kind_times, 0.95))}
        ramp = [row for row in rows if step["ramp_start"] <= row[0] < step["hold_start"] and row[1] == "sign in (POST)"]
        mine = [s for s in samples if begin <= s["ts"] < end]

        def stat(getter, how):
            values = [v for v in (getter(s) for s in mine) if v is not None]
            return round(how(values), 2) if values else None

        server = lambda s: sum(c["cpu"] for c in s.get("containers", {}).values()) if s.get("containers") else None  # noqa: E731
        out.append({
            "users": step["users"], "users_at_end": step["count_at_end"], "window_s": round(end - begin), "page_requests": len(pages),
            "rps": round(len(pages) / max(end - begin, 1), 1), "all_requests_rps": round(len(window) / max(end - begin, 1), 1),
            "median_ms": round(statistics.median(times)) if times else None, "p95_ms": round(percentile(times, 0.95)) if times else None,
            "p99_ms": round(percentile(times, 0.99)) if times else None, "errors": len(failures),
            "error_pct": round(100 * len(failures) / len(pages), 2) if pages else None, "by_kind": by_kind,
            "signins_in_ramp": len(ramp), "signin_median_ms": round(statistics.median([r[2] for r in ramp])) if ramp else None,
            "signin_p95_ms": round(percentile([r[2] for r in ramp], 0.95)) if ramp else None, "signin_failures": sum(1 for r in ramp if not r[3]),
            "server_cores_mean": stat(server, statistics.mean), "server_cores_max": stat(server, max),
            "host_cores_mean": stat(lambda s: s["host"]["cpu_cores"], statistics.mean), "locust_cores_mean": stat(lambda s: s["host"]["locust_cores"], statistics.mean),
            "containers_mem_mib_max": stat(lambda s: sum(c["mem_mib"] for c in s.get("containers", {}).values()) or None, max),
            "pg_connections_max": stat(lambda s: s.get("postgres", {}).get("connections"), max), "pg_active_max": stat(lambda s: s.get("postgres", {}).get("active"), max),
            "pgb_sv_active_max": stat(lambda s: s.get("pgbouncer", {}).get("sv_active"), max), "pgb_cl_active_max": stat(lambda s: s.get("pgbouncer", {}).get("cl_active"), max),
            "pgb_cl_waiting_max": stat(lambda s: s.get("pgbouncer", {}).get("cl_waiting"), max), "pgb_maxwait_s": stat(lambda s: s.get("pgbouncer", {}).get("maxwait_s"), max),
            "redis_mem_mib_max": stat(lambda s: s.get("redis", {}).get("mem_mib"), max), "redis_keys_max": stat(lambda s: s.get("redis", {}).get("keys"), max),
            "redis_evicted_end": stat(lambda s: s.get("redis", {}).get("evicted"), max),
        })
        cpu_rps = out[-1]["server_cores_mean"]
        out[-1]["rps_per_server_core"] = round(out[-1]["rps"] / cpu_rps, 1) if cpu_rps else None
    return out


def show(rows):
    print("| Users | Page requests/s | Median ms | p95 ms | p99 ms | Errors | Server cores busy | Requests/s per busy core | Locust cores |")
    print("|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in rows:
        print(f"| {r['users']} | {r['rps']} | {r['median_ms']} | {r['p95_ms']} | {r['p99_ms']} | {r['errors']} ({r['error_pct']}%) | {r['server_cores_mean']} | {r['rps_per_server_core']} | {r['locust_cores_mean']} |")
    print()
    print("| Users | Memory of containers (max MiB) | PostgreSQL connections (max, running a query) | PgBouncer server connections active (max), clients waiting (max), longest wait s | Redis MiB (max), keys, evicted |")
    print("|---:|---:|---:|---:|---:|")
    for r in rows:
        print(f"| {r['users']} | {r['containers_mem_mib_max']} | {r['pg_connections_max']}, {r['pg_active_max']} | {r['pgb_sv_active_max']}, {r['pgb_cl_waiting_max']}, {r['pgb_maxwait_s']} | "
              f"{r['redis_mem_mib_max']}, {r['redis_keys_max']}, {r['redis_evicted_end']} |")
    print()
    print("| Users | Sign-ins in the ramp | Sign-in median ms | Sign-in p95 ms | Failed sign-ins | Student median / p95 ms | Faculty median / p95 ms | Office median / p95 ms | Visitor median / p95 ms |")
    print("|---:|---:|---:|---:|---:|---|---|---|---|")
    for r in rows:
        kinds = [f"{r['by_kind'][k]['median_ms']} / {r['by_kind'][k]['p95_ms']}" if k in r["by_kind"] else "-" for k in ("student", "faculty", "office", "visitor")]
        print(f"| {r['users']} | {r['signins_in_ramp']} | {r['signin_median_ms']} | {r['signin_p95_ms']} | {r['signin_failures']} | " + " | ".join(kinds) + " |")


def main():
    parser = argparse.ArgumentParser(description="Summarise a Locust run, step by step.")
    parser.add_argument("folder", help="the LOAD_OUT folder of the run")
    parser.add_argument("--settle", type=float, default=20.0, help="seconds at the start of each hold that are left out (20)")
    parser.add_argument("--json", help="also write the numbers to this file")
    args = parser.parse_args()
    rows, steps, samples = load(Path(args.folder))
    result = summarise(rows, steps, samples, args.settle)
    show(result)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
