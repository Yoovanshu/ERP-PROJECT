"""Reports pages: the office dashboard, one report (view or Excel), and the Dean's programme overview."""
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render

from core import audit
from core.exports import xlsx_response
from core.permissions import portal_view

from . import services


@portal_view("office")
def dashboard(request):
    return render(request, "analytics/dashboard.html", {**services.dashboard(request), "today": services.today_label()})


@portal_view("office")
def report(request, key):
    item = services.find_report(request.user, key)
    if item is None:
        raise Http404("No such report")
    if request.GET.get("format") == "xlsx" and not services.can_download(request.user, item):
        raise PermissionDenied("Only office staff download a table that names people. You can read it on this page.")
    rows = [list(r) for r in item.rows(request)]
    if request.GET.get("format") == "xlsx":
        audit.log("export", summary=f"Report downloaded: {item.title} ({len(rows)} rows)", actor=request.user)
        return xlsx_response(item.key, item.header, rows, sheet=item.title)
    q = request.GET.get("q", "")
    shown = services.filter_rows(rows, q)
    page = Paginator(shown, 100).get_page(request.GET.get("page"))
    return render(request, "analytics/report.html", {
        "report": item, "can_download": services.can_download(request.user, item), "page": page, "cells": [[services.display(v) for v in r] for r in page.object_list], "q": q,
        "total": len(rows), "matched": len(shown)})


@portal_view("office", roles=("dean",))
def programmes(request):
    """Programmes at a glance: every programme side by side. The Dean only."""
    labels, rows = services.programme_table()
    if request.GET.get("format") == "xlsx":
        audit.log("export", summary="Programme overview downloaded", actor=request.user)
        return xlsx_response("programme-overview", ["Programme"] + labels,
                             [[r["programme"].name] + [c["display"] if c else "" for c in r["cells"]] for r in rows], sheet="Programmes")
    return render(request, "analytics/programmes.html", {"labels": labels, "rows": rows, "today": services.today_label()})


@portal_view("faculty", roles=("programme_coordinator",))
def my_programmes(request):
    """A programme coordinator's summary: the numbers for the programmes they coordinate, and nothing about named people or other programmes."""
    ids = request.user.scope_ids("programme_coordinator", "programme")
    labels, rows = services.programme_table(ids)
    return render(request, "analytics/programmes.html", {"labels": labels, "rows": rows, "today": services.today_label(), "mine": True})
