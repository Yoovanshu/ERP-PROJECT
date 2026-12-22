"""Recovery codes: shown once, only a hash kept, one use each, counted against the two-step limit, an email when one is used, and
new ones need the password or a current code typed again."""
import re

import pyotp
import pytest
from django.contrib.auth.hashers import check_password
from django.core import mail
from django.test import Client
from django.utils import timezone

from core import recovery_codes, signin_guard
from core.models import AuditEvent, Notification, RecoveryCode
from core.tests.helpers import sign_in

from .account_cast import build_cast, fresh, login

SHAPE = re.compile(r"^[a-hj-km-np-z2-9]{4}-[a-hj-km-np-z2-9]{4}$")


@pytest.fixture
def cast(make_user):
    return build_cast(make_user)


@pytest.fixture
def codes(cast):
    """Ten codes for the person who has two-step on."""
    return recovery_codes.make_codes(cast.person, by=cast.person)


def at_the_code_page(user):
    """A browser that has typed the password and now waits at the two-step page."""
    client = Client()
    assert sign_in(client, user.email).status_code == 302
    return client


# --- making them: shown once, hash only --------------------------------------------------------------

def test_turning_on_two_step_shows_ten_codes_once(make_user):
    user = make_user("fresh@test.example", "student")
    client = Client()
    sign_in(client, user.email)
    client.get("/accounts/two-step/setup/")
    done = client.post("/accounts/two-step/setup/", {"code": pyotp.TOTP(client.session["two_step_pending"]).now()})
    shown = done.context["codes"]
    assert done.status_code == 200 and len(shown) == 10 and len(set(shown)) == 10
    assert all(SHAPE.match(code) for code in shown)
    assert all(code in done.content.decode() for code in shown)
    assert "no-store" in done["Cache-Control"]
    assert b"Download as a text file" in done.content and b"data-print" in done.content and b"onclick" not in done.content
    again = client.get("/portal/account/")  # the codes are gone: not on My account, not in the session
    assert not any(code in again.content.decode() for code in shown)
    assert client.get("/accounts/two-step/setup/").status_code == 302  # two-step is on now, so the page is not shown again
    assert fresh(user).two_step_enabled and recovery_codes.remaining(user) == 10


def test_only_a_salted_hash_is_stored_never_the_code(cast, codes):
    rows = list(RecoveryCode.objects.filter(user=cast.person))
    assert len(rows) == 10
    for code in codes:
        plain = code.replace("-", "")
        assert all(plain not in row.code_hash and code not in row.code_hash for row in rows)
        assert sum(check_password(plain, row.code_hash) for row in rows) == 1
    assert len({row.code_hash for row in rows}) == 10  # a random salt for each code
    assert not any(code in str(AuditEvent.objects.values_list("summary", "changes")) for code in codes)


def test_the_download_link_carries_the_text_and_needs_no_script(make_user):
    user = make_user("fresh@test.example", "student")
    client = Client()
    sign_in(client, user.email)
    client.get("/accounts/two-step/setup/")
    page = client.post("/accounts/two-step/setup/", {"code": pyotp.TOTP(client.session["two_step_pending"]).now()}).content.decode()
    href = re.search(r'href="(data:text/plain;charset=utf-8,[^"]+)"', page).group(1)
    assert "download=" in page and "fresh%40test.example" in href and "%0A" in href
    assert "<script" not in page.split("recovery-codes")[1].split("</ol>")[1].split("</main>")[0]


# --- using one -----------------------------------------------------------------------------------------

def test_a_recovery_code_signs_in_once_and_is_used_up(cast, codes):
    client = at_the_code_page(cast.person)
    response = client.post("/accounts/two-step/recovery/", {"code": codes[0]}, follow=True)
    assert client.session["two_step_ok"] is True and response.status_code == 200
    assert "You have 9 left" in [str(m) for m in response.context["messages"]][0]
    used = RecoveryCode.objects.filter(user=cast.person, used_at__isnull=False)
    assert used.count() == 1 and recovery_codes.remaining(cast.person) == 9
    second = at_the_code_page(cast.person)
    refused = second.post("/accounts/two-step/recovery/", {"code": codes[0]})
    assert refused.status_code == 200 and not second.session.get("two_step_ok")
    assert b"did not match, or it was already used" in refused.content
    assert recovery_codes.remaining(cast.person) == 9


def test_the_code_may_be_typed_in_capitals_with_spaces_or_without_the_hyphen(cast, codes):
    client = at_the_code_page(cast.person)
    assert client.post("/accounts/two-step/recovery/", {"code": " " + codes[1].upper().replace("-", " ") + " "}).status_code == 302
    other = at_the_code_page(cast.person)
    assert other.post("/accounts/two-step/recovery/", {"code": codes[2].replace("-", "")}).status_code == 302


