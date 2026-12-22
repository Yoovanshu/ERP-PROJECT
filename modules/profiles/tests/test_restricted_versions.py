"""A question is restricted when ANY version of its form marks it: later versions, reordered questions and old change requests do not undo that."""
import io

import pytest
from django.urls import reverse
from openpyxl import load_workbook

from core.models import AuditEvent
from modules.profiles import restricted, services
from modules.profiles.models import FieldChangeRequest, FormField, FormResponse, FormResponseRevision, FormSchema, FormSection


@pytest.fixture
def v1(structure, student, office):
    """A published first version where "category" is still an ordinary question, and the student's verified answers."""
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="draft")
    schema.audience_types.add("MBA")
    section = FormSection.objects.create(schema=schema, title="About you", order=1)
    FormField.objects.create(section=section, key="blood_group", label="Blood group", purpose="Identity checks", order=1)
    FormField.objects.create(section=section, key="category", label="Category", purpose="Scholarships", order=2)
    services.publish(schema, office)
    return schema


@pytest.fixture
def answered(v1, student):
    return FormResponse.objects.create(student=student, schema=v1, status="verified", data={"blood_group": "B+", "category": "OBC"})


def make_category_restricted(v1, office, reorder=False):
    """The office marks "category" restricted in version 2 (optionally moving it to the top) and publishes."""
    v2 = services.new_draft(v1, office)
    field = FormField.objects.get(section__schema=v2, key="category")
    field.restricted = True
    if reorder:
        field.order = 0
    field.save()
    services.publish(v2, office)
    return v2


def export_as(client, person, schema, keys):
    client.force_login(person)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    out = client.post(reverse("profiles:export"), {"schema": str(schema.pk), "keys": keys})
    assert out["Content-Type"].startswith("application/vnd.openxmlformats"), out.content[:200]
    return [[c.value for c in row] for row in load_workbook(io.BytesIO(out.content)).active.iter_rows()]


@pytest.mark.parametrize("reorder", [False, True])
def test_a_question_made_restricted_in_a_later_version_is_not_exported_in_clear_to_the_dean(v1, answered, office, make_user, client, reorder):
    dean = make_user("dean@test.example", "dean")
    v2 = make_category_restricted(v1, office, reorder=reorder)
    answered.refresh_from_db()
    assert "category" not in answered.data and answered.restricted_data["category"] == "OBC"
    rows = export_as(client, dean, v2, ["blood_group", "category"])
    assert "OBC" not in str(rows) and "(restricted)" in str(rows) and "B+" in str(rows)


def test_a_question_restricted_in_an_older_version_stays_restricted_in_an_export_even_if_the_latest_row_is_plain(v1, answered, office, student):
    make_category_restricted(v1, office)
    FormField.objects.filter(section__schema__version=1, key="category").update(restricted=True)  # the older version marks it ...
    FormField.objects.filter(section__schema__version=2, key="category").update(restricted=False)  # ... the latest row does not
    header, rows = services.export_rows("mba-profile", ["blood_group", "category"], [answered])
    assert rows[0][-1] == "(restricted)"
    header, rows = services.export_rows("mba-profile", ["blood_group", "category"], [answered], include_restricted=True)
    assert rows[0][-1] == "OBC" and rows[0][-2] == "B+"


def test_office_staff_still_export_the_restricted_column_with_a_reason(v1, answered, office, client):
    v2 = make_category_restricted(v1, office, reorder=True)
    client.force_login(office)
    session = client.session
    session["two_step_ok"] = True
    session.save()
    out = client.post(reverse("profiles:export"), {"schema": str(v2.pk), "keys": ["blood_group", "category"], "include_restricted": "on",
                                                   "reason": "Checking certificates for the scholarship"})
    rows = [[c.value for c in row] for row in load_workbook(io.BytesIO(out.content)).active.iter_rows()]
    assert "OBC" in str(rows)


