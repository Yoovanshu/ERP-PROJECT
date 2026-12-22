"""The award of a PhD: two people, two steps.

1. The PhD coordinator records that the viva was held (`record_viva`), but never for a scholar they supervise: then another
   coordinator must record it. The viva milestone becomes "completed" and an award request waits for the Dean.
2. The Dean approves (`decide`), through the approval chain "phd-award" (one step, role dean). Only then does the scholar's stage
   become "awarded", the viva becomes public on the website with a notice, and everyone concerned is told.

The coordinator who recorded the viva, the scholar and the scholar's supervisors can never approve it (`PhDAward.approval_parties`,
enforced by the approval engine). The Dean can approve or send back. A request that is not approved puts the viva back to
"scheduled", so it can be recorded again once the problem is fixed. Nothing is deleted.

Events: "phd.award_approved" (milestone_id, title, summary, when, venue, demo): the Notices module posts a public notice.
"""
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import approvals, audit, events
from core.models import ApprovalPolicy
from core.notify import notify
from core.templatetags.core_tags import fulldate

from . import services
from .models import PhDAward
from .services import PhDProblem

POLICY_KEY = "phd-award"


@transaction.atomic
def record_viva(milestone, user, outcome=""):
    """The PhD coordinator records that a viva was held. Returns the award request now waiting for the Dean.

    Errors: `services.NotAllowed` (the person is not a PhD coordinator); PhDProblem (not a viva, already recorded, the coordinator supervises
    this scholar, or the "phd-award" chain is missing or has no step: it is never skipped).
    """
    services.require_coordinator(user)
    scholar = milestone.scholar
    if milestone.kind != "viva":
        raise PhDProblem("Only a viva voce is recorded as an award.")
    if milestone.status == "completed" or PhDAward.objects.filter(milestone=milestone, status="pending").exists():
        raise PhDProblem("This viva is already recorded. The award is waiting for the Dean, or has been decided.")
    if services.is_supervisor(user, scholar):
        raise PhDProblem("You supervise this scholar, so you cannot record their viva. Another PhD coordinator records it, and the Dean approves.")
    policy = ApprovalPolicy.objects.filter(key=POLICY_KEY).first()
    if policy is None or not policy.steps.exists():
        raise PhDProblem("The award approval chain is not set up. The Dean can add its step in Settings, Approval chains.")
    outcome = (outcome or "").strip()
    milestone.status, milestone.signed_off_at = "completed", timezone.now()
    if outcome:
        milestone.notes = (milestone.notes + "\n\n" if milestone.notes else "") + outcome
    milestone.save(update_fields=["status", "signed_off_at", "notes", "updated_at"])
    award = PhDAward(scholar=scholar, milestone=milestone, recorded_by=user, outcome=outcome)
    approvals.start(award, policy=policy)
    award.save()
    audit.log("create", award, summary=f"Viva of {scholar} recorded as held; award waits for the Dean", actor=user,
              changes={"before": {"stage": scholar.stage, "viva": "scheduled"}, "after": {"stage": scholar.stage, "viva": "held", "award": "waiting for the Dean"}})
    notify(approvals.approvers_for_current_step(award), f"PhD award waiting for you: {scholar.student.full_name}",
           f"The viva was recorded as held by {user.full_name}. Approve it to award the degree.", link=reverse("phd:awards"), kind="phd")
    return award


def decide(award, user, decision, comment=""):
    """The Dean approves, sends back or rejects. Returns the engine's word ("approved", "returned" or "rejected").

    Raises PermissionDenied when this person may not decide it (not the Dean; or the coordinator who recorded it, the scholar, a
    supervisor), PhDProblem when a send-back or rejection has no reason.
    """
    try:
        return approvals.decide(user, award, decision, comment)
    except ValueError as exc:
        raise PhDProblem(str(exc)) from exc


def approved(award, actor):
    """Called by the engine when the Dean approves: the degree is awarded and the viva becomes public."""
    scholar, milestone = award.scholar, award.milestone
    before = {"stage": scholar.stage}
    now = timezone.now()
    scholar.stage = "awarded"
    scholar.save(update_fields=["stage", "updated_at"])
    milestone.is_public = True
    milestone.save(update_fields=["is_public", "updated_at"])
    award.status, award.decided_by, award.decided_at = "approved", actor, now
    award.save(update_fields=["status", "decided_by", "decided_at", "updated_at"])
    audit.log("approve", award, summary=f"Degree awarded to {scholar}", actor=actor,
              changes={"before": before, "after": {"stage": "awarded", "recorded_by": award.recorded_by.full_name, "approved_by": actor.full_name if actor else ""}})
    people = [scholar.student.user, award.recorded_by] + services.supervisor_users(scholar)
    notify(people, f"Degree awarded: {scholar.student.full_name}", "The Dean approved the award of the PhD.", link=reverse("phd:scholar", args=[scholar.pk]), kind="phd")
    supervisors = ", ".join(s.faculty.display_name if s.faculty_id else s.external_name for s in scholar.supervisions.all())
    when = milestone.scheduled_at or now
    events.publish("phd.award_approved", milestone_id=str(milestone.id), title=f"PhD awarded: {scholar.student.full_name}",
                   summary=(f"“{scholar.tentative_title}”. Supervised by {supervisors}." if scholar.tentative_title else f"Supervised by {supervisors}."),
                   when=when.isoformat(), venue=milestone.venue_name, demo=scholar.is_demo, held_on=fulldate(when))


def closed(award, status, actor, comment=""):
    """Called by the engine when the Dean rejects or sends back: the viva goes back to "scheduled" and the coordinator is told why."""
    milestone = award.milestone
    milestone.status = "scheduled"
    milestone.notes = (milestone.notes + "\n\n" if milestone.notes else "") + f"Award not approved by the Dean: {comment}"
    milestone.save(update_fields=["status", "notes", "updated_at"])
    award.status, award.decided_by, award.decided_at, award.decision_note = status, actor, timezone.now(), comment
    award.save(update_fields=["status", "decided_by", "decided_at", "decision_note", "updated_at"])
    audit.log("reject", award, summary=f"Award of {award.scholar} {'not approved' if status == 'rejected' else 'sent back'}", actor=actor,
              changes={"before": {"stage": award.scholar.stage, "viva": "held"}, "after": {"stage": award.scholar.stage, "viva": "scheduled", "note_given": bool(comment)}})
    notify([award.recorded_by], f"Award not approved: {award.scholar.student.full_name}", comment, link=reverse("phd:scholar", args=[award.scholar_id]), kind="phd")


def waiting():
    """Award requests waiting for the Dean, oldest first."""
    return PhDAward.objects.filter(status="pending").select_related("scholar__student", "recorded_by", "milestone").order_by("created_at")


def recent(limit=10):
    """The latest decided requests, newest first."""
    return PhDAward.objects.exclude(status="pending").select_related("scholar__student", "decided_by", "recorded_by").order_by("-decided_at")[:limit]
