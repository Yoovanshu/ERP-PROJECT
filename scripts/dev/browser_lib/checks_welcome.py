"""Feature checks 3 and 4: welcome links (an office person invites a new student) and Sign in with Google (against a pretend Google).

What must hold: sign-in: "Welcome links (invites)" and "Sign in with Google".
"""
import re
import time
from urllib.parse import urlsplit

from . import fake_google_provider

OFFICE = "office@fcb.example"
NEW_PASSWORD = "Quokka-Harbour-2026!"
LINK = re.compile(r"https?://[^\s\"'<>]+/accounts/welcome/[^\s\"'<>]+/")


def invite_student(ctx, page, first, last, email, role="student"):
    """As office staff or the Dean: People and roles, Invite someone, fill the form, press Invite. Returns (the demo link shown on the page, the page text)."""
    ctx.go(page, "/portal/settings/people/")
    page.click("a:has-text('Invite someone')")
    page.wait_for_load_state("domcontentloaded")
    page.fill("input[name=first_name]", first)
    page.fill("input[name=last_name]", last)
    page.fill("input[name=email]", email)
    page.select_option("select[name=role]", value=role)
    page.click("form.form button[type=submit]")
    page.wait_for_load_state("domcontentloaded")
    shown = page.locator(".callout a").first.get_attribute("href") if page.locator(".callout a").count() else None
    return shown, ctx.text(page)


def queued_link(email):
    """The link inside the email the site queued for this address (read from the outbox row, as the worker would send it)."""
    from core.models import OutgoingEmail

    row = OutgoingEmail.objects.filter(to_address=email).order_by("-created_at").first()
    found = LINK.search(row.body) if row else None
    return row, (found.group(0) if found else None)


