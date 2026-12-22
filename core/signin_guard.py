"""Sign-in protection: who is refused, what gets counted, and the lines written when something goes wrong.

Views, the lockout backend and the management commands call these functions. The counting is in `core/ratelimit.py`, the
limits are `settings.FCB_RATE_LIMITS`, and the people and addresses affected are never named in plain text: an email is
hashed in the cache and masked (`a***@example.com`) in the audit log and in the security log.

Every failure, lockout and refusal writes ONE line to the logger `fcb.security` at WARNING. The format is fixed, because a
fail2ban filter reads it. Do not change it without changing that filter:

    FCB-SECURITY event=auth_failure kind=<login|two_step|reset|welcome|email|demo|google|passkey> ip=<ip> account=<masked email or ->
    FCB-SECURITY event=lockout kind=<login|two_step|passkey> ip=<ip> account=<masked email>
    FCB-SECURITY event=rate_limited kind=<login|two_step|reset|welcome|email|demo|google|passkey> ip=<ip>

`ip` is `-` when the address is not known. Passwords and codes are never logged anywhere. The `google` and `passkey` kinds are written
by `core/method_guard.py` (it calls `security_line` below). The `email` kind is a bad link for a new sign-in email (`core/views_account_requests.confirm_email`).
The fail2ban filter reads any single word as the kind, so a kind added here needs no change there, but it must be one word of letters, digits and underscores.
"""
import logging
import re

from . import audit, ratelimit
from .audit import client_ip, client_network
from .models import User

security_log = logging.getLogger("fcb.security")
_DOMAIN_UNSAFE = re.compile(r"[^A-Za-z0-9.\-]")
_FIRST_LETTER = re.compile(r"[A-Za-z0-9]")


def normalise(email):
    """An email as it is compared everywhere: trimmed and lower-cased."""
    return (email or "").strip().lower()


def mask_email(email):
    """`a***@example.com`: the first letter, three stars and the domain. `-` when nothing was typed.

    Only letters, digits, dots and hyphens survive in the domain, so a typed address can never add spaces or line breaks to a
    log line that another program reads.
    """
    email = normalise(email)
    if not email:
        return "-"
    local, domain = email.rsplit("@", 1) if "@" in email else (email, "")
    first = local[:1] if _FIRST_LETTER.fullmatch(local[:1] or "") else "?"
    return f"{first}***" + (f"@{_DOMAIN_UNSAFE.sub('?', domain)[:60]}" if domain else "")


def security_line(event, kind, request, account=None):
    """Write one FCB-SECURITY line. `account` (already masked) is left out of the line when it is None."""
    line = f"FCB-SECURITY event={event} kind={kind} ip={client_ip(request) or '-'}"
    if account is not None:
        line += f" account={account}"
    security_log.warning(line)


def log_refused(request, kind):
    """Write the `rate_limited` line for a request that was turned away."""
    security_line("rate_limited", kind, request)


# --- signing in ---------------------------------------------------------------------------------

def blocked_for(request, email=None):
    """Seconds the visitor must still wait: the longer of the address lock and the lock on the typed email. 0 when open.

    The account lock is kept for any typed email, whether or not an account exists, so nothing reveals which emails do.
    """
    ip = client_network(request)
    waits = [ratelimit.locked_for("login_ip", ip) if ip else 0]
    waits.append(ratelimit.locked_for("login_account", ratelimit.email_key(email)) if normalise(email) else 0)
    return max(waits)


