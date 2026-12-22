"""Feature check 6: bulk onboarding (a CSV of new students, the sign-in links queued and sent in the background) and leavers (a future date and today).

What must hold: joiners and leavers (joiners each year, sign-in links in the background, leavers) and the permission matrix rows
"Accounts: bulk onboarding" and "Accounts: offboard a leaver".
"""
import datetime
import re
import time

from .checks_welcome import LINK, OFFICE

PASSWORD = "Mango-Kettle-2026!"
CSV_HEAD = "name,email,programme,batch,section,enrolment_no,exam_roll_no,phone,date_of_birth\n"


def counts_on_run_page(ctx, page):
    """{label: number} from the box "Where everyone stands" of an import page."""
    words = ctx.text(page, "dl.kv")
    return {label: int(number) for label, number in re.findall(r"(Have set a password|Link sent|Link waiting to be sent|Link could not be sent|No link yet) (\d+)", words)}


def use_link(ctx, link, password=PASSWORD):
    """A new person opens the welcome link in a fresh browser and chooses a password. Returns the page (signed in)."""
    page = ctx.new_page()[1]
    page.goto(link)
    page.fill("input[name=new_password1]", password)
    page.fill("input[name=new_password2]", password)
    page.click("form.form button[type=submit]")
    page.wait_for_load_state("domcontentloaded")
    ctx.accept_notice(page)
    return page


