"""Requests about a person's own data: due dates, the officer's queue, decisions, erasure by anonymising, correction routing and reminders."""
import datetime

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core import personal_data
from core.models import AuditEvent, User
from modules.privacy import plan, rights, services
from modules.privacy.models import RightsRequest

from .conftest import sign_in


def ask(user, kind="correction", text="My phone number is wrong"):
    return rights.open_request(user, kind, text)


def test_a_request_gets_a_reference_and_a_due_date_30_days_on_and_a_hard_limit_of_90(student, officer, notice):
    row = ask(student.user)
    today = timezone.localdate()
    assert row.ref_no.startswith("RR-") and row.status == "open" and row.due_on == today + datetime.timedelta(days=30)
    assert row.hard_limit_on == today + datetime.timedelta(days=90) and row.days_left() == 30 and not row.is_overdue()
    assert row.is_overdue(today + datetime.timedelta(days=31)) and not row.is_overdue(today + datetime.timedelta(days=30))


def test_the_target_is_a_setting(student, notice, settings):
    settings.RIGHTS_REQUEST_DAYS = 12
    assert ask(student.user).due_on == timezone.localdate() + datetime.timedelta(days=12)


def test_the_person_is_told_the_officers_are_told_and_the_audit_entry_holds_no_words_from_the_request(student, officer, officer2, notice):
    row = ask(student.user, text="Please change my address to 12 Mall Road")
    assert student.user.notifications.filter(title__contains=row.ref_no).exists()
    for person in (officer, officer2):
        assert person.notifications.filter(title__contains=row.ref_no, link=reverse("privacy:request_detail", args=[row.pk])).exists()
    entry = AuditEvent.objects.filter(action="create", object_type="privacy.RightsRequest").latest("id")
    assert row.ref_no in entry.summary and "Mall Road" not in entry.summary + str(entry.changes) and entry.actor == student.user


def test_an_officer_is_not_told_about_their_own_request_and_the_dean_is_asked_to_name_an_officer_when_there_is_none(student, officer, officer2, dean, notice):
    mine = ask(officer)
    assert not officer.notifications.filter(title__startswith="New request").exists() and officer2.notifications.filter(title__startswith="New request").exists()
    from core.models import RoleAssignment

    RoleAssignment.objects.filter(role_id="data_protection_officer").delete()
    nobody = ask(student.user, "grievance", "You used my photo")
    assert dean.notifications.filter(title__contains=nobody.ref_no, link=reverse("core:settings_people")).exists()


def test_what_is_refused(student, notice, db):
    with pytest.raises(services.PrivacyProblem, match="Choose"):
        rights.open_request(student.user, "sell", "x")
    with pytest.raises(services.PrivacyProblem, match="what you want"):
        rights.open_request(student.user, "correction", "  ")
    with pytest.raises(services.PrivacyProblem, match="under 2000"):
        rights.open_request(student.user, "correction", "x" * 2001)
    first = ask(student.user)
    with pytest.raises(services.PrivacyProblem, match=first.ref_no):
        ask(student.user)
    assert rights.open_request(student.user, "access").kind == "access"  # a request to see data needs no words


def test_the_queue_is_sorted_by_due_date_and_marks_the_overdue_ones(client, student, officer, make_user, notice):
    late = ask(student.user, "correction", "Late one")
    RightsRequest.objects.filter(pk=late.pk).update(due_on=timezone.localdate() - datetime.timedelta(days=3))
    other = ask(make_user("p2@test.example", "student"), "grievance", "Second")
    RightsRequest.objects.filter(pk=other.pk).update(due_on=timezone.localdate() + datetime.timedelta(days=2))
    third = ask(make_user("p3@test.example", "student"), "erasure", "Third")
    sign_in(client, officer)
    page = client.get(reverse("privacy:queue")).content.decode()
    assert page.index(late.ref_no) < page.index(other.ref_no) < page.index(third.ref_no)
    assert 'class="is-overdue"' in page and "Overdue" in page and "Hard limit" in page
    assert [r.pk for r in rights.open_requests()] == [late.pk, other.pk, third.pk]


def test_only_the_officer_opens_the_queue_a_request_the_new_notice_page_and_the_list_of_minors(client, student, office, faculty, dean, make_user, officer, notice):
    row = ask(student.user)
    pages = [reverse("privacy:queue"), reverse("privacy:request_detail", args=[row.pk]), reverse("privacy:publish"), reverse("privacy:minors")]
    for person in (student.user, office, faculty.user, dean, make_user("a@test.example", "super_admin"), make_user("w@test.example", "website_editor")):
        sign_in(client, person)
        for page in pages:
            assert client.get(page).status_code == 403, f"{person.email} {page}"
    sign_in(client, officer)
    assert all(client.get(page).status_code == 200 for page in pages)
    sign_in(client, None)
    assert all(client.get(page)["Location"].startswith("/accounts/login/") for page in pages)