def login_attempt(request, email):
    """Count one password sign-in attempt BEFORE the password is checked, against the address and the typed email. Returns the seconds the visitor
    must wait when the attempt is refused (it is not checked), or 0 when it may be checked.

    The count comes first and is atomic, so a burst of parallel requests cannot all be checked before any of them is counted (`ratelimit.attempt`).
    The request is marked, so that `login_failed` (a wrong password) only reports the failure and locks, and `login_succeeded` (a right one) takes the
    address count back: the address counter holds failures only, as before. A refused attempt writes no audit entry (the caller writes the
    `rate_limited` line)."""
    email, ip = normalise(email), client_network(request)
    request._fcb_login_counted = True
    allowed = ratelimit.attempt("login_ip", ip) if ip else True
    account_allowed = ratelimit.attempt("login_account", ratelimit.email_key(email)) if email else True
    if allowed and account_allowed:
        return 0
    request._fcb_login_counted = False  # nothing will be checked, so nothing is left to report
    return blocked_for(request, email) or max(ratelimit.policy("login_ip").lock_seconds, ratelimit.policy("login_account").lock_seconds)


def login_failed(request, email):
    """Record a wrong email or password: audit entry, security line, and one count against the address and the typed email.

    Returns True when this failure locked the address or the account (an extra `locked` audit entry and a `lockout` line are
    written). The audit entry names the account only when it exists and always masks the typed email. When `login_attempt` already counted
    this attempt (the sign-in page does), nothing is counted again here: the failure only decides whether the limit is now reached.
    """
    email = normalise(email)
    user = User.objects.filter(email=email).first() if email else None
    masked = mask_email(email)
    audit.log("login_failed", user, summary=f"Sign-in failed for {masked}", actor=user)
    security_line("auth_failure", "login", request, masked)
    ip = client_network(request)
    if getattr(request, "_fcb_login_counted", False):
        address_locked = ratelimit.failed_attempt("login_ip", ip) if ip else False
        account_locked = ratelimit.failed_attempt("login_account", ratelimit.email_key(email)) if email else False
    else:
        address_locked = ratelimit.fail("login_ip", ip) if ip else False
        account_locked = ratelimit.fail("login_account", ratelimit.email_key(email)) if email else False
    if address_locked or account_locked:
        scope = "both" if address_locked and account_locked else "address" if address_locked else "account"
        audit.log("locked", user, summary=f"Locked after failed sign-ins for {masked}", changes={"locked": scope}, actor=user)
        security_line("lockout", "login", request, masked)
    return address_locked or account_locked


def login_succeeded(email, request=None):
    """A correct password was typed: start counting this account's failures again. The address count is kept, except for the attempt that
    `login_attempt` counted before the check, which is taken back (the address counter holds failures only)."""
    ratelimit.clear("login_account", ratelimit.email_key(email))
    if request is not None and getattr(request, "_fcb_login_counted", False):
        ip = client_network(request)
        if ip:
            ratelimit.refund("login_ip", ip)
        request._fcb_login_counted = False


def on_login_failed(sender, credentials, request=None, **kwargs):
    """Receiver for Django's `user_login_failed` signal, so a failed password check counts even when it did not come through our sign-in page.

    The website editor and the Django admin have no sign-in form of their own (both send people to our page), so this is a second line of
    defence for anything else that calls `authenticate()`. A refusal by the lockout backend also fires the signal; that case is skipped
    here because it was already written.
    """
    email = credentials.get("username") or credentials.get("email") or ""
    if not normalise(email) or blocked_for(request, email):
        return
    login_failed(request, email)


def clear_account(email):
    """Lift the sign-in lock and the two-step lock on an account and start its counts again (a password reset, or a server team command)."""
    key = ratelimit.email_key(email)
    ratelimit.clear("login_account", key)
    ratelimit.clear("two_step", key)


# --- two-step codes -----------------------------------------------------------------------------

def two_step_locked(user):
    """True when this account has used up its wrong two-step codes and must sign in again later."""
    return bool(ratelimit.locked_for("two_step", ratelimit.email_key(user.email)))


def two_step_attempt(user):
    """Count one two-step (or recovery) code attempt BEFORE the code is checked, against the two-step limit and the account's sign-in limit.
    True when the code may be checked, False when the two-step limit is reached or locked (the caller signs the person out, as for a lock).

    The count comes first and is atomic, so five parallel requests cannot each be checked before any of them is counted. Only the two-step limit
    refuses: the sign-in limit is counted too (a wrong code adds to it, as before) but a lock made by wrong passwords does not stop the person who has
    already typed the right password from entering their code. Report the answer with `two_step_failed(..., counted=True)` or
    `two_step_passed(..., counted=True)`."""
    key = ratelimit.email_key(user.email)
    step_ok = ratelimit.attempt("two_step", key)
    ratelimit.count_attempt("login_account", key)
    return step_ok


