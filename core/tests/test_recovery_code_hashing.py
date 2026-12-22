"""How recovery codes are hashed: ten new codes in under two seconds with the real PBKDF2 hasher, still single use, and every older hash still verifies.

The other tests run with the fast MD5 hasher (`config/settings/test.py`), so every test here switches to Django's own default list, which is what a real
site uses. Timings are measured, not estimated: on a four-core server one hash of 1,000,000 rounds takes about 0.28 seconds and one of 250,000 about 0.07.
"""
import math
import time

import pyotp
import pytest
from django.conf import global_settings
from django.contrib.auth.hashers import PBKDF2PasswordHasher, make_password
from django.test import Client

from core import recovery_codes
from core.models import RecoveryCode
from .account_cast import build_cast, login

SECONDS_FOR_TEN = 2.0  # what a person may wait for ten new codes (it was 3.0 with 1,000,000 rounds on the machine this was measured on, 7 to 8 on a busy one)


@pytest.fixture
def real_hashers(settings):
    """The hashers a real site has: PBKDF2 first, with Django's own count of rounds (1,000,000 in Django 5.2)."""
    settings.PASSWORD_HASHERS = list(global_settings.PASSWORD_HASHERS)
    assert PBKDF2PasswordHasher.iterations >= 1_000_000


@pytest.fixture
def cast(make_user):
    """People made with the fast test hasher, before `real_hashers` is switched on, so that making them does not cost 0.3 seconds each."""
    return build_cast(make_user)


@pytest.fixture
def other(make_user):
    return make_user("other@test.example", "student")


def old_hash(code, rounds):
    """A hash as an earlier version of the site made it: PBKDF2-SHA256 with `rounds` rounds and a random salt."""
    hasher = PBKDF2PasswordHasher()
    return hasher.encode(recovery_codes.normalise(code), hasher.salt(), rounds)


# --- the count of rounds ----------------------------------------------------------------------------------

def test_the_count_is_slower_than_a_plain_hash_and_never_below_the_floor():
    assert recovery_codes.MIN_ITERATIONS >= 200_000  # a 39.6 bit code needs a real work factor: do not lower this number to make a test pass
    assert recovery_codes.ITERATIONS >= recovery_codes.MIN_ITERATIONS


def test_the_codes_carry_about_39_bits():
    """The number the docs and the choice of `ITERATIONS` rest on: 31 symbols, eight places."""
    assert len(recovery_codes.ALPHABET) == 31 and recovery_codes.LENGTH == 8
    assert 31**8 == 852_891_037_441
    assert round(math.log2(31**8), 1) == 39.6


def test_new_codes_are_stored_as_pbkdf2_with_a_random_salt_and_the_chosen_count(cast, real_hashers):
    recovery_codes.make_codes(cast.person, by=cast.person)
    stored = list(RecoveryCode.objects.filter(user=cast.person).values_list("code_hash", flat=True))
    assert len(stored) == 10 and len({row.split("$")[2] for row in stored}) == 10  # ten different salts
    assert {row.split("$")[:2][0] for row in stored} == {"pbkdf2_sha256"}
    assert {row.split("$")[1] for row in stored} == {str(recovery_codes.ITERATIONS)}


def test_a_site_whose_own_count_is_lower_is_never_made_slower_than_its_passwords(monkeypatch, real_hashers):
    monkeypatch.setattr(PBKDF2PasswordHasher, "iterations", 1000)
    assert recovery_codes.hash_code("abcdefgh").startswith("pbkdf2_sha256$1000$")


def test_another_first_hasher_gets_its_own_normal_hash(settings):
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    assert recovery_codes.hash_code("abcdefgh").startswith("md5$")


# --- the time -----------------------------------------------------------------------------------------------

def test_ten_new_codes_take_under_two_seconds_with_the_real_hasher(cast, real_hashers):
    started = time.perf_counter()
    codes = recovery_codes.make_codes(cast.person, by=cast.person)
    took = time.perf_counter() - started
    assert len(codes) == 10 and took < SECONDS_FOR_TEN, f"ten codes took {took:.2f} s"


def test_turning_two_step_on_shows_the_ten_codes_in_under_two_seconds_with_the_real_hasher(make_user, real_hashers):
    user = make_user("fresh@test.example", "student")  # (made after the switch: its own password hash costs time that is not measured)
    client = login(Client(), user)
    client.get("/accounts/two-step/setup/")
    started = time.perf_counter()
    done = client.post("/accounts/two-step/setup/", {"code": pyotp.TOTP(client.session["two_step_pending"]).now()})
    took = time.perf_counter() - started
    assert done.status_code == 200 and len(done.context["codes"]) == 10
    assert took < SECONDS_FOR_TEN, f"the set-up answer took {took:.2f} s"


