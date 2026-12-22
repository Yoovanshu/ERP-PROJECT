"""Hall pages: office list and editor, day view, and the public campus board."""
import datetime

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core import audit
from core.permissions import portal_view, require

from .forms import BlackoutForm, VenueForm
from .models import Blackout, Venue
from .selectors import board as board_rows
from .selectors import day_grid


def _can_write(user):
    """Office staff add and change halls and blackouts. The Dean reads the halls and approves requests; nobody else changes a hall."""
    return user.has_role("office_staff")


def _day_from(request):
    try:
        return datetime.date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        return timezone.localdate()


@portal_view("office")
def halls(request):
    day = _day_from(request)
    if request.method == "POST":
        require(_can_write(request.user), "Only office staff add a blackout.")
    form = BlackoutForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        blackout = form.save()
        audit.log("create", blackout, summary=f"Blackout added: {blackout.reason}")
        messages.success(request, "Blackout added.")
        return redirect("spaces:halls")
    context = {
        "venues": Venue.objects.all(),
        "grid": day_grid(day),
        "day": day,
        "prev": day - datetime.timedelta(days=1),
        "next": day + datetime.timedelta(days=1),
        "blackouts": Blackout.objects.filter(ends_at__gte=timezone.now()).select_related("venue"),
        "form": form,
        "can_write": _can_write(request.user),
    }
    if request.htmx and request.GET.get("partial"):
        return render(request, "spaces/partials/daygrid.html", context)
    return render(request, "spaces/halls.html", context)


@portal_view("office")
def hall_edit(request, pk=None):
    require(_can_write(request.user), "Only office staff add or change a hall.")
    venue = get_object_or_404(Venue, pk=pk) if pk else None
    form = VenueForm(request.POST or None, instance=venue)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        audit.log("update" if venue else "create", saved)
        messages.success(request, f"{saved.name} saved.")
        return redirect("spaces:halls")
    return render(request, "spaces/hall_form.html", {"form": form, "venue": venue})


@portal_view("office")
def blackout_end(request, pk):
    require(_can_write(request.user), "Only office staff end a blackout.")
    blackout = get_object_or_404(Blackout, pk=pk)
    if request.method == "POST":
        blackout.ends_at = max(timezone.now(), blackout.starts_at + datetime.timedelta(minutes=1))
        blackout.save(update_fields=["ends_at", "updated_at"])
        audit.log("update", blackout, summary=f"Blackout ended early: {blackout.reason}")
        messages.success(request, "Blackout ended.")
    return redirect("spaces:halls")


def campus(request):
    day = timezone.localdate()
    return render(request, "spaces/campus.html", {"board": board_rows(), "grid": day_grid(day, public=True), "day": day})


def board(request):
    """HTMX partial for the live board (home page and /campus/ poll it every minute)."""
    return render(request, "spaces/partials/board.html", {"board": board_rows()})


def public_halls(request):
    return render(request, "spaces/public_halls.html", {"venues": Venue.objects.filter(is_active=True)})
