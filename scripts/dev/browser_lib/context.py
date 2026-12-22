"""What every feature check of the browser check runs in: a browser for each person, the sign-in steps a person takes (password, privacy notice, two-step code, set-up
of two-step), and the list of steps that becomes the results table.

A check is a function `check(ctx)`. It drives the site with `ctx.context()` and `page` objects, and records what it saw with `ctx.step(...)`:

    ctx.step("Typed the wrong password nine times", ok=count == 9, evidence="the page said: That email and password do not match")

A step that is not ok fails the check but the check goes on (so the table shows every difference, not only the first). An exception inside a check
becomes one failed step with its message and, with `--screenshots`, a picture of every open page.
"""
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import pyotp

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from core.demo import DEMO_PASSWORD  # noqa: E402  (plain data, needs no Django set-up)

STEP_SECONDS = 30
TIMEOUT_MS = 60000  # turning two-step on makes ten slow password hashes inside the request: on a busy computer that can take many seconds


@dataclass
class Step:
    check: str
    did: str
    ok: bool
    evidence: str


WELCOME_LINK = re.compile(r"(/accounts/welcome/)[^\s/\"']+/[^\s/\"']+/?")


def tidy(text, limit=260):
    """One line of plain text for the table: white space collapsed, a welcome link's person and token left out (the results are kept in documents), cut at `limit`."""
    text = WELCOME_LINK.sub(r"\1<id>/<token>/", re.sub(r"\s+", " ", str(text or "")).strip())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "..."


