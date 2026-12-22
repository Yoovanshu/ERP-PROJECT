"""Graduates: tell students their account will be switched off, then switch it off after the grace period. A scheduled job.

The timeline for one student, top to bottom:
1. The office moves a finished batch to alumni (Academic structure). Its students become "graduated" and the batch "alumni".
2. The grace period starts that day: `GRADUATE_GRACE_DAYS` (90 unless the setting says otherwise).
3. `OFFBOARD_NOTICE_DAYS` (14) before the end of the grace period the student is emailed, and told in the portal, what will happen: the
   account is switched off on a named day, every record is kept, and the Documents page is the place to download letters first.
   The same step writes a scheduled leaving (`core.lifecycle`, source "graduation") so the Leavers list shows it.
4. On that day the job does the leaving: account off, roles ended, sessions ended, one audit entry per person.
Whoever is told is given at least the full notice, even for a batch finished long ago.

Who is touched: a student with an account whose batch is not active any more (alumni) and who is graduated or still marked active. Never a
student whose batch is still active, never one on leave or withdrawn, never someone who is also a teacher, staff member or holds a staff
role, and never someone the office switched on again or called off (their leaving is on record, so the job does not repeat it).
What the University counts as "left" is an open question.
"""
import datetime
import logging
from collections import Counter

from django.conf import settings
from django.db.models import Max, Q
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from core import audit, lifecycle, roles
from core.models import Offboarding
from core.notify import notify
from core.templatetags.core_tags import fulldate

from .models import Student

logger = logging.getLogger("fcb.graduates")
STUDENT_ROLES = {"student", "class_rep", "office_bearer"}  # roles a leaver may hold and still be switched off by the job
REASON = "Course completed. Account switched off after the grace period; records are kept."


def grace_days():
    """Days a student keeps the account after the batch ends (`GRADUATE_GRACE_DAYS`, 90 unless changed)."""
    return max(0, int(settings.FCB.get("GRADUATE_GRACE_DAYS", 90)))


def notice_days():
    """Days before the switch-off that the student is told (`OFFBOARD_NOTICE_DAYS`, 14 unless changed)."""
    return max(0, int(settings.FCB.get("OFFBOARD_NOTICE_DAYS", 14)))


def _only_a_student(user):
    """True when the account is a student's and nothing else: no teacher or staff record, no role beyond the student ones."""
    return not (user.role_keys - STUDENT_ROLES) and not hasattr(user, "faculty") and not hasattr(user, "staff")


def candidates():
    """Students whose course has ended and who still have a switched-on account, as a list of (student, the day it ended).

    The day is when the student was marked graduated (the status history), or when the batch was moved to alumni. A student whose batch is
    active is never listed, whatever their status says. A student marked on leave or withdrawn is never listed.
    """
    rows = (Student.objects.filter(user__isnull=False, user__is_active=True, status__in=("graduated", "active"))
            .exclude(batch__status="active").select_related("user", "batch")
            .annotate(graduated_at=Max("status_history__created_at", filter=Q(status_history__to_status="graduated"))))
    rows = list(rows)
    roles.preload([row.user for row in rows])
    found = []
    for student in rows:
        if not _only_a_student(student.user):
            continue
        moment = student.graduated_at or student.batch.updated_at
        found.append((student, timezone.localtime(moment).date()))
    return found


def _desk_link():
    try:
        return reverse("services:desk")  # the Documents page, if that module is on
    except NoReverseMatch:
        return "/portal/"


def tell(student, leaves_on):
    """Email the student, and put a notice in their portal, saying their account will be switched off on `leaves_on` and what stays."""
    first = student.user.get_short_name()
    body = (
        f"Hello {first},\n\n"
        f"Your course at the {settings.FCB['INSTITUTION']} has ended. Your FCB Digital Campus account will be switched off on {fulldate(leaves_on)}. "
        "After that day you cannot sign in.\n\n"
        "Your records are not deleted. Your marks, attendance, letters and requests stay with the department.\n\n"
        "Before that day, open the Documents page and download any letter or certificate you want to keep. "
        f"If you think this is a mistake, or you still need your account, write to the office: {settings.FCB['OFFICE_EMAIL']}."
    )
    notify([student.user], f"Your account will be switched off on {fulldate(leaves_on)}", body, link=_desk_link(), kind="account", email=True)


def _cancel_stale(candidate_ids):
    """A scheduled graduate leaving for someone who is no longer a candidate (a new active batch, say) is called off. Returns how many."""
    stale = Offboarding.objects.filter(source="graduation", done_at__isnull=True, cancelled_at__isnull=True).exclude(user_id__in=candidate_ids)
    count = 0
    for row in stale.select_related("user"):
        lifecycle.cancel_scheduled(row, None, note="The student no longer qualifies (for example, a new active batch).")
        count += 1
    return count


def run(today=None):
    """Tell the students who are 14 days from the end of their grace period, and switch off those whose day has come. Returns a Counter.

    Keys: `told`, `switched_off`, `waiting` (graduates whose notice date has not come), `called_off` (leavings that no longer apply),
    `problems`. Safe to run any number of times a day: a student already told has a scheduled leaving and is not told again. Writes one
    audit entry per person (through `core.lifecycle`) and, when anything happened, one summary entry. One person's failure never stops the rest.
    """
    today = today or timezone.localdate()
    grace, notice = datetime.timedelta(days=grace_days()), datetime.timedelta(days=notice_days())
    counts = Counter()
    found = candidates()
    for student, ended_on in found:
        user = student.user
        try:
            waiting = lifecycle.pending(user)
            if waiting is not None:  # a leaving is scheduled already, by an earlier run or by the office
                if waiting.source == "graduation" and waiting.leaving_on <= today:
                    lifecycle.complete(waiting, None)
                    counts["switched_off"] += 1
                continue
            if Offboarding.objects.filter(user=user, source="graduation", created_at__date__gte=ended_on).exists():
                continue  # switched on again, or called off: the job never repeats a leaving
            leaves_on = ended_on + grace
            if today < leaves_on - notice:
                counts["waiting"] += 1
                continue
            leaves_on = max(leaves_on, today + notice)  # always the full notice, even for a batch that finished long ago
            lifecycle.offboard(user, None, REASON, leaves_on, source="graduation")
            tell(student, leaves_on)
            counts["told"] += 1
        except Exception:  # noqa: BLE001 - one student's failure must not stop the others
            logger.exception("Graduate clean-up failed for account #%s", user.pk)  # the account number, never the address
            counts["problems"] += 1
    counts["called_off"] = _cancel_stale([student.user_id for student, _ in found])
    if counts["told"] or counts["switched_off"] or counts["called_off"]:
        audit.log("update", summary=f"Graduates: {counts['told']} told, {counts['switched_off']} switched off, {counts['waiting']} waiting, "
                                    f"{counts['called_off']} called off", changes=audit.diff({}, dict(counts)))
    return counts


def run_job():
    """Scheduled job for `run_jobs`: `run()` as a short line of text."""
    counts = run()
    return f"{counts['told']} told, {counts['switched_off']} switched off, {counts['waiting']} waiting"
