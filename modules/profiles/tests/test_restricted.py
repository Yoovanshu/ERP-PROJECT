"""Restricted profile answers (category, disability, Aadhaar, bank): office staff only, a reason every time, audited without values,
encrypted change requests, exports that tell the Dean, and a designer who cannot switch protection off."""
import datetime
import io

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils import timezone

from core.models import AuditEvent, Notification
from modules.profiles import restricted, services
from modules.profiles.forms import FieldForm
from modules.profiles.models import FieldChangeRequest, FormField, FormResponse, FormSchema, FormSection

AADHAAR = "1234 5678 9012"
GOOD_REASON = "Checking the category certificate for a scholarship form"


@pytest.fixture
def form(structure, student):
    """A published form with one plain and two restricted questions, and the student's verified answers."""
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="published", published_at=timezone.now())
    schema.audience_types.add("MBA")
    section = FormSection.objects.create(schema=schema, title="About you", order=1)
    fields = {key: FormField.objects.create(section=section, key=key, label=label, purpose="Identity checks", restricted=hidden, order=n)
              for n, (key, label, hidden) in enumerate([("blood_group", "Blood group", False), ("aadhaar", "Aadhaar number", True),
                                                        ("category", "Category", True)], start=1)}
    response = FormResponse.objects.create(student=student, schema=schema, status="verified", data={"blood_group": "B+"})
    response.set_restricted({"aadhaar": AADHAAR, "category": "OBC"})
    response.save()
    return {"schema": schema, "section": section, "fields": fields, "response": response}


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


def events(action):
    return AuditEvent.objects.filter(action=action)


def audit_text(event):
    return f"{event.summary} {event.changes}"


# --- opening restricted answers ----------------------------------------------------------------------------

def test_office_staff_open_restricted_answers_only_with_a_written_reason(form, office, client):
    url = reverse("profiles:reveal", args=[form["response"].pk])
    client.force_login(office)
    assert "Why do you need to see them" in client.get(url).content.decode()  # GET shows only the small form
    assert not events("view_restricted").exists()
    for reason in ("", "   ", "too short"):
        page = client.post(url, {"reason": reason}).content.decode()
        assert "short reason" in page and AADHAAR not in page
    assert not events("view_restricted").exists()
    page = client.post(url, {"reason": GOOD_REASON}).content.decode()
    assert AADHAAR in page and "OBC" in page and "recorded in the audit log" in page


def test_every_look_is_audited_with_the_reason_and_never_the_answers(form, office, client):
    client.force_login(office)
    client.post(reverse("profiles:reveal", args=[form["response"].pk]), {"reason": GOOD_REASON})
    event = events("view_restricted").get()
    assert event.actor == office and event.object_id == str(form["response"].pk)
    assert event.changes["reason"] == GOOD_REASON and sorted(event.changes["fields"]) == ["aadhaar", "category"]
    assert GOOD_REASON in event.summary and "Asha Rao" in event.summary
    assert AADHAAR not in audit_text(event) and "OBC" not in audit_text(event)


def test_the_dean_the_super_admin_and_everyone_else_are_refused(form, dean, admin, faculty, student, make_user, client):
    url = reverse("profiles:reveal", args=[form["response"].pk])
    coordinator = make_user("pc@test.example", "faculty", "programme_coordinator", scope={"programme_coordinator": ("programme", form["response"].student.programme_id)})
    for person in (dean, admin, faculty.user, student.user, coordinator):
        client.force_login(person)
        assert client.get(url).status_code == 403, person
        assert client.post(url, {"reason": GOOD_REASON}).status_code == 403, person
    assert not events("view_restricted").exists()
    with pytest.raises(PermissionDenied):
        restricted.reveal(form["response"], dean, GOOD_REASON)


def test_the_review_page_tells_the_dean_that_only_office_staff_open_them(form, dean, office, client):
    client.force_login(dean)
    page = client.get(reverse("profiles:review", args=[form["response"].pk])).content.decode()
    assert "Only office staff can open them" in page and "Show restricted answers" not in page and AADHAAR not in page
    client.force_login(office)
    assert "Show restricted answers" in client.get(reverse("profiles:review", args=[form["response"].pk])).content.decode()


# --- change requests on restricted answers --------------------------------------------------------------------

def ask_change(form, student, new_value="Aadhaar 9999 8888 7777"):
    return services.request_change(form["response"], form["fields"]["aadhaar"], new_value, "I made a typing mistake", student.user)


def test_a_change_request_for_a_restricted_answer_keeps_both_values_encrypted(form, student):
    change = ask_change(form, student)
    change.refresh_from_db()
    assert change.restricted is True
    assert AADHAAR not in str(change.old_value) and "9999" not in str(change.new_value)
    assert change.values() == (AADHAAR, "Aadhaar 9999 8888 7777")


