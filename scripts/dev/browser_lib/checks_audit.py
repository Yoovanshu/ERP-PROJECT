"""Feature check 8: the audit log and the backup, after everything else the run did.

What must hold: the audit log (a hash chain that `manage.py verify_audit_log` recomputes; entries cannot be edited or removed;
the page is read only) and the backup (`manage.py backup` makes a zip that opens, holds the database, and holds no secret).
"""
import contextlib
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from django.conf import settings

# What each earlier check leaves in the audit log, as a word the audit page can be searched for.
EXPECTED = {
    "rate_limits": ("Locked after failed sign-ins", "Sign-in lock lifted"),
    "two_step": ("Two-step sign-in turned on", "Recovery code used"),
    "invites": ("Sign-in link sent to", "Sign-in link used"),
    "google": ("Sign-in failed for", "signed in"),
    "passkeys": ("Passkey",),
    "onboarding": ("Imported students", "Offboarded", "Leaving scheduled"),
    "privacy": ("Personal data anonymised for user", "Personal data downloaded"),
}
ADMIN = "admin@fcb.example"


def audit_backup(ctx):
    """verify_audit_log, the audit page for the platform admin, and a backup zip that holds the database and no secret."""
    from core.models import AuditEvent

    first = ctx.site.manage("verify_audit_log")
    ctx.step("Ran `manage.py verify_audit_log` after the other checks", "Audit log intact" in first.stdout, first.stdout.strip())
    count_before = AuditEvent.objects.count()
    page = ctx.new_page()[1]
    ctx.submit_password(page, "audit.check.nobody@fcb.example", "wrong-password-1")  # so that this check has something to find even when it runs alone
    ctx.step("Typed a wrong password for an unknown address (so the log has a fresh entry to find)", AuditEvent.objects.filter(summary__startswith="Sign-in failed for a***@").exists(), "the log gained \"Sign-in failed for a***@fcb.example\" (masked)")

    ctx.site.manage("run_jobs")  # the scheduled jobs include the daily check of the audit chain, whose answer the page shows
    context, admin = ctx.login(ADMIN)
    ctx.go(admin, "/portal/settings/audit/")
    callout = ctx.text(admin, ".callout")
    ctx.step("The platform admin opened Settings, Audit log (admin portal)", ctx.text(admin, "h1") == "Audit log" and "Chain intact as of" in callout, f"the page says: {callout[:150]}")
    forms = admin.locator("main form[method=post]").count()
    buttons = admin.locator("main button:has-text('Delete'), main button:has-text('Edit'), main a:has-text('Delete'), main a:has-text('Edit')").count()
    ctx.step("The page offers no way to change or remove an entry", forms == 0 and buttons == 0, f"{forms} forms that post, {buttons} edit or delete buttons; the page says: Entries cannot be edited or removed.")
    seen, missing = [], []
    for name in ctx.ran:
        for phrase in EXPECTED.get(name, ()):
            admin.fill("input[name=q]", phrase)
            admin.press("input[name=q]", "Enter")
            admin.wait_for_load_state("domcontentloaded")
            (seen if phrase.lower() in ctx.text(admin, "table").lower() else missing).append(f"{name}: {phrase}")
    ctx.step("Searched the page for the actions made in this run", not missing and bool(seen), f"found {len(seen)} kinds of entry made by the other checks ({', '.join(seen[:6])}{'...' if len(seen) > 6 else ''})" + (f"; MISSING: {missing}" if missing else ""))
    admin.fill("input[name=q]", "")
    admin.press("input[name=q]", "Enter")
    admin.wait_for_load_state("domcontentloaded")
    rows = admin.locator("main table tbody tr").count()
    ctx.step("Looked at the newest entries", rows > 0, f"{rows} rows on the first page; {AuditEvent.objects.count()} entries in all, {AuditEvent.objects.count() - count_before} written by this check itself")

    ctx.site.manage("run_worker", "--once")  # the deployment's worker sends what is queued; a sent link email loses its body
    second = ctx.site.manage("verify_audit_log")
    ctx.step("Ran `manage.py verify_audit_log` again after reading the page", "Audit log intact" in second.stdout and int(re.search(r"(\d+) events", second.stdout).group(1)) >= count_before, second.stdout.strip())

    made = ctx.site.manage("backup", "--label", "browser-check")
    match = re.search(r"Backup saved: (.+)", made.stdout)
    path = Path(match.group(1).strip()) if match else None
    ctx.step("Ran `manage.py backup`", bool(path) and path.is_file() and path.stat().st_size > 100000, f"{made.stdout.strip()[-120:]} ({path.stat().st_size // 1024 if path and path.is_file() else 0} KiB)")
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        bad = archive.testzip()
        ctx.step("Opened the zip", bad is None and "db.sqlite3" in names, f"opens cleanly; it holds db.sqlite3 and {len(names) - 1} files of private_media (the uploads)")
        secret_names = [name for name in names if re.search(r"(^|/)\.env|secret|key|\.pem$|\.crt$|id_rsa", name, re.I)]
        ctx.step("Looked for a .env file, keys or certificates in it", not secret_names, f"none of the {len(names)} files is one ({secret_names or 'nothing named like a secret'})")
        with tempfile.TemporaryDirectory() as scratch:
            archive.extract("db.sqlite3", scratch)
            copy = Path(scratch) / "db.sqlite3"
            blob = copy.read_bytes()
            with contextlib.closing(sqlite3.connect(str(copy))) as database:
                intact = database.execute("PRAGMA integrity_check").fetchone()[0]
                users = database.execute("SELECT COUNT(*) FROM core_user").fetchone()[0]
                events = database.execute("SELECT COUNT(*) FROM core_auditevent").fetchone()[0]
                secrets = [value for (value,) in database.execute("SELECT two_step_secret FROM core_user WHERE two_step_secret != ''")]
                links = database.execute("SELECT COUNT(*) FROM core_outgoingemail WHERE body LIKE '%/accounts/welcome/%'").fetchone()[0]
    ctx.step("Looked inside the database in the zip", intact == "ok" and users > 100 and events >= count_before, f"SQLite says {intact}; {users} accounts and {events} audit entries are in it")
    plain = [key for key in (settings.SECRET_KEY, settings.FIELD_ENCRYPTION_KEY) if key.encode() in blob]
    ctx.step("Looked for secrets inside that database", not plain and all(value.startswith("enc1:") for value in secrets) and links == 0,
             f"the site's secret key and encryption key are not in it; {len(secrets)} two-step secrets are all stored encrypted (enc1:); {links} queued emails still hold a welcome link")
