"""A change request can never point a profile photo or file answer at someone else's private file, and a photo is shown only when it is the student's own

Before, `request_change` took any typed text for a photo question. Once the office approved it, the student's ID card page embedded the bytes of whichever
stored file that id named (here a restricted grievance attachment of another student) as a picture.
"""
import base64
import re

import pytest
from django.urls import reverse
from django.utils import timezone

from core import personal_files
from core.models import StoredFile
from core.tests.samples import PDF, picture, upload
from modules.profiles import services
from modules.profiles.models import FieldChangeRequest, FormField, FormResponse, FormSchema, FormSection
from modules.profiles.selectors import photo_file
from modules.services import services as desk


@pytest.fixture
def form(structure, student):
    """A published form with a photo, a text, a phone and an address question, and the student's verified answers."""
    schema = FormSchema.objects.create(name="MBA profile", lineage="mba-profile", status="published", published_at=timezone.now())
    schema.audience_types.add("MBA")
    section = FormSection.objects.create(schema=schema, title="About you", order=1)
    kinds = [("photo", "Photo", "photo"), ("fathers_name", "Father's name", "text"), ("mobile", "Mobile", "phone"), ("home", "Home address", "address")]
    fields = {key: FormField.objects.create(section=section, key=key, label=label, field_type=kind, purpose="Letters", order=n)
              for n, (key, label, kind) in enumerate(kinds, start=1)}
    response = FormResponse.objects.create(student=student, schema=schema, status="verified", data={"fathers_name": "Ravi Rao"})
    return {"schema": schema, "fields": fields, "response": response}


@pytest.fixture
def victim_file(make_user):
    victim = make_user("victim@test.example", "student", first_name="Vik")
    return StoredFile.from_upload(upload("complaint.pdf", PDF + b"% the victim's restricted complaint\n", "application/pdf"), owner=victim, restricted=True)


# --- the request itself ------------------------------------------------------------------------------------------

def test_a_change_request_for_a_photo_answer_is_refused_and_nothing_is_stored(form, student, victim_file):
    with pytest.raises(ValueError, match="photo or file cannot be changed"):
        services.request_change(form["response"], form["fields"]["photo"], str(victim_file.pk), "New photo", student.user)
    assert not FieldChangeRequest.objects.exists()


@pytest.mark.parametrize("kind", ["photo", "signature", "file"])
def test_every_kind_of_file_answer_refuses_a_typed_change(form, student, victim_file, kind):
    field = FormField.objects.create(section=form["fields"]["photo"].section, key=f"extra_{kind}", label=kind, field_type=kind, purpose="x", order=9)
    with pytest.raises(ValueError):
        services.request_change(form["response"], field, str(victim_file.pk), "Typo", student.user)
    assert not FieldChangeRequest.objects.exists()


def test_the_change_page_shows_the_refusal_for_a_photo_and_keeps_the_text_request_working(form, student, victim_file, client):
    client.force_login(student.user)
    sent = client.post(reverse("profiles:change_request"), {"key": "photo", "new_value": str(victim_file.pk), "reason": "Blurred"}, follow=True)
    assert "photo or file cannot be changed" in sent.content.decode() and not FieldChangeRequest.objects.exists()
    sent = client.post(reverse("profiles:change_request"), {"key": "fathers_name", "new_value": "Ravi K. Rao", "reason": "Full name"}, follow=True)
    assert "sent to the office" in sent.content.decode()
    assert FieldChangeRequest.objects.get().new_value == "Ravi K. Rao"


def test_the_profile_page_sends_a_student_to_the_office_for_a_photo_and_offers_the_request_form_for_the_rest(form, student, client):
    student.classifier_confirmed = True
    student.save(update_fields=["classifier_confirmed"])
    form["response"].consent_given_at = timezone.now()
    form["response"].save(update_fields=["consent_given_at"])
    client.force_login(student.user)
    page = client.get(reverse("profiles:mine")).content.decode()
    assert page.count(">Request a change</summary>") == 3  # father's name, mobile and home address; not the photo
    assert "ask the office to send your profile back" in page


def test_a_typed_change_must_pass_the_questions_own_rules(form, student):
    phone = form["fields"]["mobile"]
    with pytest.raises(ValueError, match="mobile number"):
        services.request_change(form["response"], phone, "not a number", "New SIM", student.user)
    change = services.request_change(form["response"], phone, "98765-43210", "New SIM", student.user)
    assert change.new_value == "9876543210"  # stored the way an answer typed in the form is, not as typed


