"""Placements: the public page with charts per programme, and the office's seasons list and form."""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from core.permissions import portal_view, require

from . import services
from .forms import SeasonForm
from .models import PlacementSeason


# The corporate relations teams, as listed on the department's contact page.
CONTACTS = [("MBA (Business Analytics)", "crt@mbadu.org"), ("MBA (International Business)", "placements@mibdu.org"),
            ("MBA (Human Resource Development)", "corporate.relations@commerce.example"), ("M.Com", "placements@commerce.example")]


def public(request):
    stories = services.programme_stories()
    return render(request, "placements/public.html", {"stories": stories, "demo": any(s["is_demo"] for s in stories), "contacts": CONTACTS})


@portal_view("office")
def office(request):
    seasons = PlacementSeason.objects.select_related("programme", "approved_by").prefetch_related("recruiters").order_by("programme__order", "-label")
    groups = {}
    for s in seasons:
        groups.setdefault(s.programme, []).append(s)
    return render(request, "placements/office.html", {"groups": groups.items(), "drafts": sum(1 for s in seasons if not s.published),
                                                      "can_draft": services.can_draft(request.user)})


@portal_view("office")
def season(request, pk=None):
    item = get_object_or_404(PlacementSeason, pk=pk) if pk else PlacementSeason()
    require(pk or services.can_draft(request.user), "Only office staff add a season.")
    if request.method == "POST" and request.POST.get("action") in ("publish", "unpublish") and pk:
        require(request.user.has_role("office_staff", "dean"), "Only office staff or the Dean publish placement figures.")
        try:
            if request.POST["action"] == "publish":
                services.publish(item, request.user)
                messages.success(request, "Published. The figures are on the website now.")
            else:
                services.unpublish(item, request.user)
                messages.success(request, "Taken off the website.")
        except services.PlacementProblem as exc:
            messages.error(request, str(exc))
        return redirect("placements:season", pk=item.pk)
    initial = {"sectors_text": services.sectors_text(item.sectors), "recruiters_text": "\n".join(
        f"{r.name}: {r.sector}" if r.sector else r.name for r in item.recruiters.all())} if pk else {"is_demo": False}
    can_draft = services.can_draft(request.user)
    if request.method == "POST":
        require(can_draft, "Only office staff enter placement figures.")
    form = SeasonForm(request.POST or None, instance=item, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            saved = services.save_season(form.save(commit=False), request.user, form.cleaned_data["sectors_text"], form.cleaned_data["recruiters_text"])
        except services.PlacementProblem as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "Saved as a draft. Check the figures, then publish." if not saved.published else "Saved.")
            return redirect("placements:season", pk=saved.pk)
    return render(request, "placements/season.html", {
        "form": form, "item": item if pk else None, "problems": services.check(item) if pk else [], "can_draft": can_draft,
        "can_publish": bool(pk) and services.can_publish(request.user, item),
        "is_drafter": bool(pk) and item.drafted_by_id is not None and item.drafted_by_id == request.user.id})