def test_publishing_seals_a_waiting_change_request_and_clears_the_old_revision_copies(v1, answered, student, office):
    change = services.request_change(answered, FormField.objects.get(section__schema=v1, key="category"), "General", "Wrong certificate used", student.user)
    assert change.restricted is False and change.old_value == "OBC" and change.new_value == "General"
    FormResponseRevision.objects.create(response=answered, data_before={"blood_group": "B+", "category": "OBC"},
                                        data_after={"blood_group": "B+", "category": "General"}, changed_by=student.user, note="Changed Category")
    make_category_restricted(v1, office)
    change.refresh_from_db()
    assert change.restricted is True and change.old_value != "OBC" and "General" not in str(change.new_value)
    assert change.values() == ("OBC", "General")  # the audited reveal step still opens it
    revision = FormResponseRevision.objects.get(response=answered)
    assert revision.data_before == {"blood_group": "B+"} and revision.data_after == {"blood_group": "B+"}
    event = AuditEvent.objects.get(action="update", summary__contains="newly restricted")
    assert event.changes["after"]["sealed_change_requests"] == 1 and event.changes["after"]["cleared_revisions"] == 1
    assert "OBC" not in f"{event.summary} {event.changes}"


def test_publishing_twice_does_nothing_the_second_time(v1, answered, student, office):
    services.request_change(answered, FormField.objects.get(section__schema=v1, key="category"), "General", "Wrong certificate used", student.user)
    v2 = make_category_restricted(v1, office)
    sealed = FieldChangeRequest.objects.get().old_value
    assert restricted.protect_existing_answers(v2, office) == 0
    assert FieldChangeRequest.objects.get().old_value == sealed


def test_approving_an_old_change_request_for_a_now_restricted_question_writes_no_clear_value_to_the_audit_log(v1, answered, student, office):
    change = services.request_change(answered, FormField.objects.get(section__schema=v1, key="category"), "OtherCat9", "Wrong certificate used", student.user)
    make_category_restricted(v1, office)
    change = FieldChangeRequest.objects.get(pk=change.pk)
    services.decide_change(change, True, office)
    answered.refresh_from_db()
    assert "category" not in answered.data and answered.restricted_data["category"] == "OtherCat9"
    entry = AuditEvent.objects.filter(object_type="profiles.FieldChangeRequest", action="approve").latest("id")
    text = f"{entry.summary} {entry.changes}"
    assert "OtherCat9" not in text and "OBC" not in text and entry.changes["after"]["restricted"] is True
    for revision in FormResponseRevision.objects.filter(response=answered):
        assert "OtherCat9" not in str(revision.data_before) + str(revision.data_after) and "OBC" not in str(revision.data_before) + str(revision.data_after)


def test_a_change_request_still_clear_in_the_row_is_sealed_when_it_is_decided_after_the_question_became_restricted(v1, answered, office):
    """A request that slipped past the sealing at publish (made on the old version after it) is treated as restricted when it is decided."""
    make_category_restricted(v1, office)
    answered.refresh_from_db()
    clear = FieldChangeRequest.objects.create(response=answered, field_key="category", old_value="OBC", new_value="OtherCat9", reason="Certificate", restricted=False)
    services.decide_change(clear, True, office)
    clear.refresh_from_db()
    answered.refresh_from_db()
    assert clear.restricted is True and clear.old_value != "OBC" and "OtherCat9" not in str(clear.new_value)
    assert "category" not in answered.data and answered.restricted_data["category"] == "OtherCat9"
    entry = AuditEvent.objects.filter(object_type="profiles.FieldChangeRequest", action="approve").latest("id")
    assert "OtherCat9" not in f"{entry.changes}" and "OBC" not in f"{entry.changes}"


def test_an_ordinary_question_is_still_exported_and_changed_as_before(v1, answered, student, office, client, make_user):
    dean = make_user("dean@test.example", "dean")
    make_category_restricted(v1, office)
    schema = FormSchema.objects.get(lineage="mba-profile", version=2)
    rows = export_as(client, dean, schema, ["blood_group"])
    assert "B+" in str(rows)
    change = services.request_change(FormResponse.objects.get(pk=answered.pk), FormField.objects.get(section__schema=schema, key="blood_group"), "O+", "Lab report", student.user)
    services.decide_change(change, True, office)
    answered.refresh_from_db()
    assert answered.data["blood_group"] == "O+"
    entry = AuditEvent.objects.filter(object_type="profiles.FieldChangeRequest", action="approve").latest("id")
    assert "O+" not in str(entry.changes) and entry.changes["after"]["field"] == "blood_group"
