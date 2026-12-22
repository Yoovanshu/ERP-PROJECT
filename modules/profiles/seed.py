"""Three published profile forms built from the spec's suggested fields, and demo answers.
Every answer is fictional."""
import datetime
import io
import random

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from core.models import StoredFile

from .models import FormField, FormResponse, FormSchema, FormSection
from .services import progress

CONSENT = """Why we ask. The department uses your profile to issue certificates, your ID card and library card, to reach you and your family in an emergency, and to send the University the returns it asks for. Each question tells you what it is used for.

What is optional. Questions marked optional can be left blank. Restricted questions (category, disability support, Aadhaar last four digits, bank details) are encrypted. Only office staff can open them, with a written reason each time.

How long. While you study here and for 1 year after, unless a rule says longer. Your academic record is kept for good.

Your rights. You can see, correct, download and ask to erase your data in My data, and complain to the data protection contact. The full notice is in My data and on the sign-in page."""

B = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]
ALL = []

# (section title, [(key, label, type, required, options, extra)]) extra: restricted, visible_if, types, validation, purpose, help
SECTIONS = [
    ("About you", [
        ("photo", "Passport-size photo", "photo", True, [], {"purpose": "ID card and records", "help": "A clear, recent photo on a plain background."}),
        ("full_name_records", "Full name as in University records", "text", True, [], {"purpose": "Certificates"}),
        ("date_of_birth", "Date of birth", "date", True, [], {"purpose": "Certificates and ID card"}),
        ("gender", "Gender", "choice", True, ["Female", "Male", "Other", "Prefer not to say"], {"purpose": "University returns"}),
        ("blood_group", "Blood group", "choice", False, B, {"purpose": "ID card and emergency care"}),
        ("nationality", "Nationality", "text", True, [], {"purpose": "University returns"}),
        ("category", "Category", "choice", False, ["General", "OBC (non-creamy layer)", "SC", "ST", "EWS"], {"restricted": True, "purpose": "University returns and scholarships"}),
        ("pwbd", "Are you a person with a benchmark disability (PwBD)?", "boolean", False, [], {"restricted": True, "purpose": "Reserved seats and support"}),
        ("disability_details", "Tell us what support you need", "textarea", False, [], {"restricted": True, "visible_if": {"field": "pwbd", "equals": "Yes"}, "purpose": "Support and accommodations"}),
    ]),
    ("Contact and address", [
        ("personal_email", "Personal email", "email", True, [], {"purpose": "Contact"}),
        ("mobile", "Mobile number", "phone", True, [], {"purpose": "Urgent messages"}),
        ("alternate_mobile", "Another number we can call", "phone", False, [], {"purpose": "Urgent messages"}),
        ("permanent_address", "Permanent address", "address", True, [], {"purpose": "Records and certificates"}),
        ("hostel_resident", "Do you live in a hostel?", "boolean", True, [], {"purpose": "Records"}),
        ("hostel_name", "Hostel name and room", "text", True, [], {"visible_if": {"field": "hostel_resident", "equals": "Yes"}, "purpose": "Emergency contact"}),
        ("current_address", "Where you live in Delhi", "address", True, [], {"visible_if": {"field": "hostel_resident", "equals": "No"}, "purpose": "Emergency contact"}),
    ]),
    ("Family and emergency contact", [
        ("fathers_name", "Father's or guardian's name", "text", True, [], {"purpose": "Certificates"}),
        ("mothers_name", "Mother's name", "text", False, [], {"purpose": "Certificates"}),
        ("emergency_name", "Emergency contact name", "text", True, [], {"purpose": "Emergencies"}),
        ("emergency_relation", "Relationship", "text", True, [], {"purpose": "Emergencies"}),
        ("emergency_phone", "Emergency contact number", "phone", True, [], {"purpose": "Emergencies"}),
    ]),
    ("Education", [
        ("education", "Previous qualifications", "table", True, ["Qualification", "Board or university", "Year", "Percentage or CGPA"], {"purpose": "Eligibility records"}),
    ]),
    ("Admission", [
        ("entrance_exam", "Entrance test", "choice", True, ["CAT", "CUET (PG)", "Other"], {"types": ["MBA", "MCOM"], "purpose": "Admission records"}),
        ("entrance_score", "Score or percentile", "text", False, [], {"types": ["MBA", "MCOM"], "purpose": "Admission records"}),
        ("specialisation_interest", "Specialisations you are interested in", "multichoice", False, ["Accounting", "Finance", "Human Resource", "International Business", "Marketing"], {"types": ["MCOM"], "purpose": "Elective planning"}),
    ]),
    ("Work and internships", [
        ("work_experience", "Work experience and internships", "table", False, ["Organisation", "Role", "From", "To"], {"types": ["MBA"], "purpose": "Placements"}),
        ("linkedin", "LinkedIn profile", "text", False, [], {"types": ["MBA", "MCOM"], "purpose": "Placements"}),
    ]),
    ("Research", [
        ("research_area", "Research area", "text", True, [], {"types": ["PHD"], "purpose": "Doctoral records"}),
        ("tentative_title", "Tentative thesis title", "text", False, [], {"types": ["PHD"], "purpose": "Doctoral records"}),
        ("supervisor", "Supervisor", "text", True, [], {"types": ["PHD"], "purpose": "Doctoral records"}),
        ("fellowship", "Fellowship", "choice", True, ["JRF", "Non-NET fellowship", "Other", "None"], {"types": ["PHD"], "purpose": "Fellowship payments"}),
        ("coursework_phase", "Coursework phase", "text", False, [], {"types": ["PHD"], "purpose": "Coursework timetable"}),
    ]),
    ("Documents", [
        ("aadhaar_last4", "Last four digits of Aadhaar", "text", False, [], {"restricted": True, "validation": {"pattern": "^[0-9]{4}$"}, "purpose": "Scholarship and fellowship processing", "help": "Only the last four digits. Never type the full number."}),
        ("bank_details", "Bank account for fellowship payments", "textarea", False, [], {"restricted": True, "types": ["PHD"], "purpose": "Fellowship payments"}),
        ("signature", "Your signature", "signature", False, [], {"purpose": "ID card", "help": "Sign on white paper and upload a photo of it."}),
    ]),
]

