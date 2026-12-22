"""Service types and letter templates (reference data the office edits in Settings), plus demo
requests in every state. Demo requests belong to fictional demo students only.

Letters are plain HTML with merge fields; services.MERGE_FIELDS lists them.
"""
import datetime
import random
import secrets

from django.utils import timezone

from core import approvals
from core.models import ApprovalAction, ApprovalPolicy, User
from core.services import assign_role

from . import services
from .models import DocumentTemplate, IssuedDocument, LibraryCard, ServiceRequest, ServiceType

BONAFIDE = """<h1 class="title">Bonafide Certificate</h1>
{% if student.is_phd %}
<p>This is to certify that <strong>{{ student.full_name }}</strong>, {{ relation }} of {{ profile.fathers_name }}, is a bonafide research scholar registered for the <strong>{{ programme.name }}</strong> in the Department of Commerce, Faculty of Commerce and Business, Delhi School of Economics, University of Delhi, since {{ batch.intake_year }}.</p>
{% else %}
<p>This is to certify that <strong>{{ student.full_name }}</strong>, {{ relation }} of {{ profile.fathers_name }}, is a bonafide student of <strong>{{ programme.name }}</strong>, batch {{ batch.label }}, in the Department of Commerce, Faculty of Commerce and Business, Delhi School of Economics, University of Delhi.</p>
<p>In the academic year {{ academic_year }}, the student is in the {{ year_of_study }} year (Semester {{ semester }}) of the programme.</p>
{% endif %}
<p>{{ their|capfirst }} date of birth, as recorded with the department, is {{ dob }}.{% if student.du_enrolment_no %} {{ their|capfirst }} University enrolment number is {{ student.du_enrolment_no }}.{% endif %}</p>
<p>This certificate is issued at {{ their }} request. Purpose: {{ purpose }}.</p>"""

CHARACTER = """<h1 class="title">Character Certificate</h1>
<p>This is to certify that <strong>{{ student.full_name }}</strong>, {{ relation }} of {{ profile.fathers_name }}, is a student of <strong>{{ programme.name }}</strong>, batch {{ batch.label }}, in the Department of Commerce, Faculty of Commerce and Business, Delhi School of Economics, University of Delhi.</p>
<p>To the best of the department's knowledge, {{ their }} conduct and character have been good. Nothing adverse has come to the department's notice during {{ their }} time here.</p>
<p>The department wishes {{ them }} every success. Purpose: {{ purpose }}.</p>"""

NOC = """<h1 class="title">No Objection Certificate</h1>
<p>This is to certify that <strong>{{ student.full_name }}</strong> is a student of <strong>{{ programme.name }}</strong>, batch {{ batch.label }}, in the Department of Commerce, Faculty of Commerce and Business, Delhi School of Economics, University of Delhi.</p>
<p>The department has no objection to {{ them }} taking up an internship with <strong>{{ details.organisation }}</strong> from {{ details.starts_on }} to {{ details.ends_on }}, provided it does not affect {{ their }} classes, attendance and examinations.</p>
<p>Purpose: {{ purpose }}.</p>"""

ETHICS = """<h1 class="title">Research Ethics Clearance</h1>
<p>The Research Ethics Committee of the Department of Commerce, Faculty of Commerce and Business, Delhi School of Economics, University of Delhi, has reviewed the study <strong>“{{ details.study_title }}”</strong> proposed by <strong>{{ student.full_name }}</strong>, {{ programme.name }}.</p>
<p>The committee is satisfied that the study, as described in application {{ details.ethics_ref }}, respects the rights, safety and privacy of its participants, and clears it to proceed.</p>
<p>Any change to the participants, the method of data collection or the storage of data must be reported to the committee before it is made. This clearance is valid for two years from the date of issue.</p>"""

