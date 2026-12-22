"""The counters, and the limits on reset requests, bad links and demo sign-in, and the deploy check."""
import logging
import re
import time

import pytest
from django.core import checks, mail
from django.core.cache import cache
from django.test import Client

from core import ratelimit, signin_guard, throttle
from core.models import AuditEvent
from core.tests.helpers import PASSWORD, SECURITY_LINE, fail_sign_in, security_lines, sign_in

NEW_PASSWORD = "Zebra-Quartz-4471"


# --- the counters ------------------------------------------------------------------------------

def test_a_counter_counts_up_and_forgets_after_its_window():
    assert [ratelimit.hit("k1", 60) for _ in range(3)] == [1, 2, 3]
    assert ratelimit.count("k1") == 3
    now = time.time()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "time", lambda: now + 61)
        assert ratelimit.count("k1") == 0
        assert ratelimit.hit("k1", 60) == 1


def test_a_block_lasts_for_its_time_and_reset_lifts_it():
    ratelimit.hit("k2", 60)
    ratelimit.block("k2", 900)
    assert 899 <= ratelimit.is_blocked("k2") <= 900
    assert ratelimit.count("k2") == 0  # blocking starts the person with a clean count
    ratelimit.reset("k2")
    assert ratelimit.is_blocked("k2") == 0


def test_a_policy_locks_at_its_limit_and_clear_unlocks():
    assert [ratelimit.fail("login_account", "abc") for _ in range(10)] == [False] * 9 + [True]
    assert ratelimit.locked_for("login_account", "abc") > 0
    ratelimit.clear("login_account", "abc")
    assert ratelimit.locked_for("login_account", "abc") == 0


def test_a_use_policy_allows_its_limit_and_refuses_the_next():
    assert [ratelimit.used("reset_email", "abc") for _ in range(4)] == [False, False, False, True]


def test_an_email_is_hashed_the_same_whatever_its_capitals():
    key = ratelimit.email_key(" Pat@Test.Example ")
    assert key == ratelimit.email_key("pat@test.example") and re.fullmatch(r"[0-9a-f]{32}", key)


def test_no_email_is_ever_kept_in_the_cache_as_typed(client, person):
    fail_sign_in(client, person.email, 3)
    client.post("/accounts/password-reset/", {"email": person.email})
    keys = list(cache._cache)
    assert keys and not [key for key in keys if "pat" in key or "test.example" in key]


def test_the_public_form_limit_keeps_its_behaviour(rf):
    request = rf.get("/")
    assert [throttle.too_many(request, "grievance", limit=2) for _ in range(3)] == [False, False, True]
    assert throttle.too_many(request, "other-form", limit=2) is False
    assert throttle.too_many(rf.get("/", REMOTE_ADDR="198.51.100.9"), "grievance", limit=2) is False


@pytest.mark.parametrize("typed, masked", [
    ("pat@test.example", "p***@test.example"), ("  PAT@Test.Example ", "p***@test.example"), ("", "-"), ("abc", "a***"),
    ("a@b c\nd", "a***@b?c?d"), ("@x.example", "?***@x.example"),
])
def test_emails_are_masked_to_the_first_letter_and_the_domain(typed, masked):
    assert signin_guard.mask_email(typed) == masked


# --- password reset requests -------------------------------------------------------------------

def ask_for_reset(client, email, **extra):
    return client.post("/accounts/password-reset/", {"email": email}, **extra)


def test_a_reset_request_for_a_real_and_an_unknown_email_gets_the_same_page(client, person):
    real = ask_for_reset(client, person.email)
    unknown = ask_for_reset(client, "nobody@test.example")
    assert real.status_code == unknown.status_code == 302 and real.url == unknown.url == "/accounts/password-reset/sent/"
    assert len(mail.outbox) == 1


def test_four_reset_requests_for_one_email_in_an_hour_send_three_emails_and_look_the_same(client, person):
    results = [ask_for_reset(client, person.email, REMOTE_ADDR=f"198.51.100.{n}") for n in range(4)]
    assert len(mail.outbox) == 3
    assert {(r.status_code, r.url) for r in results} == {(302, "/accounts/password-reset/sent/")}


