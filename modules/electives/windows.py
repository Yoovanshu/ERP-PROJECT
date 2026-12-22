"""The life of an elective window: save it (with its options), open it, close it. Allocation and publishing are in `services.py`.

Who may do each step is `rules.py`: office staff for any window, a programme coordinator for windows of their own programmes and
batches of those programmes, nobody else. Every change writes the audit log with the old and new values.
"""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from core import audit
from modules.academics.models import CourseOffering

from . import rules
from .models import ElectiveOption, ElectiveWindow
from .services import ElectiveProblem, require_manager


def snapshot(window):
    """The values of a window as plain text, for the old and new side of an audit entry. None for a window that does not exist yet."""
    if window is None or window.pk is None:
        return None
    return {"title": window.title, "term": str(window.term), "programme": str(window.programme) if window.programme_id else "",
            "batches": sorted(str(b) for b in window.batches.all()), "basket": window.basket,
            "opens_at": window.opens_at.isoformat(), "closes_at": window.closes_at.isoformat(), "min_choices": window.min_choices,
            "max_choices": window.max_choices, "picks": window.picks, "status": window.status,
            "options": sorted(o.offering.course.code for o in window.options.select_related("offering__course"))}


@transaction.atomic
def save_window(form, user, before=None):
    """Create or change a window from a valid WindowForm, with its options. Returns the window.

    Inputs: the valid form, the person, and `before`, the window's `snapshot` taken before the form changed it (None for a new window).
    A new window needs someone who may create windows; a change needs someone who may manage this one (PermissionDenied otherwise).
    A programme coordinator can only name their own programmes and batches of those programmes: the form offers nothing else, and this
    checks again. Raises ElectiveProblem for a window that has closed (open it again first). Writes the audit log with before and after.
    """
    window = form.instance
    editing = before is not None
    if editing:
        require_manager(user, ElectiveWindow.objects.get(pk=window.pk))  # the stored window: the form has already changed `window` in memory
        if before["status"] not in ("draft", "open"):
            raise ElectiveProblem("This window has closed. Open it again before changing it.")
    elif not rules.can_create(user):
        raise PermissionDenied("You do not run any programme, so you cannot create an elective window.")
    allowed = rules.limited_to_programmes(user)
    if allowed is not None:
        batches = form.cleaned_data.get("batches") or []
        if not form.cleaned_data.get("programme") or str(form.cleaned_data["programme"].pk) not in allowed or any(str(b.programme_id) not in allowed for b in batches):
            raise PermissionDenied("An elective window is for your own programme and its batches.")
    saved = form.save()
    keep = []
    for course in form.cleaned_data["courses"]:
        offering, _ = CourseOffering.objects.get_or_create(course=course, term=saved.term, programme=saved.programme)
        option, _ = ElectiveOption.objects.get_or_create(window=saved, offering=offering, defaults={"capacity": form.cleaned_data["capacity"]})
        keep.append(option.pk)
    if saved.status in ("draft", "open"):
        saved.options.exclude(pk__in=keep).filter(allocations__isnull=True).delete()
    audit.log("update" if editing else "create", saved, summary=f"Elective window saved: {saved}", actor=user,
              changes={"before": before, "after": snapshot(saved)})
    return saved


@transaction.atomic
def change_status(window, action, user):
    """Open a draft (or a closed) window for ranking, or close an open one. Returns the window.

    `action` is "open" or "close". Only office staff and the coordinator of the window's programme may (PermissionDenied otherwise).
    Raises ElectiveProblem when the window is not in a state that allows it. The audit log keeps the old and new status and times.
    """
    require_manager(user, window)
    now = timezone.now()
    before = {"status": window.status, "opens_at": window.opens_at.isoformat(), "closes_at": window.closes_at.isoformat()}
    if action == "open":
        if window.status not in ("draft", "closed"):
            raise ElectiveProblem("Only a draft or closed window can be opened.")
        if window.closes_at <= now:
            raise ElectiveProblem("The closing time has passed. Edit the window and set a new closing time first.")
        window.status, window.opens_at = "open", min(window.opens_at, now)
    elif action == "close":
        if window.status != "open":
            raise ElectiveProblem("Only an open window can be closed.")
        window.status, window.closes_at = "closed", min(window.closes_at, now)
    else:
        raise ElectiveProblem("Unknown action.")
    window.save(update_fields=["status", "opens_at", "closes_at", "updated_at"])
    audit.log("update", window, summary=f"Elective window {action}: {window}", actor=user,
              changes={"before": before, "after": {"status": window.status, "opens_at": window.opens_at.isoformat(), "closes_at": window.closes_at.isoformat()}})
    return window
