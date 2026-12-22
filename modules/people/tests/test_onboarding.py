"""Bulk onboarding: the student and faculty imports (preview first, nothing saved until confirmed, one transaction), the roles through the
services, the tiers, and sign-in links asked for after an import and sent in the background."""
import io

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core import invitations
from core.models import AuditEvent, Invitation, RoleAssignment, User
from modules.people import onboarding, services
from modules.people.models import Faculty, ImportRun, Staff, Student

STUDENT_HEADER = "name,email,programme,batch,section,enrolment_no,exam_roll_no,phone\n"
FACULTY_HEADER = "email,first_name,last_name,designation,title\n"


def csv_upload(text, name="list.csv"):
    return SimpleUploadedFile(name, text.encode("utf-8"), content_type="text/csv")


def student_line(name, email, programme="mba-ba", batch="2025-27"):
    return f"{name},{email},{programme},{batch},,E1,R1,\n"


@pytest.fixture
def signed_in(client, cast):
    client.force_login(cast.office)
    return client


def counts():
    return {"users": User.objects.count(), "students": Student.objects.count(), "faculty": Faculty.objects.count(), "runs": ImportRun.objects.count()}


# --- the student import: preview first -------------------------------------------------------------------

def test_the_preview_shows_a_problem_per_row_and_saves_nothing(signed_in, cast, make_user):
    Staff.objects.create(full_name="Clerk", designation="Clerk", user=make_user("clerk-staff@test.example", "student"))
    before = counts()
    text = (STUDENT_HEADER + student_line("Good One", "good.one@students.example")
            + student_line("Good One Again", "good.one@students.example")  # the same email twice
            + student_line("", "no.name@students.example")  # no name
            + student_line("Wrong Programme", "wrong@students.example", programme="nope")
            + student_line("Wrong Batch", "wrong.batch@students.example", batch="1999-01")
            + student_line("A Teacher", cast.instructor.user.email)  # belongs to a faculty account
            + student_line("A Clerk", "clerk-staff@test.example"))  # belongs to a staff account
    page = signed_in.post(reverse("people:import"), {"file": csv_upload(text)}).content.decode()
    assert "1 row ready, 6 with problems" in page
    for problem in ("appears twice", "Name is missing", "Unknown programme", "No batch", "faculty or staff account"):
        assert problem in page
    assert counts() == before  # nothing saved at the preview


def test_confirming_the_preview_saves_once_and_gives_the_student_role_through_the_service(signed_in, cast):
    text = STUDENT_HEADER + student_line("Priya Nair", "priya.nair@students.example") + student_line("Ravi Das", "ravi.das@students.example")
    signed_in.post(reverse("people:import"), {"file": csv_upload(text)})
    assert not Student.objects.filter(email="priya.nair@students.example").exists()
    response = signed_in.post(reverse("people:import"), {"confirm": "1"})
    run = ImportRun.objects.get()
    assert response.status_code == 302 and response["Location"] == reverse("people:import_run", args=[run.pk])
    assert (run.created_count, run.updated_count, run.kind, run.by) == (2, 0, "students", cast.office)
    priya = Student.objects.get(email="priya.nair@students.example")
    assert priya.user.has_role("student") and priya.programme.code == "mba-ba" and run.users.count() == 2
    granted = AuditEvent.objects.filter(action="role_granted", summary__contains="Priya Nair").get()
    assert granted.actor == cast.office  # given through assign_role with the signed-in person
    assert AuditEvent.objects.filter(summary="Imported students: 2 new, 0 updated", actor=cast.office).exists()
    assert signed_in.post(reverse("people:import"), {"confirm": "1"}).status_code == 200  # the preview is used up: nothing is imported twice
    assert ImportRun.objects.count() == 1


def test_an_expired_preview_imports_nothing(signed_in):
    response = signed_in.post(reverse("people:import"), {"confirm": "1"})
    assert response.status_code == 200 and "preview expired" in response.content.decode()
    assert not ImportRun.objects.exists()


