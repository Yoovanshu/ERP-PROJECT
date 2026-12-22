"""Run the whole test suite in parallel: against PostgreSQL, so the tests that are skipped on SQLite (the audit log lock, the job lease, hall bookings) run too,
or against SQLite (the Mac's kind of database) with the word `sqlite` instead of a server address.

    python scripts/dev/test_postgres.py postgres://fcb:PASSWORD@127.0.0.1:5433       (a PostgreSQL 16 server you can reach; no database name)
    python scripts/dev/test_postgres.py sqlite --jobs 4                              (the same suite on SQLite, in four processes)
    python scripts/dev/test_postgres.py URL --jobs 4 -- -x                          (anything after -- goes to pytest)

Logs go to the system temp folder (fcb-test-logs). Each job gets its own database name (fcb_pgtest_1, fcb_pgtest_2, ...), so the jobs never touch each other, and pytest-django makes and drops a
`test_` copy of each one. The test files are dealt out round-robin between the jobs. Exit code 0 only when every job passed.
A throwaway server in Docker (data kept in a volume, switched-off disk syncing because it is only for tests):

    docker run -d --name fcb-pg-test -e POSTGRES_PASSWORD=testpw -e POSTGRES_USER=fcb -p 127.0.0.1:5433:5432 postgres:16 -c max_connections=200 -c fsync=off

Run it from the project folder (it finds the folder from its own location).
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOGS = Path(tempfile.gettempdir()) / "fcb-test-logs"  # outside the project folder, so a log can never end up in the generated file list


def test_files():
    """Every test file the suite would collect, sorted, as paths relative to the project folder."""
    found = []
    for top in ("core", "modules", "portals"):
        found += sorted((ROOT / top).rglob("test_*.py")) + sorted((ROOT / top).rglob("tests.py"))
    return [path.relative_to(ROOT).as_posix() for path in found]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("server", help="postgres://USER:PASSWORD@HOST:PORT (no database name at the end), or the word sqlite")
    parser.add_argument("--jobs", type=int, default=4, help="how many pytest processes to run side by side (default 4)")
    parser.add_argument("pytest_args", nargs="*", help="extra pytest arguments, after --")
    options = parser.parse_args()
    files = test_files()
    jobs = max(1, min(options.jobs, len(files)))
    groups = [files[i::jobs] for i in range(jobs)]
    label = "sqlite" if options.server == "sqlite" else "postgres"
    started = time.time()
    running = []
    for number, group in enumerate(groups, start=1):
        env = dict(os.environ)
        if options.server == "sqlite":
            env.pop("DATABASE_URL", None)  # the test settings then use SQLite in memory
        else:
            env["DATABASE_URL"] = f"{options.server.rstrip('/')}/fcb_pgtest_{number}"
        LOGS.mkdir(exist_ok=True)
        log = open(LOGS / f"{label}-{number}.log", "w", encoding="utf-8")
        command = [sys.executable, "-m", "pytest", *group, *options.pytest_args]
        running.append((number, subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT), log, len(group)))
        print(f"job {number}: {len(group)} files, log {LOGS / f'{label}-{number}.log'}")
    failed = 0
    for number, process, log, count in running:
        code = process.wait()
        log.close()
        tail = (LOGS / f"{label}-{number}.log").read_text(encoding="utf-8").strip().splitlines()[-1:]
        print(f"job {number} ({count} files): exit {code}: {tail[0] if tail else ''}")
        failed += code != 0
    print(f"{'PASSED' if not failed else 'FAILED'} in {time.time() - started:.0f} s ({jobs} jobs)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