def test_an_address_change_is_still_one_typed_line_as_before(form, student):
    change = services.request_change(form["response"], form["fields"]["home"], "12 New Road, Delhi 110007", "I moved", student.user)
    assert change.new_value == "12 New Road, Delhi 110007"
    with pytest.raises(ValueError, match="at most"):
        services.request_change(form["response"], form["fields"]["home"], "x" * 10001, "I moved", student.user)


# --- a request saved before the check existed ----------------------------------------------------------------------

def old_request(form, key, value):
    return FieldChangeRequest.objects.create(response=form["response"], field_key=key, old_value=None, new_value=value, reason="old request")


def test_a_request_from_before_the_check_cannot_be_approved_and_changes_nothing_but_can_be_rejected(form, victim_file, office):
    change = old_request(form, "photo", str(victim_file.pk))
    with pytest.raises(ValueError, match="photo or file cannot be changed"):
        services.decide_change(change, True, office)
    change.refresh_from_db()
    form["response"].refresh_from_db()
    assert change.status == "pending" and "photo" not in form["response"].data
    services.decide_change(change, False, office)
    change.refresh_from_db()
    assert change.status == "rejected" and "photo" not in form["response"].data


def test_the_changes_page_says_why_an_old_photo_request_was_not_approved_and_leaves_it_waiting(form, victim_file, office, client):
    change = old_request(form, "photo", str(victim_file.pk))
    client.force_login(office)
    sent = client.post(reverse("profiles:changes"), {"change": str(change.pk), "decision": "approve"}, follow=True)
    assert sent.status_code == 200 and "Not approved: A photo or file cannot be changed" in sent.content.decode()
    change.refresh_from_db()
    assert change.status == "pending"


def test_a_valid_text_change_is_still_approved_and_written(form, student, office):
    change = services.request_change(form["response"], form["fields"]["fathers_name"], "Ravi K. Rao", "Full name", student.user)
    services.decide_change(change, True, office)
    form["response"].refresh_from_db()
    change.refresh_from_db()
    assert change.status == "approved" and form["response"].data["fathers_name"] == "Ravi K. Rao"


# --- the photo that is shown ---------------------------------------------------------------------------------------

def test_a_photo_answer_that_names_another_persons_file_gives_no_photo(form, student, victim_file):
    form["response"].data["photo"] = str(victim_file.pk)
    form["response"].save()
    assert photo_file(student) is None


def test_a_photo_answer_that_is_not_a_file_id_gives_no_photo_instead_of_an_error(form, student):
    for junk in ("a-file", "../../etc/passwd", "12345", {"x": 1}):
        form["response"].data["photo"] = junk
        form["response"].save()
        assert photo_file(student) is None


def test_the_students_own_uploaded_photo_is_still_their_photo(form, student):
    mine = StoredFile.from_upload(upload("me.png", picture("PNG"), "image/png"), owner=student.user)
    form["response"].data["photo"] = str(mine.pk)
    form["response"].save()
    assert photo_file(student) == mine
    assert desk.photo_data_uri(student).startswith("data:image/png;base64,")


def test_without_a_photo_answer_the_photo_on_the_student_record_is_used(form, student):
    record = StoredFile.from_upload(upload("record.png", picture("PNG"), "image/png"), owner=student.user)
    student.photo = record
    student.save(update_fields=["photo"])
    assert photo_file(student) == record


def test_the_id_card_page_never_embeds_another_persons_file(form, student, victim_file, client):
    """A photo answer holding the id of another student's restricted file made the ID card page print that file's bytes."""
    form["response"].data["photo"] = str(victim_file.pk)
    form["response"].save()
    client.force_login(student.user)
    page = client.get(reverse("services:id_card"))
    assert page.status_code == 200
    for found in re.finditer(rb"data:[^;]+;base64,([A-Za-z0-9+/=]+)", page.content):
        assert b"restricted complaint" not in base64.b64decode(found.group(1))
    assert desk.photo_data_uri(student) == ""


def test_a_file_that_is_not_a_picture_is_never_made_into_a_data_picture(form, student):
    pdf = StoredFile.from_upload(upload("proof.pdf", PDF, "application/pdf"), owner=student.user)
    student.photo = pdf
    student.save(update_fields=["photo"])
    assert desk.photo_data_uri(student) == "" and desk.photo_data_uri(student, 384) == ""


def test_a_sealed_photo_is_never_shown(form, student):
    sealed = StoredFile.from_upload(upload("me.png", picture("PNG"), "image/png"), owner=student.user)
    student.photo = sealed
    student.save(update_fields=["photo"])
    assert desk.photo_data_uri(student).startswith("data:image/png")
    personal_files.seal_stored_file(sealed)
    student.refresh_from_db()
    assert desk.photo_data_uri(student) == ""