def test_the_officer_takes_a_request_and_a_second_press_changes_nothing(student, officer, notice):
    row = ask(student.user)
    rights.take(row, officer)
    row.refresh_from_db()
    assert row.status == "in_progress" and row.assigned_to == officer
    before = AuditEvent.objects.count()
    rights.take(row, officer)
    assert AuditEvent.objects.count() == before


def test_the_officer_closes_a_request_with_a_reply_and_the_person_is_told(student, officer, notice):
    row = ask(student.user)
    rights.decide(row, officer, "completed", "Your phone number was corrected.")
    row.refresh_from_db()
    assert row.status == "completed" and row.decided_by == officer and row.decided_at and row.decision_note == "Your phone number was corrected."
    told = student.user.notifications.filter(title__startswith=f"Your request {row.ref_no}").latest("created_at")
    assert told.body == "Your phone number was corrected." and told.link == reverse("privacy:my_data")
    entry = AuditEvent.objects.filter(action="approve", object_type="privacy.RightsRequest").latest("id")
    assert row.ref_no in entry.summary and "corrected" not in entry.summary + str(entry.changes)
    with pytest.raises(services.PrivacyProblem, match="already closed"):
        rights.decide(row, officer, "refused", "Changed my mind")


def test_a_refusal_needs_a_reason_and_is_audited_as_a_rejection(student, officer, notice):
    row = ask(student.user, "erasure", "Erase me")
    with pytest.raises(services.PrivacyProblem, match="Write the reply"):
        rights.decide(row, officer, "refused", " ")
    with pytest.raises(services.PrivacyProblem, match="Approve erasure"):
        rights.decide(row, officer, "completed", "Done")
    rights.decide(row, officer, "refused", "The law makes us keep your academic record.")
    row.refresh_from_db()
    assert row.status == "refused" and AuditEvent.objects.filter(action="reject", object_type="privacy.RightsRequest").exists()
    assert not personal_data.is_anonymised(User.objects.get(pk=student.user.pk))


def test_nobody_but_an_officer_decides_and_an_officer_never_decides_their_own_request(student, officer, officer2, office, dean, notice, make_user):
    row = ask(student.user)
    for person in (student.user, office, dean, make_user("a@test.example", "super_admin")):
        with pytest.raises(PermissionDenied):
            rights.decide(row, person, "completed", "Done")
        with pytest.raises(PermissionDenied):
            rights.take(row, person)
    mine = ask(officer)
    for act in (lambda: rights.take(mine, officer), lambda: rights.decide(mine, officer, "completed", "Done"), lambda: rights.approve_erasure(mine, officer, "Done")):
        with pytest.raises(PermissionDenied, match="about you"):
            act()
    rights.decide(mine, officer2, "completed", "Done")  # another officer can
    assert RightsRequest.objects.get(pk=mine.pk).status == "completed"


def test_the_officer_page_refuses_to_act_on_their_own_request(client, officer, notice):
    mine = ask(officer)
    sign_in(client, officer)
    url = reverse("privacy:request_detail", args=[mine.pk])
    page = client.get(url).content.decode()
    assert "This request is about you" in page and "Take this request" not in page and "Close as done" not in page
    assert client.post(url, {"action": "done", "note": "Self service"}).status_code == 403
    assert RightsRequest.objects.get(pk=mine.pk).status == "open"


def test_the_officer_page_does_the_whole_job(client, student, officer, notice):
    row = ask(student.user, "grievance", "You shared my number")
    sign_in(client, officer)
    url = reverse("privacy:request_detail", args=[row.pk])
    assert "You shared my number" in client.get(url).content.decode()
    client.post(url, {"action": "take"})
    assert RightsRequest.objects.get(pk=row.pk).status == "in_progress"
    assert client.post(url, {"action": "done", "note": ""}).status_code == 200  # no reply: the page stays and says so
    client.post(url, {"action": "done", "note": "We looked into it and stopped sharing it."})
    assert RightsRequest.objects.get(pk=row.pk).status == "completed"


# --- erasure -------------------------------------------------------------------------------------------------------------------------

def sensitive_answers(student):
    from modules.profiles.models import FormResponse, FormSchema

    schema = FormSchema.objects.create(name="Profile", lineage="p", status="published", published_at=timezone.now())
    response = FormResponse.objects.create(student=student, schema=schema, data={"mothers_name": "Sunita Rao"})
    response.set_restricted({"category": "SC"})
    response.save()
    return response


def test_the_erasure_plan_lists_kinds_and_counts_and_never_what_a_record_says(student, notice):
    sensitive_answers(student)
    found = plan.erasure_plan(student.user)
    text = repr(found)
    assert found["tables"] > 3 and found["rows"] >= found["tables"] and found["restricted"] and not found["phd"] and not found["done"]
    tables = {item["table"]: item for item in found["items"]}
    assert tables["Form responses"]["rows"] == 1 and ("Data", "emptied") in tables["Form responses"]["replaced"]
    for secret in ("Sunita Rao", "Asha Rao", student.user.email, "SC"):
        assert secret not in text, secret


