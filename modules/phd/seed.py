"""Demo doctoral data: research profiles and milestones for the demo PhD students, plus four
senior demo scholars so the public page has seminars and vivas. Every scholar is fictional
(is_demo=True) and supervised by demo faculty only, never by real department members.

Dr. Meera Iyer (faculty persona) supervises Rohan Verma (PhD persona) and is the PhD coordinator.
"""
import datetime
import random

from django.utils import timezone

from core.services import assign_role

from . import services
from .models import Milestone, PhDScholar, Supervision

# name (existing demo student) -> research area, tentative title, supervisor (demo faculty full name)
TOPICS = {
    "Rohan Verma": ("Financial inclusion", "Financial literacy and retirement saving among gig workers in Delhi", "Meera Iyer"),
    "Aisha Bansal": ("Sustainable finance", "Board diversity and ESG disclosure in listed Indian firms", "Meera Iyer"),
    "Gauri Jain": ("Corporate finance", "Promoter pledging and firm value in Indian mid-cap companies", "Meera Iyer"),
    "Ananya Kaur": ("Accounting", "Expected credit loss provisioning under Ind AS 109 in Indian banks", "Kavya Menon"),
    "Arjun Yadav": ("Marketing", "Vernacular content and brand trust on Indian social commerce platforms", "Priya Natarajan"),
    "Gauri Dhillon": ("Human resources", "Hybrid work and the careers of women managers in Indian IT firms", "Ishita Chawla"),
    "Laksh Dhillon": ("International business", "Production-linked incentives and export competitiveness of Indian electronics firms", "Farhan Siddiqui"),
    "Tara Nair": ("Behavioural finance", "Herding among retail investors in Indian equity derivatives", "Aditya Khurana"),
    "Unnati Kapoor": ("Taxation", "GST compliance costs for micro and small enterprises in Delhi", "Sameer Kulkarni"),
    "Veer Singh": ("Fintech", "Trust and adoption of UPI credit lines among small merchants", "Radhika Saxena"),
    "Vihaan Joshi": ("Operations", "Last-mile delivery costs in India's quick commerce", "Vikram Sood"),
}

# senior demo scholars: name, intake year, area, title, supervisor, what is happening
SENIORS = [
    ("Ira Chatterjee", 2020, "Banking", "Monetary policy transmission to lending rates of small finance banks", "Aditya Khurana", "seminar"),
    ("Siddharth Rao", 2021, "Sustainable finance", "Green bonds and the cost of capital for Indian firms", "Meera Iyer", "viva"),
    ("Farah Naqvi", 2020, "Development finance", "Microfinance, women's agency and household consumption in eastern Uttar Pradesh", "Rahul Bhandari", "awarded"),
    ("Manpreet Gill", 2021, "Market microstructure", "Algorithmic trading and liquidity in Indian equity markets", "Vikram Sood", "submitted"),
]
VENUE = "Committee Room, Department of Commerce"
# 31 July 2026 reports still with the scholar (overdue) or with the supervisor (waiting)
OVERDUE = {"Veer Singh", "Unnati Kapoor"}
WAITING = {"Rohan Verma", "Laksh Dhillon", "Vihaan Joshi"}
PROPOSAL_PENDING = {"Arjun Yadav", "Gauri Dhillon", "Unnati Kapoor"}


def _at(day, hour=11, minute=0):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour, minute)))


def _done(scholar, kind, day, title="", public=False, venue=""):
    return Milestone.objects.create(scholar=scholar, kind=kind, title=title, due_on=day, scheduled_at=_at(day) if kind not in ("coursework", "progress_report") else None,
                                    status="completed", signed_off_at=_at(day, 16), submitted_at=_at(day - datetime.timedelta(days=3), 18) if kind == "progress_report" else None,
                                    supervisor_signed_off=kind == "progress_report", is_public=public, venue_name=venue)


def _reports(scholar, dues, name, today):
    for due in dues:
        if due > today:
            continue
        last = due == dues[-1]
        if last and name in OVERDUE:
            Milestone.objects.create(scholar=scholar, kind="progress_report", title="Six-monthly progress report", due_on=due, status="upcoming")
        elif last and name in WAITING:
            Milestone.objects.create(scholar=scholar, kind="progress_report", title="Six-monthly progress report", due_on=due, status="submitted",
                                     submitted_at=_at(due - datetime.timedelta(days=2), 19),
                                     notes="Finished the pilot survey and the first draft of the literature review.")
        else:
            _done(scholar, "progress_report", due, "Six-monthly progress report")


def seed_policy():
    """The approval chain for the award of a PhD: one step, the Dean. Never overwrites a step the Dean already edited.

    The data migration `phd.0004` makes the same chain on every database. This is for tests, and for `seed_reference` (safe in
    production). Returns True if it made a step.
    """
    from core.models import ApprovalPolicy, ApprovalStep

    policy, _ = ApprovalPolicy.objects.get_or_create(
        key="phd-award", defaults={"name": "Award of a PhD", "description": "The PhD coordinator records the viva; the Dean approves the award."})
    if policy.steps.exists():
        return False
    ApprovalStep.objects.create(policy=policy, order=1, label="Dean", role_id="dean", scope="any")
    return True


