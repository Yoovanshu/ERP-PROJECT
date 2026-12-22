"""Changing a password, asking for a reset link and choosing a new password from it.

Small subclasses of Django's own views: same addresses, templates and behaviour, plus the limits (core/signin_guard.py), the
audit entries and the "your password was changed" email (core/services.py).
"""
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import views as auth_views
from django.http import HttpResponseRedirect
from django.urls import reverse_lazy

from . import services, signin_guard
from .forms_accounts import OutboxPasswordResetForm
from .views import too_many_page


class PasswordChange(auth_views.PasswordChangeView):
    """A signed-in person changes their own password. Every other session of theirs ends (the password hash changes)."""

    template_name = "core/password_change.html"
    success_url = reverse_lazy("core:account")

    def form_valid(self, form):
        response = super().form_valid(form)
        services.password_changed(self.request.user)
        return response


class PasswordReset(auth_views.PasswordResetView):
    """Ask for a reset link by email: 5 requests an hour per address and 3 per email.

    Over the limit, the person sees the same "check your email" page as everyone else and nothing is sent, so the page never
    shows whether an account exists or whether a limit was hit.
    """

    template_name = "core/password_reset.html"
    form_class = OutboxPasswordResetForm
    email_template_name = "core/email/password_reset.txt"
    subject_template_name = "core/email/password_reset_subject.txt"
    success_url = reverse_lazy("core:password_reset_sent")

    def form_valid(self, form):
        email = form.cleaned_data["email"]
        if signin_guard.reset_limited(self.request, email):
            return HttpResponseRedirect(self.get_success_url())
        signin_guard.reset_requested(email)
        # The link is built from SITE_URL, never from the Host header of the request, so a forged Host cannot point it elsewhere.
        site = urlsplit(settings.SITE_URL)
        self.extra_email_context = {"domain": site.netloc, "protocol": site.scheme, "site_name": "FCB Digital Campus"}
        return super().form_valid(form)


class PasswordResetSent(auth_views.PasswordResetDoneView):
    """The "check your email" page."""

    template_name = "core/password_reset_sent.html"


class PasswordResetConfirm(auth_views.PasswordResetConfirmView):
    """Choose a new password from the emailed link. Bad links are counted per address (20 an hour).

    A successful reset lifts any sign-in lock on the account, writes `password_changed` and emails the person.
    """

    template_name = "core/password_reset_confirm.html"
    success_url = reverse_lazy("core:login")

    def dispatch(self, request, *args, **kwargs):
        wait = signin_guard.token_blocked(request)
        if wait:
            signin_guard.log_refused(request, "reset")
            return too_many_page(request, wait)
        response = super().dispatch(request, *args, **kwargs)
        # A good link answers with a redirect (to the form without the token in the address) or shows the form;
        # only the "link expired" page, shown when no link is valid, is a failure.
        if not getattr(self, "validlink", False) and not isinstance(response, HttpResponseRedirect):
            signin_guard.token_failed(request, "reset")
        return response

    def form_valid(self, form):
        response = super().form_valid(form)
        signin_guard.clear_account(form.user.email)
        services.password_changed(form.user)
        return response
