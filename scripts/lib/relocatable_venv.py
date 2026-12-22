"""Make a virtual environment (.venv) survive being moved or renamed.

A virtual environment writes the absolute path of its own folder into its `activate` scripts and into the first
line of every command it installs (pytest, pip, gunicorn and so on). Move or rename the project folder and those
paths point at nothing: `source .venv/bin/activate` puts a missing folder on PATH and `pytest` answers
"bad interpreter".

This script rewrites those few files so that they work out where they are at the moment they run:

  * `activate` computes VIRTUAL_ENV from its own location (bash and zsh).
  * every installed command starts with a tiny `/bin/sh` line that runs the `python` sitting next to it.
  * `activate.csh`, `activate.fish` and the `command =` line of `pyvenv.cfg` get the current folder written in
    (they are not used here; this stops an old path lingering). The original lines inside `activate` are left
    as they are: the new block overrides them.

Use:

    python scripts/lib/relocatable_venv.py .venv            fix whatever needs fixing
    python scripts/lib/relocatable_venv.py .venv --check    only report; exit code 1 if something needs fixing

It is safe to run as often as you like: it touches only files that still need it. `scripts/setup.sh` and
`scripts/start.sh` run it every time, so a folder that was moved is put right by itself. It uses only the
standard library and never deletes anything.

If you install a package by hand (`pip install ...`) the new command it brings has an absolute path again until
the next `bash scripts/setup.sh`; nothing breaks until the folder is moved.
"""
import os
import re
import shlex
import shutil
import sys
from pathlib import Path

MARK = "# FCB: location-independent"

# Inserted into `activate` just before it saves PATH. Works in bash and zsh (BASH_SOURCE in bash, $0 when sourced in zsh).
ACTIVATE_BLOCK = (
    MARK + " (added by scripts/lib/relocatable_venv.py; safe to run again).\n"
    "# VIRTUAL_ENV is worked out from where this file is, so the project folder can be moved or renamed.\n"
    'VIRTUAL_ENV="$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]:-$0}")/.." > /dev/null 2>&1 && pwd)"\n'
    "export VIRTUAL_ENV\n"
    "# On a Mac, PDF letters need Homebrew's Pango; tell the loader where Homebrew keeps its libraries.\n"
    'if [ "$(uname)" = "Darwin" ]; then\n'
    "    for _fcb_lib in /opt/homebrew/lib /usr/local/lib; do\n"
    '        if [ -d "$_fcb_lib" ]; then\n'
    '            case ":${DYLD_FALLBACK_LIBRARY_PATH:-}:" in\n'
    '                *":$_fcb_lib:"*) ;;\n'
    '                *) export DYLD_FALLBACK_LIBRARY_PATH="$_fcb_lib:${DYLD_FALLBACK_LIBRARY_PATH:-}" ;;\n'
    "            esac\n"
    "        fi\n"
    "    done\n"
    "    unset _fcb_lib\n"
    "fi\n"
    "\n"
)

DIRECT_SHEBANG = re.compile(rb"^#!\s*(/\S*/(python[0-9.]*))\s*$")
TRAMPOLINE = re.compile(rb"^'''exec' (?:\"[^\"]*\"|'[^']*'|\S+) \"\$0\" \"\$@\"\s*$")
RELOCATABLE_EXEC = b'\'\'\'exec\' "$(dirname "$0")/python" "$0" "$@"'
RELOCATABLE_HEAD = b"#!/bin/sh\n" + RELOCATABLE_EXEC + b"\n' '''\n"


def _write_keeping_mode(path, data):
    """Replace a file's contents in one step, keeping its permissions (so scripts stay runnable)."""
    temp = path.with_name(path.name + ".fcb-tmp")
    temp.write_bytes(data)
    shutil.copymode(path, temp)
    os.replace(temp, path)


def patch_activate(path, write=True):
    """Make `activate` find its own folder. Returns True if the file changed (or would, when write is False)."""
    text = path.read_text(encoding="utf-8")
    if MARK in text:
        return False
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if line.startswith("_OLD_VIRTUAL_PATH="):
            if write:
                lines.insert(index, ACTIVATE_BLOCK)
                _write_keeping_mode(path, "".join(lines).encode())
            return True
    return False  # an unfamiliar activate script: leave it alone rather than guess


def patch_command(path, venv_bin_names, write=True):
    """Make an installed command start `python` from its own folder.
    Returns True if the file changed (or would, when write is False)."""
    with path.open("rb") as handle:
        if handle.read(2) != b"#!":
            return False
    data = path.read_bytes()
    first, _, rest = data.partition(b"\n")
    direct = DIRECT_SHEBANG.match(first)
    if direct:
        if direct.group(2).decode() not in venv_bin_names:
            return False  # points at some other Python, not this environment's: not ours to change
        if write:
            _write_keeping_mode(path, RELOCATABLE_HEAD + rest)
        return True
    if first.strip() == b"#!/bin/sh":
        second, _, after = rest.partition(b"\n")
        if TRAMPOLINE.match(second) and b"$(dirname" not in second:
            if write:
                _write_keeping_mode(path, b"#!/bin/sh\n" + RELOCATABLE_EXEC + b"\n" + after)
            return True
    return False


# (file, the one line to keep current). Each rewrite is anchored to a whole line, so running it twice changes nothing.
LOCATION_LINES = (
    ("bin/activate.csh", re.compile(r"^(setenv VIRTUAL_ENV ).*$", re.M)),
    ("bin/activate.fish", re.compile(r"^(set -gx VIRTUAL_ENV ).*$", re.M)),
    ("pyvenv.cfg", re.compile(r"^(command = .* -m venv ).*$", re.M)),
)


def patch_location_line(path, pattern, venv, write=True):
    """Write the current environment folder into one line of a file. Returns True if the file changed (or would)."""
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    updated = pattern.sub(lambda match: match.group(1) + shlex.quote(str(venv)), text)
    if updated == text:
        return False
    if write:
        _write_keeping_mode(path, updated.encode())
    return True


def relocate(venv, check_only=False):
    """Fix everything in the environment at `venv`. Returns the list of files that were (or would be) changed."""
    venv = Path(os.path.abspath(venv))
    bin_dir = venv / "bin"
    if not (bin_dir / "python").exists():
        raise SystemExit(f"{venv} does not look like a virtual environment (no bin/python).")
    write = not check_only
    changed = []
    names = {p.name for p in bin_dir.iterdir() if p.name.startswith("python")}

    activate = bin_dir / "activate"
    if activate.is_file() and patch_activate(activate, write):
        changed.append(activate)

    for path in sorted(bin_dir.iterdir()):
        if path.is_symlink() or not path.is_file() or path.name.startswith("activate"):
            continue
        if patch_command(path, names, write):
            changed.append(path)

    for name, pattern in LOCATION_LINES:
        path = venv / name
        if patch_location_line(path, pattern, venv, write):
            changed.append(path)
    return changed


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    flags = {a for a in argv if a.startswith("--")}
    if len(args) != 1 or not flags <= {"--check", "--quiet"}:
        print("usage: python scripts/lib/relocatable_venv.py VENV [--check] [--quiet]")
        return 2
    changed = relocate(args[0], check_only="--check" in flags)
    if "--check" in flags:
        if changed:
            print(f"{len(changed)} file(s) in {args[0]} still point at an old folder.")
            return 1
        print("The environment does not depend on where the folder is.")
        return 0
    if changed and "--quiet" not in flags:
        print(f"Made the environment independent of the folder location ({len(changed)} files updated).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