def seed_demo(ctx):
    seed_policy()
    if PhDScholar.objects.exists():
        return "Scholars already present"
    from core.models import User
    from modules.academics.models import Batch, Programme, Section
    from modules.people.models import Faculty, Student
    from modules.people.seed import _make_student

    rng = random.Random(1967)
    today = timezone.localdate()
    faculty = {f.full_name: f for f in Faculty.objects.filter(is_demo=True)}
    meera = faculty["Meera Iyer"]
    if meera.user_id:
        assign_role(meera.user, "phd_coordinator")

    made = 0
    for student in Student.objects.filter(programme__code="phd").select_related("batch", "section"):
        area, title, supervisor = TOPICS.get(student.full_name, ("Commerce", "", "Meera Iyer"))
        intake = student.batch.intake_year
        registered = datetime.date(intake + 1, 2, 10)
        scholar = PhDScholar.objects.create(student=student, registration_date=registered, research_area=area, tentative_title=title,
                                            fellowship=rng.choice(["jrf", "jrf", "non_net", "none"]), stage="research", is_demo=True,
                                            coursework_phase=f"{student.section.label} ({student.batch.label})" if student.section_id else "")
        Supervision.objects.create(scholar=scholar, faculty=faculty[supervisor], role="supervisor")
        _done(scholar, "coursework", datetime.date(intake + 1, 1, 20), "Coursework (12 credits)")
        if student.full_name in PROPOSAL_PENDING:
            Milestone.objects.create(scholar=scholar, kind="proposal", title="Research proposal before the DRC", status="scheduled",
                                     due_on=datetime.date(2026, 10, 14), scheduled_at=_at(datetime.date(2026, 10, 14)), venue_name=VENUE)
        else:
            _done(scholar, "proposal", datetime.date(intake + 1, 4, 20), "Research proposal approved by the DRC", venue=VENUE)
        dues = [datetime.date(y, m, 31) for y in range(intake + 1, today.year + 1) for m in (1, 7)]
        dues = [d for d in dues if d > registered]
        _reports(scholar, dues, student.full_name, today)
        made += 1

    # Rohan has his Research Advisory Committee meeting coming up.
    rohan = PhDScholar.objects.filter(student__full_name="Rohan Verma").first()
    if rohan:
        Milestone.objects.create(scholar=rohan, kind="rac", title="Research Advisory Committee meeting", status="scheduled",
                                 due_on=today + datetime.timedelta(days=22), scheduled_at=_at(today + datetime.timedelta(days=22), 11, 30), venue_name=VENUE)

    # Senior scholars, so seminars and vivas can be shown.
    programme = Programme.objects.get(code="phd")
    for index, (name, intake, area, title, supervisor, state) in enumerate(SENIORS, start=900):
        batch, _ = Batch.objects.get_or_create(programme=programme, label=f"{intake}-{str(intake + 1)[2:]}",
                                               defaults={"intake_year": intake, "expected_end_year": intake + 6})
        section, _ = Section.objects.get_or_create(batch=batch, label="Research")
        email = f"{name.lower().replace(' ', '.')}@students.fcb.example"
        student = _make_student(User, name, section, email, index)
        stage = {"seminar": "research", "viva": "submitted", "awarded": "awarded", "submitted": "submitted"}[state]
        scholar = PhDScholar.objects.create(student=student, registration_date=datetime.date(intake + 1, 3, 15), research_area=area, tentative_title=title,
                                            fellowship=rng.choice(["jrf", "non_net"]), stage=stage, is_demo=True)
        Supervision.objects.create(scholar=scholar, faculty=faculty[supervisor], role="supervisor")
        _done(scholar, "coursework", datetime.date(intake + 1, 1, 20), "Coursework (12 credits)")
        _done(scholar, "proposal", datetime.date(intake + 1, 5, 12), "Research proposal approved by the DRC", venue=VENUE)
        for due in [datetime.date(y, m, 31) for y in range(intake + 1, 2027) for m in (1, 7)]:
            if datetime.date(intake + 1, 3, 15) < due <= min(today, datetime.date(2026, 7, 31)) and (state == "seminar" or due.year < 2026):
                _done(scholar, "progress_report", due, "Six-monthly progress report")
        if state == "seminar":
            services.schedule(scholar, "pre_submission", _at(today + datetime.timedelta(days=6), 11), VENUE, None)
        elif state == "viva":
            _done(scholar, "pre_submission", today - datetime.timedelta(days=150), public=True, venue=VENUE)
            _done(scholar, "thesis_submission", today - datetime.timedelta(days=110), "Thesis submitted to the University")
            services.schedule(scholar, "viva", _at(today + datetime.timedelta(days=13), 15), "Conference Room, Department of Commerce", None)
        elif state == "awarded":
            _done(scholar, "pre_submission", today - datetime.timedelta(days=260), public=True, venue=VENUE)
            _done(scholar, "thesis_submission", today - datetime.timedelta(days=200), "Thesis submitted to the University")
            _done(scholar, "viva", today - datetime.timedelta(days=20), public=True, venue="Conference Room, Department of Commerce")
        else:
            _done(scholar, "pre_submission", today - datetime.timedelta(days=120), public=True, venue=VENUE)
            _done(scholar, "thesis_submission", today - datetime.timedelta(days=40), "Thesis submitted to the University")
        made += 1
    reports = Milestone.objects.filter(kind="progress_report")
    return (f"{made} demo scholars, {reports.filter(status='submitted').count()} reports waiting for sign-off, "
            f"{reports.filter(status='upcoming').count()} overdue, 1 public seminar and 1 viva that goes public once its award is approved")