def test_a_change_request_for_a_plain_answer_stays_readable(form, student):
    change = services.request_change(form["response"], form["fields"]["blood_group"], "O+", "Wrong group", student.user)
    assert change.restricted is False and change.old_value == "B+" and change.new_value == "O+"


def test_the_changes_page_never_prints_a_restricted_value(form, student, office, dean, client):
    ask_change(form, student)
    for person in (office, dean):
        client.force_login(person)
        page = client.get(reverse("profiles:changes")).content.decode()
        assert "restricted question" in page and AADHAAR not in page and "9999" not in page
    assert not events("view_restricted").exists()


def test_the_values_of_a_restricted_change_open_only_with_a_reason_and_are_audited(form, student, office, dean, client):
    change = ask_change(form, student)
    url = reverse("profiles:change_reveal", args=[change.pk])
    client.force_login(dean)
    assert client.get(url).status_code == 403 and client.post(url, {"reason": GOOD_REASON}).status_code == 403
    client.force_login(office)
    assert AADHAAR not in client.post(url, {"reason": "no"}).content.decode()
    page = client.post(url, {"reason": GOOD_REASON}).content.decode()
    assert AADHAAR in page and "9999 8888 7777" in page
    event = events("view_restricted").get()
    assert event.object_type == "profiles.FieldChangeRequest" and event.changes["reason"] == GOOD_REASON
    assert AADHAAR not in audit_text(event) and "9999" not in audit_text(event)


def test_approving_a_restricted_change_updates_the_encrypted_store_and_audits_no_value(form, student, office):
    change = ask_change(form, student)
    services.decide_change(change, True, office)
    form["response"].refresh_from_db()
    assert form["response"].restricted_data["aadhaar"] == "Aadhaar 9999 8888 7777"
    assert "aadhaar" not in form["response"].data
    event = events("approve").filter(object_type="profiles.FieldChangeRequest").get()
    assert event.changes["before"] == {"field": "aadhaar", "restricted": True}
    assert "9999" not in audit_text(event) and AADHAAR not in audit_text(event)


def test_only_office_staff_decide_changes_and_verify_profiles(form, student, dean, admin, office, client):
    change = ask_change(form, student)
    for person in (dean, admin):
        with pytest.raises(PermissionDenied):
            services.decide_change(change, True, person)
        with pytest.raises(PermissionDenied):
            services.verify(form["response"], person)
    client.force_login(dean)
    assert client.get(reverse("profiles:changes")).status_code == 200  # the Dean reads
    assert client.post(reverse("profiles:changes"), {"change": str(change.pk), "decision": "approve"}).status_code == 403
    assert client.post(reverse("profiles:verification"), {"action": "bulk_verify", "ids": [str(form["response"].pk)]}).status_code == 403
    assert client.post(reverse("profiles:remind"), {"section": str(student.section_id)}).status_code == 403
    change.refresh_from_db()
    assert change.status == "pending"


def test_the_student_can_ask_for_a_change_and_a_missing_profile_does_not_crash(form, student, client):
    client.force_login(student.user)
    client.post(reverse("profiles:change_request"), {"key": "aadhaar", "new_value": "5555 6666 7777", "reason": "Typing mistake"})
    assert FieldChangeRequest.objects.get().restricted is True
    FormResponse.objects.all().delete()
    FormSchema.objects.all().update(status="retired")
    assert client.post(reverse("profiles:change_request"), {"key": "aadhaar", "new_value": "x", "reason": "y"}).status_code == 403  # no form: refused, not a 500


# --- exports --------------------------------------------------------------------------------------------------------

def export_post(client, form, **extra):
    data = {"schema": str(form["schema"].pk), "keys": ["blood_group", "aadhaar"]}
    data.update(extra)
    return client.post(reverse("profiles:export"), data)


def test_an_export_with_restricted_columns_needs_a_reason_and_office_staff(form, office, client):
    client.force_login(office)
    response = export_post(client, form, include_restricted="on")
    assert response.status_code == 200 and "text/html" in response["Content-Type"]  # back to the form with an error, no file
    assert not events("export").exists()
    response = export_post(client, form, include_restricted="on", reason=GOOD_REASON)
    assert response["Content-Type"].startswith("application/vnd.openxmlformats")


def test_that_export_is_audited_with_the_students_and_never_the_values(form, student, office, client):
    client.force_login(office)
    export_post(client, form, include_restricted="on", reason=GOOD_REASON)
    event = events("export").get()
    assert event.actor == office and event.changes["count"] == 1 and event.changes["students"] == [str(student.pk)]
    assert event.changes["restricted_fields"] == ["aadhaar"] and event.changes["reason"] == GOOD_REASON
    assert AADHAAR not in audit_text(event)


