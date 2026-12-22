"""Demo sign-in personas. Created by `python manage.py seed_demo`; shown on the sign-in
page only when DEMO_MODE is on. All demo people are fictional and use @fcb.example.

Every account has the same password (DEMO_PASSWORD). Each persona has a `kind` (Student, Faculty, Office staff,
Dean and admin) and there are at least two of each kind, so two people can try the same kind of sign-in at the same time.
`python manage.py demo_logins` prints this list as a sheet. A test keeps the "at least two of each kind" promise.

The data protection officer (`dpo@fcb.example`) is a faculty member who also holds the role `data_protection_officer`, so she counts as
a third Faculty persona. She is one of the fictional demo faculty of `modules/academics/seed.py`, never a real member of staff. Like the
other staff personas she has no two-step secret in the seed: where two-step is required (`REQUIRE_TWO_STEP_FOR_STAFF`, as in the
browser check) the site asks her to set it up at her first sign-in, and with it off (the laptop and demo default) she signs in at once.
"""
DEMO_PASSWORD = "fcb-demo-2026"

PERSONAS = [
    {
        "email": "student@fcb.example",
        "kind": "Student",
        "name": "Aarav Mehta",
        "role": "Student, MBA (BA) 2025-27",
        "blurb": "Senior MBA student and convenor of the Analytics Committee. Can book halls.",
        "tone": "marigold",
    },
    {
        "email": "mcom@fcb.example",
        "kind": "Student",
        "name": "Sana Qureshi",
        "role": "Student, M.Com 2026-28, Section B",
        "blurb": "First-year M.Com student filling in her profile.",
        "tone": "neem",
    },
    {
        "email": "phd@fcb.example",
        "kind": "Student",
        "name": "Rohan Verma",
        "role": "PhD scholar",
        "blurb": "Doctoral scholar with coursework, milestones and a supervisor.",
        "tone": "lilac",
    },
    {
        "email": "faculty@fcb.example",
        "kind": "Faculty",
        "name": "Dr. Meera Iyer",
        "role": "Faculty",
        "blurb": "Teaches MBA and M.Com classes, advises the Analytics Committee, supervises a scholar.",
        "tone": "sky",
    },
    {
        "email": "coordinator@fcb.example",
        "kind": "Faculty",
        "name": "Prof. Arjun Sethi",
        "role": "Faculty, programme coordinator",
        "blurb": "Coordinates MBA (BA): electives, timetable drafts and approvals.",
        "tone": "bougainvillea",
    },
    {
        "email": "office@fcb.example",
        "kind": "Office staff",
        "name": "Neha Bhatia",
        "role": "Office staff",
        "blurb": "Runs the student master, the request queue, fees and hall bookings.",
        "tone": "neem",
    },
    {
        "email": "admin@fcb.example",
        "kind": "Dean and admin",
        "name": "Platform admin",
        "role": "Platform admin (super admin and website editor)",
        "blurb": "Accounts, roles, modules, the audit log and the website editor. Cannot read private records or open the office pages.",
        "tone": "lilac",
    },
    {
        "email": "office2@fcb.example",
        "kind": "Office staff",
        "name": "Divya Kapoor",
        "role": "Office staff (second login)",
        "blurb": "A second office login, for trying two staff at once, for example one raising a request while the other works the queue.",
        "tone": "neem",
    },
    {
        "email": "dean@fcb.example",
        "kind": "Dean and admin",
        "name": "Demo Dean",
        "role": "Dean",
        "blurb": "The Dean's login: every report, Programmes at a glance, the last step of letters that need the Dean's approval, and the approval chains.",
        "tone": "lilac",
    },
    {
        "email": "dpo@fcb.example",
        "kind": "Faculty",
        "name": "Dr. Leena Dsouza",
        "role": "Faculty, data protection officer",
        "blurb": "Teaches law and governance and is the data protection officer: works the Requests about data queue, answers people's rights requests and approves anonymising. Has no general access to student records or private files.",
        "tone": "bougainvillea",
    },
]