def test_a_retired_code_does_not_work(cast, codes):
    RecoveryCode.objects.filter(user=cast.person).update(retired_at=timezone.now())
    assert recovery_codes.use(cast.person, codes[0]) is False and recovery_codes.remaining(cast.person) == 0


def test_a_code_made_for_someone_else_does_not_work(cast, codes, make_user):
    other = make_user("other@test.example", "student")
    turn = recovery_codes.make_codes(other)
    assert recovery_codes.use(other, codes[0]) is False
    assert recovery_codes.use(cast.person, turn[0]) is False


def test_two_requests_with_the_same_code_cannot_both_succeed(cast, codes, monkeypatch):
    """Both read the unused row before either marked it: the conditional UPDATE lets one win."""
    row = RecoveryCode.objects.filter(user=cast.person).first()
    plain = next(code for code in codes if check_password(code.replace("-", ""), row.code_hash))
    real = recovery_codes.active
    stale = list(real(cast.person))
    RecoveryCode.objects.filter(pk=row.pk).update(used_at=timezone.now())  # the other request got there first
    monkeypatch.setattr(recovery_codes, "active", lambda user: stale)
    assert recovery_codes.use(cast.person, plain) is False


def test_using_a_code_is_audited_without_the_code_and_the_person_is_emailed(cast, codes):
    mail.outbox.clear()
    client = at_the_code_page(cast.person)
    client.post("/accounts/two-step/recovery/", {"code": codes[0]})
    entry = AuditEvent.objects.filter(summary__startswith="Recovery code used").get()
    assert entry.actor == cast.person and entry.changes == {"before": {"recovery_codes_left": 10}, "after": {"recovery_codes_left": 9}}
    assert codes[0] not in f"{entry.summary}{entry.changes}"
    sent = [m for m in mail.outbox if m.to == [cast.person.email]]
    assert len(sent) == 1
    assert re.search(r"A recovery code was used to sign in to your account on \w+, \d+ \w+ 20\d\d at \d\d:\d\d\. If this was not you, contact the department office\.", sent[0].body)
    assert codes[0] not in sent[0].body
    assert Notification.objects.filter(user=cast.person, title__startswith="A recovery code was used").exists()


def test_a_warning_appears_when_two_or_fewer_are_left(cast, codes):
    for code in codes[:7]:
        assert recovery_codes.use(cast.person, code)
    assert recovery_codes.remaining(cast.person) == 3
    shown = at_the_code_page(cast.person).post("/accounts/two-step/recovery/", {"code": codes[7]}, follow=True)
    text = " ".join(str(m) for m in shown.context["messages"])
    assert "You have 2 left" in text and "nearly out of recovery codes" in text


def test_no_warning_when_plenty_are_left(cast, codes):
    shown = at_the_code_page(cast.person).post("/accounts/two-step/recovery/", {"code": codes[0]}, follow=True)
    assert "nearly out" not in " ".join(str(m) for m in shown.context["messages"])


# --- the limit --------------------------------------------------------------------------------------------

def test_five_wrong_recovery_codes_sign_the_session_out(cast, codes):
    client = at_the_code_page(cast.person)
    results = [client.post("/accounts/two-step/recovery/", {"code": "abcd-efgh"}).status_code for _ in range(5)]
    assert results == [200, 200, 200, 200, 302]
    assert "_auth_user_id" not in client.session
    assert signin_guard.two_step_locked(cast.person)
    assert AuditEvent.objects.filter(action="two_step_failed", summary="Wrong recovery code").count() == 5
    assert AuditEvent.objects.filter(action="locked", actor=cast.person).exists()


def test_while_locked_even_a_right_code_is_refused_and_stays_unused(cast, codes):
    client = at_the_code_page(cast.person)
    for _ in range(5):
        client.post("/accounts/two-step/recovery/", {"code": "abcd-efgh"})
    again = at_the_code_page(cast.person)
    assert again.post("/accounts/two-step/recovery/", {"code": codes[0]})["Location"].startswith("/accounts/login/")
    assert recovery_codes.remaining(cast.person) == 10 and not again.session.get("two_step_ok")


def test_wrong_codes_of_both_kinds_share_one_count(cast, codes):
    client = at_the_code_page(cast.person)
    for _ in range(3):
        client.post("/accounts/two-step/recovery/", {"code": "abcd-efgh"})
    assert client.post("/accounts/two-step/", {"code": "000000"}).status_code == 200
    assert client.post("/accounts/two-step/", {"code": "000001"}).status_code == 302  # the fifth wrong one of either kind signs out
    assert "_auth_user_id" not in client.session


