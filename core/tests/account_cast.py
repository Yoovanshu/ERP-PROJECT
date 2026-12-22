"""The people and small helpers the account-request tests share (invites, recovery codes, two-step reset, email change)."""
import re
from types import SimpleNamespace

import pyotp
from django.conf import settings

from core.models import User


def build_cast(make_user):
    """One account for each part in the stories: a student who has two-step on, two office staff, two Deans, a super admin and a teacher."""
    cast = SimpleNamespace(
        person=make_user("pat@test.example", "student", first_name="Pat"),
        office=make_user("office@test.example", "office_staff", first_name="Neha"),
        clerk=make_user("clerk@test.example", "office_staff", first_name="Chitra"),
        dean=make_user("dean@test.example", "dean", first_name="Dara"),
        other_dean=make_user("dean2@test.example", "dean", first_name="Dev"),
        admin=make_user("admin@test.example", "super_admin", first_name="Asha"),
        teacher=make_user("teacher@test.example", "faculty", first_name="Meera"),
    )
    cast.secret = turn_on_two_step(cast.person)
    return cast


def turn_on_two_step(user):
    """Give `user` a two-step secret and switch it on, as the set-up page does. Returns the secret."""
    user.two_step_secret, user.two_step_enabled = pyotp.random_base32(), True
    user.save(update_fields=["two_step_secret", "two_step_enabled"])
    return user.two_step_secret


def login(client, user, portal=None):
    """Sign `user` in on `client` with the two-step step already passed (the quick way the other tests sign people in)."""
    client.force_login(user)
    session = client.session
    session["two_step_ok"] = True
    if portal:
        session["portal"] = portal
    session.save()
    return client


def fresh(user):
    """The account as the database holds it now."""
    return User.objects.get(pk=user.pk)


def path_of(link):
    """The address part of an emailed link, for the test client (which does not take the site name)."""
    assert link.startswith(settings.SITE_URL)
    return link[len(settings.SITE_URL):]


def links_in(text):
    """Every web address in an email body."""
    return re.findall(r"https?://\S+", text)
