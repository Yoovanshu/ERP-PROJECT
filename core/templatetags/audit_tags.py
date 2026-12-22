"""The Audit log page's one-line answer to "has anyone tampered with this?".

    {% load audit_tags %}
    {% audit_chain_status as chain %}
    {{ chain.text }}   {{ chain.tone }}   (good, warn or bad)

It reads the result of the last daily check (core/audit_verify.py `last_status`: the cache, then the log itself). It never runs a
verification, so it is cheap on every page view.
"""
import datetime

from django import template
from django.utils import timezone

from core import audit_verify

register = template.Library()
STALE_AFTER = datetime.timedelta(days=2)


def _full_date(moment):
    moment = timezone.localtime(moment)
    return f"{moment:%A}, {moment.day} {moment:%B %Y}"


@register.simple_tag
def audit_chain_status():
    """{"tone": "good" | "warn" | "bad", "text": a sentence} from the last daily check."""
    state = audit_verify.last_status()
    if state is None:
        return {"tone": "warn", "text": "The chain has not been checked yet. The daily check runs with the scheduled jobs."}
    moment = datetime.datetime.fromisoformat(state["at"])
    when = _full_date(moment)
    if not state["ok"]:
        return {"tone": "bad", "text": f"Chain check failed on {when}. {state['problem']} Tell the platform maintainer now."}
    if timezone.now() - moment > STALE_AFTER:
        return {"tone": "warn", "text": f"Chain intact as of {when}, but the daily check has not run since."}
    return {"tone": "good", "text": f"Chain intact as of {when}."}
