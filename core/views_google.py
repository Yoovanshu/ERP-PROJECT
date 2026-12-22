"""Sign in with Google: the page that starts it and the page Google sends the person back to. The rules are in core/google_signin.py.

Both answer 404 when Google sign-in is not switched on. The start page is an ordinary link (a GET), so no form is submitted and the
content security policy needs no change. `next` is kept in the session while the person is at Google.
"""
import logging
from urllib.parse import quote

import requests
from authlib.integrations.base_client.errors import MismatchingStateError, OAuthError
from django.contrib.auth import get_user_model
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from . import google_signin, method_guard, ratelimit, signin_guard
from .audit import client_network
from .views import _finish_login, safe_next, too_many_page

User = get_user_model()
logger = logging.getLogger("fcb.google")
NEXT_KEY = "google_next"


def _refused_page(request, message, status):
    return render(request, "core/google_refused.html", {"message": message}, status=status)


def google_start(request):
    """Send the visitor to Google. Remembers where they wanted to go (checked again when they come back)."""
    if not google_signin.enabled():
        raise Http404
    if request.user.is_authenticated:
        return redirect(safe_next(request))
    target = request.GET.get("next", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        request.session[NEXT_KEY] = target
    else:
        request.session.pop(NEXT_KEY, None)  # a destination left over from an earlier, unfinished try must not be reused
    try:
        return google_signin.client().authorize_redirect(request, google_signin.redirect_uri(), **google_signin.authorize_hint())
    except (requests.RequestException, OAuthError, ValueError) as error:
        logger.warning("Google could not be reached: %s", type(error).__name__)
        return _refused_page(request, "Google could not be reached just now. Try again in a moment, or sign in with your password.", 503)


def google_callback(request):
    """Where Google sends the person back. Checks everything, then signs in an existing active account as the FIRST step.

    Order: switched on; at most 20 callbacks in 15 minutes from one address; the code is exchanged and the ID token checked (state,
    nonce, signature, issuer, audience, expiry); the claims are checked (core.google_signin.account_for); the account is not locked.
    Every refusal writes the audit entry and the FCB-SECURITY line (kind=google). Someone who cancelled at Google just sees a page.
    """
    if not google_signin.enabled():
        raise Http404
    if request.user.is_authenticated:
        return redirect("portals:home")
    ip = client_network(request)
    if ip and ratelimit.used("google_ip", ip):
        signin_guard.log_refused(request, "google")
        return too_many_page(request, ratelimit.policy("google_ip").seconds)
    try:
        token = google_signin.client().authorize_access_token(request, claims_options=google_signin.claims_options())
    except OAuthError as error:
        if error.error == "access_denied":
            return _refused_page(request, "Google sign-in was cancelled. You can try again, or sign in with your password.", 400)
        method_guard.refused(request, "google", "state" if isinstance(error, MismatchingStateError) else "oauth_error")
        return _refused_page(request, "Google sign-in did not work. Try again, or sign in with your password.", 400)
    except requests.RequestException as error:
        logger.warning("Google could not be reached: %s", type(error).__name__)
        return _refused_page(request, "Google could not be reached just now. Try again in a moment, or sign in with your password.", 503)
    except Exception as error:  # noqa: BLE001  a token that does not verify raises one of several signature and claim errors
        method_guard.refused(request, "google", "token_invalid")
        logger.info("Google ID token refused: %s", type(error).__name__)
        return _refused_page(request, "Google sign-in did not work. Try again, or sign in with your password.", 400)
    claims = token.get("userinfo")
    if not claims:
        method_guard.refused(request, "google", "no_id_token")
        return _refused_page(request, "Google sign-in did not work. Try again, or sign in with your password.", 400)
    try:
        user = google_signin.account_for(claims)
    except google_signin.Refusal as refusal:
        method_guard.refused(request, "google", refusal.reason, email=refusal.email)
        return _refused_page(request, refusal.message, refusal.status)
    wait = signin_guard.blocked_for(request)
    if wait:
        signin_guard.log_refused(request, "google")
        return too_many_page(request, wait)
    target = request.session.pop(NEXT_KEY, "")
    if not (target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure())):
        target = ""
    _finish_login(request, user, method="google")
    if user.two_step_enabled:
        return redirect(f"{reverse('core:two_step_verify')}?next={quote(target or '/portal/')}")
    return redirect(target or "portals:home")
