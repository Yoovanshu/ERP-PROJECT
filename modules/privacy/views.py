"""Privacy pages for everyone: the public notice, the one-time acknowledgement, and My data (what is held, download, consents, requests, nominee).

Views stay thin: they check who is asking, call a service in services.py, rights.py or nominees.py, and render. Every page works on the signed-in person's
own records only; nothing here takes a person's id from the address.
"""
import datetime
import json
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from core import personal_data, reauth
from core.models import AuditEvent
from core.permissions import portal_view
from core.views import safe_next

from . import markup, minors, nominees, plan, rights, services
from .forms import NomineeForm
from .middleware import SESSION_KEY
from .models import ACKNOWLEDGED, ConsentRecord

PORTALS = ("student", "faculty", "office", "admin")
DOWNLOADS_PER_DAY = 3
YOUR_REQUESTS = [("correction", "Ask for a correction", "pen-line",
                  "Something we hold about you is wrong, missing or out of date. Say what and what it should be."),
                 ("erasure", "Ask for erasure", "user-x",
                  "Ask us to anonymise your personal data and switch your account off. Your academic record is kept without your details. Say why, if you like."),
                 ("grievance", "Make a complaint about your data", "message-square",
                  "You think we did not respect your rights, or used your data in a way you did not expect.")]


# --- the notice ----------------------------------------------------------------------------------------------------------------------

def public_notice(request):
    """/privacy/: the current privacy notice, for anyone. Shows the data protection contact and that a draft is a draft."""
    notice = services.current_notice()
    return render(request, "privacy/notice.html", {"notice": notice, "html": markup.render(notice.body) if notice else ""})


def acknowledge(request):
    """The page that shows the notice once after sign-in. "I have read this" records an acknowledgement and goes on to where the person was heading."""
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    notice = services.current_notice()
    target = safe_next(request, reverse("portals:home"))
    if request.method == "POST" or notice is None or services.has_acknowledged(request.user, notice):
        if request.method == "POST":
            services.acknowledge(request.user)
        if notice is not None:
            request.session[SESSION_KEY] = notice.version
        return redirect(target)
    return render(request, "privacy/acknowledge.html", {"notice": notice, "html": markup.render(notice.body), "next": target})


# --- My data --------------------------------------------------------------------------------------------------------------------------

def _downloads_today(user):
    since = timezone.now() - datetime.timedelta(hours=24)
    return AuditEvent.objects.filter(actor=user, action="export", object_type="core.User", object_id=str(user.pk), at__gte=since).count()


def _confirm_first(request, why):
    """None when the person confirmed their password or a two-step code in the last 10 minutes; else a redirect to confirm it first."""
    if reauth.is_recent(request):
        return None
    messages.info(request, why)
    return redirect(f"{reverse('core:reauth')}?next={quote(reverse('privacy:my_data'))}")


@portal_view(PORTALS)
def my_data(request):
    """/portal/my-data/: what is held about the person, the download, their consents, their requests and their nominee."""
    user = request.user
    notice = services.current_notice()
    seen = ConsentRecord.objects.filter(user=user, purpose=ACKNOWLEDGED, withdrawn_at__isnull=True).order_by("-given_at").first()
    return render(request, "privacy/my_data.html", {
        "held": plan.held_by(user), "consents": services.consent_rows(user), "notice": notice, "seen": seen, "requests": rights.requests_of(user),
        "nominee": nominees.current(user), "nominee_history": nominees.history(user).exclude(ended_at__isnull=True), "nominee_form": NomineeForm(),
        "ask": YOUR_REQUESTS, "young": minors.is_minor(user), "downloads_left": max(0, DOWNLOADS_PER_DAY - _downloads_today(user)),
        "anonymised": personal_data.is_anonymised(user),
    })


@portal_view(PORTALS)
@require_POST
def download(request):
    """Send the person a JSON file of everything held about them (`core.personal_data.export_person`). Asks for the password again; three a day."""
    away = _confirm_first(request, "Confirm it is you, then press Download my data again.")
    if away:
        return away
    if _downloads_today(request.user) >= DOWNLOADS_PER_DAY:
        messages.error(request, f"You have downloaded your data {DOWNLOADS_PER_DAY} times in the last 24 hours. Please try again tomorrow, or ask the data protection contact.")
        return redirect("privacy:my_data")
    data = personal_data.export_person(request.user, by=request.user)
    response = HttpResponse(json.dumps(data, indent=2, ensure_ascii=False), content_type="application/json; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="my-data-{timezone.localdate().isoformat()}.json"'
    response["Cache-Control"] = "no-store"
    return response


@portal_view(PORTALS)
@require_POST
def consent(request):
    """Give or withdraw one optional consent. Giving needs the box ticked (never pre-ticked); withdrawing is one press."""
    key, action = request.POST.get("purpose", ""), request.POST.get("action", "")
    try:
        if action == "give":
            if request.POST.get("agree") != "on":
                raise services.PrivacyProblem("Tick the box to say yes. Nothing is switched on until you do.")
            services.give_consent(request.user, key)
            messages.success(request, "Saved. You can withdraw this at any time.")
        elif action == "withdraw":
            services.withdraw_consent(request.user, key)
            messages.success(request, "Your withdrawal is recorded with today's date. The office checks what it changes and tells you if it needs a reply.")
    except services.PrivacyProblem as problem:
        messages.error(request, str(problem))
    return redirect("privacy:my_data")


@portal_view(PORTALS)
@require_POST
def ask(request):
    """Open a request: a correction, an erasure or a complaint. An erasure asks for the password again and for a tick."""
    kind = request.POST.get("kind", "")
    if kind not in {offered[0] for offered in YOUR_REQUESTS}:  # seeing your data is the download; a nominee has its own form
        messages.error(request, "Choose what you want to ask for.")
        return redirect("privacy:my_data")
    if kind == "erasure":
        if request.POST.get("confirm") != "on":
            messages.error(request, "Tick the box to say you understand what erasure means.")
            return redirect("privacy:my_data")
        away = _confirm_first(request, "Confirm it is you, then ask for erasure again.")
        if away:
            return away
    try:
        row = rights.open_request(request.user, kind, request.POST.get("details", ""))
        messages.success(request, f"Received as {row.ref_no}. We aim to answer by {row.due_on:%d %B %Y}.")
    except services.PrivacyProblem as problem:
        messages.error(request, str(problem))
    return redirect("privacy:my_data")


@portal_view(PORTALS)
@require_POST
def nominee(request):
    """Name or change the nominee, or remove the current one."""
    try:
        if request.POST.get("action") == "remove":
            nominees.remove_nominee(request.user)
            messages.success(request, "Your nominee was removed.")
        else:
            form = NomineeForm(request.POST)
            if not form.is_valid():
                raise services.PrivacyProblem("Write the nominee's full name and email address.")
            nominees.name_nominee(request.user, form.cleaned_data["name"], form.cleaned_data["email"])
            messages.success(request, "Your nominee was saved.")
    except services.PrivacyProblem as problem:
        messages.error(request, str(problem))
    return redirect("privacy:my_data")
