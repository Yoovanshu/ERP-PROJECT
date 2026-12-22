"""Files and records the permission matrix tests look at: one private file of every kind, and the records behind the detail pages.

`private_files(world)` creates a private file of each kind in the permission matrix for the world's student, and returns
`{kind: (file, people who open it besides its owner, people who are refused)}`. It also leaves the records it made in `world.objects`.
`detail_pages(world)` returns the address of one detail page of each kind (a ticket, a fee schedule, a scholar...) with the matrix row
it belongs to, for the sweep in test_matrix_pages.py.
"""
import datetime

from django.utils import timezone

from core.models import ApprovalPolicy, StoredFile

from .samples import PDF, picture, upload


def keep(owner, name="a.pdf", data=PDF, restricted=False):
    return StoredFile.from_upload(upload(name, data), owner=owner, restricted=restricted)


def private_files(world):
    """{kind: (the file, who opens it besides its owner, who is refused)} as the private files table says."""
    from modules.attendance.models import LeaveRequest
    from modules.bookings.models import BookingRequest, EventReport
    from modules.fees.models import FeeHead, FeeRecord, FeeSchedule
    from modules.grievance import services as grievance
    from modules.phd.models import Milestone, PhDScholar, Supervision
    from modules.profiles.models import FormResponse, FormSchema
    from modules.services.models import IssuedDocument

    cast, p, today, found = world.cast, world.people, timezone.localdate(), {}
    world.objects = objects = {}
    student = cast.student
    common = [cast.student2.user, cast.admin, cast.outsider]  # another student, the super admin, a student with no record
    ended_office, ended_phd, ended_gc, ended_ec = (p[k].user for k in ("ended_office_staff", "ended_phd_coordinator", "ended_grievance_committee", "ended_ethics_committee"))
    stored = keep(student.user)
    head = FeeHead.objects.create(name="Programme fee", kind="programme")
    schedule = FeeSchedule.objects.create(fee_head=head, label="S3", programme=world.structure["programme"], batch=world.structure["batch"], term=world.structure["term"],
                                          amount=50000, due_on=today)
    FeeRecord.objects.create(student=student, schedule=schedule, receipt=stored, status="submitted")
    objects["schedule"] = schedule
    found["fee payment proof"] = (stored, [cast.office], [*common, cast.dean, cast.instructor.user, ended_office])
    stored = keep(student.user)
    IssuedDocument.objects.create(student=student, title="Bonafide", serial_no="FCB/T/1", file=stored, verify_token="tok1")
    found["issued document"] = (stored, [cast.office, cast.dean], [*common, cast.instructor.user, ended_office])
    stored = keep(student.user, restricted=True)
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="published", published_at=timezone.now())
    objects["response"] = FormResponse.objects.create(student=student, schema=schema, status="submitted", data={"scan": str(stored.pk)})
    objects["schema"] = schema
    found["profile document"] = (stored, [cast.office], [*common, cast.dean, cast.instructor.user, cast.coordinator, ended_office])
    stored = keep(student.user, "me.png", picture("PNG"))
    student.photo = stored
    student.save(update_fields=["photo"])
    found["profile photo"] = (stored, [cast.office, cast.instructor.user, cast.coordinator],
                              [*common, cast.dean, cast.other_teacher.user, cast.other_coordinator, cast.ended_coordinator, ended_office])
    stored = keep(student.user)
    LeaveRequest.objects.create(ref_no="LV-1", student=student, kind="medical", from_date=today, to_date=today, reason="Unwell", evidence=stored)
    found["leave evidence"] = (stored, [cast.office, cast.coordinator], [*common, cast.dean, cast.instructor.user, cast.other_coordinator, cast.ended_coordinator])
    stored = keep(student.user)
    booking = BookingRequest.objects.create(ref_no="BK-1", requester=student.user, body=world.body, title="Talk", venue=world.venue,
                                            starts_at=timezone.now() - datetime.timedelta(days=3), ends_at=timezone.now() - datetime.timedelta(days=3, hours=-2))
    EventReport.objects.create(booking=booking, summary="Went well", submitted_by=student.user).photos.add(stored)
    found["event report photo"] = (stored, [cast.office, p["faculty_advisor"].user], [*common, cast.dean, cast.instructor.user, cast.coordinator])
    stored = keep(student.user, restricted=True)
    objects["scholar"] = scholar = PhDScholar.objects.create(student=student, stage="research")
    Supervision.objects.create(scholar=scholar, faculty=world.faculty, role="supervisor")
    Milestone.objects.create(scholar=scholar, kind="progress_report", document=stored, status="submitted")
    found["PhD progress report"] = (stored, [cast.instructor.user, p["phd_coordinator"].user], [*common, cast.office, cast.dean, cast.other_teacher.user, ended_phd])
    text = "Something happened that the committee should know about, and it needs a careful reading."
    objects["ticket"] = item = grievance.submit("academic", "Marks", text, user=student.user, upload=upload("n.pdf", PDF))
    general = item.attachment
    found["grievance attachment, general case"] = (general, [p["grievance_committee"].user, cast.office, cast.dean], [*common, cast.instructor.user, ended_gc])
    conduct = grievance.submit("conduct", "Pressure", text, user=student.user, upload=upload("n.pdf", PDF)).attachment
    found["grievance attachment, conduct case"] = (conduct, [p["grievance_committee"].user, cast.dean], [*common, cast.office, cast.instructor.user, ended_gc])
    anonymous = grievance.submit("conduct", "Pressure", text, user=student.user, anonymous=True, upload=upload("n.pdf", PDF)).attachment
    found["anonymous grievance attachment"] = (anonymous, [p["grievance_committee"].user, cast.dean], [*common, cast.office, student.user, ended_gc])
    app = grievance.apply_for_ethics(student.user, "Saving among gig workers", "A survey of how gig workers save, with interviews. " * 2, True, "Interviews on an encrypted drive.",
                                     supervisor=world.faculty, uploads=[upload("study.pdf", PDF)])
    objects["ethics"] = app
    found["ethics document"] = (app.documents.get(), [p["ethics_committee"].user, cast.dean, cast.instructor.user], [*common, cast.office, ended_ec])
    return found


