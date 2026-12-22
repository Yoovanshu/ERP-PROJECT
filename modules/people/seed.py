"""Reference data (the real faculty and staff directory) and demo students.

Real faculty and staff are directory records only: no accounts are created for
them. Demo students are fictional and use @students.fcb.example addresses; the
three student personas sign in with the demo password.
"""
import datetime
import json
import random
from pathlib import Path

from django.conf import settings

from core.services import assign_role
from modules.academics.models import Programme, Section

from .models import Faculty, Staff, Student

SEED = Path(settings.BASE_DIR) / "seed" / "people.json"

FIRST = ["Aanya", "Advait", "Ananya", "Arjun", "Avni", "Dev", "Diya", "Eshan", "Gauri", "Ishaan", "Jahnvi", "Kabir",
         "Kiara", "Laksh", "Mahika", "Nikhil", "Nisha", "Om", "Pari", "Pranav", "Riya", "Rudra", "Saanvi", "Shaurya",
         "Tara", "Tanish", "Vanya", "Veer", "Yash", "Zoya", "Aisha", "Harleen", "Imran", "Jasleen", "Mehul", "Neel",
         "Parth", "Ritika", "Sahil", "Simran", "Tejas", "Unnati", "Vihaan", "Aditi", "Karan", "Megha", "Rohit", "Sneha"]
LAST = ["Agarwal", "Bansal", "Bhatt", "Chopra", "Das", "Dutta", "Garg", "Gill", "Goyal", "Iyer", "Jain", "Joshi",
        "Kapoor", "Khan", "Kohli", "Malhotra", "Mishra", "Nair", "Pandey", "Rana", "Rao", "Saini", "Sharma", "Sinha",
        "Tandon", "Thakur", "Tiwari", "Verma", "Yadav", "Zaidi", "Arora", "Batra", "Chauhan", "Dhillon", "Kaur", "Rawat"]

# Used to write "son of" or "daughter of" correctly in demo letters, and to keep "Kaur" for women.
FEMALE = {"Aanya", "Ananya", "Avni", "Diya", "Gauri", "Jahnvi", "Kiara", "Mahika", "Nisha", "Pari", "Riya", "Saanvi", "Tara",
          "Vanya", "Zoya", "Aisha", "Harleen", "Jasleen", "Ritika", "Simran", "Unnati", "Aditi", "Megha", "Sneha", "Sana",
          "Ira", "Farah"}


def gender_for(name):
    return "female" if name.split()[0] in FEMALE else "male"


PERSONA_STUDENTS = [
    # persona key, name, programme code, batch label, section label
    ("student", "Aarav Mehta", "mba-ba", "2025-27", ""),
    ("mcom", "Sana Qureshi", "mcom", "2026-28", "B"),
    ("phd", "Rohan Verma", "phd", "2025-26", "Phase 1"),
]


def seed_reference():
    data = json.loads(SEED.read_text(encoding="utf-8"))
    for row in data["faculty"]:
        Faculty.objects.update_or_create(full_name=row["full_name"], is_demo=False, defaults={
            "title": row["title"], "designation": row["designation"], "areas": row["areas"],
            "role_note": row["role_note"], "email": row["email"], "on_leave_note": row["on_leave_note"],
            "is_dean": row["is_dean"], "sort_order": row["sort_order"], "is_public": True,
        })
    for row in data["staff"]:
        Staff.objects.update_or_create(full_name=row["full_name"], defaults={
            "title": row["title"], "designation": row["designation"], "employment": row["employment"], "sort_order": row["sort_order"]})
    return f"{Faculty.objects.filter(is_demo=False).count()} faculty, {Staff.objects.count()} staff"


def _make_student(user_model, name, section, email, index, persona=False):
    batch = section.batch
    programme = batch.programme
    first, _, last = name.partition(" ")
    user, _ = user_model.objects.get_or_create(email=email, defaults={"first_name": first, "last_name": last})
    student, _ = Student.objects.update_or_create(user=user, defaults={
        "student_type_id": programme.student_type_id, "programme": programme, "batch": batch, "section": section,
        "full_name": name, "email": email, "status": "active", "gender": gender_for(name),
        "du_enrolment_no": f"DU{batch.intake_year}{programme.code.upper().replace('-', '')}{index:03d}",
        "exam_roll_no": f"{str(batch.intake_year)[2:]}{programme.order:02d}{index:04d}",
        "joined_on": datetime.date(batch.intake_year, 7, 20), "classifier_confirmed": not persona or programme.code != "mcom",
    })
    assign_role(user, "student")
    return student


def seed_demo(ctx):
    from django.contrib.auth import get_user_model

    User = get_user_model()
    rng = random.Random(2026)
    users = ctx.get("users", {})
    students = []
    used = set()
    for section in Section.objects.select_related("batch__programme").filter(batch__status="active"):
        programme = section.batch.programme
        count = 5 if programme.level == "doctoral" else (8 if programme.code == "mcom" else 10)
        for n in range(count):
            while True:
                name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
                if name.endswith(" Kaur") and gender_for(name) == "male":
                    name = name.replace(" Kaur", " Singh")
                if name not in used:
                    used.add(name)
                    break
            email = f"{name.lower().replace(' ', '.')}@students.fcb.example"
            students.append(_make_student(User, name, section, email, len(students) + 1))

    persona_students = {}
    for key, name, code, batch_label, section_label in PERSONA_STUDENTS:
        section = Section.objects.get(batch__programme__code=code, batch__label=batch_label, label=section_label)
        user = users.get(key) or User.objects.get(email=f"{key}@fcb.example")
        student = _make_student(User, name, section, user.email, len(students) + 1, persona=True)
        persona_students[key] = student
        students.append(student)
    # Sana has not confirmed her classifier yet, so the demo shows the first-run flow.
    Student.objects.filter(pk=persona_students["mcom"].pk).update(classifier_confirmed=False)

    # Demo faculty with accounts: the three personas. Dr. Leena Dsouza is the demo data protection officer (the privacy module gives her that role).
    meera = Faculty.objects.get(full_name="Meera Iyer", is_demo=True)
    arjun = Faculty.objects.get(full_name="Arjun Sethi", is_demo=True)
    leena = Faculty.objects.get(full_name="Leena Dsouza", is_demo=True)
    for person, key in [(meera, "faculty"), (arjun, "coordinator"), (leena, "dpo")]:
        user = users.get(key) or User.objects.get(email=f"{key}@fcb.example")
        person.user = user
        person.email = user.email
        person.save(update_fields=["user", "email"])
        assign_role(user, "faculty")
    mba_ba = Programme.objects.get(code="mba-ba")
    assign_role(arjun.user, "programme_coordinator", "programme", str(mba_ba.id))
    ctx["students"] = students
    ctx["persona_students"] = persona_students
    ctx["persona_faculty"] = {"faculty": meera, "coordinator": arjun, "dpo": leena}
    return f"{len(students)} demo students, faculty personas linked"