def test_every_current_dean_is_told_and_an_ended_dean_is_not(form, office, dean, make_user, client):
    second = make_user("dean2@test.example", "dean", first_name="Dev")
    past = make_user("former@test.example", "dean", first_name="Fay")
    past.role_assignments.update(valid_until=datetime.date.today() - datetime.timedelta(days=3))
    client.force_login(office)
    export_post(client, form, include_restricted="on", reason=GOOD_REASON)
    for person in (dean, second):
        note = Notification.objects.get(user=person, title="Restricted student data was exported")
        assert "1 students" in note.body and GOOD_REASON in note.body and AADHAAR not in note.body
    assert not Notification.objects.filter(user=past).exists()
    assert not Notification.objects.filter(user=office).exists()


def test_the_dean_cannot_export_restricted_answers_but_can_export_the_rest(form, dean, client):
    client.force_login(dean)
    refused = export_post(client, form, include_restricted="on", reason=GOOD_REASON)
    assert "text/html" in refused["Content-Type"] and "Only office staff can export restricted answers" in refused.content.decode()
    assert not events("export").exists()
    plain = export_post(client, form, keys=["blood_group"])
    assert plain["Content-Type"].startswith("application/vnd.openxmlformats")
    assert events("export").get().changes["count"] == 1


def test_a_plain_export_leaves_restricted_columns_out_even_if_picked(form, office, client):
    client.force_login(office)
    from openpyxl import load_workbook

    response = export_post(client, form)  # aadhaar picked, include_restricted not ticked
    sheet = load_workbook(io.BytesIO(response.content)).active
    assert [c.value for c in sheet[2]][-1] == "(restricted)" and AADHAAR not in str([[c.value for c in row] for row in sheet.iter_rows()])


# --- the designer ---------------------------------------------------------------------------------------------------

def field_data(form, key, label, restricted_on):
    data = {"section": str(form["section"].pk), "label": label, "key": key, "field_type": "text", "purpose": "Identity checks", "lock_after_verify": "on"}
    if restricted_on:
        data["restricted"] = "on"
    return data


def test_a_designer_cannot_unrestrict_a_question_that_already_has_answers(form):
    field = form["fields"]["aadhaar"]
    editor = FieldForm(field_data(form, "aadhaar", "Aadhaar number", False), instance=field, schema=form["schema"])
    assert not editor.is_valid() and "already answered" in editor.errors["restricted"][0]
    field.refresh_from_db()
    assert field.restricted is True


def test_a_designer_can_unrestrict_a_question_nobody_has_answered_and_can_restrict_any(form):
    empty = FormField.objects.create(section=form["section"], key="bank_account", label="Bank account", purpose="Scholarship", restricted=True, order=9)
    editor = FieldForm(field_data(form, "bank_account", "Bank account", False), instance=empty, schema=form["schema"])
    assert editor.is_valid(), editor.errors
    plain = form["fields"]["blood_group"]
    editor = FieldForm(field_data(form, "blood_group", "Blood group", True), instance=plain, schema=form["schema"])
    assert editor.is_valid(), editor.errors


def test_publishing_a_form_that_newly_restricts_a_question_encrypts_the_existing_answers(form, student, office):
    form["response"].data = {"blood_group": "B+", "disability": "None declared"}
    form["response"].save()
    FormField.objects.create(section=form["section"], key="disability", label="Disability", purpose="Support", restricted=True, order=8)
    draft = services.new_draft(form["schema"], office)
    services.publish(draft, office)
    form["response"].refresh_from_db()
    assert "disability" not in form["response"].data and form["response"].restricted_data["disability"] == "None declared"
    event = events("update").get(summary__contains="newly restricted")
    assert event.changes["after"]["encrypted_answers"] == 1 and "None declared" not in audit_text(event)


# --- the super admin ------------------------------------------------------------------------------------------------

def test_the_super_admin_opens_none_of_the_office_pages_of_the_profile_builder(form, admin, student, client):
    change = ask_change(form, student)
    client.force_login(admin)
    pages = [reverse(name) for name in ("profiles:forms", "profiles:verification", "profiles:changes", "profiles:export")]
    pages += [reverse("profiles:builder", args=[form["schema"].pk]), reverse("profiles:preview", args=[form["schema"].pk]),
              reverse("profiles:review", args=[form["response"].pk]), reverse("profiles:reveal", args=[form["response"].pk]),
              reverse("profiles:change_reveal", args=[change.pk])]
    for url in pages:
        assert client.get(url).status_code == 403, url


def test_the_dean_and_office_staff_both_design_forms(form, dean, office, client):
    for person in (dean, office):
        client.force_login(person)
        assert client.get(reverse("profiles:forms")).status_code == 200
        assert client.get(reverse("profiles:builder", args=[form["schema"].pk])).status_code == 200
