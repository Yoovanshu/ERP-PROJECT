"""Account requests: a lost two-step device and a change of sign-in email. Both need a second person (core/account_requests.py).

The pages here only ask the services and show the reason they give; the rules are not repeated in a view.

- The person, stuck at the two-step page: "I have lost my phone and my recovery codes" (`two_step_lost`).
- The person, on My account: "Change my sign-in email" (`email_change_ask`) and Cancel (`cancel`).
- Office staff, the Dean and the super admin, from the person page in Settings: a request for someone else, with a reason (`ask_for_person`).
- The Dean and the super admin: the queue and the decision (`queue`, `decide`).
- Anyone with the link sent to a new address: confirm it (`confirm_email`).
"""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import account_requests as rules
from . import email_change, signin_guard, two_step_reset
from .forms_accounts import EmailChangeForm, ReasonForm
from .models import EmailChange, User
from .permissions import default_portal, portal_view, portals_for
from .views import too_many_page

PORTALS = ("office", "admin")
DECIDERS = ("dean", "super_admin")
SERVICES = {"two-step": two_step_reset, "email": email_change}


def _kind(kind):
    """The table and the service for a kind named in an address (404 for anything else)."""
    if kind not in rules.KINDS:
        raise Http404
    return rules.KINDS[kind], SERVICES[kind]


def _portal(request):
    """Draw My account pages in the portal the person last opened (the same rule as the My account page)."""
    chosen = request.session.get("portal")
    request.portal = chosen if chosen in portals_for(request.user) else default_portal(request.user)


# --- the person -------------------------------------------------------------------------

@login_required
def two_step_lost(request):
    """"I have lost my phone and my recovery codes": the person, signed in with their password but stuck at the two-step page, asks for a reset.

    A Dean or the super admin must approve it, after checking who the person is. Until then nothing changes and the person stays at
    the two-step page. A person who is not stuck (two-step is off, or already passed) is sent to My account.
    """
    user = request.user
    if not user.two_step_enabled or request.session.get("two_step_ok"):
        return redirect("core:account")
    form = ReasonForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            two_step_reset.request_reset(user, user, form.cleaned_data["reason"])
        except ValueError as problem:
            messages.error(request, str(problem))
        else:
            messages.success(request, "Reset asked for. A Dean or the super admin will check who you are and decide.")
        return redirect("core:two_step_lost")
    open_request = next((r for r in rules.open_for(user) if r.kind == "two-step"), None)
    return render(request, "core/two_step_lost.html", {"form": form, "open_request": open_request})


@login_required
def email_change_ask(request):
    """My account, "Change my sign-in email": asks for a new address. Nothing changes until a Dean or the super admin approves and the new address confirms."""
    _portal(request)
    form = EmailChangeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            email_change.request_change(request.user, form.cleaned_data["new_email"], request.user, form.cleaned_data["reason"])
        except ValueError as problem:
            form.add_error("new_email", str(problem))
        else:
            messages.success(request, "Change asked for. A Dean or the super admin will decide, then we send a link to the new address.")
            return redirect("core:account")
    return render(request, "core/email_change.html", {"form": form})


@login_required
@require_POST
def cancel(request, kind, pk):
    """The person who asked, or the person it is about, withdraws a request that is still open."""
    model, _ = _kind(kind)
    try:
        rules.cancel(request.user, get_object_or_404(model, pk=pk))
    except ValueError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, "Request cancelled.")
    return redirect("core:account")


# --- office staff, the Dean and the super admin, from the person page ------------------------

@portal_view(PORTALS)
@require_POST
def ask_for_person(request, pk, kind):
    """Settings, person page: ask for a two-step reset, or for a new sign-in email, for someone else, with a reason.

    Who may ask for whom is the account-powers rule (`core.accounts.can_manage`), enforced by the service: office staff for ordinary
    accounts, the Dean also for sensitive roles and office staff, the super admin for anyone else. Never your own account (use My account).
    """
    _kind(kind)
    person = get_object_or_404(User, pk=pk)
    if person.pk == request.user.pk:
        raise PermissionDenied("Use My account for your own account.")
    reason = request.POST.get("reason", "")
    try:
        if kind == "two-step":
            two_step_reset.request_reset(person, request.user, reason)
        else:
            email_change.request_change(person, request.POST.get("new_email", ""), request.user, reason)
    except ValueError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, "Asked for. A Dean or the super admin must approve it before anything changes.")
    return redirect("core:settings_person", pk=pk)


# --- the Dean and the super admin ---------------------------------------------------------

@portal_view(PORTALS, roles=DECIDERS)
def queue(request):
    """Account requests waiting for the signed-in Dean or super admin, with the reason, and the last ones decided.

    A request the person is party to (their own, or one they made) is not listed for them: someone else decides those.
    """
    waiting = rules.waiting_for(request.user)
    decided = []
    for model in rules.KINDS.values():
        decided += list(model.objects.exclude(status="pending").select_related("user", "requested_by", "decided_by").order_by("-updated_at")[:15])
    decided = sorted(decided, key=lambda r: r.updated_at, reverse=True)[:15]
    return render(request, "core/settings/account_requests.html", {"waiting": waiting, "decided": decided, "now": timezone.now()})


@portal_view(PORTALS, roles=DECIDERS)
@require_POST
def decide(request, kind, pk):
    """Approve or turn down one request. Approving needs the box "I have checked who this is"; turning down needs a reason.

    The service refuses the requester, the person and anyone who is not a Dean or super admin with a 403.
    """
    model, service = _kind(kind)
    req = get_object_or_404(model, pk=pk)
    approve = request.POST.get("decision") == "approve"
    if approve and request.POST.get("identity_checked") != "on":
        messages.error(request, "Tick the box to say you have checked who this is, then approve.")
        return redirect("core:account_requests")
    try:
        service.decide(request.user, req, approve, request.POST.get("note", ""))
    except ValueError as problem:
        messages.error(request, str(problem))
    else:
        messages.success(request, "Approved." if approve else "Turned down.")
    return redirect("core:account_requests")


# --- the new address -----------------------------------------------------------------------

def confirm_email(request, pk, token):
    """The link sent to a NEW sign-in address. Opening it shows a button; pressing the button changes the email.

    A button, not the link itself, makes the change, so a mail scanner that opens the link cannot confirm it. A link that does not work
    is counted against the address like a bad welcome link and the page never says why. After the change every session of the person ends.
    """
    wait = signin_guard.token_blocked(request)
    if wait:
        signin_guard.log_refused(request, "email")
        return too_many_page(request, wait)
    change = EmailChange.objects.filter(pk=pk).select_related("user").first()
    problem = email_change.link_problem(change, token)
    if problem:
        signin_guard.token_failed(request, "email")
        return render(request, "core/confirm_email.html", {"state": "invalid", "days": settings.EMAIL_CHANGE_LINK_DAYS}, status=400)
    if request.method == "POST":
        try:
            email_change.confirm(change, token)
        except ValueError as refused:
            return render(request, "core/confirm_email.html", {"state": "refused", "problem": str(refused)}, status=400)
        return render(request, "core/confirm_email.html", {"state": "done", "change": change})
    return render(request, "core/confirm_email.html", {"state": "ask", "change": change})
