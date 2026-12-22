"""Demo data for core: approval chains and the demo accounts every other module uses.

Accounts are created here (with roles added by later modules, which know about
programmes and bodies). `ctx["users"]` maps persona keys to User objects.
"""
from .demo import DEMO_PASSWORD, PERSONAS
from .models import ApprovalPolicy, ApprovalStep, User
from .services import assign_role

POLICIES = [
    # key, name, description, steps [(label, role, scope)]
    ("student-event", "Student body event", "Hall bookings and events by a student body.",
     [("Faculty advisor", "faculty_advisor", "student_body"), ("Department office", "office_staff", "any")]),
    ("faculty-booking", "Faculty booking", "Extra classes, guest lectures and meetings booked by faculty.",
     [("Department office", "office_staff", "any")]),
    ("certificate", "Certificate", "Bonafide, character and similar certificates.",
     [("Department office", "office_staff", "any")]),
    ("certificate-dean", "Certificate signed by the Dean", "Letters that need the Dean's approval.",
     [("Department office", "office_staff", "any"), ("Dean", "dean", "any")]),
    ("leave", "Duty or medical leave", "Attendance leave requests from students.",
     [("Programme coordinator", "programme_coordinator", "programme")]),
]


def seed_policies():
    for key, name, description, steps in POLICIES:
        policy, _ = ApprovalPolicy.objects.update_or_create(key=key, defaults={"name": name, "description": description})
        if not policy.steps.exists():
            for order, (label, role, scope) in enumerate(steps, start=1):
                ApprovalStep.objects.create(policy=policy, order=order, label=label, role_id=role, scope=scope)


def seed_demo(ctx):
    seed_policies()
    users = {}
    for persona in PERSONAS:
        first, _, last = persona["name"].replace("Dr. ", "").replace("Prof. ", "").partition(" ")
        user, created = User.objects.get_or_create(email=persona["email"], defaults={"first_name": first, "last_name": last})
        if created or not user.has_usable_password():
            user.set_password(DEMO_PASSWORD)
            user.save()
        users[persona["email"].split("@")[0]] = user
    admin = users["admin"]  # the platform admin: super_admin and website_editor, and (for createsuperuser parity) the superuser flag
    admin.is_staff = True
    admin.is_superuser = True
    admin.save(update_fields=["is_staff", "is_superuser"])
    assign_role(admin, "super_admin")
    assign_role(admin, "website_editor")
    assign_role(users["office"], "office_staff")
    assign_role(users["office2"], "office_staff")  # a second office login, like the first
    assign_role(users["dean"], "dean")  # the Dean opens the office portal: every report, and the Dean's step in approval chains
    ctx["users"] = users
    return "Approval chains and demo accounts ready"
