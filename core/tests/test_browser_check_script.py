"""The browser check (scripts/dev/browser_check.py) is a tool, not part of the site, but it must stay runnable and must never touch the real data.

These tests need no browser. They check that the script explains itself, that every check it lists exists, that the copy it works on is a copy (the source
database is only read), that the settings of the copy point nowhere near the project's own data folders, and that the pretend Google round-trips.
"""
import contextlib
import importlib
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

ROOT = Path(settings.BASE_DIR)
DEV = ROOT / "scripts" / "dev"
SCRIPT = DEV / "browser_check.py"
FEATURES = ["rate_limits", "two_step", "invites", "google", "passkeys", "onboarding", "privacy", "audit_backup", "refusals"]


@pytest.fixture
def lib(monkeypatch):
    """The `browser_lib` package of scripts/dev, importable the way the script imports it."""
    monkeypatch.syspath_prepend(str(DEV))
    for name in [name for name in sys.modules if name == "browser_lib" or name.startswith("browser_lib.")]:
        monkeypatch.delitem(sys.modules, name)
    return importlib.import_module("browser_lib")


def run_script(*arguments, cwd):
    return subprocess.run([sys.executable, str(SCRIPT), *arguments], cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=120)


def test_the_script_explains_itself_from_any_folder(tmp_path):
    result = run_script("--help", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "--only" in result.stdout and "--keep" in result.stdout and "--screenshots" in result.stdout and "--self-test" in result.stdout and "Exit code" in result.stdout


def test_the_layout_detectors_see_a_page_made_to_have_each_fault(tmp_path):
    """Needs Chromium: skipped where there is none. A crawl that reports nothing means nothing unless the detectors are known to work."""
    result = run_script("--self-test", cwd=tmp_path)
    said = result.stdout + result.stderr
    if "Executable doesn't exist" in said or "playwright install" in said or "Playwright is not installed" in said:
        pytest.skip("Playwright or Chromium is not installed here")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "700 px box (yes)" in result.stdout and "button label that do not fit (yes)" in result.stdout and "broken image (yes)" in result.stdout


def test_the_script_lists_the_layout_and_all_nine_feature_checks(tmp_path):
    result = run_script("--list", cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    for name in ["layout", *FEATURES]:
        assert name in result.stdout


def test_an_unknown_check_name_is_refused_with_the_names(tmp_path):
    result = run_script("--only", "nonsense", cwd=tmp_path)
    assert result.returncode == 2 and "rate_limits" in result.stderr


def test_every_listed_check_is_a_function_in_its_module(lib, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    check = importlib.import_module("browser_check")
    assert sorted(check.CHECKS) == sorted(FEATURES)
    for name in FEATURES:
        module, function, line = check.CHECKS[name]
        assert callable(getattr(importlib.import_module(f"browser_lib.{module}"), function)) and line


def test_a_missing_source_database_is_reported_not_created(lib, tmp_path):
    from browser_lib import site

    with pytest.raises(site.SourceMissing):
        site.make_work_folder(tmp_path / "nothing.sqlite3")
    assert not (tmp_path / "nothing.sqlite3").exists()


def test_the_copy_is_a_copy_and_the_source_is_never_written(lib, tmp_path):
    from browser_lib import site

    source = tmp_path / "db.sqlite3"
    with contextlib.closing(sqlite3.connect(str(source))) as database:
        database.execute("CREATE TABLE people (name TEXT)")
        database.execute("INSERT INTO people VALUES ('Asha')")
        database.commit()
    (tmp_path / "private_media").mkdir()
    (tmp_path / "private_media" / "photo.png").write_bytes(b"png")
    before = source.read_bytes()
    work = site.make_work_folder(source)
    try:
        with contextlib.closing(sqlite3.connect(str(work / "db.sqlite3"))) as copy:
            assert copy.execute("SELECT name FROM people").fetchall() == [("Asha",)]
            copy.execute("INSERT INTO people VALUES ('Changed in the copy')")
            copy.commit()
        assert source.read_bytes() == before  # the original did not change by a byte
        assert (work / "private_media" / "photo.png").read_bytes() == b"png" and (tmp_path / "private_media" / "photo.png").exists()
        assert (work / "db.pristine.sqlite3").is_file()  # a clean copy to go back to
        assert work not in source.parents
    finally:
        import shutil

        shutil.rmtree(work, ignore_errors=True)


def test_the_settings_of_the_copy_point_into_its_own_folder_only(tmp_path):
    program = ("import json; from django.conf import settings; "
               "print(json.dumps([str(settings.DATABASES['default']['NAME']), str(settings.MEDIA_ROOT), str(settings.PRIVATE_MEDIA_ROOT), "
               "str(settings.BACKUP_DIR), settings.CACHES['default']['LOCATION'], settings.EMAIL_BACKEND]))")
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "browser_lib.settings", "PYTHONPATH": os.pathsep.join([str(ROOT), str(DEV)]), "FCB_BROWSER_CHECK_DIR": str(tmp_path)}
    result = subprocess.run([sys.executable, "-c", program], cwd=tmp_path, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert result.returncode == 0, result.stderr
    import json

    *folders, mail = json.loads(result.stdout)
    assert all(Path(folder).is_relative_to(tmp_path) for folder in folders), folders
    assert mail.endswith("filebased.EmailBackend")  # nothing is sent


def test_the_pretend_google_hands_back_who_chose_their_account(lib):
    from browser_lib import fake_google_provider as fake

    code = fake.encode_code({"email": "asha@fcb.example", "hd": "fcb.example", "verified": True}, "nonce-1")
    assert fake.decode_code(code) == {"email": "asha@fcb.example", "hd": "fcb.example", "verified": True, "nonce": "nonce-1", "sub": "1130000000000000009"}
    assert fake.START_PAGE.match("http://localhost:8000/accounts/google/") and fake.START_PAGE.match("http://localhost:8000/accounts/google/?next=%2Fportal%2F")
    assert not fake.START_PAGE.match("http://localhost:8000/accounts/google/callback/?code=x")


def test_the_layout_crawl_leaves_out_addresses_that_hand_over_a_file(lib):
    from browser_lib import layout

    for address in ("/portal/analytics/reports/fees/?format=xlsx", "/research/phd/abc.ics", "/portal/x/export/", "/files/abc/download"):
        assert layout.is_download(address), address
    assert not layout.is_download("/portal/fees/") and layout.pattern_of("/portal/attendance/classes/72cb32d9-9a55-4c96-9f15-45da6944308b/") == "/portal/attendance/classes/{id}/"


def test_the_same_problem_on_different_records_is_one_line_in_the_report(lib):
    from browser_lib import layout

    first = layout.plain_detail("500 http://localhost:54029/files/0f80f4ed-9667-4843-a835-8fa188527607/")
    second = layout.plain_detail("500 http://localhost:41111/files/7d4f1d2f-a95d-481d-90bc-415a79ef92c8/")
    assert first == second == "500 http://localhost/files/{id}/"


def test_a_welcome_link_never_reaches_the_results_table(lib):
    from browser_lib.context import tidy

    shown = tidy("the page said: Asha can now sign in. http://localhost:8000/accounts/welcome/MTMz/dh4x5f-f1885f8075a753764985a637867ba9bb/ and more")
    assert "dh4x5f" not in shown and "MTMz" not in shown and "/accounts/welcome/<id>/<token>/" in shown
