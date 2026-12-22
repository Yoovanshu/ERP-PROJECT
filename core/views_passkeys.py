"""Passkey pages and the small JSON endpoints that `ui/static/ui/js/passkeys.js` talks to. The rules are in core/passkeys.py.

Pages: confirm it is you (`reauth`), add a passkey (`passkey_add`), remove one (`passkey_remove`).
Endpoints (all POST, all CSRF-protected through the `X-CSRFToken` header): register options and verify; sign-in options and verify
(first and second step in one, for someone who is not signed in); two-step options and verify (second step only, for someone who has
typed the password). Every answer is `{"ok": true, "redirect": ...}` or `{"ok": false, "message": ...}`.

A passkey is always optional. Nothing here is ever required of anyone, and a failed or cancelled attempt only shows a sentence that
points back to the password: it never locks the person out of the other way in.
"""
import json
import math
from functools import partial, wraps
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.views import redirect_to_login
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render, resolve_url
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import audit, method_guard, passkeys, ratelimit, reauth, signin_guard
from .audit import client_network
from .forms_passkeys import PasskeyNameForm, ReauthForm
from .models import Passkey
from .permissions import default_portal, portals_for
from .views import _finish_login, safe_next, too_many_page

FALLBACK = "That did not work. Nothing was changed. You can sign in with your email and password instead."
MAX_BODY = 32_000


def _portal(request):
    """The portal shell for the signed-in pages (the same choice My account makes)."""
    chosen = request.session.get("portal")
    request.portal = chosen if chosen in portals_for(request.user) else default_portal(request.user)


def _answer(ok=True, message="", status=None, **extra):
    return JsonResponse({"ok": ok, **({"message": message} if message else {}), **extra}, status=status or (200 if ok else 400))


def _body(request):
    """The JSON the browser sent, as a dict. None when it is too big, not JSON, or not an object."""
    if len(request.body) > MAX_BODY:
        return None
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def second_step_done(user, request):
    """False for someone who has typed the password but still owes the second step. They may not touch passkeys until they have it."""
    return not (user.two_step_enabled and not request.session.get("two_step_ok"))


def finished_sign_in(view, json_answer=False):
    """Wrap a view for signed-in people who have also finished the second step.

    `/accounts/` is not held back by the two-step middleware (the code page itself lives there), so the passkey pages and endpoints
    check it here. Without this, someone with only a stolen password could add a passkey of their own, and a passkey counts as both steps.
    """
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            if json_answer:
                return _answer(False, "Please sign in first.", 401, redirect=reverse("core:login"))
            return redirect_to_login(request.get_full_path(), reverse("core:login"))
        if not second_step_done(request.user, request):
            if json_answer:
                return _answer(False, "Finish signing in first.", 403)
            return redirect(f"{reverse('core:two_step_verify')}?next={quote(request.get_full_path())}")
        return view(request, *args, **kwargs)

    return wrapper


def _wait_message(seconds, instead="sign in with your email and password"):
    minutes = max(1, math.ceil(seconds / 60))
    return f"Too many attempts. Try again in about {minutes} minute{'s' if minutes != 1 else ''}, or {instead}."


# --- confirm it is you, then add a passkey -------------------------------------------------