def two_step_failed(request, user, what="two-step code", counted=False):
    """Record a wrong two-step code for a signed-in `user`: audit entry, security line, and counts.

    Each wrong code counts against the two-step limit and against the account's sign-in limit. Returns True when either limit is
    reached, which means the caller must sign the person out (a `locked` audit entry and a `lockout` line are written).
    `what` names the thing typed in the audit summary ("recovery code" for a wrong recovery code, which counts the same way).
    `counted=True` says `two_step_attempt` already counted this code before it was checked, so it is not counted again, only judged.
    """
    masked = mask_email(user.email)
    audit.log("two_step_failed", user, summary=f"Wrong {what}", actor=user)
    security_line("auth_failure", "two_step", request, masked)
    key = ratelimit.email_key(user.email)
    check = ratelimit.failed_attempt if counted else ratelimit.fail
    step_locked = check("two_step", key)
    account_locked = check("login_account", key)
    if step_locked or account_locked:
        audit.log("locked", user, summary="Locked after wrong two-step codes", changes={"locked": "account"}, actor=user)
        security_line("lockout", "two_step" if step_locked else "login", request, masked)
    return step_locked or account_locked


def two_step_passed(user, counted=False):
    """A correct two-step code: forget the wrong ones. `counted=True` also takes back the sign-in count `two_step_attempt` made for this code."""
    key = ratelimit.email_key(user.email)
    ratelimit.clear("two_step", key)
    if counted:
        ratelimit.refund("login_account", key)


# --- welcome links, reset links, demo sign-in, reset requests ----------------------------------------

def token_blocked(request):
    """Seconds this address must wait after too many bad welcome or reset links. 0 when open."""
    ip = client_network(request)
    return ratelimit.locked_for("token_ip", ip) if ip else 0


def token_failed(request, kind):
    """Record a welcome link, reset link or email confirmation link that did not work. `kind` is "welcome", "reset" or "email". Counts against the address."""
    security_line("auth_failure", kind, request, "-")
    ip = client_network(request)
    if ip:
        ratelimit.fail("token_ip", ip)


def demo_limited(request):
    """Count one demo one-click sign-in. True when this address has used too many (the next one is refused)."""
    ip = client_network(request)
    return bool(ip) and ratelimit.used("demo_ip", ip)


def demo_failed(request, email):
    """Record a demo sign-in for an address that is not a demo account."""
    security_line("auth_failure", "demo", request, mask_email(email))


def reset_limited(request, email):
    """Count one password reset request against the address and the email. True when either is over its limit.

    The caller then shows the usual "check your email" page and sends nothing, exactly as for a request that was allowed,
    so the answer never says whether an account exists.
    """
    ip = client_network(request)
    over_address = ratelimit.used("reset_ip", ip) if ip else False
    over_email = ratelimit.used("reset_email", ratelimit.email_key(email))
    if over_address or over_email:
        log_refused(request, "reset")
        return True
    return False


def reset_requested(email):
    """Write the audit entry for an allowed password reset request. Names the account only when it exists; masks the email."""
    email = normalise(email)
    user = User.objects.filter(email=email).first()
    audit.log("password_reset_requested", user, summary=f"Password reset requested for {mask_email(email)}", actor=user)


def unlock_account(email):
    """Lift the locks on an account by hand (the `unlock_account` command, for the server team) and write an audit entry.

    Works for any typed email, even one without an account, because lockouts are kept for those too. Returns the account, or None.
    """
    email = normalise(email)
    clear_account(email)
    user = User.objects.filter(email=email).first()
    audit.log("update", user, summary=f"Sign-in lock lifted by the server team for {mask_email(email)}", actor=user)
    return user
