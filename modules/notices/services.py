"""Notice rules: who a notice reaches, delivering it to inboxes, reading and acknowledging.

Audience rule (Notice.audience), all keys optional, combined with OR:
    {"programmes": [id], "batches": [id], "sections": [id], "groups": [id], "bodies": [id], "roles": [key], "users": [id]}
An empty rule on a portal-only notice means everyone signed in.

Who may send a portal notice (docs/security/permission-matrix.md): office staff and the Dean, to any audience; a teacher, to the groups
they teach this term; a programme coordinator, to their own programme (its batches and sections). Nobody else, the super admin
included. A notice made in the website editor is a public website notice only: it reaches no inbox.

Events: "notice.published" (notice_id).
"""
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from core import audit, events, roles
from core.models import User
from core.notify import notify
from modules.people.models import Student

from .models import Notice, NoticeReceipt


class NoticeProblem(Exception):
    """A readable reason a notice action cannot go ahead."""


def plain_to_html(text):
    """Paragraphs from plain text typed in the portal (blank line = new paragraph)."""
    parts = [p.strip() for p in (text or "").replace("\r", "").split("\n\n") if p.strip()]
    return "".join("<p>" + escape(p).replace("\n", "<br>") + "</p>" for p in parts)


def audience_users(audience):
    """Active users a rule reaches (students by programme, batch, section, class or body; staff by role)."""
    audience = audience or {}
    students = Q(pk__in=[])
    if audience.get("programmes"):
        students |= Q(programme_id__in=audience["programmes"])
    if audience.get("batches"):
        students |= Q(batch_id__in=audience["batches"])
    if audience.get("sections"):
        students |= Q(section_id__in=audience["sections"])
    ids = set(Student.objects.filter(students, status="active", user__isnull=False).values_list("user_id", flat=True))
    if audience.get("groups"):
        from modules.academics.models import TeachingGroup

        for group in TeachingGroup.objects.filter(pk__in=audience["groups"]):
            ids |= set(Student.objects.filter(pk__in=group.student_ids(), user__isnull=False).values_list("user_id", flat=True))
    if audience.get("bodies"):
        try:  # student bodies live in the bookings module, which may be switched off
            from modules.bookings.models import BodyMembership
            ids |= set(BodyMembership.objects.filter(body_id__in=audience["bodies"], student__user__isnull=False)
                       .values_list("student__user_id", flat=True))
        except ImportError:
            pass
    if audience.get("roles"):
        # Only roles that hold today reach anyone: a role that has ended, or not begun, receives nothing.
        ids |= set(User.objects.filter(roles.valid_today("role_assignments__"), role_assignments__role_id__in=audience["roles"])
                   .values_list("pk", flat=True))
    if audience.get("users"):
        ids |= {int(u) if str(u).isdigit() else u for u in audience["users"]}
    return User.objects.filter(pk__in=ids, is_active=True)


def describe(audience, is_public=False):
    """Plain words for an audience rule, for lists and the compose preview."""
    from modules.academics.models import Batch, Programme, Section, TeachingGroup

    audience = audience or {}
    parts = []
    parts += [p.short_name for p in Programme.objects.filter(pk__in=audience.get("programmes", []))]
    parts += [str(b) for b in Batch.objects.filter(pk__in=audience.get("batches", [])).select_related("programme")]
    parts += [s.short_label for s in Section.objects.filter(pk__in=audience.get("sections", [])).select_related("batch__programme")]
    parts += [str(g) for g in TeachingGroup.objects.filter(pk__in=audience.get("groups", [])).select_related("offering__course")]
    parts += [r.replace("_", " ") for r in audience.get("roles", [])]
    if audience.get("bodies"):
        parts.append(f"{len(audience['bodies'])} student bod{'ies' if len(audience['bodies']) != 1 else 'y'}")
    if not parts:
        return "Everyone (public)" if is_public else "Everyone signed in"
    return ", ".join(parts) + (" and the public website" if is_public else "")


