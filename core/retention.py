"""The retention schedule: how long each kind of personal data is kept, and the review that lists what has passed its time.

The schedule is data (`SCHEDULE`). Every declaration of personal data names one of its rules by key (core/modules.py: `PersonalData.retention`),
so the data inventory can say how long each table is kept. EVERY period below is a proposal: each carries a "To confirm" line for the
university and its lawyer. The office can change a period without code: set `FCB_RETENTION` in the settings, for example

    FCB_RETENTION = {"fees": {"years": 10}, "contact_details": {"days": 400}, "attendance": "permanent"}

NOTHING HERE ANONYMISES OR DELETES. The scheduled job `retention_review` only writes a dated `RetentionReview` row: per rule, how many
records are past their period and for which people (account ids only). The data protection officer reads it and decides. Anonymising a
person is a separate, deliberate act (core/personal_data.py).

How a period is counted (`kind`): `years` counts from a date column named by the declaration (`PersonalData.clock`: the record's own date,
the day a case closed, the year the batch ends); `days_after_off` counts from the day the person's account was switched off;
`permanent` and `outside` (not in the database, for example the server logs) are never listed.
"""
import datetime
import logging
from dataclasses import dataclass, replace

from django.conf import settings
from django.db import models
from django.utils import timezone

from . import audit
from .personal_validate import resolve

logger = logging.getLogger("fcb.retention")
REVIEW_EVERY_DAYS = 30


@dataclass(frozen=True)
class Rule:
    """One line of the schedule. `kind` is "permanent", "years", "days_after_off" or "outside"; `amount` counts years or days."""

    key: str
    description: str
    kind: str
    amount: int
    counted_from: str
    legal_note: str
    confirm: str

    @property
    def period(self):
        """The period in plain words."""
        if self.kind == "permanent":
            return "Permanent"
        if self.kind == "days_after_off":
            return f"While the account is active, plus {self.amount} days"
        unit = "year" if self.kind == "years" and self.amount == 1 else "years" if self.kind == "years" else "days"
        return f"{self.amount} {unit} {self.counted_from}".strip()


SCHEDULE = {rule.key: rule for rule in [
    Rule("academic_record", "Student academic record: enrolment, marks, results, status history, issued documents and the PhD journey", "permanent", 0, "",
          "A university keeps results and degree records so that it can verify them for life. University of Delhi and UGC record rules apply.",
          "That the University of Delhi's own record rules set no different period, and whether 'permanent' also covers the personal fields of the record."),
    Rule("attendance", "Attendance records and leave requests", "years", 5, "after the batch ends",
          "No law found that fixes this. Five years is a working period for disputes about exam eligibility.",
          "The period, and whether the University of Delhi sets one."),
    Rule("fees", "Fee and exam form records", "years", 8, "after the record was made",
          "Eight years is a common period for financial records in India (the Companies Act 2013, section 128, uses it for company books). Audit rules of the university decide.",
          "The period, with the university's finance and audit office."),
    Rule("grievance", "Grievance records and the messages in them", "years", 5, "after the case was closed",
          "No law found that fixes this. Conduct and harassment cases may need a longer period under the university's own rules.",
          "The period, and whether conduct cases are kept longer."),
    Rule("research_ethics", "Research ethics applications and their documents", "years", 10, "after the decision",
          "Research record rules (ICMR guidance, journal practice) ask for research records to be kept for years. Ten is a cautious working period.",
          "The period, with the ethics committee."),
    Rule("profile_answers", "Profile answers that are not part of the academic record (family, address, blood group)", "years", 1, "after the batch ends",
          "Kept while the person studies, then one year for questions about the record.", "The period."),
    Rule("restricted_fields", "Restricted answers: category, disability, Aadhaar and bank details", "years", 1, "after the batch ends",
          "These are the most sensitive answers. The shorter the better; scholarships or reservation audits may need them longer.",
          "The period, and whether any audit needs the category or disability answer after the course."),
    Rule("contact_details", "Contact details: email address and phone number", "days_after_off", 365, "",
          "Kept while the account is active, then a year so the office can answer questions about the record.", "The period."),
    Rule("notifications", "Portal notifications and notice read receipts", "years", 2, "after they were sent",
          "Short-lived messages. Acknowledgements of a required notice may be needed as evidence for a limited time.", "The period."),
    Rule("account_security", "Account security records: recovery codes, passkeys, two-step and email change requests, role history", "days_after_off", 365, "",
          "Needed to show who could sign in and what they could do, for a limited time after the account closes.", "The period."),
    Rule("invitations", "Sign-in link invitations", "years", 1, "after they were requested",
          "Operational records of the account set-up.", "The period."),
    Rule("operational_requests", "Service desk requests, elective choices, hall bookings and event reports", "years", 3, "after the request was made",
          "Operational records. Issued documents are not here: they are part of the permanent academic record.", "The period."),
    Rule("staff_directory", "Faculty and staff directory records (name, designation, public profile)", "days_after_off", 365, "",
          "The public directory is kept while the person is on the staff. Older members may be listed as emeritus or alumni by choice.",
          "The period, and who decides when a former member leaves the directory."),
    Rule("server_logs", "Server and access logs (outside the database)", "outside", 200, "",
          "Kept 200 days in the server journal. The CERT-In Directions of 28 April 2022 ask for 180 days.",
          "Whether the DPDP Rules ask for one year of logs."),
    Rule("consent_records", "Consent records and acknowledgements of the privacy notice, with the notice version", "years", 5, "after the consent was withdrawn",
          "The university must be able to show what a person agreed to and which notice they saw if a complaint arrives.",
          "The period. An acknowledgement of the notice is never withdrawn, so it is not listed while the person's account is active."),
    Rule("rights_requests", "Requests about personal data (access, correction, erasure, complaints) and nominations", "years", 5, "after the request was closed",
          "The record that the university answered in time, and what it decided. Kept until any complaint to the Data Protection Board or appeal has ended "
          "", "The period."),
    Rule("audit_log", "The audit log: who did what and when", "permanent", 0, "",
          "Append only by design, so the history cannot be changed quietly. Kept to meet legal duties and to defend claims.",
          "That keeping the audit log as it is falls under the legitimate use of complying with law (DPDP Act section 7), and for how long."),
]}


