"""Two-step sign-in: asking for the code after the password, turning it on, and turning it off.

A code works once (core/twostep.py). Five wrong codes in 15 minutes sign the person out completely and send them back to the
sign-in page (core/signin_guard.py). The same limit applies on the set-up page.
"""
import pyotp
import segno
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import audit, passkeys, ratelimit, recovery_codes, signin_guard, twostep
from .forms import TwoStepCodeForm
from .templatetags.core_tags import fulldate
from .views import safe_next


def _too_many_codes(request):
    """Sign the person out completely, say why in plain words and send them to the sign-in page."""
    minutes = max(1, ratelimit.policy("two_step").lock_seconds // 60)
    logout(request)
    messages.error(request, f"Too many wrong codes, so you were signed out for your safety. Sign in again in about {minutes} minutes.")
    return redirect("core:login")


def codes_page(request, codes, first_time=False):
    """The page that shows a new set of recovery codes once. `codes` are plain text and exist only in this answer.

    Nothing keeps them: not the session, not a redirect, not the audit log, and the answer is marked so that no browser or proxy stores it.
    The download link carries the text inside the address itself (a `data:` link), so the file never touches the server either.
    """
    user = request.user
    lines = [f"FCB Digital Campus recovery codes for {user.email}", f"Made on {fulldate(timezone.localdate())}", "Each code works once. Keep this file somewhere safe.", ""]
    response = render(request, "core/recovery_codes.html", {"codes": codes, "first_time": first_time, "file_text": "\n".join(lines + codes) + "\n"})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
def two_step_verify(request):
    user = request.user
    if not user.two_step_enabled or request.session.get("two_step_ok"):
        return redirect(safe_next(request))
    if signin_guard.two_step_locked(user):
        return _too_many_codes(request)
    form = TwoStepCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not signin_guard.two_step_attempt(user):  # the attempt is counted BEFORE the code is checked, so a burst of parallel guesses is cut off at the limit
            return _too_many_codes(request)
        if twostep.verify_code(user, form.cleaned_data["code"]):
            signin_guard.two_step_passed(user, counted=True)
            request.session["two_step_ok"] = True
            return redirect(safe_next(request))
        if signin_guard.two_step_failed(request, user, counted=True):
            return _too_many_codes(request)
        form.add_error("code", "That code did not match, or it was already used. Codes change every 30 seconds; wait for the newest one.")
    return render(request, "core/two_step_verify.html", {"form": form, "next": request.GET.get("next", ""),
                                                         "has_passkeys": passkeys.active_for(user).exists()})


@login_required
def two_step_setup(request):
    user = request.user
    if user.two_step_enabled:
        return redirect("core:account")
    if signin_guard.two_step_locked(user):
        return _too_many_codes(request)
    secret = request.session.get("two_step_pending") or pyotp.random_base32()
    request.session["two_step_pending"] = secret
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="FCB Digital Campus")
    qr_svg = segno.make(uri, error="m").svg_inline(scale=5, dark="#1F1B2D", light=None, border=2)
    form = TwoStepCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        step = twostep.match_code(secret, form.cleaned_data["code"])
        if step is not None:
            user.two_step_secret = secret
            user.two_step_enabled = True
            user.two_step_last_counter = step  # the code just typed cannot be used again to sign in
            user.save(update_fields=["two_step_secret", "two_step_enabled", "two_step_last_counter"])
            request.session.pop("two_step_pending", None)
            request.session["two_step_ok"] = True
            signin_guard.two_step_passed(user)
            audit.log("update", user, summary="Two-step sign-in turned on")
            messages.success(request, "Two-step sign-in is on.")
            return codes_page(request, recovery_codes.make_codes(user, by=user), first_time=True)  # shown once, in this answer
        if signin_guard.two_step_failed(request, user):
            return _too_many_codes(request)
        form.add_error("code", "That code did not match. Scan the QR code again and enter the newest code.")
    required = settings.FCB.get("REQUIRE_TWO_STEP_FOR_STAFF")
    return render(request, "core/two_step_setup.html", {"form": form, "qr_svg": qr_svg, "secret": secret, "required": required})


@login_required
@require_POST
def two_step_disable(request):
    user = request.user
    from .permissions import needs_two_step

    if settings.FCB.get("REQUIRE_TWO_STEP_FOR_STAFF") and needs_two_step(user):
        messages.error(request, "Office and admin accounts must keep two-step sign-in on.")
        return redirect("core:account")
    user.two_step_enabled = False
    user.two_step_secret = ""
    user.save(update_fields=["two_step_secret", "two_step_enabled"])
    audit.log("update", user, summary="Two-step sign-in turned off")
    recovery_codes.retire_all(user, by=user)  # the codes belong to two-step sign-in
    messages.success(request, "Two-step sign-in is off.")
    return redirect("core:account")
