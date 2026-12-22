"""Reference data (real) and demo data (fictional) for academics.

Reference data comes from seed/academics.json: the five programmes, every course
code and title from the department's published syllabi, and the programme
structure. It is safe in production.

Demo data adds an academic year with terms, a few calendar dates, and this
term's course offerings and teaching groups, taught by fictional demo faculty.
"""
import datetime
import json
from pathlib import Path

from django.conf import settings

from .models import (
    AcademicYear,
    Batch,
    CalendarEvent,
    Course,
    CourseOffering,
    Programme,
    ProgrammeCourse,
    Section,
    Specialisation,
    StudentType,
    TeachingAssignment,
    TeachingGroup,
    Term,
)

SEED = Path(settings.BASE_DIR) / "seed" / "academics.json"

# Real structure: current batches of each programme. M.Com has three sections.
BATCHES = [
    ("mba-ba", "2025-27", 2025, 2027, [""]),
    ("mba-ba", "2026-28", 2026, 2028, [""]),
    ("mba-ib", "2025-27", 2025, 2027, [""]),
    ("mba-ib", "2026-28", 2026, 2028, [""]),
    ("mba-hrd", "2025-27", 2025, 2027, [""]),
    ("mba-hrd", "2026-28", 2026, 2028, [""]),
    ("mcom", "2025-27", 2025, 2027, ["A", "B", "C"]),
    ("mcom", "2026-28", 2026, 2028, ["A", "B", "C"]),
    ("phd", "2024-25", 2024, 2030, ["Phase 2"]),
    ("phd", "2025-26", 2025, 2031, ["Phase 1"]),
]


def seed_reference():
    data = json.loads(SEED.read_text(encoding="utf-8"))
    for order, (key, name) in enumerate([("MBA", "MBA"), ("MCOM", "M.Com"), ("PHD", "PhD")], start=1):
        StudentType.objects.update_or_create(key=key, defaults={"name": name, "order": order})
    programmes = {}
    for row in data["programmes"]:
        row = dict(row)
        code = row.pop("code")
        row["student_type_id"] = row.pop("student_type")
        programmes[code], _ = Programme.objects.update_or_create(code=code, defaults=row)
    specs = {}
    for row in data["specialisations"]:
        specs[row["name"]], _ = Specialisation.objects.update_or_create(
            programme=programmes["mcom"], name=row["name"], defaults={"code": row["code"]})
    for row in data["courses"]:
        Course.objects.update_or_create(code=row["code"], defaults={
            "title": row["title"], "course_type": row["course_type"], "credits": row.get("credits", 4),
            "specialisation": specs.get(row.get("specialisation")),
        })
    courses = {c.code: c for c in Course.objects.all()}
    for row in data["structure"]:
        ProgrammeCourse.objects.update_or_create(
            programme=programmes[row["programme"]], course=courses[row["course"]], term_number=row["term_number"],
            defaults={"is_mandatory": row["is_mandatory"], "basket": row["basket"], "order": row["order"]},
        )
    for code, label, start, end, sections in BATCHES:
        batch, _ = Batch.objects.update_or_create(
            programme=programmes[code], label=label, defaults={"intake_year": start, "expected_end_year": end})
        for section_label in sections:
            Section.objects.get_or_create(batch=batch, label=section_label, defaults={"capacity": 60 if code != "phd" else 20})
    return f"{len(programmes)} programmes, {len(courses)} courses, {Batch.objects.count()} batches"


# --- demo -------------------------------------------------------------------

DEMO_FACULTY = [
    # (title, name, areas) - fictional people who teach the demo timetable
    ("Dr.", "Meera Iyer", ["Finance", "Analytics"]),
    ("Prof.", "Arjun Sethi", ["Marketing", "Analytics"]),
    ("Dr.", "Kavya Menon", ["Accounting"]),
    ("Dr.", "Rahul Bhandari", ["Economics"]),
    ("Prof.", "Nandini Rao", ["Organisational Behaviour"]),
    ("Dr.", "Farhan Siddiqui", ["International Business"]),
    ("Dr.", "Ishita Chawla", ["Human Resources"]),
    ("Dr.", "Vikram Sood", ["Operations", "Statistics"]),
    ("Dr.", "Priya Natarajan", ["Marketing"]),
    ("Dr.", "Aditya Khurana", ["Finance"]),
    ("Dr.", "Leena Dsouza", ["Law", "Governance"]),
    ("Dr.", "Harsh Vardhan Ahuja", ["Information Systems"]),
    ("Dr.", "Tanvi Bose", ["Human Resources"]),
    ("Dr.", "Sameer Kulkarni", ["Accounting", "Taxation"]),
    ("Dr.", "Ananya Pillai", ["Research Methods"]),
    ("Dr.", "Kunal Grover", ["International Business"]),
    ("Dr.", "Radhika Saxena", ["Finance"]),
    ("Dr.", "Mohit Anand", ["Strategy"]),
]

