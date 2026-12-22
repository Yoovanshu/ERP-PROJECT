"""Limits count an IPv6 visitor by network, and leaving retires passkeys."""
from django.test import RequestFactory

from core import audit


def _request(address):
    return RequestFactory().get("/", REMOTE_ADDR=address)


def test_two_addresses_in_one_ipv6_network_share_one_limit_key():
    assert audit.client_network(_request("2001:db8:1:2:aaaa::1")) == audit.client_network(_request("2001:db8:1:2:bbbb::9"))


def test_addresses_in_different_ipv6_networks_have_different_keys():
    assert audit.client_network(_request("2001:db8:1:2::1")) != audit.client_network(_request("2001:db8:1:3::1"))


def test_an_ipv4_address_is_kept_whole_and_the_audit_address_stays_full():
    assert audit.client_network(_request("203.0.113.7")) == "203.0.113.7"
    assert audit.client_ip(_request("2001:db8:1:2:aaaa::1")) == "2001:db8:1:2:aaaa::1"


def test_leaving_retires_the_passkeys_so_they_do_not_come_back_on_reactivation(make_user):
    from core import lifecycle, passkeys
    from core.models import Passkey

    person = make_user("leaver@test.example", "student")
    Passkey.objects.create(user=person, credential_id="cred1", public_key=b"key", user_handle="h", name="Phone")
    assert len(list(passkeys.active_for(person))) == 1
    lifecycle.offboard(person, by=None, reason="Left the department")
    assert len(list(passkeys.active_for(person))) == 0
    assert Passkey.objects.filter(user=person, retired_at__isnull=False).count() == 1  # kept for history
