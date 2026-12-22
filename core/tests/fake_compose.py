"""A stand-in for `docker compose` that the backup and restore script tests run instead (COMPOSE="python core/tests/fake_compose.py").

It keeps its state in the folder named by FAKE_COMPOSE_STATE and understands only the commands docker/backup.sh and docker/restore.sh send:

    state/dump.bin        what pg_dump "dumps"          state/uploads/   the files tar "archives"
    state/ledger.jsonl    the erasure ledger            state/databases  the databases that "exist", one per line
    state/log             every command that changed something, one per line
    state/fail_dump, state/fail_restore, state/web_down   make that step fail, the way a broken server would
"""
import gzip
import io
import os
import re
import sys
import tarfile
from pathlib import Path

STATE = Path(os.environ["FAKE_COMPOSE_STATE"])


def log(line):
    with open(STATE / "log", "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def databases():
    path = STATE / "databases"
    return path.read_text(encoding="utf-8").split() if path.exists() else ["fcb", "postgres"]


def save(names):
    (STATE / "databases").write_text("\n".join(names) + "\n", encoding="utf-8")


def psql(sql):
    exists = re.search(r"count\(\*\) FROM pg_database WHERE datname = '([a-z0-9_]+)'", sql)
    create = re.match(r"CREATE DATABASE ([a-z0-9_]+) OWNER (fcb(?:_owner)?)", sql)
    limited = "FROM pg_roles WHERE rolname = 'fcb_owner'" in sql
    rename = re.match(r"ALTER DATABASE ([a-z0-9_]+) RENAME TO ([a-z0-9_]+)", sql)
    if exists:
        print(1 if exists.group(1) in databases() else 0)
    elif limited:
        print(1 if (STATE / "limited_logins").exists() else 0)  # a server that uses fcb_owner and fcb_app
    elif create:
        save(databases() + [create.group(1)])
        log(f"create {create.group(1)}")
        with open(STATE / "owners", "a", encoding="utf-8") as handle:  # who owns each database that was made (a test reads it)
            handle.write(f"{create.group(1)} {create.group(2)}\n")
    elif rename:
        names = [rename.group(2) if name == rename.group(1) else name for name in databases()]
        save(names)
        log(f"rename {rename.group(1)} {rename.group(2)}")
    elif "pg_terminate_backend" in sql:
        log("terminate")
    elif "core_user" in sql:
        print("accounts: 3")
    elif "core_auditevent" in sql:
        print("audit events: 6, last id 6")


def main(args):
    command, rest = args[0], args[1:]
    if command in ("stop", "start"):
        log(f"{command} {' '.join(rest)}")
        return 0
    if command == "run":
        sent = 0 if sys.stdin.isatty() else len(sys.stdin.buffer.read())  # restore.sh streams the uploads archive in; read it all, as tar would
        log("run " + " ".join(rest) + (f" <stdin {sent} bytes" if sent else ""))
        return 0
    assert command == "exec" and rest[:1] == ["-T"], args
    service, tool, tail = rest[1], rest[2], rest[3:]
    if service == "db" and tool == "pg_dump":
        with open(STATE / "dump-args", "a", encoding="utf-8") as handle:  # what pg_dump was asked, one run per line (a test reads it)
            handle.write(" ".join(tail) + "\n")
        if (STATE / "fail_dump").exists():
            return 2
        sys.stdout.buffer.write(b"PGDMP" + (STATE / "dump.bin").read_bytes())
    elif service == "db" and tool == "pg_restore" and tail[:1] == ["--list"]:
        return 0 if sys.stdin.buffer.read().startswith(b"PGDMP") else 1
    elif service == "db" and tool == "pg_restore":
        data = sys.stdin.buffer.read()
        if (STATE / "fail_restore").exists():
            return 3
        log(f"restore {tail[tail.index('-d') + 1]} {len(data)}" + (" role fcb_owner" if "--role=fcb_owner" in tail else ""))
    elif service == "db" and tool == "psql":
        psql(tail[-1])
    elif service == "db" and tool == "bash":  # the roles script, run on the restored database
        log("roles " + " ".join(tail))
    elif service == "web" and tool == "tar":
        if (STATE / "web_down").exists():
            return 1
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for folder in ("media", "private_media"):
                if (STATE / "uploads" / folder).is_dir():
                    archive.add(STATE / "uploads" / folder, arcname=folder)
        sys.stdout.buffer.write(gzip.compress(buffer.getvalue()))
    elif service == "web" and tool == "sh":
        ledger = STATE / "ledger.jsonl"
        if not ledger.exists() or not ledger.stat().st_size:
            return 1
        sys.stdout.buffer.write(ledger.read_bytes())
    else:
        sys.stderr.write(f"fake compose does not know: {args}\n")
        return 99
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