def test_six_reset_requests_from_one_address_send_five_emails_and_look_the_same(client, make_user, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    people = [make_user(f"p{n}@test.example", "student") for n in range(6)]
    results = [ask_for_reset(client, p.email) for p in people]
    assert len(mail.outbox) == 5
    assert {(r.status_code, r.url) for r in results} == {(302, "/accounts/password-reset/sent/")}
    assert security_lines(caplog) == ["FCB-SECURITY event=rate_limited kind=reset ip=127.0.0.1"]


def test_an_allowed_reset_request_is_in_the_audit_log_with_a_masked_email(client, person):
    ask_for_reset(client, person.email)
    ask_for_reset(client, "nobody@test.example")
    known, unknown = AuditEvent.objects.filter(action="password_reset_requested").order_by("at")
    assert known.actor == person and known.summary == "Password reset requested for p***@test.example"
    assert unknown.actor is None and "nobody" not in unknown.summary


def reset_link_path(message):
    return re.search(r"/accounts/password-reset/[^\s/]+/[^\s/]+/", message.body).group(0)


def test_choosing_a_new_password_from_the_link_unlocks_the_account_and_tells_the_person(client, person):
    fail_sign_in(client, person.email, 10)
    assert sign_in(client, person.email, PASSWORD).status_code == 429
    ask_for_reset(client, person.email)
    link = client.get(reset_link_path(mail.outbox[0]))
    assert link.status_code == 302
    done = client.post(link.url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
    assert done.status_code == 302 and done.url == "/accounts/login/"
    assert sign_in(Client(), person.email, NEW_PASSWORD).status_code == 302
    assert AuditEvent.objects.filter(action="password_changed", actor=person).count() == 1
    notice = mail.outbox[1]
    assert notice.to == [person.email] and "If this was not you, contact the department office." in notice.body
    assert NEW_PASSWORD not in notice.body


def test_changing_the_password_is_audited_and_the_person_is_emailed_and_stays_signed_in(client, person):
    sign_in(client, person.email)
    response = client.post("/accounts/password/", {"old_password": PASSWORD, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
    assert response.status_code == 302 and response.url == "/portal/account/"
    assert AuditEvent.objects.filter(action="password_changed", actor=person).count() == 1
    assert mail.outbox[-1].to == [person.email] and "password was changed" in mail.outbox[-1].subject
    assert client.get("/portal/account/").status_code == 200


# --- bad welcome and reset links --------------------------------------------------------------

def test_twenty_bad_welcome_links_from_one_address_then_the_next_is_refused(client, db, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    results = [client.get("/accounts/welcome/MQ/not-a-real-token/").status_code for _ in range(21)]
    assert results == [400] * 20 + [429]
    lines = security_lines(caplog)
    assert lines[0] == "FCB-SECURITY event=auth_failure kind=welcome ip=127.0.0.1 account=-"
    assert lines[-1] == "FCB-SECURITY event=rate_limited kind=welcome ip=127.0.0.1" and all(SECURITY_LINE.match(line) for line in lines)


def test_twenty_bad_reset_links_from_one_address_then_the_next_is_refused(client, db):
    results = [client.get("/accounts/password-reset/MQ/not-a-real-token/").status_code for _ in range(21)]
    assert results == [200] * 20 + [429]
    assert client.get("/accounts/password-reset/MQ/not-a-real-token/", REMOTE_ADDR="198.51.100.9").status_code == 200


def test_a_good_reset_link_is_not_counted_against_the_address(client, person):
    ask_for_reset(client, person.email)
    path = reset_link_path(mail.outbox[0])
    assert [client.get(path).status_code for _ in range(25)] == [302] * 25


# --- demo sign-in ---------------------------------------------------------------------------------

def test_thirty_demo_sign_ins_from_one_address_then_the_next_is_refused(client, make_user, settings, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    make_user("student@fcb.example", "student")
    results = [client.post("/accounts/demo-login/", {"email": "student@fcb.example"}).status_code for _ in range(31)]
    assert results == [302] * 30 + [429]
    assert security_lines(caplog) == ["FCB-SECURITY event=rate_limited kind=demo ip=127.0.0.1"]


def test_demo_sign_in_for_an_address_that_is_not_a_demo_account_is_refused_and_logged(client, make_user, settings, caplog):
    caplog.set_level(logging.WARNING, logger="fcb.security")
    settings.FCB = {**settings.FCB, "DEMO_MODE": True}
    make_user("real@test.example", "office_staff")
    assert client.post("/accounts/demo-login/", {"email": "real@test.example"}).status_code == 403
    assert security_lines(caplog) == ["FCB-SECURITY event=auth_failure kind=demo ip=127.0.0.1 account=r***@test.example"]


# --- the deploy check --------------------------------------------------------------------------------

def deploy_ids():
    other = ("fcb.W004", "fcb.W005", "fcb.W006")  # encryption key, email backend and database login: tested in their own files
    return [message.id for message in checks.run_checks(include_deployment_checks=True) if message.id.startswith("fcb.") and message.id not in other]


def test_the_deploy_check_warns_when_limits_would_be_counted_per_process(settings):
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": True}  # fcb.W003 is about two-step; tested in test_scale_settings.py
    settings.DEBUG = False
    assert deploy_ids() == ["fcb.W001"]
    message = [m for m in checks.run_checks(include_deployment_checks=True) if m.id == "fcb.W001"][0]
    assert message.msg == "Rate limits and lockouts are kept per process. Set REDIS_URL."


def test_the_deploy_check_is_quiet_in_debug_and_with_a_shared_cache(settings):
    settings.FCB = {**settings.FCB, "REQUIRE_TWO_STEP_FOR_STAFF": True}  # fcb.W003 is about two-step; tested in test_scale_settings.py
    settings.DEBUG = True
    assert deploy_ids() == []
    settings.DEBUG = False
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": "redis://redis:6379/0"}}
    assert deploy_ids() == []