def test_approving_erasure_anonymises_the_person_closes_the_request_and_tells_them_by_email(student, officer, dean, notice, django_capture_on_commit_callbacks):
    sensitive_answers(student)
    row = ask(student.user, "erasure", "Please erase my data, my number is 9812345678")
    address = student.user.email
    with django_capture_on_commit_callbacks(execute=True):
        summary = rights.approve_erasure(row, officer, "Your data was anonymised. Your academic record is kept.")
    person = User.objects.get(pk=student.user.pk)
    row.refresh_from_db()
    assert summary and personal_data.is_anonymised(person) and not person.is_active
    assert row.status == "completed" and row.decided_by == officer and "9812345678" not in row.details and row.decision_note.startswith("Your data was anonymised")
    assert mail.outbox and mail.outbox[-1].to == [address] and "anonymised" in mail.outbox[-1].body
    entry = AuditEvent.objects.filter(action="anonymise").latest("id")
    assert row.ref_no in str(entry.changes["reason"]) and "9812345678" not in str(entry.changes) and address not in str(entry.changes)
    assert dean.notifications.filter(title__contains=row.ref_no).exists()  # restricted answers were included: the Dean is told, with no name
    assert student.full_name not in dean.notifications.get(title__contains=row.ref_no).body


def test_erasure_is_refused_for_a_wrong_kind_a_missing_reply_the_last_admin_and_the_wrong_person_and_changes_nothing(student, officer, office, make_user, notice):
    correction = ask(student.user)
    with pytest.raises(services.PrivacyProblem, match="not an erasure"):
        rights.approve_erasure(correction, officer, "Done")
    erase = ask(make_user("p@test.example", "student"), "erasure", "Erase me")
    with pytest.raises(services.PrivacyProblem, match="Write the reply"):
        rights.approve_erasure(erase, officer, "")
    with pytest.raises(PermissionDenied):
        rights.approve_erasure(erase, office, "Done")
    admin = make_user("admin@test.example", "super_admin")
    last = ask(admin, "erasure", "Erase me")
    with pytest.raises(services.PrivacyProblem, match="last"):
        rights.approve_erasure(last, officer, "Done")
    for pending in (erase, last):
        pending.refresh_from_db()
        assert pending.status == "open"
    assert not personal_data.is_anonymised(User.objects.get(pk=admin.pk))


# --- corrections -----------------------------------------------------------------------------------------------------------------------

def test_a_correction_for_a_student_goes_to_office_staff_with_a_link_to_the_record(student, officer, office, notice):
    row = ask(student.user, "correction", "My name is spelt Asha Roa")
    rights.route_correction(row, officer)
    row.refresh_from_db()
    assert row.status == "in_progress" and row.routed_at and row.assigned_to == officer
    told = office.notifications.get(title__contains=row.ref_no)
    assert told.link == reverse("people:student_detail", args=[student.pk]) and "Asha Roa" in told.body
    assert not AuditEvent.objects.filter(summary__contains="Asha Roa").exists()


def test_a_correction_for_a_teacher_goes_to_the_faculty_list_and_one_for_nobody_with_a_record_is_decided_by_the_officer(faculty, officer, office, make_user, notice):
    row = ask(faculty.user, "correction", "My designation is wrong")
    rights.route_correction(row, officer)
    assert office.notifications.get(title__contains=row.ref_no).link == reverse("people:faculty")
    admin = make_user("admin@test.example", "super_admin")
    with pytest.raises(services.PrivacyProblem, match="no student or faculty record"):
        rights.route_correction(ask(admin, "correction", "Fix my name"), officer)
    with pytest.raises(services.PrivacyProblem, match="Only a correction"):
        rights.route_correction(ask(admin, "grievance", "Not fair"), officer)


# --- reminders -------------------------------------------------------------------------------------------------------------------------

def test_the_officers_are_reminded_seven_days_before_the_due_date_once(student, officer, officer2, notice):
    row = ask(student.user)
    today = timezone.localdate()
    assert rights.remind_job(today) == "no request is due soon"
    assert "1 reminder" in rights.remind_job(today + datetime.timedelta(days=23))  # 7 days to go
    assert rights.remind_job(today + datetime.timedelta(days=24)) == "no request is due soon"  # once only
    for person in (officer, officer2):
        assert person.notifications.filter(title=f"Request {row.ref_no} is due soon").count() == 1
    assert not student.user.notifications.filter(title__contains="due soon").exists()


def test_an_overdue_request_is_reminded_to_the_officer_who_took_it(student, officer, officer2, notice):
    row = ask(student.user)
    rights.take(row, officer2)
    RightsRequest.objects.filter(pk=row.pk).update(due_on=timezone.localdate() - datetime.timedelta(days=2))
    rights.remind_job()
    assert officer2.notifications.filter(title=f"Request {row.ref_no} is overdue").exists() and not officer.notifications.filter(title__contains="overdue").exists()


def test_a_closed_request_is_not_reminded(student, officer, notice):
    row = ask(student.user)
    rights.decide(row, officer, "completed", "Done")
    assert rights.remind_job(timezone.localdate() + datetime.timedelta(days=40)) == "no request is due soon"
