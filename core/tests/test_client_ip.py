"""The visitor's address: a forged X-Forwarded-For header must never decide who the visitor is."""
import pytest
from django.test import RequestFactory

from core.audit import client_ip
from core.models import AuditEvent
from core.tests.helpers import sign_in


def request_from(remote="10.0.0.5", forwarded=None):
    extra = {"REMOTE_ADDR": remote} if remote is not None else {}
    if forwarded is not None:
        extra["HTTP_X_FORWARDED_FOR"] = forwarded
    request = RequestFactory().get("/", **extra)
    if remote is None:
        request.META.pop("REMOTE_ADDR", None)
    return request


def test_with_no_trusted_proxy_the_header_is_ignored(settings):
    settings.TRUSTED_PROXY_COUNT = 0
    assert client_ip(request_from("10.0.0.5", "1.2.3.4")) == "10.0.0.5"


def test_with_one_trusted_proxy_the_last_entry_is_used_and_forged_ones_on_the_left_are_not(settings):
    settings.TRUSTED_PROXY_COUNT = 1
    assert client_ip(request_from("172.18.0.2", "6.6.6.6, 203.0.113.7")) == "203.0.113.7"
    assert client_ip(request_from("172.18.0.2", "203.0.113.7")) == "203.0.113.7"


def test_with_two_trusted_proxies_the_second_entry_from_the_right_is_used(settings):
    settings.TRUSTED_PROXY_COUNT = 2
    assert client_ip(request_from("172.18.0.2", "6.6.6.6, 203.0.113.7, 172.18.0.9")) == "203.0.113.7"


def test_a_header_with_fewer_entries_than_trusted_proxies_falls_back_to_the_connection(settings):
    settings.TRUSTED_PROXY_COUNT = 2
    assert client_ip(request_from("10.0.0.5", "203.0.113.7")) == "10.0.0.5"


def test_a_missing_header_falls_back_to_the_connection(settings):
    settings.TRUSTED_PROXY_COUNT = 1
    assert client_ip(request_from("10.0.0.5")) == "10.0.0.5"


@pytest.mark.parametrize("forged", ["not-an-address", "1.2.3.4:5678", "999.1.1.1", "' OR 1=1 --", "", "203.0.113.7\nX-Evil: 1"])
def test_an_entry_that_is_not_an_address_falls_back_to_the_connection(settings, forged):
    settings.TRUSTED_PROXY_COUNT = 1
    assert client_ip(request_from("10.0.0.5", f"6.6.6.6, {forged}")) == "10.0.0.5"


def test_addresses_are_written_in_one_standard_form(settings):
    settings.TRUSTED_PROXY_COUNT = 1
    assert client_ip(request_from("10.0.0.5", "2001:0DB8:0:0:0:0:0:1")) == "2001:db8::1"
    assert client_ip(request_from("10.0.0.5", " 203.0.113.7 ")) == "203.0.113.7"


def test_the_address_never_goes_past_the_length_of_the_database_column(settings):
    settings.TRUSTED_PROXY_COUNT = 1
    assert len(client_ip(request_from("10.0.0.5", "2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff"))) <= 45


def test_no_request_or_no_usable_connection_address_gives_none(settings):
    settings.TRUSTED_PROXY_COUNT = 1
    assert client_ip(None) is None
    assert client_ip(request_from(None)) is None
    assert client_ip(request_from("")) is None
    assert client_ip(request_from("not-an-address")) is None


def test_the_audit_log_records_the_connection_not_the_forged_header(client, person, settings):
    settings.TRUSTED_PROXY_COUNT = 0
    sign_in(client, person.email, HTTP_X_FORWARDED_FOR="6.6.6.6", REMOTE_ADDR="203.0.113.50")
    assert AuditEvent.objects.get(action="login").ip == "203.0.113.50"


def test_forging_the_header_does_not_give_a_fresh_allowance_to_a_guesser(client, db, settings):
    """The address limit counts the real address even when every request claims to come from somewhere else."""
    settings.TRUSTED_PROXY_COUNT = 0
    for number in range(19):
        sign_in(client, f"nobody{number}@test.example", "wrong-password-1", REMOTE_ADDR="203.0.113.50", HTTP_X_FORWARDED_FOR=f"6.6.6.{number}")
    last = sign_in(client, "nobody99@test.example", "wrong-password-1", REMOTE_ADDR="203.0.113.50", HTTP_X_FORWARDED_FOR="6.6.6.99")
    assert last.status_code == 429


def test_behind_one_proxy_a_forged_left_entry_does_not_hide_the_guesser(client, db, settings):
    settings.TRUSTED_PROXY_COUNT = 1
    for number in range(19):
        sign_in(client, f"nobody{number}@test.example", "wrong-password-1", REMOTE_ADDR="172.18.0.2", HTTP_X_FORWARDED_FOR=f"6.6.6.{number}, 203.0.113.50")
    last = sign_in(client, "nobody99@test.example", "wrong-password-1", REMOTE_ADDR="172.18.0.2", HTTP_X_FORWARDED_FOR="6.6.6.99, 203.0.113.50")
    assert last.status_code == 429
    other = sign_in(client, "nobody100@test.example", "wrong-password-1", REMOTE_ADDR="172.18.0.2", HTTP_X_FORWARDED_FOR="6.6.6.99, 198.51.100.4")
    assert other.status_code == 200  # a different real visitor behind the same proxy is not affected