FORMS = [("MBA profile 2026", "mba-profile", "MBA"), ("M.Com profile 2026", "mcom-profile", "MCOM"), ("PhD scholar profile 2026", "phd-profile", "PHD")]
CITIES = [("New Delhi", "Delhi", "110007"), ("Jaipur", "Rajasthan", "302001"), ("Lucknow", "Uttar Pradesh", "226001"), ("Chandigarh", "Chandigarh", "160017"),
          ("Patna", "Bihar", "800001"), ("Dehradun", "Uttarakhand", "248001"), ("Bhopal", "Madhya Pradesh", "462001"), ("Guwahati", "Assam", "781001")]
PARENTS = ["Rajesh", "Sunil", "Anil", "Manoj", "Vivek", "Sanjay", "Ashok", "Ravi"]
MOTHERS = ["Sunita", "Anita", "Rekha", "Meena", "Kavita", "Pooja", "Neelam", "Asha"]


def build_schemas():
    from modules.academics.models import StudentType

    schemas = {}
    for name, lineage, type_key in FORMS:
        schema, created = FormSchema.objects.get_or_create(lineage=lineage, version=1, defaults={
            "name": name, "status": "published", "published_at": timezone.now(), "consent_text": CONSENT,
            "description": f"Profile for {StudentType.objects.get(key=type_key).name} students."})
        schemas[type_key] = schema
        if not created:
            continue
        schema.audience_types.set([type_key])
        order = 0
        for s_order, (title, fields) in enumerate(SECTIONS, start=1):
            rows = [f for f in fields if not f[5].get("types") or type_key in f[5]["types"]]
            if not rows:
                continue
            section = FormSection.objects.create(schema=schema, title=title, order=s_order)
            for key, label, kind, required, options, extra in rows:
                order += 1
                FormField.objects.create(section=section, key=key, label=label, field_type=kind, required=required, options=options,
                                         restricted=extra.get("restricted", False), visible_if=extra.get("visible_if", {}),
                                         validation=extra.get("validation", {}), purpose=extra.get("purpose", ""),
                                         help_text=extra.get("help", ""), order=order)
    return schemas


