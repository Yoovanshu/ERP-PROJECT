"""Remember the current request so services can log who did something without passing it around, and give each request an id."""
import contextvars
import logging
import re
import time
import uuid
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.contrib.auth import logout
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from .logging import request_id_var

logger = logging.getLogger("fcb.request")

_request_var = contextvars.ContextVar("fcb_request", default=None)
REQUEST_ID_OK = re.compile(r"^[A-Za-z0-9._-]{8,64}$")  # what an id sent by the proxy may look like; anything else is replaced


def get_current_request():
    return _request_var.get()


class RequestIdMiddleware:
    """Gives every request an id, so one visit can be followed through the web log, the audit log and a person's report of a problem.

    The id is the `X-Request-ID` header the proxy sends (Caddy writes one for each request, docker/Caddyfile) when it is a plain token of
    8 to 64 letters, digits, dots, dashes and underscores, otherwise a new random one. It is kept on `request.request_id`, put on every log
    line (core/logging.py) and returned in the `X-Request-ID` header of the response. Nothing is stored in the database."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        sent = request.META.get("HTTP_X_REQUEST_ID", "")
        request.request_id = sent if REQUEST_ID_OK.match(sent) else uuid.uuid4().hex
        token = request_id_var.set(request.request_id)
        try:
            response = self.get_response(request)
        finally:
            request_id_var.reset(token)
        response["X-Request-ID"] = request.request_id
        return response


# The unread request body. Gunicorn 26 throws away at most 64 KiB of a body the application did not read, then closes the connection;
# Caddy, still sending, gets "broken pipe" and answers the visitor 502 instead of the redirect or the 403 the application gave.
UNREAD_BODY_MIN = 64 * 1024  # a body this small is thrown away by Gunicorn itself, so the application leaves it alone
UNREAD_BODY_MAX = 60_000_000  # never more than Caddy lets through (`request_body ... max_size 60MB` for /cms/ in docker/Caddyfile)
UNREAD_BODY_SECONDS = 30  # the longest the whole discarding may take, checked between two reads
UNREAD_BODY_IDLE_SECONDS = 5  # the longest one read waits for the visitor's next bytes (Gunicorn's own limit when it discards a body)
UNREAD_BODY_CHUNK = 64 * 1024  # one read; the body is never held in memory
UNREAD_BODY_METHODS = ("POST", "PUT", "PATCH")


def declared_body_length(request):
    """The number of bytes the visitor said the body has (Content-Length), 0 when there is none or it is not a number."""
    try:
        return max(int(request.META.get("CONTENT_LENGTH") or 0), 0)
    except (TypeError, ValueError):
        return 0


def body_is_unsized(request):
    """True for a body sent in pieces (`Transfer-Encoding: chunked`): there is no Content-Length, and the server says its input ends by itself
    (`wsgi.input_terminated`, which Gunicorn and Waitress set). Django cannot read such a body: it limits every read to Content-Length."""
    return "CONTENT_LENGTH" not in request.META and bool(request.META.get("wsgi.input_terminated"))


def discard_unread_body(request, max_bytes=UNREAD_BODY_MAX, max_seconds=UNREAD_BODY_SECONDS, idle_seconds=UNREAD_BODY_IDLE_SECONDS):
    """Read and throw away what is left of the request body, in chunks, so that nothing is held in memory. Returns the number of bytes thrown away.

    Stops at the first of: the end of the body (what `Content-Length` promised, which Django enforces; for a chunked body, its last piece),
    `max_bytes`, `max_seconds` in all, or any error on the way (the visitor went away, a read timed out). It never raises. A body the page has
    already read in full leaves nothing to read, so a successful upload costs one empty read. Under Gunicorn the socket's own timeout is set
    to `idle_seconds` for the time this takes (the same method Gunicorn uses for its own discarding), so a visitor whose connection has
    stalled does not hold the thread."""
    stream = request.META["wsgi.input"] if body_is_unsized(request) else request  # request.read stops at Content-Length; a chunked body needs the raw input
    sock = request.META.get("gunicorn.socket")
    timed = hasattr(sock, "settimeout") and hasattr(sock, "gettimeout")
    thrown = 0
    reason = ""
    try:
        before = sock.gettimeout() if timed else None
        if timed:
            sock.settimeout(idle_seconds)
        deadline = time.monotonic() + max_seconds
        try:
            while True:
                if thrown >= max_bytes:
                    if stream.read(1):  # one more byte: the body is longer than the limit, otherwise it ended exactly here
                        reason = "the size limit was reached"
                    break
                if time.monotonic() >= deadline:
                    reason = "the time limit was reached"
                    break
                chunk = stream.read(min(UNREAD_BODY_CHUNK, max_bytes - thrown))
                if not chunk:
                    break
                thrown += len(chunk)
        finally:
            if timed:
                try:
                    sock.settimeout(before)
                except OSError:
                    pass
    except Exception as error:  # noqa: BLE001 - whatever went wrong, the visitor's answer must still be sent
        reason = f"a read failed ({type(error).__name__})"
    if reason:
        logger.warning("Stopped throwing away an unread request body after %d bytes: %s", thrown, reason)
    return thrown


class UnreadBodyMiddleware:
    """Lets a visitor whose large upload was refused early still see the refusal, not a 502 from the proxy.

    A page can answer before it reads the body: an editor whose session has ended sends a video to /cms/ (a redirect to sign in), or a request
    fails the CSRF check (403), or Django refuses a body that is too large for it (400). Gunicorn then discards at most 64 KiB of the rest
    and closes the connection, while Caddy is still sending, and the visitor gets "502 Bad Gateway".

    This middleware is near the top of MIDDLEWARE, so it sees every answer made by the ones below it. When the request was a POST, PUT or PATCH
    with a body over 64 KiB, and the page did not read it all, the rest is read and thrown away (`discard_unread_body`, in chunks, never into
    memory) before the answer is returned. A request whose body was read, which is every successful upload, is not touched, and neither is
    a small one or one without a body. The cost of a refused upload is that the refusal comes when the visitor has finished sending, not at once.

    The limits are in the constants above: at most 60 MB (Caddy's own limit), 30 seconds in all, 5 seconds of silence from the visitor. A body sent
    in pieces (`Transfer-Encoding: chunked`, no Content-Length) is read from the server's own input, because Django never reads it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.method in UNREAD_BODY_METHODS and (declared_body_length(request) > UNREAD_BODY_MIN or body_is_unsized(request)):
            thrown = discard_unread_body(request)
            if thrown:
                logger.info("Threw away %d bytes of a request body that the page did not read (%s, answered %s)", thrown, request.method, response.status_code)
        return response


class RequestContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _request_var.set(request)
        try:
            return self.get_response(request)
        finally:
            _request_var.reset(token)


class TwoStepMiddleware:
    """Asks for the six-digit code after sign-in when two-step sign-in is on for the account.

    Someone who has typed the password but not yet the code (`two_step_ok` missing from the session) may reach only the pages they
    need to finish signing in: the list `STEP_PAGES` below, the files the pages load, and the public verification page. Every other
    address, including every other page under `/accounts/` (turn two-step off, change the password, end other sessions, passkeys),
    sends them to the code page. The list is the allowed set, so a new page under `/accounts/` is held back by default.
    """

    # What a person with only the password may open. Sign-in entry points handle a signed-in visitor themselves.
    STEP_PAGES = (
        "/accounts/two-step/",  # exact match only, see below
        "/accounts/two-step/recovery/",
        "/accounts/two-step/lost/",
        "/accounts/passkeys/two-step/options/",
        "/accounts/passkeys/two-step/verify/",
        "/accounts/logout/",
        "/accounts/login/",
        "/accounts/demo-login/",
        "/accounts/google/",
        "/accounts/google/callback/",
        "/accounts/session/extend/",
    )
    STEP_PREFIXES = ("/accounts/welcome/", "/accounts/password-reset/", "/accounts/confirm-email/")
    OPEN = ("/static/", "/media/", "/favicon", "/verify/")
    # The enrolment page for staff who must switch two-step on is reached by those whose two-step is still off (see __call__).
    SETUP = "/accounts/two-step/setup/"

    def __init__(self, get_response):
        self.get_response = get_response

    def _allowed_before_code(self, path):
        return path.startswith(self.OPEN) or path in self.STEP_PAGES or path.startswith(self.STEP_PREFIXES)

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            path = request.path
            if user.two_step_enabled and not request.session.get("two_step_ok"):
                if not self._allowed_before_code(path):
                    return redirect(f"{reverse('core:two_step_verify')}?next={quote(request.get_full_path())}")
            elif settings.FCB.get("REQUIRE_TWO_STEP_FOR_STAFF") and not user.two_step_enabled:
                if not path.startswith(("/accounts/", "/static/", "/media/", "/favicon", "/verify/")):
                    from .permissions import needs_two_step

                    if needs_two_step(user):
                        return redirect("core:two_step_setup")
        return self.get_response(request)


class SessionTimeoutMiddleware:
    """Signs a person out after a stretch without activity, and after a fixed total time since they signed in.

    Limits (settings): SESSION_IDLE_MINUTES, SESSION_IDLE_MINUTES_STAFF (office staff, Dean, super admin and website editor) and
    SESSION_ABSOLUTE_HOURS. The session keeps `signed_in_at` (set when the person signs in) and `last_seen`, both in epoch
    seconds. `last_seen` is rewritten at most once a minute, so a busy person does not cause a write on every click. A session that
    has neither (made before this rule existed) starts counting from its next request.

    The reason is stored in the session as `signed_out_notice`, and the sign-in page shows it: this middleware runs before the
    messages middleware, so it cannot add a message itself. A page loaded by HTMX gets an empty 204 answer with an HX-Redirect
    header instead of a redirect, because a redirect would put the whole sign-in page inside a small part of the screen.
    Requests for static files, uploads and the icon are ignored.
    """

    SKIP = ("/static/", "/media/", "/favicon")
    WRITE_EVERY = 60  # seconds between updates of last_seen

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated or request.path.startswith(self.SKIP):
            return self.get_response(request)
        now = int(time.time())
        session = request.session
        signed_in_at = session.get("signed_in_at")
        last_seen = session.get("last_seen")
        if signed_in_at is None or last_seen is None:
            signed_in_at = last_seen = session["signed_in_at"] = session["last_seen"] = now
        expired = self._expiry(user, now, signed_in_at, last_seen)
        if expired:
            return self._sign_out(request, user, *expired)
        if now - last_seen >= self.WRITE_EVERY:
            session["last_seen"] = now
        return self.get_response(request)

    @staticmethod
    def _is_staff(user):
        from .permissions import needs_two_step

        return needs_two_step(user) or user.has_role("website_editor")

    def _expiry(self, user, now, signed_in_at, last_seen):
        """(sentence for the person, audit summary) when the session is over, or None when it may go on."""
        hours = settings.SESSION_ABSOLUTE_HOURS
        if now - signed_in_at >= hours * 3600:
            return f"You were signed out after {hours} hours. Please sign in again.", f"Signed out after {hours} hours"
        quiet = now - last_seen
        shortest = min(settings.SESSION_IDLE_MINUTES, settings.SESSION_IDLE_MINUTES_STAFF)
        if quiet < shortest * 60:
            return None  # cheap exit: not even the stricter limit is reached, so there is no need to look up the person's roles
        minutes = settings.SESSION_IDLE_MINUTES_STAFF if self._is_staff(user) else settings.SESSION_IDLE_MINUTES
        if quiet >= minutes * 60:
            return f"You were signed out after {minutes} minutes without activity.", f"Signed out after {minutes} minutes without activity"
        return None

    def _sign_out(self, request, user, notice, summary):
        from . import audit

        audit.log("logout", user, summary=summary, actor=user)
        logout(request)
        request.session["signed_out_notice"] = notice
        if request.headers.get("HX-Request") == "true":
            try:
                current = urlsplit(request.headers.get("HX-Current-URL", ""))
            except ValueError:  # a header that is not a web address: fall back to the address of this request
                current = urlsplit("")
            target = (current.path + (f"?{current.query}" if current.query else "")) or request.get_full_path()
            response = HttpResponse(status=204)
            response["HX-Redirect"] = f"{reverse('core:login')}?next={quote(target)}"
            return response
        return redirect(f"{reverse('core:login')}?next={quote(request.get_full_path())}")