def test_a_file_with_no_rows_or_too_many_rows_is_refused_with_a_reason(signed_in, monkeypatch):
    page = signed_in.post(reverse("people:import"), {"file": csv_upload(STUDENT_HEADER)}).content.decode()
    assert "no rows" in page
    monkeypatch.setattr(services, "MAX_IMPORT_ROWS", 2)
    text = STUDENT_HEADER + "".join(student_line(f"S{n}", f"s{n}@students.example") for n in range(3))
    assert "at most 2" in signed_in.post(reverse("people:import"), {"file": csv_upload(text)}).content.decode()


def test_a_big_preview_draws_every_problem_and_a_sample_of_the_ready_rows(signed_in, monkeypatch):
    from modules.people import views_onboarding

    monkeypatch.setattr(views_onboarding, "SHOWN_READY", 2)
    text = STUDENT_HEADER + "".join(student_line(f"Student {n}", f"s{n}@students.example") for n in range(6)) + student_line("", "bad@students.example")
    page = signed_in.post(reverse("people:import"), {"file": csv_upload(text)}).content.decode()
    assert "6 rows ready, 1 with problems" in page and "4 more not shown" in page and "Name is missing" in page
    assert page.count("s5@students.example") == 0 and page.count("s0@students.example") == 1


def test_only_office_staff_open_or_confirm_an_import(client, cast):
    for person in (cast.dean, cast.admin, cast.coordinator, cast.instructor.user, cast.student.user):
        client.force_login(person)
        assert client.get(reverse("people:import")).status_code == 403
        assert client.post(reverse("people:import"), {"confirm": "1"}).status_code == 403


def test_the_service_refuses_anyone_but_office_staff(cast):
    checked = services.check_rows([{"name": "X Y", "email": "xy@students.example", "programme": "mba-ba", "batch": "2025-27", "section": ""}])
    for person in (cast.dean, cast.admin, cast.coordinator, cast.instructor.user):
        with pytest.raises(PermissionDenied):
            services.commit_import(checked, False, person)
        with pytest.raises(PermissionDenied):
            services.invite_run(ImportRun.objects.create(kind="students"), person)
    assert not Student.objects.filter(email="xy@students.example").exists()


def test_the_import_saves_all_or_nothing(cast, monkeypatch):
    from modules.people import services as people_services

    checked = services.check_rows([{"name": f"S {n}", "email": f"s{n}@students.example", "programme": "mba-ba", "batch": "2025-27", "section": ""} for n in range(3)])
    real = people_services.assign_role
    calls = []

    def second_fails(user, role, **kwargs):
        calls.append(user.email)
        if len(calls) == 2:
            raise RuntimeError("the database went away")
        return real(user, role, **kwargs)

    monkeypatch.setattr(people_services, "assign_role", second_fails)
    before = counts()
    with pytest.raises(RuntimeError):
        services.commit_import(checked, False, cast.office)
    assert counts() == before


# --- sign-in links after an import --------------------------------------------------------------------------

def test_asking_for_links_at_the_import_queues_them_and_sends_nothing_in_the_request(signed_in, cast):
    text = STUDENT_HEADER + student_line("Priya Nair", "priya.nair@students.example") + student_line("Ravi Das", "ravi.das@students.example")
    signed_in.post(reverse("people:import"), {"file": csv_upload(text), "send_invites": "on"})
    signed_in.post(reverse("people:import"), {"confirm": "1", "send_invites": "on"})
    assert Invitation.objects.filter(status="queued").count() == 2 and not mail.outbox
    assert invitations.send_queued_invitations()["sent"] == 2 and len(mail.outbox) == 2