# --- the schedule in force (the shipped one with the office's changes) -------------------------------------------------------------------

def _unit(rule):
    """The unit a change to this rule is written in: years for a rule counted in years (or kept forever), days for the others."""
    return "years" if rule.kind in ("years", "permanent") else "days"


def _sound(rule, change):
    """True when `change` is 'permanent' or {unit: a whole number above 0}, with the unit that suits the rule."""
    if change == "permanent":
        return True
    unit = _unit(rule)
    return isinstance(change, dict) and set(change) == {unit} and type(change[unit]) is int and change[unit] > 0


def overrides_problems():
    """Sentences about anything wrong in `FCB_RETENTION` (an unknown rule, a period of the wrong kind). Empty when it is sound."""
    found = []
    for key, change in (getattr(settings, "FCB_RETENTION", None) or {}).items():
        rule = SCHEDULE.get(key)
        if rule is None:
            found.append(f"FCB_RETENTION names {key!r}, which is not a rule in core/retention.py")
        elif not _sound(rule, change):
            found.append(f"FCB_RETENTION[{key!r}] must be 'permanent' or {{'{_unit(rule)}': a whole number above 0}}")
    return found


def rules():
    """The schedule in force: {key: Rule}. The shipped periods, with the office's changes from `FCB_RETENTION` applied.

    A change is 'permanent', or {"years": n} for a rule counted in years (or one now kept for ever, which then gets a period), or {"days": n} for a rule counted
    in days. A wrong change is ignored and named by `overrides_problems`, so a typo in the settings cannot stop the review."""
    found = dict(SCHEDULE)
    problems = overrides_problems()
    if problems:
        logger.warning("FCB_RETENTION is ignored where it is wrong: %s", "; ".join(problems))
    for key, change in (getattr(settings, "FCB_RETENTION", None) or {}).items():
        rule = SCHEDULE.get(key)
        if rule is None or not _sound(rule, change):
            continue
        if change == "permanent":
            found[key] = replace(rule, kind="permanent", amount=0, counted_from="")
        elif rule.kind == "permanent":  # a period where there was none: counted from the record's own date
            found[key] = replace(rule, kind="years", amount=change["years"], counted_from="after the record was made")
        else:
            found[key] = replace(rule, amount=change[_unit(rule)])
    return found


# --- which rows are past their period ----------------------------------------------------------------------------------------------------

def _years_ago(today, years):
    try:
        return today.replace(year=today.year - years)
    except ValueError:  # 29 February
        return today.replace(year=today.year - years, day=28)