TEMPLATES = [
    # key, name, signatory designation, html
    ("bonafide", "Bonafide certificate", "Head of the Department", BONAFIDE),
    ("ethics-clearance", "Research ethics clearance", "Chair, Research Ethics Committee", ETHICS),
    ("character", "Character certificate", "Head and Dean", CHARACTER),
    ("noc-internship", "No objection certificate for an internship", "Head of the Department", NOC),
]

# key, name, description, icon, tone, template, policy, working days, serial prefix, valid for days, collect in person,
# purposes, extra questions, profile answers that must be verified, student types (empty = everyone)
TYPES = [
    ("bonafide", "Bonafide certificate", "Proof that you study here, for a bank, passport office, scholarship or visa.",
     "file-badge", "sky", "bonafide", "certificate", 2, "FCB/BON", 180, False,
     ["Opening a bank account", "Passport application", "Scholarship application", "Internship", "Visa application", "Education loan",
      "Travel concession", "Other official use"], [], ["fathers_name", "date_of_birth"], []),
    ("character", "Character certificate", "Signed by the Head and Dean. Employers and universities abroad often ask for one.",
     "award", "lilac", "character", "certificate-dean", 5, "FCB/CHR", None, True,
     ["Higher studies", "Employment", "Visa application", "Other official use"], [], ["fathers_name"], []),
    ("noc-internship", "NOC for an internship", "Tells an organisation the department has no objection to your internship.",
     "briefcase", "marigold", "noc-internship", "certificate", 2, "FCB/NOC", None, False,
     ["Summer internship", "Winter internship", "Live project"],
     [{"key": "organisation", "label": "Organisation", "type": "text"}, {"key": "starts_on", "label": "Starts on", "type": "date"},
      {"key": "ends_on", "label": "Ends on", "type": "date"}], [], ["MBA", "MCOM"]),
    ("id-card", "Replacement ID card", "If your card is lost or damaged, or your details changed. New students get a card without asking.",
     "id-card", "bougainvillea", None, "certificate", 3, "FCB/ID", None, True, ["Lost", "Damaged", "Details changed"], [], [], []),
    ("library-card", "Library card", "Created as soon as the office approves. Collect it from the office.",
     "library", "neem", None, "certificate", 1, "FCB/LIB", None, True, ["New card", "Lost card", "Renewal"], [], [], []),
    ("fee-receipt", "Duplicate fee receipt", "A copy of a fee receipt for a scholarship, loan or income tax.",
     "receipt", "marigold", None, "certificate", 3, "FCB/FEE", None, False, ["Scholarship", "Education loan", "Income tax", "Other"],
     [{"key": "which_fee", "label": "Which fee (semester and year)", "type": "text"}], [], []),
    ("other", "Something else", "A letter or document not listed here. Tell the office what you need.",
     "message-square", "sky", None, "certificate", 5, "FCB/GEN", None, False, [], [], [], []),
]

def seed_reference():
    """Letter templates and service types. Existing rows are left alone so office edits survive."""
    from core.seed import seed_policies
    from modules.academics.models import StudentType

    if not ApprovalPolicy.objects.filter(key="certificate").exists():
        seed_policies()
    templates = {}
    for key, name, designation, html in TEMPLATES:
        templates[key], _ = DocumentTemplate.objects.get_or_create(key=key, defaults={"name": name, "html": html, "signatory_designation": designation})
    created = 0
    for order, row in enumerate(TYPES):
        key, name, text, icon, tone, template, policy, days, prefix, validity, collect, purposes, questions, keys, types = row
        stype, made = ServiceType.objects.get_or_create(key=key, defaults={
            "name": name, "description": text, "icon": icon, "tone": tone, "template": templates.get(template),
            "approval_policy": ApprovalPolicy.objects.filter(key=policy).first(), "target_days": days, "serial_prefix": prefix,
            "validity_days": validity, "collect_in_person": collect, "purposes": purposes, "questions": questions,
            "required_field_keys": keys, "order": order * 10})
        if made:
            created += 1
            if types:
                stype.eligible_types.set(StudentType.objects.filter(key__in=types))
    return f"{created} service types" if created else None