def test_a_wrong_code_costs_the_stored_count_and_not_the_password_count(cast, real_hashers):
    recovery_codes.make_codes(cast.person, by=cast.person)
    started = time.perf_counter()
    assert recovery_codes.use(cast.person, "zzzz-zzzz") is False  # ten checks, all wrong
    took = time.perf_counter() - started
    assert took < SECONDS_FOR_TEN, f"ten wrong checks took {took:.2f} s"


def test_the_slow_hashing_is_done_before_anything_is_written(cast, real_hashers, monkeypatch):
    """No row of the older set is retired and no new row exists while the hashes are being made, so nothing stays locked for those 0.7 seconds."""
    recovery_codes.make_codes(cast.person, by=cast.person)
    seen = []
    real = recovery_codes.hash_code

    def watching(cleaned):
        seen.append((RecoveryCode.objects.filter(user=cast.person).count(), RecoveryCode.objects.filter(user=cast.person, retired_at__isnull=False).count()))
        return real(cleaned)

    monkeypatch.setattr(recovery_codes, "hash_code", watching)
    recovery_codes.make_codes(cast.person, by=cast.person)
    assert seen == [(10, 0)] * 10
    assert RecoveryCode.objects.filter(user=cast.person).count() == 20 and recovery_codes.remaining(cast.person) == 10


# --- what must not change -------------------------------------------------------------------------------------

def test_every_new_code_verifies_and_works_once_with_the_real_hasher(cast, real_hashers):
    codes = recovery_codes.make_codes(cast.person, by=cast.person)
    assert recovery_codes.use(cast.person, codes[0]) is True
    assert recovery_codes.use(cast.person, codes[0]) is False  # single use
    assert recovery_codes.use(cast.person, codes[1].upper().replace("-", " ")) is True  # typed in capitals, with a space
    assert recovery_codes.use(cast.person, "abcd-efgh") is False
    assert recovery_codes.remaining(cast.person) == 8


def test_the_stored_hash_never_holds_the_code_with_the_real_hasher(cast, real_hashers):
    codes = recovery_codes.make_codes(cast.person, by=cast.person)
    rows = " ".join(RecoveryCode.objects.filter(user=cast.person).values_list("code_hash", flat=True))
    assert not any(code.replace("-", "") in rows or code in rows for code in codes)


@pytest.mark.parametrize("rounds", [1_000_000, 390_000, 260_000, 20_000])
def test_a_hash_made_earlier_with_another_count_still_verifies_and_is_used_up(cast, real_hashers, rounds):
    code = "mnpq-rstu"
    RecoveryCode.objects.create(user=cast.person, code_hash=old_hash(code, rounds))
    assert recovery_codes.use(cast.person, "mnpq-rstt") is False
    assert recovery_codes.use(cast.person, code) is True
    assert recovery_codes.use(cast.person, code) is False
    assert RecoveryCode.objects.get(user=cast.person).used_at is not None  # the row stays, marked used


def test_a_hash_made_with_djangos_own_default_call_still_verifies(cast, real_hashers):
    """The way this module hashed before the change: `make_password` with the first hasher (1,000,000 rounds)."""
    RecoveryCode.objects.create(user=cast.person, code_hash=make_password("vwxy-2345".replace("-", "")))
    assert RecoveryCode.objects.get(user=cast.person).code_hash.startswith("pbkdf2_sha256$1000000$")
    assert recovery_codes.accept(cast.person, "VWXY 2345") == 0


def test_an_old_set_and_a_new_set_do_not_mix(cast, real_hashers):
    """Making a new set retires the old one whatever count its hashes have."""
    RecoveryCode.objects.create(user=cast.person, code_hash=old_hash("mnpq-rstu", 1_000_000))
    fresh = recovery_codes.make_codes(cast.person, by=cast.person)
    assert recovery_codes.use(cast.person, "mnpq-rstu") is False
    assert recovery_codes.use(cast.person, fresh[0]) is True


@pytest.mark.parametrize("stored", ["", "x", "pbkdf2_sha256$abc$salt$hash", "unknown$1$salt$hash", "!", None])
def test_a_stored_value_that_is_not_a_hash_is_a_wrong_code_not_an_error(stored):
    assert recovery_codes.matches("abcdefgh", stored) is False


def test_a_code_of_another_person_does_not_work_with_the_real_hasher(cast, other, real_hashers):
    mine = recovery_codes.make_codes(cast.person, by=cast.person)
    theirs = recovery_codes.make_codes(other, by=other)
    assert recovery_codes.use(other, mine[0]) is False and recovery_codes.use(cast.person, theirs[0]) is False
