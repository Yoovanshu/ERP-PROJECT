"""Reactions to events published by other modules (see core/events.py).

"phd.milestone_scheduled": a public pre-submission seminar becomes a public notice in the PhD category, so the office never
types the same announcement twice. (A viva is never public when it is scheduled.)

"phd.award_approved": once the Dean has approved the award of a degree, the viva is announced as a public notice.
"""
import datetime

from core import events


@events.subscribe("phd.milestone_scheduled")
def announce_public_phd_event(is_public=False, title="", summary="", when="", venue="", demo=False, **_):
    if not is_public or not title:
        return
    from django.utils import timezone

    from core.templatetags.core_tags import clock, fulldate

    from . import services
    from .models import Notice

    start = datetime.datetime.fromisoformat(when)
    line = f"{fulldate(start)}, {clock(start)}" + (f", {venue}" if venue else "")
    note = "\n\nDemo notice: the scholar is fictional." if demo else ""
    body = services.plain_to_html(f"{summary}\n\n{line}. Open to all.{note}")
    Notice.objects.create(title=title, category="phd", summary=line, body=body, is_public=True, publish_at=timezone.now(),
                          expire_at=start + datetime.timedelta(days=1), link_url="/research/phd/", link_label="Doctoral notices")


@events.subscribe("phd.award_approved")
def announce_award(title="", summary="", when="", venue="", demo=False, held_on="", **_):
    """A public notice that a degree was awarded, posted only after the Dean approved the award (never when the viva is scheduled)."""
    if not title:
        return
    from django.utils import timezone

    from . import services
    from .models import Notice

    line = f"The viva voce was held on {held_on}" + (f" at {venue}" if venue else "") + "."
    note = "\n\nDemo notice: the scholar is fictional." if demo else ""
    body = services.plain_to_html(f"{summary}\n\n{line}{note}")
    Notice.objects.create(title=title, category="phd", summary=line, body=body, is_public=True, publish_at=timezone.now(),
                          expire_at=timezone.now() + datetime.timedelta(days=60), link_url="/research/phd/", link_label="Doctoral notices")
