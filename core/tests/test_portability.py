"""Portability guards: the project must keep working after its folder is moved, renamed, bundled and unpacked
somewhere else (for example onto an SSD and back after reinstalling a Mac).

 If one fails, someone has added a
hard-coded folder, a script that only works from one place, or a setting that depends on where a command was run.
"""
import contextlib
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import venv
from pathlib import Path

import pytest
from django.conf import settings

ROOT = Path(settings.BASE_DIR)
SCRIPTS = ROOT / "scripts"

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="checks the macOS and Linux shell scripts; Windows has its own (test_windows.py)")

# --- 1. No folder names written into the project --------------------------------------------------------------

SKIP_DIRS = {".git", "__pycache__", "node_modules", "private_media", "media", "staticfiles", "backups", ".pytest_cache", "worktrees"}
TEXT_SUFFIXES = {".py", ".sh", ".md", ".txt", ".yaml", ".yml", ".html", ".css", ".js", ".json", ".toml", ".cfg", ".ini",
                 ".example", ".svg"}
# A path under someone's home folder: /Users/<name>, /home/<name>, C:\Users\ (built in pieces so this file does not match itself).
USER_PATH = re.compile("/" + "Users/[A-Za-z0-9._-]+|/" + "home/[A-Za-z0-9._-]+|[A-Za-z]:" + "\\\\Users" + "\\\\")


def project_text_files():
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith((".venv", "preview", "fcb-test-files"))]
        for name in files:
            path = Path(folder) / name
            if path.suffix in TEXT_SUFFIXES or name in {"Dockerfile", ".gitignore", ".dockerignore", ".env.example"}:
                if path.stat().st_size < 2_000_000:
                    yield path


def test_no_personal_folder_paths_are_written_into_the_project():
    found = []
    for path in project_text_files():
        if path == Path(__file__):
            continue
        for number, line in enumerate(path.read_text(errors="ignore", encoding="utf-8").splitlines(), start=1):
            if USER_PATH.search(line):
                found.append(f"{path.relative_to(ROOT)}:{number}")
    assert not found, (
        "These lines name a folder on one particular computer, which breaks when the project is moved or copied: "
        + ", ".join(found[:12]) + ". Use a path relative to the file, or settings.BASE_DIR."
    )


def test_docker_projects_have_a_fixed_name():
    """Without `name:` Docker names its volumes after the folder, so renaming the folder would orphan the data."""
    for name in ("compose.yaml", "compose.prod.yaml"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert re.search(r"^name: fcb-digital-campus\s*$", text, flags=re.M), f"{name} needs a top-level 'name: fcb-digital-campus'."


# --- 2. Settings do not depend on where a command is run from --------------------------------------------------

def test_relative_paths_in_the_environment_mean_inside_the_project_folder(tmp_path):
    program = (
        "import json; from django.conf import settings; "
        "print(json.dumps([str(settings.DATABASES['default']['NAME']), str(settings.MEDIA_ROOT), str(settings.PRIVATE_MEDIA_ROOT)]))"
    )
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings.dev", "PYTHONPATH": str(ROOT),
           "DATABASE_URL": "sqlite:///db.sqlite3", "MEDIA_ROOT": "./media", "PRIVATE_MEDIA_ROOT": "./private_media"}
    result = subprocess.run([sys.executable, "-c", program], cwd=tmp_path, env=env, capture_output=True, text=True)  # a different folder
    assert result.returncode == 0, result.stderr
    database, media, private = json.loads(result.stdout)
    assert Path(database) == ROOT / "db.sqlite3"
    assert Path(media) == ROOT / "media"
    assert Path(private) == ROOT / "private_media"


def test_tests_never_write_into_the_real_upload_folders():
    assert not str(settings.PRIVATE_MEDIA_ROOT).startswith(str(ROOT)), "Tests must use a throwaway folder (config/settings/test.py)."
    assert not str(settings.MEDIA_ROOT).startswith(str(ROOT))


# --- 3. The scripts ---------------------------------------------------------------------------------------------

SCRIPT_FILES = ["setup.sh", "start.sh", "lib/common.sh"]


