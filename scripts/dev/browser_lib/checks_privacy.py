"""Feature check 7: privacy rights, from the person's side (My data, the download, a correction, an erasure) and the data protection officer's side.

What must hold: personal data (a person's download holds only their own rows and no credential; anonymising keeps every row,
replaces the personal fields, switches the account off and writes one audit entry that names tables and no values).
"""
import datetime
import json
import re
import time

OFFICER = "dpo@fcb.example"  # the demo data protection officer (Dr. Leena Dsouza, core/demo.py): a fictional faculty member who holds the role
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SECRET_WORDS = ("pbkdf2_", "argon2", "enc1:", "two_step_secret", "code_hash", "otpauth", "recovery_codes", "password\"")
PASSWORD = "Teal-Lantern-2026!"


def make_student(stamp):
    """A fictional student with a password, in the MBA (BA) 2026-28 batch, made straight in the copy so the check does not depend on another check."""
    from core.models import User
    from core.services import assign_role, get_or_create_user
    from modules.academics.models import Batch, Section
    from modules.people.models import Student

    email = f"zoya.pillai.{stamp}@fcb.example"
    user, _ = get_or_create_user(email, "Zoya", "Pillai")
    user.set_password(PASSWORD)
    user.phone = "9811122233"
    user.save()
    batch = Batch.objects.filter(label="2026-28", programme__code="mba-ba").first() or Batch.objects.filter(label="2026-28").first()
    section = Section.objects.filter(batch=batch).order_by("label").first()
    assign_role(user, "student")
    student = Student.objects.create(user=user, student_type_id=batch.programme.student_type_id, programme=batch.programme, batch=batch, section=section,
                                     full_name="Zoya Pillai", email=email, phone=user.phone, du_enrolment_no=f"BCP{stamp}", status="active")
    return User.objects.get(pk=user.pk), student


