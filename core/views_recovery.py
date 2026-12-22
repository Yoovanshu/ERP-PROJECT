"""Recovery codes: signing in with one when the phone is lost, and making a new set.

The ten codes are shown once, in the answer to the request that made them (the set-up page of two-step sign-in, or the form below). They
are never stored in plain text and never put in a redirect, the session or the audit log, and the page is marked "do not keep a copy".
Every wrong code counts against the two-step limit (`core/signin_guard.py`): five wrong in 15 minutes sign the person out.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache

from . import recovery_codes, signin_guard
from .forms_accounts import ReauthForm, RecoveryCodeForm
from .permissions import default_portal, portals_for
from .twostep import verify_code
from .views import safe_next, too_many_page
from .views_two_step import _too_many_codes, codes_page


@login_required
def recovery_sign_in(request):
    """At the two-step page, "Use a recovery code instead": a valid unused code signs the person in and is used up.

    Tells the person how many codes are left and warns at two or fewer. A wrong code counts against the two-step limit like a wrong
    six-digit code. Only reachable while the password is done and the code is not.
    """
    user = request.user
    if not user.two_step_enabled or request.session.get("two_step_ok"):
        return redirect(safe_next(request))
    if signin_guard.two_step_locked(user):
        return _too_many_codes(request)
    form = RecoveryCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not signin_guard.two_step_attempt(user):  # counted BEFORE the code is checked: a burst of parallel guesses is cut off at the limit
            return _too_many_codes(request)
        left = recovery_codes.accept(user, form.cleaned_data["code"])
        if left is not None:
            signin_guard.two_step_passed(user, counted=True)
            request.session["two_step_ok"] = True
            messages.success(request, f"Recovery code accepted. You have {left} left.")
            if left <= recovery_codes.LOW:
                messages.warning(request, "You are nearly out of recovery codes. Make new ones from My account, under Sign-in security.")
            return redirect(safe_next(request))
        if signin_guard.two_step_failed(request, user, what="recovery code", counted=True):
            return _too_many_codes(request)
        form.add_error("code", "That recovery code did not match, or it was already used.")
    return render(request, "core/recovery_signin.html", {"form": form, "next": request.GET.get("next", "")})


@login_required
@never_cache
def recovery_codes_new(request):
    """"Make new recovery codes": needs the password or a current two-step code typed again, then shows ten new codes once.

    The older set stops working the moment the new one exists. A wrong password counts as a failed sign-in and a wrong code as a wrong
    two-step code, so this page cannot be used to guess either. Lives under /portal/account/, so the two-step check of the middleware applies.
    """
    user = request.user
    request.portal = request.session.get("portal") if request.session.get("portal") in portals_for(user) else default_portal(user)
    if not user.two_step_enabled:
        messages.info(request, "Turn on two-step sign-in first. Recovery codes belong to it.")
        return redirect("core:account")
    wait = signin_guard.blocked_for(request, user.email)
    if wait or signin_guard.two_step_locked(user):
        return too_many_page(request, wait or 15 * 60)
    form = ReauthForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        password, code = form.cleaned_data["password"], (form.cleaned_data["code"] or "").strip()
        if password:
            ok = user.check_password(password)
            if not ok:
                if signin_guard.login_failed(request, user.email):
                    return too_many_page(request, signin_guard.blocked_for(request, user.email) or 15 * 60)
                form.add_error("password", "That password did not match.")
        else:
            ok = verify_code(user, code)
            if not ok and signin_guard.two_step_failed(request, user):
                return _too_many_codes(request)
            if not ok:
                form.add_error("code", "That code did not match, or it was already used. Wait for the newest code.")
        if ok:
            return codes_page(request, recovery_codes.make_codes(user, by=user))
    return render(request, "core/recovery_new.html", {"form": form, "left": recovery_codes.remaining(user)})
