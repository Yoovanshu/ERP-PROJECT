"""Feature check 5: passkeys, with Chromium's virtual authenticator (the DevTools protocol's WebAuthn domain), and the pages without any of it.

What must hold: sign-in: "Passkeys" (optional, a fresh confirmation to add one, a passkey is both steps,
removing never deletes, a failed passkey never blocks the password, the pages work where the browser has no WebAuthn).
"""
from core.demo import DEMO_PASSWORD

ONE = "faculty@fcb.example"  # Dr. Meera Iyer: no two-step
TWO = "coordinator@fcb.example"  # Prof. Arjun Sethi: turns two-step on during the check
NO_WEBAUTHN = "delete window.PublicKeyCredential;"
NO_PLATFORM = "if (window.PublicKeyCredential) { PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable = function () { return Promise.resolve(false); }; }"


def authenticator(context, page, transport="internal"):
    """Give this browser tab a virtual authenticator: CTAP2, resident keys, user verification on (the person always 'touches' and 'verifies').
    `transport` is "internal" (a laptop's own Touch ID or Windows Hello) or "usb" (a security key). Returns the DevTools session (keep it alive)."""
    cdp = context.new_cdp_session(page)
    cdp.send("WebAuthn.enable")
    cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {"protocol": "ctap2", "ctap2Version": "ctap2_1", "transport": transport, "hasResidentKey": True,
                                                              "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True}})
    return cdp


def add_passkey(ctx, page, name):
    """From My account: press Add a passkey, confirm with the password, name it, and let the authenticator make it. Returns the page text afterwards."""
    ctx.go(page, "/portal/account/")
    page.click("[data-passkey-add]")
    page.wait_for_load_state("domcontentloaded")
    asked = ctx.path(page) == "/accounts/confirm/"
    page.fill("input[name=password]", DEMO_PASSWORD)
    page.click("form.form button[type=submit]")
    page.wait_for_load_state("domcontentloaded")
    page.fill("input[name=name]", name)
    page.click("form[data-passkey-form] button[type=submit]")
    page.wait_for_url(lambda url: "/portal/account/" in url)
    page.wait_for_load_state("domcontentloaded")
    return asked, ctx.text(page, "body")


def sign_in_with_passkey(ctx, page):
    """On the sign-in page: press Sign in with a passkey. Returns the path where the person ends up (or the sign-in page when it was refused)."""
    ctx.go(page, "/accounts/login/")
    page.click("[data-passkey-button]")
    try:
        page.wait_for_url(lambda url: "/accounts/login" not in url, timeout=8000)
    except Exception:  # noqa: BLE001 - refused: the page stays and says why
        return ctx.path(page)
    page.wait_for_load_state("domcontentloaded")
    return ctx.path(page)


def who_is_signed_in(page):
    """The email shown at the top of the account menu."""
    head = page.locator("header .menu .menu__head")
    return head.last.locator("span").text_content().strip() if head.count() else ""


def passkeys(ctx):
    """Add, sign in with, use as second step, and remove a passkey; passkeys are optional on a browser without WebAuthn or without a platform authenticator."""
    from core.models import AuditEvent, Passkey

    # --- a person without two-step adds a passkey and signs in with it ----------------------------------------------------------------------
    context = ctx.context()
    page = context.new_page()
    keep = [authenticator(context, page)]
    ctx.finish_sign_in(page, ONE)
    ctx.go(page, "/portal/account/")
    ctx.step("Opened My account in a browser that has a virtual authenticator (Touch ID or Windows Hello stand-in)",
             page.locator("[data-passkey-add]").is_visible() and not page.locator("[data-passkey-unsupported]").is_visible(),
             "the Passkeys card shows Add a passkey and no \"this browser cannot use passkeys\" line")
    asked, text = add_passkey(ctx, page, "Virtual key")
    ctx.step("Pressed Add a passkey: it asked for the password first, then named it and the authenticator made it",
             asked and 'Passkey "Virtual key" added.' in text and "Not used yet" in text,
             "sent to Confirm it is you, then My account said: Passkey \"Virtual key\" added. Virtual key, Not used yet.")
    row = Passkey.objects.get(user__email=ONE, retired_at__isnull=True)
    ctx.step("The site keeps only a public key", bool(row.public_key) and not hasattr(row, "private_key"), f"the table holds a public key of {len(bytes(row.public_key))} bytes and the credential id; the private key stays in the authenticator")
    ctx.sign_out(page)
    path = sign_in_with_passkey(ctx, page)
    ctx.step("Signed out, then pressed Sign in with a passkey on the sign-in page (no password typed)", path.startswith("/portal/") and who_is_signed_in(page) == ONE, f"landed on {path} signed in as {who_is_signed_in(page)}")
    event = AuditEvent.objects.filter(actor__email=ONE, action="login").order_by("-at").first()
    row.refresh_from_db()
    ctx.step("The audit log and the passkey record the sign-in", (event.changes or {}).get("method") == "passkey" and row.last_used_at is not None,
             f"\"Signed in\" with method passkey; the passkey now says last used, sign count {row.sign_count}")
    ctx.go(page, "/portal/account/")
    ctx.step("My account shows when it was last used", "Last used" in ctx.text(page, "#passkeys ul"), ctx.text(page, "#passkeys ul")[:140])

    # --- two-step plus a passkey as the second step -------------------------------------------------------------------------------------------
    ctx.sign_out(page)
    ctx.finish_sign_in(page, TWO)
    ctx.go(page, "/portal/account/")
    page.click("a.btn:has-text('Turn on')")
    page.wait_for_load_state("domcontentloaded")
    ctx.set_up_two_step(page, TWO)
    page.click("a:has-text('I have saved my codes')")
    page.wait_for_load_state("domcontentloaded")
    asked, text = add_passkey(ctx, page, "Office laptop")
    ctx.step("An account with two-step on added a passkey the same way", 'Passkey "Office laptop" added.' in text, "My account said: Passkey \"Office laptop\" added.")
    ctx.sign_out(page)
    ctx.submit_password(page, TWO)
    shown = page.locator("[data-passkey-button]").is_visible()
    ctx.step("Signed in with the password: the code page offers a passkey as well as the six digits", ctx.path(page) == "/accounts/two-step/" and shown, "the page shows Use a passkey instead, under the code box")
    page.click("[data-passkey-button]")
    page.wait_for_url(lambda url: "/accounts/two-step/" not in url, timeout=10000)
    page.wait_for_load_state("domcontentloaded")
    second = AuditEvent.objects.filter(actor__email=TWO, summary__icontains="completed with a passkey").exists()
    ctx.step("Pressed Use a passkey instead (no code typed)", ctx.path(page).startswith("/portal/") and second, f"landed on {ctx.path(page)}; audit entry: Second sign-in step completed with a passkey")
    ctx.sign_out(page)

    # --- passkeys are optional: no WebAuthn in the browser at all ---------------------------------------------------------------------------
    plain = ctx.context(scripts=[NO_WEBAUTHN])
    old = plain.new_page()
    ctx.go(old, "/accounts/login/")
    gone = old.evaluate("typeof window.PublicKeyCredential") == "undefined"
    ctx.step("A browser with the WebAuthn API removed: the sign-in page", gone and not old.locator("[data-passkey-button]").is_visible(), "window.PublicKeyCredential is undefined and the passkey button stays hidden")
    where = ctx.finish_sign_in(old, ONE)
    ctx.step("Password sign-in still works there", where.startswith("/portal/") and who_is_signed_in(old) == ONE, f"landed on {where}")
    ctx.go(old, "/portal/account/")
    ctx.step("My account in that browser", old.locator("[data-passkey-unsupported]").is_visible() and not old.locator("[data-passkey-add]").is_visible()
             and "This browser cannot use passkeys. You can keep signing in with your password and code." in ctx.text(old),
             "one quiet line: This browser cannot use passkeys. You can keep signing in with your password and code. No Add button")
    ctx.sign_out(old)
    ctx.submit_password(old, TWO)
    ctx.step("The code page for someone who has a passkey, in that browser", ctx.path(old) == "/accounts/two-step/" and not old.locator("[data-passkey-button]").is_visible(), "no passkey button; the six-digit box is there")
    ctx.enter_code(old, ctx.next_code(ctx.secrets[TWO]))
    ctx.step("Typed the six-digit code instead", ctx.path(old).startswith("/portal/"), f"landed on {ctx.path(old)}")

    # --- an older device: no built-in authenticator, only a security key ---------------------------------------------------------------------
    legacy_context = ctx.context(scripts=[NO_PLATFORM])
    legacy = legacy_context.new_page()
    keep.append(authenticator(legacy_context, legacy, transport="usb"))
    ctx.finish_sign_in(legacy, ONE)
    ctx.go(legacy, "/accounts/passkeys/add/")
    if ctx.path(legacy) == "/accounts/confirm/":
        legacy.fill("input[name=password]", DEMO_PASSWORD)
        legacy.click("form.form button[type=submit]")
        legacy.wait_for_load_state("domcontentloaded")
    ctx.step("A device with no platform authenticator opened Add a passkey", legacy.locator("[data-passkey-no-platform]").is_visible() and legacy.locator("form[data-passkey-form]").is_visible(),
             "it says: This device has no built-in passkey support. You can use your phone or a security key instead. The form is still there")
    legacy.fill("input[name=name]", "Security key")
    legacy.click("form[data-passkey-form] button[type=submit]")
    legacy.wait_for_url(lambda url: "/portal/account/" in url)
    legacy.wait_for_load_state("domcontentloaded")
    ctx.step("Added a passkey with a USB security key (a virtual one)", 'Passkey "Security key" added.' in ctx.text(legacy, "body"), "My account said: Passkey \"Security key\" added.")
    ctx.sign_out(legacy)
    path = sign_in_with_passkey(ctx, legacy)
    ctx.step("Signed in with the security key on the sign-in page", path.startswith("/portal/") and who_is_signed_in(legacy) == ONE, f"landed on {path}")

    # --- removing: the row stays, the passkey stops working, the password still works --------------------------------------------------------
    ctx.go(legacy, "/portal/account/")
    before = Passkey.objects.filter(user__email=ONE, retired_at__isnull=True).count()
    while legacy.locator("#passkeys form button:has-text('Remove')").count():
        legacy.locator("#passkeys form button:has-text('Remove')").first.click()
        ctx.confirm(legacy)
    rows = Passkey.objects.filter(user__email=ONE)
    ctx.step("Removed the passkeys from My account", before == 2 and not rows.filter(retired_at__isnull=True).exists() and rows.count() == 2 and "removed" in ctx.text(legacy, "body"),
             f"{before} passkeys removed; both rows are still in the table with a retired date, nothing was deleted")
    ctx.sign_out(legacy)
    mark = ctx.site.log_mark()
    path = sign_in_with_passkey(ctx, legacy)
    note = legacy.locator("[data-passkey-status]").text_content().strip() if legacy.locator("[data-passkey-status]").count() else ""
    lines = [line for line in ctx.site.security_lines(mark) if "kind=passkey" in line]
    ctx.step("Tried the removed security key on the sign-in page", path == "/accounts/login/" and "You can sign in with your email and password instead." in note and bool(lines),
             f"stayed on sign-in and said: \"{note}\"; log: {lines[0] if lines else '(none)'}")
    where = ctx.finish_sign_in(legacy, ONE)
    ctx.step("The password still signs in", where.startswith("/portal/"), f"landed on {where}")
    ctx.sign_out(legacy)

    # --- clean up the second account: its passkeys and its two-step ---------------------------------------------------------------------------
    ctx.submit_password(legacy, TWO)
    ctx.enter_code(legacy, ctx.next_code(ctx.secrets[TWO]))
    ctx.go(legacy, "/portal/account/")
    while legacy.locator("#passkeys form button:has-text('Remove')").count():
        legacy.locator("#passkeys form button:has-text('Remove')").first.click()
        ctx.confirm(legacy)
    legacy.click("form[action='/accounts/two-step/off/'] button")
    ctx.confirm(legacy)
    ctx.step("Cleaned up: removed the second account's passkey and turned its two-step off", not Passkey.objects.filter(user__email=TWO, retired_at__isnull=True).exists() and "Two-step sign-in is off." in ctx.text(legacy, "body"), "the second account is back to a password only")
    ctx.sign_out(legacy)

