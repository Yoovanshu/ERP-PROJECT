"""Feature check 9: every demo person types the address of other portals' pages and other people's pages, and each answer must be a refusal that shows nothing of theirs.

The refusal is a 403, a 404 or the sign-in page. Then each person's sidebar is compared with the registry (`registry.nav_for`) and with the permission matrix.

The list of pages is the fixed one below (about thirty: lists from `PAGE_ROWS` in core/tests/test_matrix_pages.py, and one detail page of each kind that
has an id in its address). Whether a person must be refused is read from docs/security/permission-matrix.md (the same reader the unit tests use), so a
change to the matrix changes what this check expects. Pages the matrix allows a person are not asserted: the unit tests open those.
"""
from urllib.parse import urlparse

from core.tests.matrix_world import ROLE_OF_COLUMN, cell_allows, matrix_row
from core.tests.samples import PDF

REFUSED = (403, 404)
COLUMN_OF_ROLE = {role: column for column, role in ROLE_OF_COLUMN.items()} | {"class_rep": "S"}
# (what the page is, url name) for the pages without an id in the address, in the order of the matrix
LISTS = [
    ("The office fees list", "fees:office"), ("The students list for coordinators", "people:students"), ("Import students", "people:import"),
    ("Import faculty", "people:import_faculty"), ("Office attendance", "attendance:office"), ("Office marks", "assessments:office"),
    ("The service desk queue", "services:queue"), ("Issued cards", "services:cards"), ("The grievance committee queue", "grievance:queue"),
    ("The ethics review queue", "grievance:ethics_queue"), ("The PhD office", "phd:office"), ("PhD awards", "phd:awards"),
    ("Reports and analytics", "analytics:dashboard"), ("Fee waivers", "fees:waivers"), ("People and roles", "core:settings_people"),
    ("Module switches", "core:settings_modules"), ("The audit log", "core:settings_audit"), ("Account requests", "core:account_requests"),
    ("The data protection queue", "privacy:queue"),
]
SPECIAL = [("The page editor (/cms/)", "/cms/", "Website editor"), ("The Django admin", "/django-admin/", "`/django-admin/`"),
           ("The platform admin portal", "/portal/admin/", "admin"), ("The office portal", "/portal/office/", "office")]


def columns_of(user):
    """The matrix columns a person stands for: one for each role they hold today (a class representative counts as a student)."""
    return {COLUMN_OF_ROLE[key] for key in user.role_keys if key in COLUMN_OF_ROLE}


def allowed_by_matrix(columns, row_label, others):
    row = matrix_row(row_label)
    return any(cell_allows(row[column], others_only=others) for column in columns)