def test_the_import_page_invites_everyone_who_has_not_set_a_password_yet(signed_in, cast):
    text = STUDENT_HEADER + student_line("Priya Nair", "priya.nair@students.example") + student_line("Ravi Das", "ravi.das@students.example")
    signed_in.post(reverse("people:import"), {"file": csv_upload(text)})
    signed_in.post(reverse("people:import"), {"confirm": "1"})
    run = ImportRun.objects.get()
    url = reverse("people:import_run", args=[run.pk])
    html = signed_in.get(url).content.decode()
    assert "Invite everyone who has not set a password yet" in html and "No link yet" in html
    ravi = User.objects.get(email="ravi.das@students.example")
    ravi.set_password("chosen-1-password")
    ravi.save()
    assert signed_in.post(url, {"action": "invite"}).status_code == 302
    assert list(Invitation.objects.values_list("user__email", flat=True)) == ["priya.nair@students.example"]  # the one who has a password is left out
    invitations.send_queued_invitations()
    html = signed_in.get(url).content.decode()
    assert "Link sent" in html and "Has set a password" in html
    Invitation.objects.filter(user__email="priya.nair@students.example").update(status="failed", last_error="Boom")
    assert "Link could not be sent" in signed_in.get(url).content.decode()
    signed_in.post(url, {"action": "invite"})  # asking again queues the failed one once more
    assert Invitation.objects.filter(user__email="priya.nair@students.example", status="queued").count() == 1


def test_an_unknown_action_on_the_import_page_is_refused(signed_in, cast):
    run = ImportRun.objects.create(kind="students", by=cast.office)
    assert signed_in.post(reverse("people:import_run", args=[run.pk]), {"action": "delete"}).status_code == 403


def test_only_office_staff_open_an_import_or_ask_for_its_links(client, cast):
    run = ImportRun.objects.create(kind="students", by=cast.office)
    for person in (cast.dean, cast.admin, cast.coordinator, cast.instructor.user, cast.student.user):
        client.force_login(person)
        assert client.get(reverse("people:import_run", args=[run.pk])).status_code == 403
        assert client.post(reverse("people:import_run", args=[run.pk]), {"action": "invite"}).status_code == 403
    assert not Invitation.objects.exists()


def test_the_students_page_invites_one_batch(signed_in, cast, structure):
    for n in range(2):
        user = User.objects.create_user(email=f"mba{n}@students.example", first_name=f"Mba{n}")
        Student.objects.create(user=user, student_type_id="MBA", programme=structure["programme"], batch=structure["batch"], full_name=f"Mba {n}", email=user.email)
    html = signed_in.get(reverse("people:students"), {"batch": str(structure["batch"].pk)}).content.decode()
    assert "Invite this batch" in html
    response = signed_in.post(reverse("people:invite_batch"), {"batch": str(structure["batch"].pk)})
    assert response.status_code == 302
    assert sorted(Invitation.objects.values_list("user__email", flat=True)) == ["mba0@students.example", "mba1@students.example"]  # the demo student has a password
    assert signed_in.get(reverse("people:invite_batch")).status_code == 403  # a button, not a page


def test_inviting_a_batch_is_for_office_staff_only(client, cast, structure):
    for person in (cast.dean, cast.admin, cast.coordinator, cast.student.user):
        client.force_login(person)
        assert client.post(reverse("people:invite_batch"), {"batch": str(structure["batch"].pk)}).status_code == 403


# --- the faculty import ---------------------------------------------------------------------------------------

def check(text, by=None):
    return onboarding.check_faculty_rows(services.read_rows(io.BytesIO(text.encode("utf-8"))), by)


def test_the_faculty_preview_shows_a_problem_per_row(cast, make_user):
    Staff.objects.create(full_name="Clerk", designation="Clerk", user=make_user("clerk-staff@test.example", "student"))
    pc = make_user("pc@test.example", "faculty")
    RoleAssignment.objects.create(user=pc, role_id="programme_coordinator", scope_type="programme", scope_id="1")
    text = (FACULTY_HEADER + "new.teacher@uni.example,New,Teacher,professor,Prof.\n"
            + "new.teacher@uni.example,Same,Again,professor,\n"  # repeated
            + ",No,Email,,\n" + "no.first@uni.example,,Name,,\n"
            + f"{cast.student.user.email},A,Student,,\n" + "clerk-staff@test.example,A,Clerk,,\n"
            + "pc@test.example,A,Coordinator,,\n" + f"{cast.instructor.user.email},Meera,Test,,\n"
            + "odd@uni.example,Odd,Designation,Chancellor,\n")
    rows = check(text, cast.office)
    assert not rows[0]["errors"] and "twice" in rows[1]["errors"][0]
    assert "valid email" in rows[2]["errors"][0] and "First name" in rows[3]["errors"][0]
    assert "student" in rows[4]["errors"][0] and "staff member" in rows[5]["errors"][0] and "staff role" in rows[6]["errors"][0]
    assert not rows[7]["errors"] and rows[7]["action"] == "unchanged" and "nothing to change" in rows[7]["note"]  # already a teacher: a note, not an error
    assert "Unknown designation" in rows[8]["errors"][0]


