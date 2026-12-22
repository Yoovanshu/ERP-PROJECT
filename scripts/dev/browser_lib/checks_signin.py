"""Feature checks 1 and 2: rate limits and lockout, and two-step sign-in with recovery codes. Driven in Chromium the way a person does it.

What must hold: sign-in (the limits, the security log, two-step codes work once, recovery codes) and the
permission matrix row "Accounts: recovery codes".
"""
import re

from core.demo import DEMO_PASSWORD

WRONG = "wrong-password-1"
MISMATCH = "That email and password do not match an account"
CODE_SHAPE = re.compile(r"^[a-z2-9]{4}-[a-z2-9]{4}$")


def rate_limits(ctx):
    """Wrong passwords until the lockout, the plain message, the FCB-SECURITY lines, a right password refused while locked, then `unlock_account`."""
    email, masked = "mcom@fcb.example", "m***@fcb.example"
    ip = ctx.address()
    context = ctx.context(ip=ip)
    page = context.new_page()
    mark = ctx.site.log_mark()
    shown, statuses = [], []
    for attempt in range(1, 10):
        response = ctx.submit_password(page, email, WRONG)
        statuses.append(response.status)
        shown.append(MISMATCH in ctx.text(page))
    ctx.step("Typed a wrong password for a real account 9 times on the sign-in page", all(shown) and set(statuses) == {200},
             f"each time the page stayed on sign-in (HTTP 200) and said: \"{MISMATCH}. Check both and try again.\"")
    stranger = ctx.submit_password(page, "nobody.here@fcb.example", WRONG)
    ctx.step("Typed a wrong password for an email that has no account", MISMATCH in ctx.text(page) and stranger.status == 200,
             "the same plain message, so nothing shows which emails are real")
    response = ctx.submit_password(page, email, WRONG)
    text = ctx.text(page)
    ctx.step("Typed the 10th wrong password for the account", response.status == 429 and "Too many attempts" in text and "about 15 minutes" in text,
             f"HTTP {response.status}, the page said: {text[text.find('Too many attempts'):][:150]}")
    lines = ctx.site.security_lines(mark)
    failures = [line for line in lines if f"event=auth_failure kind=login ip={ip} account={masked}" in line]
    lockouts = [line for line in lines if f"event=lockout kind=login ip={ip} account={masked}" in line]
    ctx.step("Read the server log (security lines) for those attempts", len(failures) == 10 and len(lockouts) == 1,
             f"{len(failures)} auth_failure lines and {len(lockouts)} lockout line, for example: {lockouts[0] if lockouts else '(none)'}")
    everything = "\n".join(ctx.site.log_since(mark))
    ctx.step("The whole server log of those attempts holds no password and no full email", WRONG not in everything and DEMO_PASSWORD not in everything and not any(email in line for line in lines),
             f"{len(everything.splitlines())} log lines; the security lines name only {masked}")
    response = ctx.submit_password(page, email, DEMO_PASSWORD)
    text = ctx.text(page)
    after = ctx.site.security_lines(mark)
    refused = [line for line in after if f"event=rate_limited kind=login ip={ip}" in line]
    ctx.step("Typed the CORRECT password while the account was locked", response.status == 429 and "Too many attempts" in text and ctx.path(page) == "/accounts/login/",
             f"HTTP {response.status}, still on the sign-in page, and the log has: {refused[-1] if refused else '(no rate_limited line)'}")
    ctx.go(page, "/portal/")
    ctx.step("Opened the portal straight after that", "/accounts/login" in ctx.path(page), f"sent back to {ctx.path(page)}")
    ctx.go(page, "/accounts/login/")
    run = ctx.site.manage("unlock_account", "--email", email)
    ctx.step("Ran `manage.py unlock_account --email mcom@fcb.example`", "lock lifted" in run.stdout, run.stdout.strip())
    where = ctx.finish_sign_in(page, email)
    ctx.step("Signed in with the correct password after the unlock", where.startswith("/portal/"), f"landed on {where}")
    from core.models import AuditEvent

    lifted = AuditEvent.objects.filter(summary__icontains="Sign-in lock lifted").exists()
    ctx.step("The unlock is in the audit log", lifted, "an entry \"Sign-in lock lifted by the server team for m***@fcb.example\"")
    ctx.sign_out(page)
    ctx.step("Signed out again", ctx.path(page) == "/", f"landed on {ctx.path(page)}")


