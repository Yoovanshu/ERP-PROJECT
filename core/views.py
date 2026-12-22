"""Sign-in, welcome links, my account, notifications and private files. Two-step pages: views_two_step.py. Password pages: views_password.py."""
import logging
import math
import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_decode
from django.views.decorators.http import require_POST

from . import audit, google_signin, passkeys, ratelimit, selectors, services, signin_guard
from .demo import PERSONAS
from .forms import AccountForm, EmailLoginForm
from .models import Notification, StoredFile
from .permissions import PORTALS, default_portal, portals_for
from .tokens import invite_tokens

User = get_user_model()


def safe_next(request, fallback="portals:home"):
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


def too_many_page(request, seconds):
    """The friendly "too many attempts" page, with HTTP status 429 and a Retry-After header. Never says whether an account exists."""
    minutes = max(1, math.ceil(seconds / 60))
    response = render(request, "core/too_many.html", {"minutes": minutes}, status=429)
    response["Retry-After"] = str(seconds)
    return response


def _finish_login(request, user, demo=False, method=None, two_step_done=False):
    """Sign `user` in on this request and write the audit entry. `demo=True` marks a one-click demo sign-in, which is recorded as such.

    `method` ("google" or "passkey") is kept in the audit entry (`changes["method"]`); a password sign-in leaves it out.
    `two_step_done=True` is for a passkey, which already counts as both steps: the code page is then skipped.
    """
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    now = int(time.time())
    request.session["signed_in_at"] = now  # the session time limits count from here (core.middleware.SessionTimeoutMiddleware)
    request.session["last_seen"] = now
    request.session["two_step_ok"] = two_step_done or not user.two_step_enabled
    portal = default_portal(user)
    if portal:
        request.session["portal"] = portal
    signin_guard.login_succeeded(user.email, request)
    agent = request.META.get("HTTP_USER_AGENT", "")[:200]
    if demo:
        audit.log("demo_login", user, summary=f"Demo sign-in (no password): {user.email}", actor=user, changes={"agent": agent, "demo": True})
    else:
        audit.log("login", user, summary=f"{user.email} signed in", actor=user, changes={"agent": agent, **({"method": method} if method else {})})


# --- signing in -----------------------------------------------------------------

def login_view(request):
    if request.user.is_authenticated:
        return redirect(safe_next(request))
    notice = request.session.pop("signed_out_notice", "")  # why the session ended (time limits); see SessionTimeoutMiddleware
    if notice:
        messages.info(request, notice)
    typed = request.POST.get("username", "") if request.method == "POST" else ""
    wait = signin_guard.blocked_for(request, typed) if request.method == "POST" else 0
    if wait:
        signin_guard.log_refused(request, "login")
        return too_many_page(request, wait)
    if request.method == "POST" and typed.strip() and request.POST.get("password"):
        wait = signin_guard.login_attempt(request, typed)  # counted BEFORE the password is checked, so a burst of parallel guesses is cut off at the limit
        if wait:
            signin_guard.log_refused(request, "login")
            return too_many_page(request, wait)
    form = EmailLoginForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        _finish_login(request, user)
        if user.two_step_enabled:
            return redirect(f"{_url('core:two_step_verify')}?next={safe_next(request, '/portal/')}")
        return redirect(safe_next(request))
    if request.method == "POST":
        wait = signin_guard.blocked_for(request, typed)  # this very failure may have locked the account or the address
        if wait:
            return too_many_page(request, wait)  # the lockout line was already written
    personas = []
    if settings.FCB.get("DEMO_MODE"):
        existing = set(User.objects.filter(email__in=[p["email"] for p in PERSONAS]).values_list("email", flat=True))
        personas = [p for p in PERSONAS if p["email"] in existing]
    return render(request, "core/login.html", {"form": form, "personas": personas, "next": request.GET.get("next", ""),
                                               "google_enabled": google_signin.enabled()})


def _url(name):
    from django.urls import reverse

    return reverse(name)


@require_POST
def demo_login(request):
    """One-click sign-in for the demo personas. Only works when DEMO_MODE is on. At most 30 a quarter hour from one address.

    Only the exact addresses listed in `core.demo.PERSONAS` are accepted, not every `@fcb.example` address: an account that is not
    a persona card (such as `dean-office@fcb.example`) is refused even when it exists. Each use is written to the audit log as a
    demo sign-in. Never on in production.
    """
    if not settings.FCB.get("DEMO_MODE"):
        raise Http404
    if signin_guard.demo_limited(request):
        signin_guard.log_refused(request, "demo")
        return too_many_page(request, ratelimit.policy("demo_ip").seconds)
    email = request.POST.get("email", "").strip().lower()
    if email not in {persona["email"] for persona in PERSONAS}:
        signin_guard.demo_failed(request, email)
        raise PermissionDenied("Only the demo accounts shown on the sign-in page can use one-click sign-in.")
    user = User.objects.filter(email=email, is_active=True).first()
    if user is None:
        signin_guard.demo_failed(request, email)
        raise Http404
    _finish_login(request, user, demo=True)
    return redirect(safe_next(request))


@require_POST
def logout_view(request):
    if request.user.is_authenticated:
        audit.log("logout", request.user, summary=f"{request.user.email} signed out", actor=request.user)
    logout(request)
    messages.success(request, "Signed out.")
    return redirect("/")