@finished_sign_in
def reauth_view(request):
    """Ask for the password again (or a current two-step code), then go on to `next` (default: the add-a-passkey page)."""
    user = request.user
    target = safe_next(request, reverse("core:passkey_add"))
    form = ReauthForm(request.POST or None, two_step=user.two_step_enabled)
    if request.method == "POST" and form.is_valid():
        outcome = reauth.confirm(request, user, form.cleaned_data.get("password", ""), form.cleaned_data.get("code", ""))
        if outcome == "ok":
            return redirect(target)
        if outcome == "locked":
            signin_guard.log_refused(request, "login")
            return too_many_page(request, signin_guard.blocked_for(request, user.email) or ratelimit.policy("login_account").lock_seconds)
        if outcome == "signed_out":
            minutes = max(1, ratelimit.policy("two_step").lock_seconds // 60)
            logout(request)
            messages.error(request, f"Too many wrong codes, so you were signed out for your safety. Sign in again in about {minutes} minutes.")
            return redirect("core:login")
        form.add_error(None, "That did not match. Check it and try again.")
    _portal(request)
    return render(request, "core/reauth.html", {"form": form, "next": request.GET.get("next", "")})


@finished_sign_in
def passkey_add(request):
    """The add-a-passkey page. Needs a confirmation in the last 10 minutes; without one the person is sent to confirm first."""
    if not reauth.is_recent(request):
        return redirect(f"{reverse('core:reauth')}?next={reverse('core:passkey_add')}")
    _portal(request)
    context = {"form": PasskeyNameForm(), "passkey_count": passkeys.active_for(request.user).count(), "max_passkeys": passkeys.MAX_ACTIVE,
               "origin": passkeys.origin()}
    return render(request, "core/passkey_add.html", context)


@require_POST
@partial(finished_sign_in, json_answer=True)
def passkey_register_options(request):
    """JSON: the options for `navigator.credentials.create()`. Needs the 10-minute confirmation. Body: `{"name": "My iPhone"}`."""
    if not reauth.is_recent(request):
        return _answer(False, "Please confirm it is you first.", 403, redirect=f"{reverse('core:reauth')}?next={reverse('core:passkey_add')}")
    data = _body(request)
    if data is None:
        return _answer(False, "That request was not understood.")
    try:
        return _answer(options=passkeys.registration_options(request, request.user, str(data.get("name", ""))))
    except passkeys.PasskeyError as error:
        return _answer(False, error.message)


@require_POST
@partial(finished_sign_in, json_answer=True)
def passkey_register_verify(request):
    """JSON: check what the browser made and store the passkey. Needs the 10-minute confirmation. Body: `{"credential": {...}}`."""
    if not reauth.is_recent(request):
        return _answer(False, "Please confirm it is you first.", 403, redirect=f"{reverse('core:reauth')}?next={reverse('core:passkey_add')}")
    data = _body(request)
    if data is None or not isinstance(data.get("credential"), dict):
        return _answer(False, "That request was not understood.")
    try:
        passkey = passkeys.register(request, request.user, data["credential"])
    except passkeys.PasskeyError as error:
        return _answer(False, error.message)
    messages.success(request, f'Passkey "{passkey.name}" added.')
    return _answer(redirect=reverse("core:account"))


@require_POST
@finished_sign_in
def passkey_remove(request, pk):
    """Remove (retire) one of the signed-in person's own passkeys. The row stays. Emails the person and writes the audit entry."""
    passkey = get_object_or_404(Passkey, pk=pk, user=request.user, retired_at__isnull=True)
    passkeys.retire(passkey, by=request.user)
    messages.success(request, f'Passkey "{passkey.name}" removed.')
    return redirect("core:account")


# --- signing in with a passkey -------------------------------------------------------------

def _limited(request):
    """A JSON answer when this address may not use a passkey now (a lock, or too many challenges asked for), otherwise None."""
    wait = max(signin_guard.blocked_for(request), method_guard.passkey_blocked_for(request))
    if not wait and ratelimit.used("passkey_ip", client_network(request) or "-"):
        wait = ratelimit.policy("passkey_ip").seconds
    if wait:
        signin_guard.log_refused(request, "passkey")
        return _answer(False, _wait_message(wait), 429)
    return None


@require_POST
def passkey_sign_in_options(request):
    """JSON: options for `navigator.credentials.get()` that let the browser offer any passkey it holds for this site."""
    if request.user.is_authenticated:
        return _answer(False, "You are already signed in.")
    return _limited(request) or _answer(options=passkeys.authentication_options(request))


@require_POST
def passkey_sign_in_verify(request):
    """JSON: check the passkey answer and sign the person in. A passkey counts as BOTH steps, so the code page is skipped.

    Refusals (unknown or retired passkey, bad signature, old count, locked or inactive account) write the audit entry and the
    FCB-SECURITY line (kind=passkey). They count towards a lock that stops passkeys only (core/method_guard.py), never the password.
    A locked account or address (wrong passwords) cannot use a passkey either. On success `{"ok": true, "redirect": ...}`.
    """
    if request.user.is_authenticated:
        return _answer(redirect=resolve_url(safe_next(request)))
    limited = max(signin_guard.blocked_for(request), method_guard.passkey_blocked_for(request))
    if limited:
        signin_guard.log_refused(request, "passkey")
        return _answer(False, _wait_message(limited), 429)
    data = _body(request)
    if data is None or not isinstance(data.get("credential"), dict):
        return _answer(False, FALLBACK)
    try:
        passkey = passkeys.authenticate(request, data["credential"])
    except passkeys.PasskeyError as error:
        method_guard.refused(request, "passkey", error.reason, user=error.user)
        return _answer(False, FALLBACK)
    user = passkey.user
    wait = max(signin_guard.blocked_for(request), method_guard.passkey_blocked_for(request, user))
    if wait:
        signin_guard.log_refused(request, "passkey")
        return _answer(False, _wait_message(wait), 429)
    method_guard.passkey_succeeded(user)
    _finish_login(request, user, method="passkey", two_step_done=True)
    return _answer(redirect=resolve_url(safe_next(request)))


def _second_step_ready(request):
    """True when the signed-in person has typed the password, still owes the code, and so may use a passkey for it."""
    user = request.user
    return user.is_authenticated and user.two_step_enabled and not request.session.get("two_step_ok")


@require_POST
def passkey_two_step_options(request):
    """JSON: options for the second step, offering only this person's own passkeys. For someone waiting at the code page."""
    if not _second_step_ready(request):
        return _answer(False, "You do not need a second step right now.")
    if not passkeys.active_for(request.user).exists():
        return _answer(False, "You have no passkey. Use the six-digit code instead.")
    wait = method_guard.passkey_blocked_for(request, request.user)
    if wait:
        signin_guard.log_refused(request, "passkey")
        return _answer(False, _wait_message(wait, "type your six-digit code"), 429)
    return _limited(request) or _answer(options=passkeys.authentication_options(request, user=request.user))


@require_POST
def passkey_two_step_verify(request):
    """JSON: check a passkey answer as the second step. It must be this person's own passkey. On success the code page is skipped.

    A refusal is counted like any refused passkey and leaves the code page as it was: the six digits still work.
    """
    if not _second_step_ready(request):
        return _answer(False, "You do not need a second step right now.")
    user = request.user
    wait = method_guard.passkey_blocked_for(request, user)
    if wait:
        signin_guard.log_refused(request, "passkey")
        return _answer(False, "Too many tries with a passkey. Type your six-digit code instead.", 429)
    data = _body(request)
    if data is None or not isinstance(data.get("credential"), dict):
        return _answer(False, FALLBACK)
    try:
        passkeys.authenticate(request, data["credential"], expected_user=user)
    except passkeys.PasskeyError as error:
        method_guard.refused(request, "passkey", error.reason, user=user)
        return _answer(False, "That passkey did not work. Nothing was changed. Type your six-digit code instead.")
    method_guard.passkey_succeeded(user)
    signin_guard.two_step_passed(user)
    request.session["two_step_ok"] = True
    audit.log("update", user, summary="Second sign-in step completed with a passkey", actor=user, changes={"method": "passkey"})
    return _answer(redirect=resolve_url(safe_next(request, "/portal/")))