def two_step(ctx):
    """Two-step on from My account, sign in with a code, the same code refused, recovery codes used once, and office staff sent to set it up first."""
    email = "phd@fcb.example"
    context = ctx.context()
    page = context.new_page()
    ctx.finish_sign_in(page, email)
    ctx.go(page, "/portal/account/")
    ctx.step("Opened My account and looked at Two-step sign-in", "Two-step sign-in" in ctx.text(page) and "Off." in ctx.text(page), "it said: Off. Adds a code from your phone after your password.")
    page.click("a.btn:has-text('Turn on')")
    page.wait_for_load_state("domcontentloaded")
    key = (page.locator(".secret").text_content() or "").strip()
    ctx.step("Pressed Turn on and read the key under \"Can't scan? Type this key instead\"", ctx.path(page) == "/accounts/two-step/setup/" and re.fullmatch(r"[A-Z2-7]{32}", key),
             f"set-up page at {ctx.path(page)}, key of {len(key)} letters and digits")
    codes = ctx.set_up_two_step(page, email)
    header = ctx.last_post.headers.get("cache-control", "")
    ctx.step("Typed the code an authenticator app would show", "Two-step sign-in is on" in ctx.text(page) and len(codes) == 10 and all(CODE_SHAPE.match(code) for code in codes),
             f"the page said \"Two-step sign-in is on\" and showed {len(codes)} recovery codes such as {codes[0] if codes else '-'} (the answer took {ctx.last_post_seconds:.1f} s: ten salted PBKDF2 hashes of 250,000 rounds are made while the person waits; it was 7 to 8 s with 1,000,000 rounds, T-011)")
    ctx.step("The recovery codes page asks the browser not to keep a copy", "no-store" in header, f"Cache-Control: {header}")
    page.click("a:has-text('I have saved my codes')")
    page.wait_for_load_state("domcontentloaded")
    account = ctx.text(page)
    ctx.step("Went back to My account", "On. You enter a code from your phone" in account and "10 left" in account and not any(code in account for code in codes),
             "it says two-step is On, 10 recovery codes left, and does not show the codes again")
    ctx.sign_out(page)

    secret = ctx.secrets[email]
    ctx.submit_password(page, email)
    ctx.step("Signed out, then signed in with the password: asked for a code", ctx.path(page) == "/accounts/two-step/", f"at {ctx.path(page)}")
    code = ctx.next_code(secret)
    ctx.enter_code(page, code)
    ctx.step("Typed the next six-digit code", ctx.path(page).startswith("/portal/"), f"landed on {ctx.path(page)}")
    ctx.sign_out(page)

    ctx.submit_password(page, email)
    ctx.enter_code(page, code)
    refusal = ctx.text(page)
    ctx.step("Signed in again and typed the SAME code a second time", ctx.path(page) == "/accounts/two-step/" and "already used" in refusal, f"refused: {refusal[refusal.find('That code'):].split(' Verify')[0]}")

    page.click("a:has-text('Use a recovery code instead')")
    page.wait_for_load_state("domcontentloaded")
    used = codes[0]
    ctx.enter_code(page, used)
    ctx.step("Used one recovery code instead", ctx.path(page).startswith("/portal/") and "Recovery code accepted. You have 9 left." in ctx.text(page, "body"),
             f"landed on {ctx.path(page)} with the message: Recovery code accepted. You have 9 left.")
    ctx.sign_out(page)

    ctx.submit_password(page, email)
    page.click("a:has-text('Use a recovery code instead')")
    page.wait_for_load_state("domcontentloaded")
    ctx.enter_code(page, used)
    refusal = ctx.text(page)
    ctx.step("Tried the SAME recovery code a second time", ctx.path(page) == "/accounts/two-step/recovery/" and "already used" in refusal, f"refused: {refusal[refusal.find('That recovery'):].split(' Sign in with this code')[0]}")
    ctx.enter_code(page, codes[1])
    ctx.step("Tried a different, unused recovery code", ctx.path(page).startswith("/portal/") and "You have 8 left." in ctx.text(page, "body"), f"signed in, 8 left")

    from core.models import RecoveryCode

    stored = RecoveryCode.objects.filter(user__email=email)
    hashed = all(row.code_hash.startswith("pbkdf2_") and not any(code.replace("-", "") in row.code_hash for code in codes) for row in stored)
    ctx.step("Looked at how the codes are kept in the database", hashed and stored.count() >= 10, f"{stored.count()} rows, every one a salted hash ({stored.first().code_hash.split('$')[0]}), no code in plain text")

    ctx.go(page, "/portal/account/")
    page.click("form[action='/accounts/two-step/off/'] button")
    ctx.confirm(page)
    ctx.step("Turned two-step off again from My account (this check's own clean-up)", "Two-step sign-in is off." in ctx.text(page, "body") and "Off." in ctx.text(page),
             "My account says: Two-step sign-in is off.")
    ctx.sign_out(page)

    # Office staff must have a second step: with no two-step they are sent to set it up before anything else.
    staff = "office2@fcb.example"
    context = ctx.context()
    page = context.new_page()
    ctx.submit_password(page, staff)
    first = ctx.path(page)
    ctx.step("Office staff (Divya Kapoor, no two-step yet) signed in with the password", first == "/accounts/two-step/setup/" and "Office accounts need a second step" in ctx.text(page),
             f"sent straight to {first}: \"Office accounts need a second step at sign-in.\"")
    ctx.go(page, "/portal/office/")
    ctx.step("Tried to open the office portal without setting it up", ctx.path(page) == "/accounts/two-step/setup/", f"sent back to {ctx.path(page)}")
    ctx.set_up_two_step(page, staff)
    page.click("a:has-text('I have saved my codes')")
    page.wait_for_load_state("domcontentloaded")
    ctx.accept_notice(page)
    ctx.go(page, "/portal/office/")
    ctx.step("Set it up (key, code, recovery codes) and opened the office portal", ctx.path(page) == "/portal/office/", f"the office portal opened at {ctx.path(page)}")
    ctx.go(page, "/portal/account/")
    page.click("form[action='/accounts/two-step/off/'] button")
    ctx.confirm(page)
    ctx.step("Tried to turn two-step off as office staff", "must keep two-step sign-in on" in ctx.text(page, "body"), "refused: Office and admin accounts must keep two-step sign-in on.")
    ctx.sign_out(page)
