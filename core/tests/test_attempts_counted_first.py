"""Sign-in limits count an attempt BEFORE it is checked, atomically: a burst of parallel guesses cannot all be checked before any is counted.

Counting after the check let N parallel requests all pass the lock check, all be checked, and only then be counted, so one lock allowed N
guesses. These tests count in sequence and with a thread pool, and prove the count exists at the moment the code or password is checked.
"""
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.cache import cache
from django.test import RequestFactory
from django.urls import reverse

from core import ratelimit, signin_guard, twostep
from core.models import User

LIMIT_STEP, LIMIT_ACCOUNT, LIMIT_IP = 5, 10, 20


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()
    yield
    cache.clear()


def burst(checked_by, attempts, workers=16):
    """Run `attempts` parallel tries. `checked_by()` is the attempt: True means it was checked (counted as a wrong answer afterwards)."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda _: checked_by(), range(attempts)))


# --- the counter -----------------------------------------------------------------------------------

def test_attempts_are_counted_in_sequence_and_the_one_at_the_limit_locks_when_it_is_wrong():
    allowed, locked = [], []
    for _ in range(LIMIT_STEP + 2):
        ok = ratelimit.attempt("two_step", "abc")
        allowed.append(ok)
        if ok:
            locked.append(ratelimit.failed_attempt("two_step", "abc"))
    assert allowed == [True] * LIMIT_STEP + [False, False]
    assert locked == [False] * (LIMIT_STEP - 1) + [True]  # the fifth wrong answer locks, as before
    assert ratelimit.locked_for("two_step", "abc") > 0


def test_a_right_answer_takes_the_attempt_back_and_starts_the_count_again():
    for _ in range(LIMIT_STEP - 1):
        assert ratelimit.attempt("two_step", "abc")
        ratelimit.failed_attempt("two_step", "abc")
    assert ratelimit.attempt("two_step", "abc")  # the fifth, and it is right
    ratelimit.clear("two_step", "abc")
    assert [ratelimit.attempt("two_step", "abc") for _ in range(LIMIT_STEP)] == [True] * LIMIT_STEP


def test_refund_never_goes_below_zero_and_gives_one_attempt_back():
    ratelimit.refund("login_ip", "10.0.0.1")
    assert ratelimit.count("rl:login_ip:10.0.0.1") == 0
    ratelimit.attempt("login_ip", "10.0.0.1")
    ratelimit.attempt("login_ip", "10.0.0.1")
    ratelimit.refund("login_ip", "10.0.0.1")
    assert ratelimit.count("rl:login_ip:10.0.0.1") == 1


@pytest.mark.parametrize("name,limit", [("two_step", LIMIT_STEP), ("login_account", LIMIT_ACCOUNT), ("login_ip", LIMIT_IP)])
def test_a_parallel_burst_is_checked_no_more_than_the_limit(name, limit):
    def one():
        if not ratelimit.attempt(name, "burst"):
            return False
        ratelimit.failed_attempt(name, "burst")  # every guess is wrong
        return True

    checked = burst(one, attempts=limit * 6)
    assert sum(checked) <= limit
    assert sum(checked) >= 1 and ratelimit.locked_for(name, "burst") > 0


# --- the guards the views call --------------------------------------------------------------------

def test_two_step_attempts_in_parallel_are_checked_no_more_than_the_limit():
    user = User(email="burst@test.example")
    checked = burst(lambda: signin_guard.two_step_attempt(user), attempts=LIMIT_STEP * 6)
    assert sum(checked) == LIMIT_STEP  # nothing failed or locked yet: only the count stops them


def test_a_lock_made_by_wrong_passwords_does_not_stop_a_code_after_the_right_password():
    """Only the two-step limit refuses a code. The account's sign-in limit is counted but never turns a code away (a password lock must not
    block another way in, as passkeys and Google already are not blocked)."""
    user = User(email="locked@test.example")
    ratelimit.block(f"rl:login_account:{ratelimit.email_key(user.email)}", 900)
    assert signin_guard.two_step_attempt(user) is True
    assert signin_guard.two_step_passed(user, counted=True) is None


def test_password_attempts_in_parallel_are_checked_no_more_than_the_account_limit():
    def one():
        request = RequestFactory().post("/accounts/login/", REMOTE_ADDR="203.0.113.9")
        return signin_guard.login_attempt(request, "burst@test.example") == 0

    checked = burst(one, attempts=LIMIT_ACCOUNT * 6)
    assert sum(checked) == LIMIT_ACCOUNT


def test_a_right_password_does_not_use_up_the_address_budget_of_a_shared_connection(db):
    request = RequestFactory().post("/accounts/login/", REMOTE_ADDR="203.0.113.10")
    for _ in range(LIMIT_IP * 3):  # a campus connection: far more right passwords than the failure limit
        assert signin_guard.login_attempt(request, "pat@test.example") == 0
        signin_guard.login_succeeded("pat@test.example", request)
    assert ratelimit.count("rl:login_ip:203.0.113.10") == 0


# --- the views count before they check ---------------------------------------------------------------

def signed_in_awaiting_code(client, make_user):
    import pyotp

    user = make_user("guarded@test.example", "student")
    user.two_step_secret, user.two_step_enabled = pyotp.random_base32(), True
    user.save()
    client.force_login(user)
    return user


def test_the_two_step_page_has_counted_the_attempt_when_it_checks_the_code(client, make_user, monkeypatch):
    user = signed_in_awaiting_code(client, make_user)
    key = f"rl:two_step:{ratelimit.email_key(user.email)}"
    seen = []

    def spy(who, code):
        seen.append(ratelimit.count(key))
        return False

    monkeypatch.setattr(twostep, "verify_code", spy)
    client.post(reverse("core:two_step_verify"), {"code": "123456"})
    assert seen == [1]  # counted already, before the check


def test_the_recovery_code_page_has_counted_the_attempt_when_it_checks_the_code(client, make_user, monkeypatch):
    from core import recovery_codes

    user = signed_in_awaiting_code(client, make_user)
    key = f"rl:two_step:{ratelimit.email_key(user.email)}"
    seen = []

    def spy(who, code):
        seen.append(ratelimit.count(key))

    monkeypatch.setattr(recovery_codes, "accept", spy)
    client.post(reverse("core:recovery_sign_in"), {"code": "abcd-efgh"})
    assert seen == [1]


def test_the_sign_in_page_has_counted_the_attempt_when_it_checks_the_password(client, make_user, monkeypatch):
    from core.forms import EmailLoginForm

    make_user("pat@test.example", "student")
    seen = []
    real = EmailLoginForm.clean

    def spy(self):
        seen.append(ratelimit.count(f"rl:login_account:{ratelimit.email_key('pat@test.example')}"))
        return real(self)

    monkeypatch.setattr(EmailLoginForm, "clean", spy)
    client.post(reverse("core:login"), {"username": "pat@test.example", "password": "wrong-password"})
    assert seen == [1]


def test_five_wrong_two_step_codes_still_sign_the_person_out_with_the_same_message(client, make_user, monkeypatch):
    signed_in_awaiting_code(client, make_user)
    monkeypatch.setattr(twostep, "verify_code", lambda who, code: False)
    for _ in range(LIMIT_STEP - 1):
        assert client.post(reverse("core:two_step_verify"), {"code": "123456"}).status_code == 200
    response = client.post(reverse("core:two_step_verify"), {"code": "123456"}, follow=True)
    assert "Too many wrong codes, so you were signed out for your safety" in response.content.decode()
    assert not client.session.get("_auth_user_id")


def test_a_right_code_after_four_wrong_ones_still_works_and_clears_the_count(client, make_user, monkeypatch):
    user = signed_in_awaiting_code(client, make_user)
    answers = iter([False] * (LIMIT_STEP - 1) + [True])
    monkeypatch.setattr(twostep, "verify_code", lambda who, code: next(answers))
    for _ in range(LIMIT_STEP - 1):
        client.post(reverse("core:two_step_verify"), {"code": "123456"})
    response = client.post(reverse("core:two_step_verify"), {"code": "123456"})
    assert response.status_code == 302 and client.session["two_step_ok"] is True
    assert ratelimit.count(f"rl:two_step:{ratelimit.email_key(user.email)}") == 0