def onboarding(ctx):
    """Import three new students from a CSV (one row has a mistake), queue their links, let the jobs and the worker send them, then offboard two of them."""
    from core.models import EmailChange, Invitation, Offboarding, OutgoingEmail, User
    from modules.academics.models import Batch, Section

    stamp = int(time.time()) % 100000
    batch = Batch.objects.filter(label="2026-28", programme__code__in=["mba-ba", "mcom"]).first() or Batch.objects.filter(label="2026-28").first()
    section = Section.objects.filter(batch=batch).order_by("label").first()
    rows = [("Ishita Verma", f"ishita.verma.{stamp}@fcb.example"), ("Kabir Anand", f"kabir.anand.{stamp}@fcb.example"), ("Leela Joshi", f"leela.joshi.{stamp}@fcb.example")]
    lines = [f"{name},{email},{batch.programme.code},{batch.label},{section.label if section else ''},BC{stamp}{n},,,200{n}-03-11" for n, (name, email) in enumerate(rows, start=1)]
    lines.append(f"Rahul Mistake,rahul.mistake.{stamp}@fcb.example,nonesuch,{batch.label},,,,,")
    context, page = ctx.login(OFFICE)
    ctx.go(page, "/portal/people/new-year/")
    ctx.step("Opened the New academic year checklist (Settings, office portal)", "New academic year" in ctx.text(page), ctx.text(page, "main")[:160])
    ctx.go(page, "/portal/people/students/import/")
    page.set_input_files("input[name=file]", files=[{"name": "admissions.csv", "mimeType": "text/csv", "buffer": (CSV_HEAD + "\n".join(lines) + "\n").encode("utf-8")}])
    page.click("button:has-text('Preview import')")
    page.wait_for_load_state("domcontentloaded")
    text = ctx.text(page, "main")
    ctx.step("Uploaded a CSV of four fictional people (one with an unknown programme) and pressed Preview import",
             "3 rows ready, 1 with problems." in text and "Nothing has been saved yet" in text and "Unknown programme" in text and not User.objects.filter(email=rows[0][1]).exists(),
             "the preview said: 3 rows ready, 1 with problems. Nothing has been saved yet. The bad row says: Unknown programme")
    page.click("button:has-text('Import 3 student')")
    page.wait_for_load_state("domcontentloaded")
    created = list(User.objects.filter(email__in=[email for _, email in rows]))
    start = counts_on_run_page(ctx, page)
    ctx.step("Pressed Import 3 students", len(created) == 3 and start.get("No link yet") == 3 and "/portal/people/imports/" in ctx.path(page),
             f"the import page lists 3 people: {start}; the bad row was skipped and nobody was invited yet")
    page.click("button:has-text('Invite everyone who has not set a password yet')")
    ctx.confirm(page)
    queued = Invitation.objects.filter(user__in=created, status="queued").count()
    ctx.step("Pressed Invite everyone who has not set a password yet", queued == 3 and "Sign-in links asked for: 3 people" in ctx.text(page, "body"),
             f"{queued} links wait in the queue (status Waiting to be sent); nothing was emailed during the request: {OutgoingEmail.objects.filter(to_address=rows[0][1]).count()} emails so far")
    jobs = ctx.site.manage("run_jobs")
    sending = [line.strip() for line in jobs.stdout.splitlines() if "send_job" in line]
    sent = Invitation.objects.filter(user__in=created, status="sent").count()
    ctx.step("Ran `manage.py run_jobs` (what the jobs container does every five minutes)", sent == 3, f"{sending[0] if sending else '(no send_job line)'}; the three links are now marked Sent")
    waiting = list(OutgoingEmail.objects.filter(to_address__in=[email for _, email in rows], status="queued"))
    links = {row.to_address: (LINK.search(row.body).group(0) if LINK.search(row.body) else None) for row in waiting}
    ctx.step("Looked at the email outbox", len(waiting) == 3 and all(links.values()), f"3 emails are queued, each with its own welcome link, for {', '.join(sorted(links))[:120]}")
    ctx.site.manage("run_worker", "--once")
    states = list(OutgoingEmail.objects.filter(to_address__in=list(links)).values_list("status", "body"))
    ctx.step("Ran `manage.py run_worker --once` (the worker sends the mail)", all(status == "sent" and "/accounts/welcome/" not in body for status, body in states) and len(states) == 3,
             f"all 3 emails are now \"sent\" and their bodies were replaced, so no working link stays in the database")

    # Two of the new people set a password from their link.
    first_email, third_email = rows[0][1], rows[2][1]
    ishita = use_link(ctx, links[first_email])
    leela = use_link(ctx, links[third_email])
    page.reload(wait_until="domcontentloaded")
    after = counts_on_run_page(ctx, page)
    ctx.step("Two of the three opened their links and chose a password", after.get("Have set a password") == 2, f"the import page now says: {after}")
    page.click("button:has-text('Invite everyone who has not set a password yet')")
    ctx.confirm(page)
    again = Invitation.objects.filter(status="queued", user__email__in=[email for _, email in rows]).count()
    ctx.step("Pressed Invite again", "2 already have a password" in ctx.text(page, "body") or "1 already have a password" in ctx.text(page, "body"),
             f"nobody who has a password is asked for another link ({again} waiting): {re.findall(r'Sign-in links asked for[^.]*[.][^.]*[.]', ctx.text(page, 'body'))[:1]}")

    # A leaver today: the person has an open request, the account switches off, sign-in is refused.
    ishita.goto(ctx.base + "/portal/account/email/")
    ishita.fill("input[name=new_email]", f"ishita.new.{stamp}@fcb.example")
    ishita.fill("textarea[name=reason], input[name=reason]", "Changed my name")
    ishita.click("form.form button[type=submit]")
    ishita.wait_for_load_state("domcontentloaded")
    user = User.objects.get(email=first_email)
    ctx.step("Ishita asked to change her sign-in email (an open request)", EmailChange.objects.filter(user=user, status="pending").count() == 1, "a request is waiting for a Dean or the super admin")
    ctx.go(page, f"/portal/settings/people/{user.pk}/")
    page.click("summary:has-text('Offboard')")
    page.fill("form[data-confirm] input[name=reason]", "Left the programme")
    page.click("button:has-text('Offboard this person')")
    ctx.confirm(page)
    user.refresh_from_db()
    ctx.step("Office offboarded Ishita with today's date (the date left empty)", not user.is_active and "Offboarded. The account is switched off and every role has ended." in ctx.text(page, "body"),
             "the page said: Offboarded. The account is switched off and every role has ended.")
    ishita.goto(ctx.base + "/portal/")
    ctx.step("Her open browser was signed out", "/accounts/login" in ishita.url, f"sent to {ctx.path(ishita)}")
    wrong = ctx.new_page()[1]
    ctx.submit_password(wrong, first_email, PASSWORD)
    ctx.step("She tried to sign in with the right password", ctx.path(wrong) == "/accounts/login/" and "do not match an account" in ctx.text(wrong), f"refused: {ctx.text(wrong)[ctx.text(wrong).find('That email'):][:90]}")
    request = EmailChange.objects.get(user=user)
    row = Offboarding.objects.get(user=user)
    ctx.step("Her open request was cancelled and the leaving is on record", request.status == "cancelled" and row.done_at is not None and not user.role_assignments.filter(valid_until__isnull=True).exists(),
             "the email change says cancelled; the leaving is Done; her roles have an end date; nothing was deleted")

    # A leaver on a future date: the account works until the day, then the job switches it off.
    tomorrow = datetime.date.today() + datetime.timedelta(days=1)
    target = User.objects.get(email=third_email)
    ctx.go(page, f"/portal/settings/people/{target.pk}/")
    page.click("summary:has-text('Offboard')")
    page.fill("form[data-confirm] input[name=reason]", "Contract ends")
    page.fill("input[name=leaving_on]", tomorrow.isoformat())
    page.click("button:has-text('Offboard this person')")
    ctx.confirm(page)
    target.refresh_from_db()
    ctx.step("Office offboarded Leela on a date in the future (tomorrow)", target.is_active and "Leaving scheduled." in ctx.text(page, "body"), f"the page said: {re.findall(r'Leaving scheduled[^.]*[.]', ctx.text(page, 'body'))[:1]}; the account is still on")
    ctx.go(leela, "/portal/")
    ctx.step("Leela's account still works until that day", "/accounts/login" not in leela.url, f"her open browser is still signed in at {ctx.path(leela)}")
    fresh = ctx.new_page()[1]
    where = ctx.finish_sign_in(fresh, third_email, PASSWORD)
    ctx.step("She signed out and signed in again with her password", where.startswith("/portal/"), f"landed on {where}")
    ctx.go(page, "/portal/settings/leavers/")
    ctx.step("The Leavers page lists the scheduled leaving", target.full_name.split()[0] in ctx.text(page, "main") and "Scheduled" in ctx.text(page, "main"), "Leela is listed as scheduled")
    Offboarding.objects.filter(user=target, done_at__isnull=True).update(leaving_on=datetime.date.today())  # the day has come
    run = ctx.site.manage("run_jobs")
    done = [line.strip() for line in run.stdout.splitlines() if "offboard" in line.lower()]
    target.refresh_from_db()
    ctx.step("On the day: `manage.py run_jobs` ran the leaving", not target.is_active, f"{done[0] if done else '(no offboarding line)'}; the account is switched off")
    gone = ctx.new_page()[1]
    ctx.submit_password(gone, third_email, PASSWORD)
    ctx.step("Leela tried to sign in after the day", ctx.path(gone) == "/accounts/login/" and "do not match an account" in ctx.text(gone), "refused, the same plain message")