# Shared electives offered this term (demo): open electives for MBA seniors, DSEs for M.Com.
DEMO_ELECTIVES = {
    "open": ["COMOE10", "COMOE11", "COMOE13", "COMOE07"],
    "mcom_sem1": ["DSEF01", "DSEM01", "DSEH01", "DSEA01"],
    "mcom_sem3": ["DSEF04", "DSEM04", "DSEA03", "DSEH03"],
}


def seed_demo(ctx):
    from modules.people.models import Faculty

    year, _ = AcademicYear.objects.update_or_create(label="2026-27", defaults={
        "starts_on": datetime.date(2026, 7, 1), "ends_on": datetime.date(2027, 6, 30), "is_current": True})
    AcademicYear.objects.exclude(pk=year.pk).update(is_current=False)
    odd, _ = Term.objects.update_or_create(academic_year=year, kind="odd", defaults={
        "label": "Semester I and III", "starts_on": datetime.date(2026, 7, 27), "ends_on": datetime.date(2026, 11, 28), "is_current": True})
    Term.objects.update_or_create(academic_year=year, kind="even", defaults={
        "label": "Semester II and IV", "starts_on": datetime.date(2027, 1, 4), "ends_on": datetime.date(2027, 4, 30), "is_current": False})
    ctx["term"] = odd

    for kind, title, start, end in [
        ("orientation", "Orientation Programme for M.Com and MBA", datetime.date(2026, 7, 28), datetime.date(2026, 7, 28)),
        ("event", "Symposium on Global Frontiers in Commerce and Management Research", datetime.date(2026, 9, 11), datetime.date(2026, 9, 11)),
        ("holiday", "Gandhi Jayanti", datetime.date(2026, 10, 2), datetime.date(2026, 10, 2)),
        ("exam_window", "End-semester examinations (demo dates)", datetime.date(2026, 12, 1), datetime.date(2026, 12, 18)),
        ("holiday", "Christmas", datetime.date(2026, 12, 25), datetime.date(2026, 12, 25)),
        ("event", "12th Annual International Commerce Conference", datetime.date(2027, 1, 22), datetime.date(2027, 1, 23)),
        ("holiday", "Republic Day", datetime.date(2027, 1, 26), datetime.date(2027, 1, 26)),
    ]:
        CalendarEvent.objects.update_or_create(title=title, starts_on=start, defaults={"kind": kind, "ends_on": end, "term": odd if start <= odd.ends_on else None})

    faculty = []
    for i, (title, name, areas) in enumerate(DEMO_FACULTY):
        person, _ = Faculty.objects.update_or_create(full_name=name, is_demo=True, defaults={
            "title": title, "designation": "professor" if title == "Prof." else "assistant_professor",
            "areas": areas, "is_public": False, "sort_order": 500 + i})
        faculty.append(person)
    ctx["demo_faculty"] = faculty

    groups = []
    turn = 0
    for section in Section.objects.select_related("batch__programme").filter(batch__status="active"):
        programme = section.batch.programme
        if programme.level == "doctoral":
            continue
        semester = section.batch.current_semester(datetime.date(2026, 9, 1))
        cores = ProgrammeCourse.objects.filter(programme=programme, term_number=semester, is_mandatory=True).select_related("course")
        for pc in cores:
            offering, _ = CourseOffering.objects.get_or_create(course=pc.course, term=odd, programme=programme)
            label = str(section)
            group, created = TeachingGroup.objects.get_or_create(offering=offering, label=label, defaults={"capacity": section.capacity})
            if created:
                group.sections.add(section)
                TeachingAssignment.objects.get_or_create(group=group, faculty=faculty[turn % len(faculty)])
                turn += 1
            groups.append(group)

    shared = []
    for pool, codes in DEMO_ELECTIVES.items():
        for code in codes:
            course = Course.objects.get(code=code)
            home = None if pool == "open" else Programme.objects.get(code="mcom")
            offering, _ = CourseOffering.objects.get_or_create(course=course, term=odd, programme=home)
            label = {"open": "MBA open elective", "mcom_sem1": "M.Com Junior elective", "mcom_sem3": "M.Com Senior elective"}[pool]
            group, created = TeachingGroup.objects.get_or_create(offering=offering, label=label, defaults={"capacity": 45})
            if created:
                TeachingAssignment.objects.get_or_create(group=group, faculty=faculty[turn % len(faculty)])
                turn += 1
            shared.append(group)
    ctx["groups"] = groups
    ctx["elective_groups"] = shared

    # PhD coursework: one group per phase.
    phd = Programme.objects.get(code="phd")
    for section in Section.objects.filter(batch__programme=phd):
        course, _ = Course.objects.get_or_create(code="PHDCW01", defaults={"title": "Research Methodology (PhD coursework)", "course_type": "research"})
        offering, _ = CourseOffering.objects.get_or_create(course=course, term=odd, programme=phd)
        group, created = TeachingGroup.objects.get_or_create(offering=offering, label=f"PhD {section.label}", defaults={"capacity": 20})
        if created:
            group.sections.add(section)
            TeachingAssignment.objects.get_or_create(group=group, faculty=faculty[0])
        groups.append(group)

    # Make sure the two demo faculty with accounts teach something recognisable.
    return f"Term {odd}, {len(groups)} core groups, {len(shared)} elective groups, {len(faculty)} demo faculty"