def test_the_faculty_preview_page_saves_nothing(signed_in, cast):
    before = counts()
    page = signed_in.post(reverse("people:import_faculty"), {"file": csv_upload(FACULTY_HEADER + "a.teacher@uni.example,A,Teacher,,\n" + ",,,,\n")}).content.decode()
    assert "1 row ready" in page and "Nothing has been saved yet" in page and "Assistant Professor" in page
    assert counts() == before


def test_a_confirmed_faculty_import_creates_records_accounts_and_the_role_through_the_service(signed_in, cast):
    text = FACULTY_HEADER + "nisha.verma@uni.example,Nisha,Verma,associate professor,Prof.\n" + "arun.rao@uni.example,Arun,Rao,,\n"
    signed_in.post(reverse("people:import_faculty"), {"file": csv_upload(text), "send_invites": "on"})
    assert not Faculty.objects.filter(email="nisha.verma@uni.example").exists()
    response = signed_in.post(reverse("people:import_faculty"), {"confirm": "1", "send_invites": "on"})
    run = ImportRun.objects.get()
    assert response.status_code == 302 and (run.kind, run.created_count, run.updated_count) == ("faculty", 2, 0)
    nisha = Faculty.objects.get(email="nisha.verma@uni.example")
    assert nisha.user.has_role("faculty") and nisha.designation == "associate_professor" and nisha.title == "Prof." and nisha.full_name == "Nisha Verma"
    assert nisha.is_public is False  # not on the public directory until the office lists the person
    assert Faculty.objects.get(email="arun.rao@uni.example").designation == "assistant_professor"
    assert AuditEvent.objects.filter(action="role_granted", summary__contains="Nisha Verma", actor=cast.office).exists()
    assert AuditEvent.objects.filter(object_type="people.Faculty", object_id=str(nisha.pk), actor=cast.office).exists()
    assert Invitation.objects.filter(status="queued").count() == 2 and not mail.outbox  # links wait for the background job


def test_an_existing_record_with_no_account_is_linked_and_not_rewritten(signed_in, cast):
    record = Faculty.objects.create(title="Dr.", full_name="Nisha K. Verma", designation="professor", email="nisha.verma@uni.example", is_public=True)
    page = signed_in.post(reverse("people:import_faculty"), {"file": csv_upload(FACULTY_HEADER + "nisha.verma@uni.example,Nisha,Verma,guest,Mr.\n")}).content.decode()
    assert "linked to a new account" in page
    signed_in.post(reverse("people:import_faculty"), {"confirm": "1"})
    record.refresh_from_db()
    run = ImportRun.objects.get()
    assert (run.created_count, run.updated_count) == (0, 1)
    assert record.user.email == "nisha.verma@uni.example" and record.user.has_role("faculty")
    assert (record.full_name, record.designation, record.is_public) == ("Nisha K. Verma", "professor", True)  # the record itself is left as it was


def test_two_new_teachers_with_the_same_name_get_different_pages(cast):
    checked = check(FACULTY_HEADER + "rakesh.one@uni.example,Rakesh,Kumar,,\n" + "rakesh.two@uni.example,Rakesh,Kumar,,\n", cast.office)
    onboarding.commit_faculty_rows(checked, cast.office)
    assert sorted(Faculty.objects.filter(full_name="Rakesh Kumar").values_list("slug", flat=True)) == ["rakesh-kumar", "rakesh-kumar-2"]