# --- demo -----------------------------------------------------------------------------------

def _dean_office():
    """A fictional stand-in so the Dean step of the demo chain can be shown. It cannot sign in."""
    user, made = User.objects.get_or_create(email="dean-office@fcb.example", defaults={"first_name": "Dean's office", "last_name": "(demo)"})
    if made:
        user.set_unusable_password()
        user.save()
        assign_role(user, "dean")
    return user

def _card_documents(students, rng):
    """ID and library cards printed at the start of each programme (no PDF kept, like a real print run)."""
    stype = ServiceType.objects.get(key="id-card")
    made = 0
    for student in students:
        if student.user_id is None or IssuedDocument.objects.filter(student=student, service_type=stype).exists():
            continue
        printed = datetime.date(student.batch.intake_year, 8, rng.randint(18, 28))
        serial = services.next_serial(stype.serial_prefix, printed)
        doc = IssuedDocument.objects.create(
            service_type=stype, student=student, title="Student ID card", serial_no=serial, verify_token=secrets.token_urlsafe(12),
            valid_until=datetime.date(student.batch.expected_end_year, 6, 30),
            snapshot={"name": student.full_name, "programme": student.programme.name, "batch": student.batch.label,
                      "title": "Student ID card", "issued_on": printed.isoformat()})
        IssuedDocument.objects.filter(pk=doc.pk).update(issued_at=timezone.make_aware(datetime.datetime.combine(printed, datetime.time(11))))
        from core.refs import next_ref

        LibraryCard.objects.create(student=student, card_no=next_ref("FCB-LIB", year=student.batch.intake_year), issued_on=printed,
                                   valid_until=datetime.date(student.batch.expected_end_year, 6, 30))
        made += 1
    return made