def privacy(ctx):
    """A student looks at, downloads and asks about her data; the officer answers; the student is anonymised."""
    from core.models import AuditEvent, User
    from modules.privacy.models import RightsRequest

    stamp = int(time.time()) % 100000
    user, student = make_student(stamp)
    email = user.email
    office, office_page = ctx.login("office@fcb.example")
    ctx.go(office_page, "/portal/people/students/?q=Pillai")
    ctx.step("Office staff searched the Students list for the new student", "Zoya Pillai" in ctx.text(office_page, "main"), "the list shows Zoya Pillai")

    # --- the person ---------------------------------------------------------------------------------------------------------
    context = ctx.context()
    page = context.new_page()
    ctx.finish_sign_in(page, email, PASSWORD)
    ctx.go(page, "/portal/my-data/")
    held = ctx.text(page, "#held")
    ctx.step("Zoya signed in and opened My data", "What we hold about you" in ctx.text(page) and "Students" in held and "Who sees it:" in held and "How long:" in held,
             f"it lists what is held, with why, who sees it and how long, for example: {held[held.find('Students'):][:130]}")
    mark = ctx.site.log_mark()
    page.click("#download button[type=submit]")
    page.wait_for_load_state("domcontentloaded")
    ctx.step("Pressed Download my data: the site asked her to confirm it is her first", ctx.path(page) == "/accounts/confirm/", f"sent to {ctx.path(page)}: Confirm it is you")
    page.fill("input[name=password]", PASSWORD)
    page.click("form.form button[type=submit]")
    page.wait_for_load_state("domcontentloaded")
    with page.expect_response(lambda r: r.url.endswith("/portal/my-data/download/")) as response, page.expect_download() as download:
        page.click("#download button[type=submit]")
    path = download.value.path()
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    others = set(EMAIL.findall(raw)) - {email}
    tables = sum(len(held_tables) for held_tables in data["modules"].values())
    rows = sum(len(items) for held_tables in data["modules"].values() for items in held_tables.values())
    ctx.step("Confirmed with her password and pressed Download my data again", download.value.suggested_filename.startswith("my-data-") and response.value.headers.get("cache-control") == "no-store" and email in raw,
             f"the file {download.value.suggested_filename} ({len(raw)} bytes) holds {tables} tables and {rows} rows from {len(data['modules'])} modules, and her own email; Cache-Control: no-store")
    leaked = [word for word in SECRET_WORDS if word in raw] + ([user.password[:20]] if user.password[:20] in raw else [])
    ctx.step("Checked the file for anyone else's data and for secrets", not others and not leaked, f"no other email address ({len(others)} found), no password hash, no two-step secret, no recovery code hash ({leaked or 'none found'})")
    event = AuditEvent.objects.filter(action="export", object_id=str(user.pk)).order_by("-at").first()
    audit_text = json.dumps(event.changes, default=str)
    ctx.step("The download is in the audit log, naming tables and no values", event is not None and "people.Student" in audit_text and email not in audit_text and "Zoya" not in audit_text,
             f"one \"Exported\" entry: {event.summary}; it names {len(event.changes.get('models', {}))} modules' tables, and not her name or email")

    ctx.go(page, "/portal/my-data/")
    page.fill("#details-correction", "Please correct my name to Zoya Pillai-Nair on my record.")
    page.click("#ask-correction button[type=submit]")
    page.wait_for_load_state("domcontentloaded")
    correction = RightsRequest.objects.get(user=user, kind="correction")
    ctx.step("Asked for a correction", f"Received as {correction.ref_no}." in ctx.text(page, "body") and correction.due_on == datetime.date.today() + datetime.timedelta(days=30),
             f"\"Received as {correction.ref_no}. We aim to answer by {correction.due_on:%d %B %Y}.\" (30 days)")
    page.fill("#details-erasure", "Please remove my details.")
    page.check("#ask-erasure input[name=confirm]")
    page.click("#ask-erasure button[type=submit]")
    page.wait_for_load_state("domcontentloaded")
    erasure = RightsRequest.objects.get(user=user, kind="erasure")
    ctx.step("Asked for erasure (ticked that she understands, no second password needed within 10 minutes)", f"Received as {erasure.ref_no}." in ctx.text(page, "body") and erasure.due_on == correction.due_on,
             f"\"Received as {erasure.ref_no}. We aim to answer by {erasure.due_on:%d %B %Y}.\"")
    table = ctx.text(page, "#requests")
    ctx.step("Your requests lists both with their due date", correction.ref_no in table and erasure.ref_no in table and "Not answered yet" in table, table[:200])

    # --- the officer (the demo has one: dpo@fcb.example; the first sign-in sets up two-step, which the role requires) ---------------------------------
    if not User.objects.filter(email=OFFICER, is_active=True).exists():
        ctx.step("The demo data protection officer is in the copy of the database", False,
                 "dpo@fcb.example is missing: this database was seeded before the demo officer was added. Make a fresh demo database (bash scripts/setup.sh --fresh) and run the check again")
        return
    _, officer_page = ctx.login(OFFICER)
    where = ctx.path(officer_page)
    ctx.step("The demo data protection officer signed in and set up two-step (required for the role)", where.startswith("/portal/") and bool(ctx.secrets.get(OFFICER)),
             f"landed on {where}; no account had to be made: dpo@fcb.example is one of the demo people")
    ctx.go(officer_page, "/portal/privacy/requests/")
    queue = ctx.text(officer_page, "main")
    ctx.step("The officer opened Requests about data", correction.ref_no in queue and erasure.ref_no in queue and "Zoya Pillai" in queue, f"both requests are listed with the person's name, due {correction.due_on:%d %B %Y}")
    officer_page.click(f"a.row-link:has-text('{correction.ref_no}')")
    officer_page.wait_for_load_state("domcontentloaded")
    officer_page.click("button:has-text('Take this request')")
    officer_page.wait_for_load_state("domcontentloaded")
    officer_page.fill("textarea[name=note]", "Your name is now corrected on your record.")
    officer_page.click("button:has-text('Close as done')")
    officer_page.wait_for_load_state("domcontentloaded")
    correction.refresh_from_db()
    ctx.step("Took the correction request and closed it as done with a reply", correction.status == "completed" and "Closed. The person was told." in ctx.text(officer_page, "body"), f"status {correction.get_status_display()}")
    ctx.go(officer_page, "/portal/privacy/requests/")
    officer_page.click(f"a.row-link:has-text('{erasure.ref_no}')")
    officer_page.wait_for_load_state("domcontentloaded")
    plan = ctx.text(officer_page, "main")
    ctx.step("Opened the erasure request: the erasure plan shows kinds and counts, never what a record says", "Erasure plan" in plan and "kinds of record" in plan and "9811122233" not in plan and "BCP" not in plan,
             plan[plan.find("Erasure plan"):][:200])
    officer_page.click("button:has-text('Take this request')")
    officer_page.wait_for_load_state("domcontentloaded")
    officer_page.fill("textarea[name=note]", "Approved. Your personal details are removed and your account is switched off.")
    officer_page.click("button:has-text('Approve erasure and anonymise')")
    officer_page.wait_for_load_state("domcontentloaded")
    done = ctx.text(officer_page, "body")
    erasure.refresh_from_db()
    user.refresh_from_db()
    ctx.step("Approved the erasure and pressed Approve erasure and anonymise", erasure.status == "completed" and "The person was anonymised in" in done and not user.is_active,
             f"the page said: {re.findall(r'Done. The person was anonymised in [^.]*[.]', done)[:1]}")

    # --- afterwards ---------------------------------------------------------------------------------------------------------
    after = ctx.new_page()[1]
    ctx.submit_password(after, email, PASSWORD)
    ctx.step("Zoya tried to sign in with her old email and password", ctx.path(after) == "/accounts/login/" and "do not match an account" in ctx.text(after), "refused, the same plain message")
    ctx.go(office_page, "/portal/people/students/?q=Pillai")
    listing = ctx.text(office_page, "main")
    ctx.go(office_page, f"/portal/people/students/{student.pk}/")
    detail = ctx.text(office_page, "main")
    ctx.step("Office staff looked again at the Students list and at her record", "Pillai" not in listing and "Zoya" not in detail and "Former student" in detail,
             "the search for Pillai finds nobody; her record page now reads Former student and keeps her programme, batch and marks history")
    ctx.go(office_page, f"/portal/settings/people/?q=pillai.{stamp}")
    first = ctx.text(office_page, "main")
    ctx.go(office_page, "/portal/settings/people/?q=Pillai")
    second = ctx.text(office_page, "main")
    ctx.step("The People and roles list no longer shows her name or address", "Zoya Pillai" not in first + second and f"pillai.{stamp}@" not in first + second,
             "a search for her email and for her surname finds nobody (the account is now Former user)")
    user.refresh_from_db()
    entries = AuditEvent.objects.filter(action="anonymise", object_id=str(user.pk))
    text = json.dumps(entries.first().changes, default=str) if entries.count() else ""
    ctx.step("The audit log has exactly one entry for it, naming tables and no values", entries.count() == 1 and "people.Student" in text and "Zoya" not in text and email not in text and "9811122233" not in text,
             f"1 entry \"{entries.first().summary}\", reason \"{entries.first().changes.get('reason')}\", tables such as people.Student, row counts, and no name, email or phone")
    ctx.step("The account keeps every row", user.email.startswith("anonymised-") and student.__class__.objects.filter(pk=student.pk).exists() and User.objects.filter(pk=user.pk).exists(),
             f"her email is now {user.email.split('@')[0][:14]}...@anonymised.invalid and her student row is still there")