def invites(ctx):
    """An office person invites a new student; the welcome link sets a password and signs in; the link twice; an expired link."""
    from core.models import AuditEvent, User
    from core.tokens import invite_tokens

    stamp = int(time.time()) % 100000
    email = f"asha.nair.{stamp}@fcb.example"
    context, page = ctx.login(OFFICE)
    ctx.go(page, "/portal/settings/people/")
    ctx.step("Signed in as office staff (Neha Bhatia, with two-step) and opened Settings, People and roles", ctx.path(page) == "/portal/settings/people/" and "People and roles" in ctx.text(page, "h1"),
             f"the page \"{ctx.text(page, 'h1')}\" opened at {ctx.path(page)}")
    mark = ctx.site.log_mark()
    shown, text = invite_student(ctx, page, "Asha", "Nair", email)
    ctx.step("Filled in Invite someone (a new student) and pressed Invite", "invited" in text.lower() and User.objects.filter(email=email).exists(),
             f"the page said: {text[text.find('Asha Nair can now'):][:150]}")
    row, link = queued_link(email)
    ctx.step("Looked for the welcome link: on the page (demo mode) and in the outbox row", bool(shown) and shown == link and row.status == "queued" and row.sensitive,
             f"the same link in both: {urlsplit(link or '').path}; the email is queued ({row.status}) and marked as holding a one-time link")
    run = ctx.site.manage("run_worker", "--once")
    row.refresh_from_db()
    ctx.step("Ran `manage.py run_worker --once` (the background worker sends the mail)", row.status == "sent" and "/accounts/welcome/" not in row.body,
             f"the row is now \"{row.status}\" and its body reads: {row.body[:70]}")
    context = ctx.context()
    visitor = context.new_page()
    response = visitor.goto(link)
    ctx.step("Opened the welcome link in a fresh browser (nobody signed in)", response.status == 200 and "Choose a password" in ctx.text(visitor) and email in ctx.text(visitor),
             f"the page said: {ctx.text(visitor)[ctx.text(visitor).find('Welcome,'):][:110]}")
    visitor.fill("input[name=new_password1]", "short")
    visitor.fill("input[name=new_password2]", "short")
    visitor.click("form.form button[type=submit]")
    visitor.wait_for_load_state("domcontentloaded")
    ctx.step("Typed a password that is too short", "at least 10" in ctx.text(visitor) or "too short" in ctx.text(visitor), f"refused: {ctx.text(visitor)[ctx.text(visitor).find('This password'):][:100]}")
    visitor.fill("input[name=new_password1]", NEW_PASSWORD)
    visitor.fill("input[name=new_password2]", NEW_PASSWORD)
    visitor.click("form.form button[type=submit]")
    visitor.wait_for_load_state("domcontentloaded")
    ctx.accept_notice(visitor)
    signed = visitor.locator("header .menu .menu__head").last.text_content() if visitor.locator("header .menu .menu__head").count() else ""
    ctx.step("Chose a password and pressed Save password and sign in", ctx.path(visitor).startswith("/portal/") and email in signed, f"landed on {ctx.path(visitor)}, signed in as {email}")
    audit = AuditEvent.objects.filter(summary__startswith="Sign-in link used").exists()
    ctx.step("The audit log has \"Sign-in link used\" and holds no token", audit and not AuditEvent.objects.filter(summary__icontains=urlsplit(link).path.split("/")[-2]).exists(), "an entry, with the email masked and no link in it")
    again = ctx.context()
    second = again.new_page()
    response = second.goto(link)
    lines = ctx.site.security_lines(mark)
    ctx.step("Opened the same link a second time, in another fresh browser", response.status == 400 and "This link does not work" in ctx.text(second),
             f"HTTP {response.status}: \"This link does not work\"; the log has {[l for l in lines if 'kind=welcome' in l][-1:] or '(no welcome line)'}")

    # An expired link: the lifetime is the date inside the link itself, so make one the way the site made it 8 days ago.
    email2 = f"dev.malhotra.{stamp}@fcb.example"
    invite_student(ctx, page, "Dev", "Malhotra", email2)
    user = User.objects.get(email=email2)
    _, fresh = queued_link(email2)
    old_stamp = invite_tokens._num_seconds(invite_tokens._now()) - 8 * 24 * 3600  # noqa: SLF001 - the generator's own clock
    old = invite_tokens._make_token_with_timestamp(user, old_stamp, invite_tokens.secret)  # noqa: SLF001
    old_link = re.sub(r"/accounts/welcome/([^/]+)/[^/]+/", lambda m: f"/accounts/welcome/{m.group(1)}/{old}/", fresh)
    third = ctx.context().new_page()
    response = third.goto(old_link)
    ctx.step("Opened a link made 8 days ago (the limit is 7 days)", response.status == 400 and "This link does not work" in ctx.text(third) and "for 7 days" in ctx.text(third),
             f"HTTP {response.status}: \"This link does not work. A welcome link works once, for 7 days...\" (the lifetime is inside the link, so there is no database date to change: the link was built for 8 days ago)")
    fourth = ctx.context().new_page()
    response = fourth.goto(fresh)
    ctx.step("Opened the new, unexpired link of the same person", response.status == 200 and "Choose a password" in ctx.text(fourth), "it still works: the page asks for a password (it was not used)")
    resend = ctx.context().new_page()
    ctx.go(page, f"/portal/settings/people/{user.pk}/")
    page.click("button:has-text('Send sign-in link')")
    page.wait_for_load_state("domcontentloaded")
    response = resend.goto(fresh)
    ctx.step("Office sent that person a new sign-in link; opened the older one", response.status == 400 and "This link does not work" in ctx.text(resend), "only the newest link works: the older link now says \"This link does not work\"")


# --- Google ---------------------------------------------------------------------------------------------------