def seed_demo(ctx):
    seed_reference()
    if ServiceRequest.objects.exists():
        return "Requests already present"
    from modules.profiles.selectors import status_for

    rng = random.Random(2026)
    office = ctx["users"]["office"]
    dean = _dean_office()
    aarav = ctx["persona_students"]["student"]
    sana = ctx["persona_students"].get("mcom")
    students = [s for s in ctx.get("students", []) if s.user_id]
    verified = [s for s in students if status_for(s) == "verified" and s.pk != aarav.pk]
    rng.shuffle(verified)
    others = [s for s in students if s.pk not in {aarav.pk, sana.pk if sana else None}]
    rng.shuffle(others)
    types = {t.key: t for t in ServiceType.objects.all()}
    now = timezone.now()

    # Cards for everyone whose profile was verified in time for the print run (and every senior).
    printed = _card_documents([s for s in students if s.batch.intake_year < timezone.localdate().year or status_for(s) == "verified"], rng)

    def ask(student, key, purpose, days_ago, details=None):
        req = services.submit_request(student, types[key], purpose, details or {}, student.user)
        created = now - datetime.timedelta(days=days_ago, hours=rng.randint(1, 5))
        due = services.working_days_from(timezone.localdate(created), types[key].target_days)
        ServiceRequest.objects.filter(pk=req.pk).update(created_at=created, due_on=due)
        req.refresh_from_db()
        return req

    def decided_after(req, hours):
        """Date the decisions (and any document) a few hours after the request, as they would have happened."""
        at = req.created_at + datetime.timedelta(hours=hours)
        actions = ApprovalAction.objects.filter(object_type=req._meta.label, object_id=str(req.pk)).order_by("at")
        for n, action in enumerate(actions):
            ApprovalAction.objects.filter(pk=action.pk).update(at=at - datetime.timedelta(hours=max(0, len(actions) - 1 - n) * 20))
        IssuedDocument.objects.filter(request=req).update(issued_at=at)
        ServiceRequest.objects.filter(pk=req.pk).update(decided_at=at)

    # Aarav: an issued bonafide he can download, and an NOC waiting for the office.
    req = ask(aarav, "bonafide", "Passport application", 12)
    approvals.decide(office, req, "approve", "")
    decided_after(req, 26)
    ask(aarav, "noc-internship", "Winter internship", 1,
        {"organisation": "Kestrel Data Labs, Gurugram", "starts_on": "4 January 2027", "ends_on": "12 February 2027"})

    used = {aarav.pk}

    def unused(rows):
        for student in rows:
            if student.pk not in used:
                used.add(student.pk)
                yield student

    pool = unused(verified)
    anyone = unused(others)
    counts = {"issued": 1}
    # Issued in the last fortnight.
    for days, purpose in [(9, "Opening a bank account"), (6, "Scholarship application"), (4, "Education loan"), (3, "Visa application")]:
        req = ask(next(pool), "bonafide", purpose, days)
        approvals.decide(office, req, "approve", "")
        decided_after(req, rng.choice([5, 20, 27, 45]))
        counts["issued"] += 1
    # Waiting: some due today, two overdue.
    for days, purpose in [(0, "Opening a bank account"), (0, "Travel concession"), (1, "Passport application"), (2, "Internship"),
                          (4, "Scholarship application"), (5, "Education loan")]:
        req = ask(next(pool), "bonafide", purpose, days)
        if days >= 4:
            services.assign(req, office)
    # A character certificate waiting for the Dean, and one ready to collect.
    req = ask(next(pool), "character", "Higher studies", 3)
    approvals.decide(office, req, "approve", "Profile checked.")
    ServiceRequest.objects.filter(pk=req.pk).update(status="in_review")
    decided_after(req, 22)
    req = ask(next(pool), "character", "Employment", 8)
    approvals.decide(office, req, "approve", "")
    approvals.decide(dean, req, "approve", "")
    decided_after(req, 70)
    # Sent back and not approved.
    req = ask(next(pool), "bonafide", "Visa application", 2)
    approvals.decide(office, req, "return", "Your father's name in the profile does not match University records. Ask for a change in your profile, then request again.")
    decided_after(req, 20)
    req = ask(next(anyone), "fee-receipt", "Income tax", 6, {"which_fee": "Semester I, 2025-26"})
    approvals.decide(office, req, "reject", "This fee was paid to the University directly. Download the receipt from the University fee portal.")
    decided_after(req, 26)
    # Cards: a library card ready to collect (created by the event handler), one replacement ID card to print.
    req = ask(next(anyone), "library-card", "Lost card", 2)
    approvals.decide(office, req, "approve", "")
    decided_after(req, 4)
    req = ask(next(anyone), "id-card", "Damaged", 3)
    approvals.decide(office, req, "approve", "")
    decided_after(req, 6)
    ask(next(anyone), "library-card", "New card", 0)
    # NOCs and an open question for the office.
    mba = list(unused([s for s in others if s.student_type_id in ("MBA", "MCOM") and status_for(s) == "verified"]))[:2]
    for student, days in zip(mba, (1, 7)):
        req = ask(student, "noc-internship", "Summer internship", days,
                  {"organisation": "Blue Pine Advisory, New Delhi", "starts_on": "2 May 2027", "ends_on": "30 June 2027"})
        if days == 7:
            approvals.decide(office, req, "approve", "")
            decided_after(req, 30)
            counts["issued"] += 1
    ask(next(anyone), "other", "A letter confirming I attended the department's placement training", 1)
    # Older requests that were collected or cancelled.
    req = ask(next(pool), "character", "Visa application", 20)
    approvals.decide(office, req, "approve", "")
    approvals.decide(dean, req, "approve", "")
    decided_after(req, 50)
    services.mark_collected(req, office)
    req = ask(next(anyone), "fee-receipt", "Education loan", 1, {"which_fee": "Semester II, 2025-26"})
    services.cancel(req, req.student.user)
    return f"{len(types)} service types, {ServiceRequest.objects.count()} requests, {IssuedDocument.objects.count()} documents ({printed} ID and library cards)"
