"""Template helpers for the sign-in security parts of My account and of the Settings person page.

    {% load account_tags %}
    {% recovery_codes_left user as codes_left %}
    {% open_requests user user as requests %}          requests about me or made by me that are still going on
    {% person_security person %}                       the "Sign-in security" card on the Settings person page

They keep the two pages free of this logic, and read only: nothing here writes.
"""
from django import template

from core import account_requests, accounts, recovery_codes
from core.forms_accounts import EmailChangeForm, ReasonForm

register = template.Library()


@register.simple_tag
def recovery_codes_left(user):
    """How many unused recovery codes `user` has."""
    return recovery_codes.remaining(user)


@register.simple_tag
def open_requests(person, viewer):
    """The two-step resets and email changes still going on about `person`, or made by `viewer`, newest first."""
    return account_requests.open_for(person, also_by=viewer)


@register.inclusion_tag("core/partials/person_security.html", takes_context=True)
def person_security(context, person):
    """The "Sign-in security" card of a person's page in Settings: two-step status, recovery codes left, the requests in progress, and the two
    forms (reset two-step, change the sign-in email), each with a reason. The forms appear only for someone who may ask for this person
    (`core.accounts.can_manage`, never for their own account); everyone else sees the reason they may not.
    """
    viewer = context["request"].user
    allowed, reason = accounts.can_manage(viewer, person)
    return {
        "person": person, "viewer": viewer, "can_ask": allowed, "why_not": reason,
        "codes_left": recovery_codes.remaining(person), "requests": account_requests.open_for(person),
        "reset_form": ReasonForm(auto_id="reset_%s", required=True), "email_form": EmailChangeForm(auto_id="email_%s", reason_required=True),
        "csrf_token": context.get("csrf_token"),
    }