def test_a_malformed_code_is_a_wrong_code_not_an_error(cast, codes):
    client = at_the_code_page(cast.person)
    for typed in ("x", "ilo0-1111", "abcd-efgh-ijkl", "%%%%"):
        assert client.post("/accounts/two-step/recovery/", {"code": typed}).status_code in (200, 302)
    assert recovery_codes.remaining(cast.person) == 10


def test_the_page_is_for_someone_waiting_at_the_code_page_only(cast, codes, client, make_user):
    assert client.get("/accounts/two-step/recovery/").status_code == 302  # a visitor goes to sign in
    plain = make_user("plain@test.example", "student")
    login(client, plain)
    assert client.get("/accounts/two-step/recovery/").status_code == 302  # no two-step on this account: nothing to get past
    done = Client()
    login(done, cast.person)  # two-step already passed
    assert done.post("/accounts/two-step/recovery/", {"code": codes[0]}).status_code == 302
    assert recovery_codes.remaining(cast.person) == 10


# --- making a new set -------------------------------------------------------------------------------------

def test_new_codes_need_the_password_or_a_code_typed_again(cast, codes):
    client = login(Client(), cast.person)
    nothing = client.post("/portal/account/recovery-codes/", {})
    assert nothing.status_code == 200 and "codes" not in nothing.context
    wrong = client.post("/portal/account/recovery-codes/", {"password": "not-the-password"})
    assert wrong.status_code == 200 and b"did not match" in wrong.content and "codes" not in wrong.context
    assert recovery_codes.remaining(cast.person) == 10 and AuditEvent.objects.filter(action="login_failed", actor=cast.person).exists()


def test_new_codes_with_the_password_retire_the_older_set(cast, codes):
    client = login(Client(), cast.person)
    made = client.post("/portal/account/recovery-codes/", {"password": "fcb-test-2026"})
    fresh_codes = made.context["codes"]
    assert made.status_code == 200 and len(fresh_codes) == 10 and set(fresh_codes).isdisjoint(codes)
    assert "no-store" in made["Cache-Control"]
    assert RecoveryCode.objects.filter(user=cast.person, retired_at__isnull=False).count() == 10
    assert recovery_codes.remaining(cast.person) == 10 and RecoveryCode.objects.filter(user=cast.person).count() == 20
    assert recovery_codes.use(cast.person, codes[0]) is False
    assert recovery_codes.use(cast.person, fresh_codes[0]) is True
    entry = AuditEvent.objects.filter(summary__startswith="New recovery codes made").latest("id")
    assert entry.changes["after"]["recovery_codes_made"] == 10 and "10 older ones retired" in entry.summary


def test_new_codes_with_a_current_two_step_code(cast, codes):
    client = login(Client(), cast.person)
    made = client.post("/portal/account/recovery-codes/", {"code": pyotp.TOTP(cast.secret).now()})
    assert made.status_code == 200 and len(made.context["codes"]) == 10
    again = client.post("/portal/account/recovery-codes/", {"code": pyotp.TOTP(cast.secret).now()})  # the same code cannot be used twice
    assert "codes" not in again.context


def test_a_wrong_code_there_counts_against_the_two_step_limit(cast, codes):
    client = login(Client(), cast.person)
    results = [client.post("/portal/account/recovery-codes/", {"code": "000000"}).status_code for _ in range(5)]
    assert results == [200, 200, 200, 200, 302] and "_auth_user_id" not in client.session


def test_a_person_without_two_step_has_nothing_to_renew(make_user, client):
    plain = make_user("plain@test.example", "student")
    login(client, plain)
    assert client.get("/portal/account/recovery-codes/")["Location"] == "/portal/account/"
    assert client.post("/portal/account/recovery-codes/", {"password": "fcb-test-2026"}).status_code == 302
    assert not RecoveryCode.objects.filter(user=plain).exists()


def test_the_page_needs_a_signed_in_person(client):
    assert client.get("/portal/account/recovery-codes/").status_code == 302


# --- retiring ---------------------------------------------------------------------------------------------

def test_turning_two_step_off_retires_every_code_and_keeps_the_rows(cast, codes):
    client = login(Client(), cast.person)
    assert client.post("/accounts/two-step/off/").status_code == 302
    assert recovery_codes.remaining(cast.person) == 0
    assert RecoveryCode.objects.filter(user=cast.person, retired_at__isnull=False).count() == 10


def test_my_account_shows_how_many_codes_are_left_and_the_button(cast, codes):
    client = login(Client(), cast.person)
    page = client.get("/portal/account/").content.decode()
    assert "Recovery codes" in page and "10 left" in page and "Make new recovery codes" in page
    for row in RecoveryCode.objects.filter(user=cast.person)[:8]:
        RecoveryCode.objects.filter(pk=row.pk).update(used_at=timezone.now())
    assert "Only 2 recovery codes left" in client.get("/portal/account/").content.decode()