def due_rows(declaration, rule, today):
    """The person's rows of one declared table that are past `rule`'s period on `today`, as a queryset (None when the rule never lists rows).

    "years": the declared clock column is older than the cutoff (a year column, such as the batch's end year, counts whole calendar years).
    "days_after_off": the person's account has been switched off, and not switched on again, for longer than the period."""
    from .models import Offboarding
    from .personal_engine import model_of, narrow

    model = model_of(declaration.model)
    if rule.kind == "years":
        cutoff = _years_ago(today, rule.amount)
        field = resolve(model, declaration.clock)
        if isinstance(field, models.DateTimeField):
            value = timezone.make_aware(datetime.datetime.combine(cutoff, datetime.time.min))
        elif isinstance(field, models.DateField):
            value = cutoff
        else:
            value = today.year - rule.amount  # a year column: due once the whole calendar year (and the years after it) are over
        return narrow(model._base_manager.filter(**{f"{declaration.clock}__lt": value}), declaration)
    if rule.kind == "days_after_off":
        limit = timezone.make_aware(datetime.datetime.combine(today - datetime.timedelta(days=rule.amount), datetime.time.min))
        off = Offboarding.objects.filter(done_at__lt=limit, cancelled_at__isnull=True, reactivated_at__isnull=True, user__is_active=False)
        return narrow(model._base_manager.filter(**{f"{declaration.person}__in": off.values("user_id")}), declaration)
    return None


def compute(today=None):
    """What is past its period today: {rule key: {"title", "records", "people" (sorted account ids), "by_model" ({"app.Model": rows})}}.
    Only rules with something due appear. Reads the declarations of every module. Changes nothing."""
    from .personal_data import declarations

    today = today or timezone.localdate()
    schedule = rules()
    results = {}
    for _, item in declarations():
        rule = schedule[item.retention]
        rows = due_rows(item, rule, today)
        count = rows.count() if rows is not None else 0
        if not count:
            continue
        entry = results.setdefault(rule.key, {"title": rule.description, "records": 0, "people": set(), "by_model": {}})
        entry["by_model"][item.model] = max(entry["by_model"].get(item.model, 0), count)  # one table declared twice is not counted twice
        entry["people"].update(pk for pk in rows.values_list(item.person, flat=True).distinct() if pk is not None)
    for entry in results.values():
        entry["records"] = sum(entry["by_model"].values())
        entry["people"] = sorted(entry["people"])
    return dict(sorted(results.items()))


def report_text(results, today=None):
    """The review as plain text, for the `retention_report` command and the job log. People are shown as account ids, never names."""
    today = today or timezone.localdate()
    if not results:
        return f"Retention review for {today:%d %B %Y}: nothing is past its period."
    lines = [f"Retention review for {today:%d %B %Y}. Nothing has been changed. The data protection officer decides what to do.", ""]
    schedule = rules()
    for key, entry in results.items():
        lines.append(f"{schedule[key].description} ({schedule[key].period}): {entry['records']} records, {len(entry['people'])} people")
        lines += [f"    {label}: {count}" for label, count in sorted(entry["by_model"].items())]
        lines.append("    people (account ids): " + (", ".join(str(pk) for pk in entry["people"][:50]) + (" ..." if len(entry["people"]) > 50 else "")))
    return "\n".join(lines)


def record_review(today=None, by=None):
    """Compute the review and save it as a dated `RetentionReview` row. Returns the row. Anonymises and deletes nothing.

    Writes one audit entry ("Retention review recorded") with the counts per rule; no names and no ids of people go into it."""
    from .models import RetentionReview

    today = today or timezone.localdate()
    results = compute(today)
    people = {pk for entry in results.values() for pk in entry["people"]}
    row = RetentionReview.objects.create(
        reviewed_on=today, results=results, schedule={key: rule.period for key, rule in rules().items()},
        total_records=sum(entry["records"] for entry in results.values()), total_people=len(people))
    audit.log("retention_review", row, summary=f"Retention review recorded: {row.total_records} records past their period", actor=by,
              changes={"rules": {key: entry["records"] for key, entry in results.items()}, "people": len(people)})
    return row


def retention_review(today=None):
    """Scheduled job (run by `manage.py run_jobs`): record a retention review when the last one is older than `REVIEW_EVERY_DAYS`.

    Does NOT anonymise or delete anything: it only lists, for the data protection officer. Returns a short text for the job log."""
    from .models import RetentionReview

    today = today or timezone.localdate()
    last = RetentionReview.objects.order_by("-reviewed_on").values_list("reviewed_on", flat=True).first()
    if last is not None and (today - last).days < REVIEW_EVERY_DAYS:
        return f"last review {last:%d %b %Y}, not due yet"
    row = record_review(today)
    return f"review recorded: {row.total_records} records, {row.total_people} people past their period (nothing changed)"