@transaction.atomic
def deliver(notice, user=None):
    """Fill inboxes and ring the bell for everyone in the audience. Safe to run twice. Publishes "notice.published"."""
    if notice.delivered_at or notice.publish_at > timezone.now():
        return 0
    users = audience_users(notice.audience) if (notice.audience or not notice.is_public) else User.objects.none()
    if not notice.audience and not notice.is_public:
        users = User.objects.filter(is_active=True)
    have = set(notice.receipts.values_list("user_id", flat=True))
    new = [NoticeReceipt(notice=notice, user=u) for u in users if u.pk not in have]
    NoticeReceipt.objects.bulk_create(new)
    notify([r.user for r in new], notice.title, notice.summary, link=reverse("notices:read", args=[notice.slug]), kind="notice")
    notice.delivered_at = timezone.now()
    notice.save(update_fields=["delivered_at", "updated_at"])
    audit.log("publish", notice, summary=f"Notice delivered to {len(new)} people: {notice}", actor=user)
    events.publish("notice.published", notice_id=str(notice.id))
    return len(new)


def deliver_due():
    """Scheduled job: deliver notices whose publish time has come."""
    return sum(deliver(n, user=n.author) for n in Notice.objects.filter(delivered_at__isnull=True, publish_at__lte=timezone.now()).select_related("author"))


def mark_read(notice, user):
    receipt, _ = NoticeReceipt.objects.get_or_create(notice=notice, user=user)
    if receipt.read_at is None:
        receipt.read_at = timezone.now()
        receipt.save(update_fields=["read_at", "updated_at"])
    return receipt


def acknowledge(notice, user):
    if not notice.requires_ack:
        raise NoticeProblem("This notice does not ask for an acknowledgement.")
    receipt = mark_read(notice, user)
    if receipt.acknowledged_at is None:
        receipt.acknowledged_at = timezone.now()
        receipt.save(update_fields=["acknowledged_at", "updated_at"])
    return receipt


def remind_unacknowledged(notice, user):
    rows = notice.receipts.filter(acknowledged_at__isnull=True).select_related("user")
    notify([r.user for r in rows], f"Please confirm: {notice.title}", "Open the notice and press “I have read this”.",
           link=reverse("notices:read", args=[notice.slug]), kind="notice")
    audit.log("update", notice, summary=f"Acknowledgement reminder to {rows.count()} people", actor=user)
    return rows.count()


def inbox(user):
    """Notices for this person: delivered to them, plus live public notices. Newest first, pinned on top."""
    now = timezone.now()
    live = Q(publish_at__lte=now) & (Q(expire_at__isnull=True) | Q(expire_at__gt=now))
    return Notice.objects.filter(live & (Q(receipts__user=user) | Q(is_public=True))).distinct().order_by("-pinned", "-publish_at")


def allowed_groups(user):
    """Teaching groups a teacher may send notices to (their own classes this term)."""
    from modules.academics.models import TeachingGroup, Term, current_assignment_q

    return TeachingGroup.objects.filter(current_assignment_q("assignments__"), assignments__faculty__user=user,
                                        offering__term=Term.current()).select_related("offering__course")


def coordinator_programmes(user):
    """Programmes this person coordinates today (a programme coordinator's scope)."""
    from modules.academics.models import Programme

    return Programme.objects.filter(pk__in=user.scope_ids("programme_coordinator", "programme"), is_active=True)


def sending_scope(user):
    """What this person may send to: {"office": bool, "groups": their classes, "programmes": the programmes they coordinate}.

    Office staff and the Dean (`office`) send to any audience. A teacher sends to their own classes. A programme coordinator sends to
    their programme (and its batches and sections). Everyone else has nothing, and cannot open the compose page.
    """
    from core.permissions import is_office

    return {"office": is_office(user), "groups": allowed_groups(user), "programmes": coordinator_programmes(user)}


def can_send(user):
    """True if `sending_scope` gives this person anything to send to."""
    scope = sending_scope(user)
    return scope["office"] or scope["groups"].exists() or scope["programmes"].exists()