@posix_only
@pytest.mark.parametrize("name", SCRIPT_FILES)
def test_scripts_are_valid_shell(name):
    result = subprocess.run(["bash", "-n", str(SCRIPTS / name)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@posix_only
@pytest.mark.parametrize("name", ["setup.sh", "start.sh"])
def test_scripts_find_the_project_from_their_own_location(name):
    """Each script starts by changing into its own project folder, so it works from anywhere and after a move."""
    assert 'cd "$(dirname "$0")/.."' in (SCRIPTS / name).read_text(encoding="utf-8")


@posix_only
@pytest.mark.parametrize("name", ["setup.sh", "start.sh"])
def test_scripts_explain_themselves(name, tmp_path):
    result = subprocess.run(["bash", str(SCRIPTS / name), "--help"], cwd=tmp_path, capture_output=True, text=True)  # from another folder
    assert result.returncode == 0, result.stderr
    assert "bash scripts/" in result.stdout


# --- 4. The Python environment survives a move -----------------------------------------------------------------

def load_relocator():
    spec = importlib.util.spec_from_file_location("relocatable_venv", SCRIPTS / "lib" / "relocatable_venv.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_shell(shell, folder, command):
    result = subprocess.run([shell, "-c", f'cd "$1" && {command}', "_", str(folder)], capture_output=True, text=True)
    assert result.returncode == 0, f"{shell}: {result.stdout}{result.stderr}"
    return result.stdout.strip()


def write_command(env_dir):
    """A command like pytest or pip, written the way pip writes it: a direct first line, or (when the path has a space,
    which a first line cannot hold) a /bin/sh line that starts Python."""
    command = env_dir / "bin" / "showprefix"
    python = f"{env_dir}/bin/python3"
    if " " in python:
        command.write_text(f"#!/bin/sh\n'\'\'exec' \"{python}\" \"$0\" \"$@\"\n' \'\'\'\nimport sys\nprint(sys.prefix)\n", encoding="utf-8")
    else:
        command.write_text(f"#!{python}\nimport sys\nprint(sys.prefix)\n", encoding="utf-8")
    command.chmod(0o755)
    return command


@pytest.mark.parametrize("start", [Path("plain") / "campus", Path("Original folder (1)") / "campus's copy"],
                         ids=["path without spaces", "path with spaces and an apostrophe"])
@posix_only
def test_environment_still_works_after_the_folder_is_moved_and_renamed(tmp_path, start):
    relocator = load_relocator()
    before = tmp_path / start
    env_dir = before / ".venv"
    venv.EnvBuilder(with_pip=False, symlinks=True).create(env_dir)
    write_command(env_dir)

    changed = {path.name for path in relocator.relocate(env_dir)}
    assert {"showprefix", "activate"} <= changed
    assert relocator.relocate(env_dir) == [], "running it a second time must change nothing"
    assert relocator.relocate(env_dir, check_only=True) == []

    # Move it twice, to places with spaces and brackets in the name. Nothing is repaired in between.
    for step, target in enumerate([tmp_path / "somewhere else" / "Renamed Folder", tmp_path / "third (final)" / "x y"]):
        target.parent.mkdir(parents=True)
        shutil.move(str(before), str(target))
        before = target
        new_env = target / ".venv"
        shown = subprocess.run([str(new_env / "bin" / "showprefix")], capture_output=True, text=True)
        assert shown.returncode == 0, shown.stderr
        assert os.path.realpath(shown.stdout.strip()) == os.path.realpath(new_env), f"move {step + 1}: the command used the old location"
        for shell in [s for s in ("bash", "zsh") if shutil.which(s)]:
            lines = run_shell(shell, target, 'source .venv/bin/activate && echo "$VIRTUAL_ENV" && command -v python').splitlines()
            assert os.path.realpath(lines[0]) == os.path.realpath(new_env), f"{shell}, move {step + 1}: activate points at the old folder"
            assert os.path.realpath(lines[1]) == os.path.realpath(new_env / "bin" / "python"), f"{shell}: python is not the environment's"

    # The repair step run after a move refreshes the files nothing uses (so the old folder name does not linger),
    # and is a no-op the next time.
    final_env = before / ".venv"
    assert "pyvenv.cfg" in {path.name for path in relocator.relocate(final_env)}
    assert shlex.quote(str(final_env)) in (final_env / "pyvenv.cfg").read_text(encoding="utf-8")
    assert relocator.relocate(final_env, check_only=True) == []


# --- 5. The bundle -----------------------------------------------------------------------------------------------

def make_small_project(base, name="My Campus Project"):
    project = base / name
    (project / "scripts" / "lib").mkdir(parents=True)
    shutil.copy(SCRIPTS / "bundle.sh", project / "scripts" / "bundle.sh")
    shutil.copy(SCRIPTS / "lib" / "common.sh", project / "scripts" / "lib" / "common.sh")
    (project / "manage.py").write_text("# stands in for the real manage.py\n", encoding="utf-8")
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / ".venv" / "bin" / "python").write_text("not part of a bundle", encoding="utf-8")
    (project / ".venv.old-20260101-000000").mkdir()
    (project / ".venv.old-20260101-000000" / "x").write_text("nor this", encoding="utf-8")
    (project / "app" / "__pycache__").mkdir(parents=True)
    (project / "app" / "__pycache__" / "x.pyc").write_bytes(b"cache")
    (project / "private_media").mkdir()
    (project / "private_media" / "receipt.pdf").write_bytes(b"%PDF-1.4 receipt")
    (project / "backups").mkdir()
    (project / "backups" / "earlier.sqlite3").write_bytes(b"an earlier backup")
    # closing(): a bare `with sqlite3.connect()` commits but leaves the file open, and bundle.sh rightly refuses to pack an open database
    with contextlib.closing(sqlite3.connect(project / "db.sqlite3")) as db:
        db.execute("create table core_user (id integer primary key, email text)")
        db.executemany("insert into core_user (email) values (?)", [("a@x",), ("b@x",), ("c@x",)])
        db.commit()
    return project