OWN, OTHERS = "own", "others"


def detail_pages(world):
    """[(url name, address, matrix row, OWN or OTHERS, person keys who may open it for a reason the row does not show)].

    `OWN` means the row's "own" cells count as access (the page can be someone's own record); `OTHERS` means the page lists or shows
    other people's records, so a column that only says "own ..." is refused. The people in the last place are the owner or the named
    supervisor of that very record, whom the object-level rule lets in (the page tests of each module check those rules).
    """
    from django.urls import reverse

    from modules.academics.models import CalendarEvent
    from modules.electives.models import ElectiveWindow
    from modules.people.models import Staff
    from modules.placements.models import PlacementSeason
    from modules.services.models import ServiceRequest, ServiceType
    from modules.services.seed import seed_reference
    from modules.timetable.models import ClassSession, TimetableVersion

    private_files(world)
    c, s, o = world.cast, world.structure, world.objects
    today = timezone.localdate()
    seed_reference()
    stype = ServiceType.objects.get(key="bonafide")
    request = ServiceRequest.objects.create(ref_no="SR-1", service_type=stype, student=c.student, status="submitted")
    event = CalendarEvent.objects.create(kind="holiday", title="Diwali", starts_on=today, ends_on=today)
    version = TimetableVersion.objects.create(term=s["term"], label="Draft", effective_from=today)
    window = ElectiveWindow.objects.create(title="Electives", term=s["term"], programme=s["programme"], status="draft", opens_at=timezone.now(),
                                           closes_at=timezone.now() + datetime.timedelta(days=3), picks=1, min_choices=1, max_choices=2)
    clerk = Staff.objects.create(full_name="Clerk Test", designation="Clerk")
    season = PlacementSeason.objects.create(programme=s["programme"], label="2025-26", eligible=10, placed=8)
    when = timezone.now() + datetime.timedelta(days=1)
    session = ClassSession.objects.create(group=s["group"], date=today + datetime.timedelta(days=1), starts_at=when, ends_at=when + datetime.timedelta(hours=1))
    policy = ApprovalPolicy.objects.get(key="leave")
    owner, supervisor = ["student"], ["faculty"]
    return [
        ("people:student_detail", reverse("people:student_detail", args=[c.student.pk]), "Coordinator student list", OTHERS, owner),
        ("people:faculty_edit", reverse("people:faculty_edit", args=[world.faculty.pk]), "Faculty and staff directory records", OTHERS, ["faculty"]),
        ("people:staff_edit", reverse("people:staff_edit", args=[clerk.pk]), "Faculty and staff directory records", OTHERS, []),
        ("academics:course_edit", reverse("academics:course_edit", args=[s["course"].pk]), "Course catalogue and academic calendar", OTHERS, []),
        ("academics:calendar_edit", reverse("academics:calendar_edit", args=[event.pk]), "Course catalogue and academic calendar", OTHERS, []),
        ("assessments:offering", reverse("assessments:offering", args=[s["offering"].pk]), "Marks (enter, release)", OTHERS, ["faculty"]),
        ("attendance:office_student", reverse("attendance:office_student", args=[c.student.pk]), "Attendance registers", OTHERS, []),
        ("bookings:body", reverse("bookings:body", args=[world.body.pk]), "Halls and hall requests", OTHERS, []),
        ("electives:window", reverse("electives:window", args=[window.pk]), "Elective windows and allocation", OTHERS, []),
        ("electives:window_edit", reverse("electives:window_edit", args=[window.pk]), "Elective windows and allocation", OTHERS, []),
        ("fees:schedule", reverse("fees:schedule", args=[o["schedule"].pk]), "Fee schedules and records", OTHERS, []),
        ("fees:schedule_edit", reverse("fees:schedule_edit", args=[o["schedule"].pk]), "Fee schedules and records", OTHERS, []),
        ("fees:student", reverse("fees:student", args=[c.student.pk]), "Fee schedules and records", OTHERS, []),
        ("grievance:ticket", reverse("grievance:ticket", args=[o["ticket"].pk]), "Grievances (general)", OTHERS, owner),
        ("grievance:ethics_detail", reverse("grievance:ethics_detail", args=[o["ethics"].pk]), "Ethics applications", OTHERS, owner + supervisor),
        ("phd:scholar", reverse("phd:scholar", args=[o["scholar"].pk]), "PhD journey and progress reports", OTHERS, owner + supervisor),
        ("placements:season", reverse("placements:season", args=[season.pk]), "Placement figures", OTHERS, []),
        ("profiles:review", reverse("profiles:review", args=[o["response"].pk]), "Student master record", OTHERS, owner),
        ("profiles:builder", reverse("profiles:builder", args=[o["schema"].pk]), "Profile Builder forms", OTHERS, []),
        ("services:request", reverse("services:request", args=[request.pk]), "Service desk requests", OWN, []),
        ("services:office_request", reverse("services:office_request", args=[request.pk]), "Service desk requests", OTHERS, owner),
        ("services:student_requests", reverse("services:student_requests", args=[c.student.pk]), "Service desk requests", OTHERS, owner),
        ("services:type_edit", reverse("services:type_edit", args=[stype.pk]), "Letter templates, service types", OTHERS, []),
        ("spaces:hall_edit", reverse("spaces:hall_edit", args=[world.venue.pk]), "Halls and hall requests", OTHERS, []),
        ("timetable:version", reverse("timetable:version", args=[version.pk]), "Timetable drafts", OTHERS, []),
        ("timetable:session", reverse("timetable:session", args=[session.pk]), "Published timetable and classes", OWN, []),
        ("core:settings_person", reverse("core:settings_person", args=[c.student.user.pk]), "Accounts: invite S, F, OB, FA", OTHERS, []),
        ("core:settings_approval_policy", reverse("core:settings_approval_policy", args=[policy.pk]), "Approval chains", OTHERS, []),
    ]