def test_an_account_that_exists_with_no_record_gets_a_record_and_the_role(cast, make_user):
    existing = User.objects.create_user(email="already.here@uni.example", first_name="Already")
    checked = check(FACULTY_HEADER + "already.here@uni.example,Already,Here,,\n", cast.office)
    assert checked[0]["action"] == "add_record" and not checked[0]["errors"]
    run = onboarding.commit_faculty_rows(checked, cast.office)
    assert (run.created_count, run.users.get()) == (1, existing)
    assert Faculty.objects.get(user=existing).full_name == "Already Here" and existing.has_role("faculty")


def test_office_staff_cannot_give_a_sensitive_or_privileged_role_through_the_import(cast):
    checked = check(FACULTY_HEADER + "x.teacher@uni.example,X,Teacher,,\n", cast.office)
    before = counts()
    for role in ("programme_coordinator", "grievance_committee", "office_staff", "dean", "super_admin"):
        with pytest.raises(PermissionDenied):
            onboarding.commit_faculty_rows(checked, cast.office, role_key=role)
    assert counts() == before and not RoleAssignment.objects.filter(user__email="x.teacher@uni.example").exists()


def test_a_refusal_from_assign_role_rolls_the_whole_import_back(cast, monkeypatch):
    checked = check(FACULTY_HEADER + "one@uni.example,One,Teacher,,\n" + "two@uni.example,Two,Teacher,,\n", cast.office)
    real = onboarding.assign_role
    seen = []

    def second_is_refused(user, role, **kwargs):
        seen.append(user.email)
        if len(seen) == 2:
            raise PermissionDenied("You may not give this role to this person.")
        return real(user, role, **kwargs)

    monkeypatch.setattr(onboarding, "assign_role", second_is_refused)
    before = counts()
    with pytest.raises(PermissionDenied):
        onboarding.commit_faculty_rows(checked, cast.office)
    assert counts() == before and not User.objects.filter(email__in=["one@uni.example", "two@uni.example"]).exists()


def test_a_row_that_stopped_being_importable_after_the_preview_is_skipped_at_the_commit(cast):
    checked = check(FACULTY_HEADER + "late@uni.example,Late,Teacher,,\n" + "fine@uni.example,Fine,Teacher,,\n", cast.office)
    Staff.objects.create(full_name="Late Clerk", designation="Clerk", email="late@uni.example")
    run = onboarding.commit_faculty_rows(checked, cast.office)
    assert (run.created_count, run.skipped_count) == (1, 1)
    assert not Faculty.objects.filter(email="late@uni.example").exists() and Faculty.objects.filter(email="fine@uni.example").exists()


def test_only_office_staff_import_faculty(client, cast):
    for person in (cast.dean, cast.admin, cast.coordinator, cast.instructor.user, cast.student.user):
        client.force_login(person)
        assert client.get(reverse("people:import_faculty")).status_code == 403
        assert client.post(reverse("people:import_faculty"), {"confirm": "1"}).status_code == 403
        with pytest.raises(PermissionDenied):
            onboarding.commit_faculty_rows([], person)
    client.force_login(cast.office)
    assert client.get(reverse("people:import_faculty")).status_code == 200
    template = client.get(reverse("people:import_faculty"), {"template": "1"})
    assert template.status_code == 200 and template.content.decode().startswith("email,first_name,last_name,designation,title")


# --- the New academic year page -------------------------------------------------------------------------------

def test_the_new_academic_year_page_lists_the_steps_with_links_for_the_office(signed_in, cast):
    html = signed_in.get(reverse("people:new_year")).content.decode()
    for link in (reverse("academics:structure"), reverse("people:import"), reverse("people:import_faculty"), reverse("core:settings_leavers")):
        assert f'href="{link}"' in html
    assert "Invite everyone who has not set a password yet" in html and "200 every five minutes" in html


def test_the_new_academic_year_page_is_for_the_office_only(client, cast):
    for person in (cast.dean, cast.admin, cast.coordinator, cast.instructor.user, cast.student.user):
        client.force_login(person)
        assert client.get(reverse("people:new_year")).status_code == 403
    client.logout()
    assert client.get(reverse("people:new_year")).status_code == 302