def welcome(request, uidb64, token):
    """First sign-in from the emailed link: choose a password. Bad links are counted per address (20 an hour).

    The link is an invite token (`core.tokens.invite_tokens`): a password reset link is refused here, an older link is refused once a
    newer one was sent, and a link works once. A good link for an account that already has a password gets a plain page that points
    to "Forgot your password?" and changes nothing. A switched-off account (someone who has left) cannot use its link: it gets the
    same page as a dead link. Only a link that does not work is counted against the address, and the page for it never says which account or why.
    """
    wait = signin_guard.token_blocked(request)
    if wait:
        signin_guard.log_refused(request, "welcome")
        return too_many_page(request, wait)
    try:
        user = User.objects.get(pk=force_str(urlsafe_base64_decode(uidb64)))
    except (User.DoesNotExist, ValueError, TypeError, OverflowError):
        user = None
    if user is None or not user.is_active or not invite_tokens.check_token(user, token):  # a switched-off account gets the same page as a dead link
        signin_guard.token_failed(request, "welcome")
        return render(request, "core/welcome_invalid.html", {"days": settings.INVITE_LINK_DAYS}, status=400)
    if user.has_usable_password():
        return render(request, "core/welcome_done.html")
    form = SetPasswordForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.save()
        signin_guard.clear_account(user.email)
        services.invite_used(user)
        services.password_changed(user, send_email=False)
        _finish_login(request, user)
        messages.success(request, "Password saved. Welcome to the portal.")
        return redirect("portals:home")
    return render(request, "core/welcome.html", {"form": form, "person": user})


# --- my account -----------------------------------------------------------------------

@login_required
def account(request):
    request.portal = request.session.get("portal") if request.session.get("portal") in portals_for(request.user) else default_portal(request.user)
    form = AccountForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Details saved.")
        return redirect("core:account")
    from . import scopes

    roles = [
        {"assignment": a, "scope": scopes.label(a.scope_type, a.scope_id)}
        for a in request.user.role_assignments.select_related("role")
        if not a.valid_until or a.valid_until >= timezone.localdate()
    ]
    return render(request, "core/account.html", {"form": form, "roles": roles, "sign_ins": selectors.recent_sign_ins(request.user),
                                                 "passkeys": passkeys.active_for(request.user)})


@login_required
@require_POST
def end_other_sessions(request):
    """Sign this person out on every other device and browser, and keep this one signed in."""
    services.end_all_sessions(request.user, by=request.user, keep_request=request)
    messages.success(request, "Signed out on all other devices.")
    return redirect("core:account")


@login_required
def switch_portal(request, key):
    if key not in portals_for(request.user):
        raise PermissionDenied("You do not have access to that portal.")
    request.session["portal"] = key
    return redirect(PORTALS[key]["home"])


# --- notifications -------------------------------------------------------------------

@login_required
def notifications(request):
    request.portal = request.session.get("portal") if request.session.get("portal") in portals_for(request.user) else default_portal(request.user)
    rows = request.user.notifications.all()
    show = request.GET.get("show", "all")
    if show == "unread":
        rows = rows.filter(read_at__isnull=True)
    page = Paginator(rows, 30).get_page(request.GET.get("page"))
    return render(request, "core/notifications.html", {"page": page, "show": show})


@login_required
def notifications_menu(request):
    """HTMX: the bell's drop-down with the latest items."""
    rows = request.user.notifications.all()[:8]
    return render(request, "core/partials/notifications_menu.html", {"rows": rows})


@login_required
def notification_open(request, pk):
    note = get_object_or_404(Notification, pk=pk, user=request.user)
    if note.read_at is None:
        note.read_at = timezone.now()
        note.save(update_fields=["read_at"])
    if note.link and url_has_allowed_host_and_scheme(note.link, allowed_hosts={request.get_host()}):
        return redirect(note.link)
    return redirect("core:notifications")


@login_required
@require_POST
def notifications_read_all(request):
    request.user.notifications.filter(read_at__isnull=True).update(read_at=timezone.now())
    if request.htmx:
        response = HttpResponse("")
        response["HX-Refresh"] = "true"
        return response
    messages.success(request, "All caught up.")
    return redirect("core:notifications")


# --- private files -----------------------------------------------------------------

@login_required
def stored_file(request, pk):
    """Stream a private upload after checking who is asking."""
    obj = get_object_or_404(StoredFile, pk=pk)
    access = obj.access_for(request.user)
    if access is None:
        raise PermissionDenied("You cannot open this file.")
    from .files import INLINE_MIMES, clean_name, extension_of, record_open

    try:
        handle = obj.file.open("rb")
    except OSError as error:  # the row is there but the bytes are not (a restored database without its uploads, a lost disk): say so plainly, never a 500
        logging.getLogger("fcb.files").error("The private file %s is missing from the disk (%s)", obj.pk, type(error).__name__)
        raise Http404("This file is no longer on the server. Tell the department office.") from error
    record_open(request.user, obj, access)  # every open by someone who is not the owner is written to the audit log (only once the file really opens)

    # Shown in the browser only for a PDF or a photo; everything else downloads. Django encodes the name (RFC 5987), and the
    # name is cleaned again here because rows saved before the clean-up rule may hold quotes or control characters.
    inline = obj.mime in INLINE_MIMES
    response = FileResponse(handle, as_attachment=not inline, content_type=obj.mime if inline else "application/octet-stream",
                            filename=clean_name(obj.original_name, extension_of(obj.file.name)))
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Cross-Origin-Resource-Policy"] = "same-origin"
    # No "sandbox" here: it stops the browser's own PDF viewer. Nothing in a private file may load or run anything else.
    response["Content-Security-Policy"] = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; object-src 'self'"
    return response


# --- error pages -------------------------------------------------------------------

def error_403(request, exception=None):
    return render(request, "403.html", {"reason": str(exception or "")}, status=403)


def error_404(request, exception=None):
    return render(request, "404.html", status=404)


def error_500(request):
    return render(request, "500.html", status=500)
