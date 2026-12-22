"""What happens when a Google or passkey sign-in is refused: the audit entry, the security log line and the counts.

`core/signin_guard.py` does this for passwords and codes. The two newer ways in (core/google_signin.py and core/passkeys.py) share this
small module so a refusal always looks the same:

- one audit entry `login_failed` with `changes={"method": "google"|"passkey", "reason": <short code>}`. It names the account only when
  the account is known, and masks the email. No token, key or credential ever goes in it.
- one line `FCB-SECURITY event=auth_failure kind=google|passkey ip=<ip> account=<masked email or ->` (the format is fixed).
- a refused passkey also counts against the visitor's address and the account (`passkey_fail_ip`, `passkey_fail_account`). Reaching
  the limit locks passkeys only, for that address or account: the password and the code keep working, so a passkey that does not work
  can never lock someone out of the other way in. The usual sign-in locks (`login_ip`, `login_account`) still apply to a passkey: an
  account locked by wrong passwords cannot use a passkey either.
- a refused Google sign-in is limited by the `google_ip` rate limit (core/google_signin.py) instead, because Google, not the visitor,
  proved who they are.
"""
from . import audit, ratelimit
from .audit import client_network
from .signin_guard import mask_email, security_line

LABELS = {"google": "Google", "passkey": "Passkey"}


def passkey_blocked_for(request, user=None):
    """Seconds this address (and this account, when known) must wait before using a passkey again. 0 when open. Passwords are not affected."""
    ip = client_network(request)
    waits = [ratelimit.locked_for("passkey_fail_ip", ip) if ip else 0]
    if user is not None:
        waits.append(ratelimit.locked_for("passkey_fail_account", ratelimit.email_key(user.email)))
    return max(waits)


def passkey_succeeded(user):
    """A passkey worked: start counting this account's refused passkeys again."""
    ratelimit.clear("passkey_fail_account", ratelimit.email_key(user.email))


def refused(request, kind, reason, user=None, email=""):
    """Record a refused sign-in by `kind` ("google" or "passkey"). Returns True when this refusal locked passkeys for the address or the account.

    `reason` is a short code such as "no_account" (never shown to the person). `user` is the account when it is known; `email` is the
    address Google vouched for when there is no account. A refused passkey adds one count to the address, and to the account when
    it is known; the refusal that reaches a limit writes `locked` and a `lockout` line (kind=passkey).
    """
    masked = mask_email(user.email if user is not None else email)
    label = LABELS[kind]
    summary = f"{label} sign-in refused for {masked}" if masked != "-" else f"{label} sign-in refused"
    audit.log("login_failed", user, summary=summary, changes={"method": kind, "reason": reason}, actor=user)
    security_line("auth_failure", kind, request, masked)
    if kind != "passkey":
        return False
    ip = client_network(request)
    address_locked = ratelimit.fail("passkey_fail_ip", ip) if ip else False
    account_locked = ratelimit.fail("passkey_fail_account", ratelimit.email_key(user.email)) if user is not None else False
    if address_locked or account_locked:
        scope = "both" if address_locked and account_locked else "address" if address_locked else "account"
        audit.log("locked", user, summary=f"Passkeys locked after refusals for {masked}", changes={"locked": scope, "method": "passkey"}, actor=user)
        security_line("lockout", "passkey", request, masked)
    return address_locked or account_locked