def google(ctx):
    """Sign in with Google against a pretend Google: an existing allowed account, other domains, no account, an unverified address, a forged state."""
    from core.models import AuditEvent, User

    choice = {"email": "mcom@fcb.example", "hd": "fcb.example", "verified": True}
    ip = ctx.address()
    reached = []  # every request the browser made to accounts.google.com: there must be none, the pretend Google answers first

    def attempt(label_state=None):
        """A new browser; the person clicks Sign in with Google; the pretend Google sends them back as `choice`. Returns (page, response of the callback)."""
        context = ctx.context(ip=ip)
        context.on("request", lambda request: reached.append(request.url) if request.url.startswith(fake_google_provider.GOOGLE_AUTH) else None)
        context.route(fake_google_provider.START_PAGE, fake_google_provider.google_route(choice | ({"state": label_state} if label_state else {})))
        page = context.new_page()
        ctx.go(page, "/accounts/login/")
        button = page.locator("a.btn:has-text('Sign in with Google')")
        with page.expect_response(lambda r: urlsplit(r.url).path == "/accounts/google/callback/") as info:
            button.click()
        page.wait_for_load_state("domcontentloaded")
        return page, info.value

    _, page = ctx.new_page()
    ctx.go(page, "/accounts/login/")
    ctx.step("Opened the sign-in page: the Google button is a plain link and the page loads nothing from Google",
             page.locator("a.btn:has-text('Sign in with Google')").count() == 1 and "google" not in " ".join(page.locator("script[src], link[href]").evaluate_all("els => els.map(e => e.src || e.href)")).lower(),
             "a link to /accounts/google/ and no script or style from Google")

    page, response = attempt()
    ctx.accept_notice(page)
    user = User.objects.get(email=choice["email"])
    event = AuditEvent.objects.filter(actor=user, action="login").order_by("-at").first()
    ctx.step("Existing account (Sana Qureshi, mcom@fcb.example, an allowed domain) pressed Sign in with Google", ctx.path(page).startswith("/portal/") and (event.changes or {}).get("method") == "google",
             f"landed on {ctx.path(page)}; the audit log says she signed in with method google")
    ctx.sign_out(page)

    before = User.objects.count()
    for label, who, expected in (
        ("An address outside the allowed domains (a gmail.com address)", {"email": "someone.else@gmail.com", "hd": None}, "That is not a university Google account"),
        ("A university-style account at another domain (other.example)", {"email": "x.person@other.example", "hd": "other.example"}, "That is not a university Google account"),
        ("An allowed email but no Google Workspace domain (hd missing)", {"email": "mcom@fcb.example", "hd": None}, "That is not a university Google account"),
        ("An allowed domain but no account (no.such.person@fcb.example)", {"email": "no.such.person@fcb.example", "hd": "fcb.example"}, "There is no account for this address. Ask the department office for an invitation."),
        ("An email Google says is not verified", {"email": "mcom@fcb.example", "hd": "fcb.example", "verified": False}, "not verified"),
    ):
        choice.clear()
        choice.update(who)
        mark = ctx.site.log_mark()
        page, response = attempt()
        text = ctx.text(page)
        line = [l for l in ctx.site.security_lines(mark) if "kind=google" in l]
        signed_in = "/portal/" in ctx.path(page)
        ctx.step(f"{label} pressed Sign in with Google", response.status == 403 and expected in text and not signed_in and bool(line),
                 f"HTTP {response.status}, the page said: \"{text[text.find('Google sign-in did not work'):][:150]}\"; log: {line[0] if line else '(none)'}")
    ctx.step("No account was created by any of those", User.objects.count() == before and not User.objects.filter(email__in=["no.such.person@fcb.example", "someone.else@gmail.com"]).exists(),
             f"{User.objects.count()} accounts before and after; none for the refused addresses")

    choice.clear()
    choice.update({"email": "mcom@fcb.example", "hd": "fcb.example", "verified": True})
    page, response = attempt(label_state="forged-state-value")
    ctx.step("The state sent back to the site was changed on the way", response.status == 400 and "Google sign-in did not work" in ctx.text(page) and "/portal/" not in ctx.path(page),
             f"HTTP {response.status}: \"Google sign-in did not work. Try again, or sign in with your password.\"")

    choice.clear()
    choice.update({"email": "dean@fcb.example", "hd": "fcb.example", "verified": True})
    page, response = attempt()
    first = ctx.path(page)
    needs_setup = first == "/accounts/two-step/setup/"
    ctx.step("The Dean signed in with Google: it is only the first step", first in ("/accounts/two-step/setup/", "/accounts/two-step/"),
             f"sent on to {first} ({'set up the second step' if needs_setup else 'enter the six-digit code'})")
    if needs_setup:
        ctx.set_up_two_step(page, "dean@fcb.example")
        page.click("a:has-text('I have saved my codes')")
        page.wait_for_load_state("domcontentloaded")
    else:
        ctx.enter_code(page, ctx.next_code(ctx.secrets["dean@fcb.example"]))
    ctx.accept_notice(page)
    ctx.go(page, "/portal/office/")
    ctx.step("Finished the second step as the Dean", ctx.path(page) == "/portal/office/", f"the office portal opened at {ctx.path(page)}")
    ctx.step("In all of this the browser never reached the real accounts.google.com", not reached, f"{len(reached)} requests to Google; the server's own calls were answered by the pretend Google too")