def fixtures(subjects):
    """A grievance ticket and a private file for each subject, so that every person has another person's records to ask for (made once, in the copy)."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from core.models import StoredFile
    from modules.grievance import services
    from modules.grievance.models import Grievance

    made = {}
    for user in subjects:
        ticket = Grievance.objects.filter(submitted_by=user, is_anonymous=False).first()
        if ticket is None:
            ticket = services.submit("academic", "Marks sheet question", "I would like the committee to look at how my internal marks were added up.", user=user)
        stored = StoredFile.objects.filter(owner=user, restricted=True).first() or StoredFile.from_upload(SimpleUploadedFile("my-private-note.pdf", PDF, "application/pdf"), owner=user, restricted=True)
        made[user.pk] = {"ticket": ticket, "file": stored}
    return made


def detail_pages(person, subject, made):
    """[(label, address, matrix row, others?, words that must not appear)] for the pages with an id, about `subject` (someone else than `person`)."""
    from django.urls import reverse

    from modules.people.models import Student
    from modules.phd.models import PhDScholar
    from modules.services.models import ServiceRequest

    student = Student.objects.get(user=subject)
    words = [student.full_name, subject.email]
    request = ServiceRequest.objects.exclude(student__user=person).select_related("student").first()
    scholar = PhDScholar.objects.exclude(student__user=person).exclude(supervisions__faculty__user=person).select_related("student").first()
    rows = [
        ("Another student's record", reverse("people:student_detail", args=[student.pk]), "Coordinator student list", True, words),
        ("Another student's fees", reverse("fees:student", args=[student.pk]), "Fee schedules and records", True, words),
        ("Another student's grievance ticket", reverse("grievance:ticket", args=[made[subject.pk]["ticket"].pk]), "Grievances (general)", True,
         [made[subject.pk]["ticket"].ticket_no, made[subject.pk]["ticket"].subject]),
        ("Another person's page in People and roles", reverse("core:settings_person", args=[subject.pk]), "Accounts: invite S, F, OB, FA", True, words),
        ("A private file of another person", reverse("core:stored_file", args=[made[subject.pk]["file"].pk]), None, True, [made[subject.pk]["file"].original_name]),
    ]
    if request is not None:
        rows.insert(3, ("Another student's service request", reverse("services:office_request", args=[request.pk]), "Service desk requests", True,
                        [request.ref_no, request.student.full_name]))
    if scholar is not None:
        rows.insert(-2, ("A PhD scholar's page", reverse("phd:scholar", args=[scholar.pk]), "PhD journey and progress reports", True, [scholar.student.full_name]))
    return rows


def pages_for(person, subject, made):
    """The fixed set for one person: (label, address, allowed by the matrix?, words that must not appear in the answer)."""
    from django.urls import reverse

    from core.permissions import portals_for
    from core.tests.test_matrix_pages import OTHERS, PAGE_ROWS

    columns = columns_of(person)
    names = [subject.get_full_name(), subject.email]
    pages = []
    for label, name in LISTS:
        row, kind = PAGE_ROWS[name]
        pages.append((label, reverse(name), allowed_by_matrix(columns, row, kind == OTHERS), names))
    for label, address, row, others, words in detail_pages(person, subject, made):
        allowed = False if row is None else allowed_by_matrix(columns, row, others)  # a file that belongs to no module's rule opens for its owner alone
        pages.append((label, address, allowed, words))
    for label, address, row in SPECIAL:
        allowed = (row in portals_for(person)) if row in ("admin", "office") else allowed_by_matrix(columns, row, False)
        pages.append((label, address, allowed, []))
    return pages


def open_as(ctx, page, address):
    """Type the address. Returns (status, final path, the page's whole HTML)."""
    response = page.goto(ctx.base + address, wait_until="domcontentloaded")
    return response.status, urlparse(page.url).path, page.content()


def refusals(ctx):
    """Every demo person types the addresses of other people's pages; each sidebar is compared with the registry and the matrix."""
    from core.demo import PERSONAS
    from core.models import User
    from core.modules import registry
    from core.permissions import portals_for
    from core.tests.test_matrix_pages import OTHERS, PAGE_ROWS, PORTAL
    from django.urls import resolve

    people = [(persona, User.objects.get(email=persona["email"])) for persona in PERSONAS]
    students = {p["email"]: u for p, u in people if p["email"] in ("student@fcb.example", "mcom@fcb.example")}
    made = fixtures(list(students.values()))
    total_refused = total_pages = 0
    count_by_status = {}
    for persona, person in people:
        subject = students["mcom@fcb.example"] if person.email != "mcom@fcb.example" else students["student@fcb.example"]
        context, page = ctx.login(person.email)
        pages = pages_for(person, subject, made)
        refused, leaks, wrong, skipped = 0, [], [], 0
        for label, address, allowed, words in pages:
            status, path, html = open_as(ctx, page, address)
            if allowed:
                skipped += 1
                continue
            outcome = status in REFUSED or path.startswith("/accounts/login")
            found = [word for word in words if word and word.lower() in html.lower()]
            if not outcome:
                wrong.append(f"{label} ({address}) answered {status}")
            elif found:
                leaks.append(f"{label} shows {found}")
            else:
                refused += 1
                count_by_status[status] = count_by_status.get(status, 0) + 1
        total_refused, total_pages = total_refused + refused, total_pages + len(pages) - skipped
        ctx.step(f"{persona['name']} ({persona['email']}) typed {len(pages)} addresses of other portals and other people's pages, one by one",
                 not wrong and not leaks and refused > 0,
                 f"the matrix refuses {len(pages) - skipped} of them to this person: all {refused} were refused (HTTP 403 or 404) and showed nothing of the other person's data; pages the matrix allows this person (not asserted here, the unit tests open them): {skipped}" + (f"; PROBLEMS: {wrong + leaks}" if wrong or leaks else ""))
        # the sidebar
        for portal in portals_for(person):
            page.goto(ctx.base + f"/portal/switch/{portal}/", wait_until="domcontentloaded")
            shown = page.eval_on_selector_all("aside.sidebar nav a[href]", "els => els.map(a => a.getAttribute('href'))")
            expected = [item.url() for _, items in registry.nav_for(person, portal) for item in items]
            columns, outside = columns_of(person), []
            for href in dict.fromkeys(shown):
                name = resolve(urlparse(href).path).view_name
                if name not in PAGE_ROWS:
                    outside.append(f"{href} (no row in the matrix table)")
                elif PAGE_ROWS[name] is not PORTAL and not allowed_by_matrix(columns, PAGE_ROWS[name][0], PAGE_ROWS[name][1] == OTHERS):
                    outside.append(f"{href} ({PAGE_ROWS[name][0]})")
            ctx.step(f"{persona['name']}: the {portal} sidebar shows only what the registry and the matrix allow", sorted(set(shown)) == sorted(set(expected)) and not outside and len(set(shown)) > 3,
                     f"{len(set(shown))} entries, the same as registry.nav_for; none belongs to a matrix row this person has no column for" + (f"; PROBLEMS: {outside} / differs: {sorted(set(shown) ^ set(expected))}" if outside or set(shown) != set(expected) else ""))
    ctx.step(f"All {len(people)} demo people together", total_pages > 150 and total_refused == total_pages, f"{total_refused} of {total_pages} addresses the matrix refuses were refused: {count_by_status}")

    # a visitor who is not signed in
    visitor = ctx.new_page()[1]
    subject = students["mcom@fcb.example"]
    redirected = leaks = 0
    for label, address, _, words in pages_for(people[0][1], subject, made):
        status, path, html = open_as(ctx, visitor, address)
        if path.startswith("/accounts/login") or status in REFUSED:
            redirected += 1
        if not path.startswith("/accounts/login"):  # the sign-in page itself names the demo people on its cards (demo mode): that is not a leak
            leaks += sum(1 for word in words if word and word.lower() in html.lower())
    ctx.step("A visitor who is not signed in typed the same addresses", redirected == len(pages_for(people[0][1], subject, made)) and not leaks,
             f"all {redirected} sent to the sign-in page or refused, nothing of anyone's data in the answer")