class Ctx:
    """Everything a check needs: the site, the browser, the sessions already signed in, and the place steps are written to."""

    def __init__(self, site, browser, shots=None, say=print):
        self.site, self.browser, self.shots, self.say = site, browser, (Path(shots) if shots else None), say
        self.steps = []
        self.name = ""
        self.secrets = {}  # email -> the two-step secret read from the set-up page
        self.recovery = {}  # email -> the recovery codes shown at set-up
        self.last_step = {}  # secret -> the last 30-second step this check used for it
        self._sessions = {}  # email -> a saved browser state (cookies), so a person is signed in once
        self._contexts = []
        self._address = 10
        self.ran = []
        self.last_post = None
        self.last_post_seconds = 0.0
        self.timings = {}
        self.browser_version = ""

    # --- results ---------------------------------------------------------------------------------------------

    @property
    def base(self):
        return self.site.base

    def begin(self, name):
        self.name = name
        self.ran.append(name)
        self.say(f"== {name}")

    def step(self, did, ok, evidence=""):
        """Record one thing done in the browser and what came of it. Returns `ok`, so a check can stop when it makes no sense to go on."""
        self.steps.append(Step(self.name, tidy(did, 400), bool(ok), tidy(evidence, 600)))
        self.say(f"   [{'ok' if ok else 'FAILED'}] {tidy(did, 110)}" + ("" if ok else f"  -> {tidy(evidence, 200)}"))
        return bool(ok)

    def failed(self, name=None):
        return [step for step in self.steps if not step.ok and (name is None or step.check == name)]

    # --- browsers --------------------------------------------------------------------------------------------

    def address(self):
        """A new made-up visitor address (TEST-NET-3). The server trusts the X-Forwarded-For header here, so each check has locks of its own."""
        self._address += 1
        return f"203.0.113.{self._address}"

    def context(self, ip=None, scripts=(), storage_state=None, **options):
        """A new private browser window with its own cookies, coming from `ip` (a new address by default)."""
        context = self.browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-IN", accept_downloads=True, storage_state=storage_state,
                                           extra_http_headers={"X-Forwarded-For": ip or self.address()}, **options)
        context.set_default_timeout(TIMEOUT_MS)
        for script in scripts:
            context.add_init_script(script)
        self._contexts.append(context)
        return context

    def new_page(self, **options):
        """(context, page) for a person who is not signed in."""
        context = self.context(**options)
        return context, context.new_page()

    def close_contexts(self):
        for context in self._contexts:
            try:
                context.close()
            except Exception:  # noqa: BLE001 - already closed
                pass
        self._contexts = []

    def snapshot_pages(self, label):
        """With --screenshots: one picture of every open page (used when a check stops with an error)."""
        if not self.shots:
            return
        self.shots.mkdir(parents=True, exist_ok=True)
        number = 0
        for context in self._contexts:
            for page in context.pages:
                number += 1
                try:
                    page.screenshot(path=str(self.shots / f"{label}-{number}.png"))
                except Exception:  # noqa: BLE001 - a picture is a courtesy
                    pass

    # --- reading pages ---------------------------------------------------------------------------------------

    @staticmethod
    def text(page, selector="main, body"):
        """The visible words of the page (the `main` area when it has one), white space collapsed."""
        try:
            return tidy(page.locator(selector).first.inner_text(timeout=5000), 100000)
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def path(page):
        return urlparse(page.url).path

    def go(self, page, path, wait="domcontentloaded"):
        """Type an address and return the response (status in `.status`)."""
        response = page.goto(self.base + path, wait_until=wait)
        return response

    # --- signing in ------------------------------------------------------------------------------------------

    def submit_password(self, page, email, password=DEMO_PASSWORD):
        """Fill the sign-in form and press the button. Returns the response of the form post (302 on success, 200 for a refusal, 429 for a lock)."""
        self.go(page, "/accounts/login/")
        page.fill("input[name=username]", email)
        page.fill("input[name=password]", password)
        with page.expect_response(lambda r: r.request.method == "POST" and urlparse(r.url).path == "/accounts/login/") as info:
            page.click("form.form button[type=submit]")
        page.wait_for_load_state("domcontentloaded")
        return info.value

    def next_code(self, secret):
        """A six-digit code the server will accept now and has not seen (one 30-second step later than the last one used, waiting for the clock when needed)."""
        pending = self.last_step.get(secret, -1)
        while True:
            now_step = int(time.time()) // STEP_SECONDS
            for step in (now_step, now_step + 1):
                if step > pending:
                    self.last_step[secret] = step
                    return pyotp.TOTP(secret).generate_otp(step)
            time.sleep(1)

    def accept_notice(self, page):
        """The privacy notice is shown once to a person who has not read it: press "I have read this". Returns True when it was shown."""
        if "/portal/privacy/notice/" in page.url:
            page.click("form button[type=submit]")
            page.wait_for_url(lambda url: "/portal/privacy/notice/" not in url)
            return True
        return False

    def enter_code(self, page, code, button="form button[type=submit]"):
        """Type a code into the code box and press the form's button. The response of the post is kept in `self.last_post`."""
        page.fill("input[name=code]", code)
        started = time.time()
        with page.expect_response(lambda r: r.request.method == "POST") as info:
            page.click(button)
        self.last_post = info.value
        self.last_post_seconds = time.time() - started
        page.wait_for_load_state("domcontentloaded")

    def confirm(self, page):
        """A button that asks "Are you sure?" opens a dialog: press its confirm button."""
        page.wait_for_selector("#confirm-dialog[open]")
        with page.expect_navigation():
            page.click("#confirm-dialog [data-confirm-ok]")
        page.wait_for_load_state("domcontentloaded")

    def set_up_two_step(self, page, email):
        """From the page `/accounts/two-step/setup/`: read the key shown under "Can't scan?", type the code an app would show, and read the recovery
        codes shown once. Returns the codes. Remembers the secret for later sign-ins."""
        secret = (page.locator(".secret").text_content() or "").strip()
        self.secrets[email] = secret
        self.enter_code(page, self.next_code(secret))
        codes = [item.inner_text().strip() for item in page.locator("ol.recovery-codes li").all()]
        self.recovery[email] = codes
        return codes

    def finish_sign_in(self, page, email, password=DEMO_PASSWORD, saved_codes=True):
        """Type the password and go through whatever the site asks next (see `settle`). Returns the path where the person ends up."""
        self.submit_password(page, email, password)
        return self.settle(page, email, saved_codes)

    def settle(self, page, email, saved_codes=True):
        """From wherever the person is after the password (or a welcome link): do what the site asks next, as a person would: the two-step code, the set-up
        of two-step (office staff must), the privacy notice. Returns the path where the person ends up."""
        for _ in range(6):
            where = self.path(page)
            if where == "/accounts/two-step/":
                if email not in self.secrets:
                    raise RuntimeError(f"{email} is asked for a two-step code but this check does not know the key")
                self.enter_code(page, self.next_code(self.secrets[email]))
            elif where == "/accounts/two-step/setup/":
                self.set_up_two_step(page, email)
                if saved_codes:
                    page.click("a:has-text('I have saved my codes')")
                    page.wait_for_load_state("domcontentloaded")
            elif "/portal/privacy/notice/" in page.url:
                self.accept_notice(page)
            elif where.startswith("/accounts/login"):
                raise RuntimeError(f"Could not sign in as {email}: {self.text(page)[:160]}")
            else:
                break
        return self.path(page)

    def login(self, email, password=DEMO_PASSWORD):
        """(context, page) already signed in as `email`. The first call signs in through the form; later calls reuse that session (a new window with
        the same cookies) so a person is not made to type a new two-step code every time."""
        saved = self._sessions.get(email)
        if saved is not None:
            context = self.context(storage_state=saved)
            page = context.new_page()
            self.go(page, "/portal/")
            self.accept_notice(page)
            if "/accounts/" not in self.path(page):
                return context, page
            context.close()
        context = self.context()
        page = context.new_page()
        self.finish_sign_in(page, email, password)
        self._sessions[email] = context.storage_state()
        return context, page

    def forget_session(self, email):
        """Drop the saved session of a person (after a check ended their sessions, or switched the account off)."""
        self._sessions.pop(email, None)

    def sign_out(self, page):
        """Open the account menu and press "Sign out", the way a person does."""
        page.click("header .menu button:has([aria-label^='Your account'])")
        page.click("form[action='/accounts/logout/'] button")
        page.wait_for_load_state("domcontentloaded")