def _avatar(student, rng):
    """A coloured square with initials, standing in for a passport photo in the demo."""
    from PIL import Image, ImageDraw, ImageFont

    colours = [(46, 139, 255), (216, 27, 114), (255, 169, 31), (31, 166, 90), (124, 92, 255)]
    image = Image.new("RGB", (300, 360), colours[rng.randrange(len(colours))])
    draw = ImageDraw.Draw(image)
    initials = "".join(p[0] for p in student.full_name.split()[:2]).upper()
    try:
        font = ImageFont.load_default(size=120)
    except TypeError:
        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), initials, font=font)
    draw.text(((300 - (box[2] - box[0])) / 2, (360 - (box[3] - box[1])) / 2 - 20), initials, fill=(255, 255, 255), font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    upload = SimpleUploadedFile(f"photo-{student.pk}.png", buffer.getvalue(), content_type="image/png")
    return StoredFile.from_upload(upload, owner=student.user)


def _answers(student, rng, complete=True):
    first, _, last = student.full_name.partition(" ")
    family = "Singh" if last == "Kaur" else last  # a father's surname is never Kaur
    city, state, pin = rng.choice(CITIES)
    hostel = rng.random() < 0.4
    data = {
        "full_name_records": student.full_name.upper(), "date_of_birth": f"{rng.randint(1999, 2003) if not student.is_phd else rng.randint(1990, 1997)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
        "gender": "Female" if student.gender == "female" else "Male", "blood_group": rng.choice(B), "nationality": "Indian", "pwbd": "No",
        "personal_email": f"{first.lower()}.{last.lower()}{rng.randint(1, 99)}@example.com", "mobile": f"9{rng.randint(100000000, 999999999)}",
        "permanent_address": {"line1": f"{rng.randint(1, 240)}, Sector {rng.randint(1, 60)}", "line2": "Near the market", "city": city, "state": state, "pin": pin},
        "hostel_resident": "Yes" if hostel else "No",
        "fathers_name": f"{rng.choice(PARENTS)} {family}", "mothers_name": f"{rng.choice(MOTHERS)} {last if last == 'Kaur' else family}",
        "emergency_name": f"{rng.choice(PARENTS)} {family}", "emergency_relation": "Father", "emergency_phone": f"9{rng.randint(100000000, 999999999)}",
        "education": [{"Qualification": "Class XII", "Board or university": "CBSE", "Year": "2019", "Percentage or CGPA": f"{rng.randint(78, 97)}%"},
                      {"Qualification": "B.Com (Hons)", "Board or university": "University of Delhi", "Year": "2024", "Percentage or CGPA": f"{rng.randint(65, 90)}%"}],
    }
    if hostel:
        data["hostel_name"] = f"PG Men's Hostel, room {rng.randint(1, 180)}" if data["gender"] == "Male" else f"Meghdoot Hostel, room {rng.randint(1, 180)}"
    else:
        data["current_address"] = {"line1": f"{rng.randint(1, 90)} Mall Road", "line2": "Kamla Nagar", "city": "New Delhi", "state": "Delhi", "pin": "110007"}
    if student.student_type_id in ("MBA", "MCOM"):
        data["entrance_exam"] = "CAT" if student.student_type_id == "MBA" else "CUET (PG)"
        data["entrance_score"] = f"{rng.randint(85, 99)}.{rng.randint(10, 99)} percentile" if student.student_type_id == "MBA" else f"{rng.randint(180, 280)} marks"
    if student.student_type_id == "MBA":
        data["work_experience"] = [{"Organisation": "A consulting firm", "Role": "Summer intern", "From": "2025", "To": "2025"}]
    if student.student_type_id == "MCOM":
        data["specialisation_interest"] = rng.sample(["Accounting", "Finance", "Human Resource", "International Business", "Marketing"], 2)
    if student.is_phd:
        data.update({"research_area": rng.choice(["Behavioural finance", "Corporate governance", "Consumer behaviour", "International trade"]),
                     "supervisor": "Assigned by the department", "fellowship": rng.choice(["JRF", "Non-NET fellowship"]), "coursework_phase": student.section.label})
    if not complete:
        for key in list(data)[rng.randint(6, 12):]:
            data.pop(key, None)
    return data


def seed_demo(ctx):
    schemas = build_schemas()
    if FormResponse.objects.exists():
        return "Profile forms ready; answers already present"
    rng = random.Random(1967)
    personas = ctx.get("persona_students", {})
    aarav, rohan, sana = personas.get("student"), personas.get("phd"), personas.get("mcom")
    office = ctx["users"]["office"]
    counts = {}
    for student in ctx.get("students", []):
        if sana and student.pk == sana.pk:
            continue  # Sana has not started: shows the first-run flow
        if aarav and student.pk == aarav.pk:
            status = "verified"
        elif rohan and student.pk == rohan.pk:
            status = "submitted"
        else:
            roll = rng.random()
            status = "verified" if roll < 0.5 else "submitted" if roll < 0.7 else "draft" if roll < 0.9 else "needs_correction" if roll < 0.95 else None
        if status is None:
            continue
        schema = schemas[student.student_type_id]
        data = _answers(student, rng, complete=status != "draft")
        born = data.pop("date_of_birth", None)  # the date of birth lives on the student record, the one source (people.Student)
        if born:
            student.date_of_birth = datetime.date.fromisoformat(born)
            student.save(update_fields=["date_of_birth", "updated_at"])
        if status != "draft" and student.user_id:
            data["photo"] = str(_avatar(student, rng).pk)
        response = FormResponse(student=student, schema=schema, data=data, status=status, consent_given_at=timezone.now())
        restricted = {"category": rng.choice(["General", "OBC (non-creamy layer)", "SC", "ST", "EWS"]), "aadhaar_last4": f"{rng.randint(1000, 9999)}"}
        if "pwbd" in data:  # a restricted question: its answer is kept in the encrypted store, not in the plain answers
            restricted["pwbd"] = data.pop("pwbd")
        response.set_restricted(restricted)
        if status in ("submitted", "verified", "needs_correction"):
            response.submitted_at = timezone.now() - datetime.timedelta(days=rng.randint(1, 20), hours=rng.randint(1, 20))
        if status == "verified":
            response.verified_by = office
            response.verified_at = response.submitted_at + datetime.timedelta(days=1)
        if status == "needs_correction":
            response.office_comment = "The photo is not clear. Upload a recent passport-size photo on a plain background."
        response.save()
        response.progress = progress(response)
        response.save(update_fields=["progress"])
        counts[status] = counts.get(status, 0) + 1
    return "3 forms, answers: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items()))
