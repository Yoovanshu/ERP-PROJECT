"""The demo sign-ins: at least two accounts for each kind of user, all working, and the printed sheet matching them.

The sheet (`python manage.py demo_logins`) is what the owner keeps on the Desktop and hands to the department for a trial,
so a missing or broken account is a real problem, not a detail.
"""
import json
from io import StringIO

import pytest
from django.conf import settings as django_settings
from django.core.management import call_command
from django.test import Client

from core.demo import DEMO_PASSWORD, PERSONAS
from core.models import User

KINDS = ["Student", "Faculty", "Office staff", "Dean and admin"]


@pytest.fixture
def demo_users(db, roles, settings):
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    call_command("seed_demo", "--only", "core", stdout=StringIO())
    return {user.email: user for user in User.objects.filter(email__in=[p["email"] for p in PERSONAS])}


def test_every_kind_of_user_has_at_least_two_demo_accounts():
    for kind in KINDS:
        accounts = [p["email"] for p in PERSONAS if p.get("kind") == kind]
        assert len(accounts) >= 2, f"Only {len(accounts)} demo account(s) for '{kind}': the owner's sheet promises two or more."


def test_every_persona_has_a_kind_and_a_unique_email():
    assert all(p.get("kind") in KINDS for p in PERSONAS), "A persona has no kind, or a kind the sheet does not list."
    emails = [p["email"] for p in PERSONAS]
    assert len(emails) == len(set(emails))


def test_every_demo_account_exists_and_signs_in_with_the_demo_password(demo_users):
    assert set(demo_users) == {p["email"] for p in PERSONAS}
    assert all(user.check_password(DEMO_PASSWORD) and user.is_active for user in demo_users.values())


def test_the_second_office_login_and_the_dean_have_their_roles(demo_users):
    assert "office_staff" in demo_users["office@fcb.example"].role_keys
    assert "office_staff" in demo_users["office2@fcb.example"].role_keys
    assert "dean" in demo_users["dean@fcb.example"].role_keys
    assert "super_admin" in demo_users["admin@fcb.example"].role_keys


def test_the_sheet_lists_every_account_and_the_password(demo_users):
    out = StringIO()
    call_command("demo_logins", stdout=out)
    text = out.getvalue()
    assert DEMO_PASSWORD in text
    assert all(p["email"] in text for p in PERSONAS)
    assert "not created yet" not in text
    assert all(kind.upper() in text for kind in KINDS)


def test_the_sheet_says_so_when_an_account_has_not_been_created(db):
    out = StringIO()
    call_command("demo_logins", stdout=out)
    assert "not created yet" in out.getvalue()


def test_saving_the_sheet_keeps_an_earlier_file(db, tmp_path):
    target = tmp_path / "FCB-ERP Logins.txt"
    target.write_text("earlier contents", encoding="utf-8")
    call_command("demo_logins", "--file", str(target), stdout=StringIO())
    assert DEMO_PASSWORD in target.read_text(encoding="utf-8")
    kept = [p for p in tmp_path.iterdir() if p.name.startswith("FCB-ERP Logins (earlier")]
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "earlier contents"


# --- the demo data protection officer -------------------------------------------------------------

OFFICER = "dpo@fcb.example"


@pytest.fixture
def demo_officer(db, roles, settings):
    """The demo database with the people and privacy modules, so the officer is linked to her faculty record and holds her role."""
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    call_command("seed_demo", "--only", "core", "academics", "people", "privacy", stdout=StringIO())
    return User.objects.get(email=OFFICER)


def test_the_demo_officer_is_a_faculty_member_who_holds_the_officer_role(demo_officer):
    from modules.people.models import Faculty

    assert set(demo_officer.role_keys) == {"faculty", "data_protection_officer"}
    assert demo_officer.check_password(DEMO_PASSWORD) and demo_officer.is_active
    assert not demo_officer.is_staff and not demo_officer.is_superuser
    assert [p["kind"] for p in PERSONAS if p["email"] == OFFICER] == ["Faculty"]
    assert Faculty.objects.get(user=demo_officer).is_demo is True


def test_the_demo_officer_is_fictional_and_not_one_of_the_real_staff(demo_officer):
    seed = json.loads((django_settings.BASE_DIR / "seed" / "people.json").read_text(encoding="utf-8"))
    real = {row["full_name"].lower() for key in ("faculty", "staff") for row in seed[key]}
    assert len(real) > 40  # the directory was read, so the check below is not an empty one
    assert demo_officer.get_full_name().lower() not in real
    assert not {row["email"] for row in seed["faculty"] if row["email"]} & {demo_officer.email}
    assert demo_officer.email.endswith("@fcb.example")


def test_the_demo_officer_gets_no_two_step_secret_like_the_other_staff_personas(demo_officer):
    others = User.objects.filter(email__in=["office@fcb.example", "dean@fcb.example"])
    assert not demo_officer.two_step_enabled and demo_officer.two_step_secret == ""
    assert all(not other.two_step_enabled and other.two_step_secret == "" for other in others)


def test_the_demo_officer_signs_in_with_one_click_and_reaches_the_queue(demo_officer):
    client = Client()
    assert client.post("/accounts/demo-login/", {"email": OFFICER}).status_code == 302
    assert client.get("/portal/privacy/requests/").status_code == 200  # the queue; a teacher who is not the officer is refused (tests of the privacy module)


def test_where_two_step_is_required_the_demo_officer_is_sent_to_set_it_up_like_office_staff(demo_officer, settings):
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": True}
    for email in (OFFICER, "office@fcb.example"):
        client = Client()
        client.post("/accounts/demo-login/", {"email": email})
        assert client.get("/portal/").headers["Location"] == "/accounts/two-step/setup/", email


def test_the_sheet_and_the_login_cards_list_the_demo_officer(demo_officer):
    out = StringIO()
    call_command("demo_logins", stdout=out)
    assert OFFICER in out.getvalue() and "data protection officer" in out.getvalue()
    page = Client().get("/accounts/login/").content.decode()
    assert OFFICER in page and "Leena Dsouza" in page and "data protection officer" in page
