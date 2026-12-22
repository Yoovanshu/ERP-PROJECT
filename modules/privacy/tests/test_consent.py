"""Consent: separate unticked boxes, recorded with the notice version, withdrawn in one step and never deleted; a guardian's consent for a student under 18."""
import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core.models import AuditEvent
from modules.privacy import minors, purposes, services
from modules.privacy.models import ACKNOWLEDGED, ConsentRecord

from .conftest import born, sign_in


def test_a_tick_is_recorded_with_the_notice_version_and_the_time(student, notice):
    record = services.give_consent(student.user, "email_copies")
    assert record.notice_version == "1.0" and record.how == "page" and record.withdrawn_at is None and record.given_at
    assert services.active_consent(student.user, "email_copies") == record
    entry = AuditEvent.objects.filter(action="create", object_type="privacy.ConsentRecord").latest("id")
    assert entry.actor == student.user and "email_copies" in entry.summary and "1.0" in entry.summary


def test_the_same_box_ticked_twice_is_one_consent(student, notice):
    assert services.give_consent(student.user, "email_copies") == services.give_consent(student.user, "email_copies")
    assert ConsentRecord.objects.filter(user=student.user, purpose="email_copies").count() == 1


def test_withdrawing_sets_a_date_and_keeps_the_row_and_giving_again_adds_a_new_one(student, notice):
    first = services.give_consent(student.user, "email_copies")
    done = services.withdraw_consent(student.user, "email_copies")
    assert done.pk == first.pk and ConsentRecord.objects.get(pk=first.pk).withdrawn_at is not None
    assert services.active_consent(student.user, "email_copies") is None
    again = services.give_consent(student.user, "email_copies")
    assert again.pk != first.pk and ConsentRecord.objects.filter(user=student.user, purpose="email_copies").count() == 2
    assert services.withdraw_consent(student.user, "alumni_messages") is None  # nothing was in force: no error, no row
    assert AuditEvent.objects.filter(action="update", summary="Consent withdrawn: email_copies").exists()


def test_a_purpose_not_offered_to_the_person_or_unknown_is_refused(student, faculty, notice):
    with pytest.raises(services.PrivacyProblem, match="not offered"):
        services.give_consent(student.user, "public_profile_photo")  # a faculty purpose
    with pytest.raises(services.PrivacyProblem, match="not offered"):
        services.give_consent(faculty.user, "alumni_messages")  # a student purpose
    with pytest.raises(services.PrivacyProblem, match="not offered"):
        services.give_consent(student.user, "sell_my_data")
    services.give_consent(faculty.user, "public_profile_photo")
    assert [p.key for p in purposes.for_user(faculty.user)] == ["public_profile_photo", "public_profile_bio", "public_profile_publications", "email_copies"]


def test_no_consent_can_be_recorded_without_a_published_notice(student, db):
    with pytest.raises(services.PrivacyProblem, match="no privacy notice"):
        services.give_consent(student.user, "email_copies")


def test_the_rows_start_unticked_and_a_person_cannot_tick_for_someone_else(student, faculty, notice):
    rows = services.consent_rows(student.user)
    assert [r["purpose"].key for r in rows] == ["email_copies", "alumni_messages"] and not any(r["record"] for r in rows)
    services.give_consent(student.user, "email_copies")
    with pytest.raises(PermissionDenied):
        services.withdraw_consent(student.user, "email_copies", by=faculty.user)
    assert services.active_consent(student.user, "email_copies") is not None


def test_my_data_shows_unticked_boxes_and_the_buttons_do_what_they_say(client, student, notice):
    services.acknowledge(student.user)
    sign_in(client, student.user)
    page = client.get(reverse("privacy:my_data")).content.decode()
    assert 'name="agree"' in page and "checked" not in page.split('id="consents"')[1].split('id="ask"')[0] and "Give consent" in page
    response = client.post(reverse("privacy:consent"), {"purpose": "email_copies", "action": "give"})  # the box was not ticked
    assert response.status_code == 302 and services.active_consent(student.user, "email_copies") is None
    client.post(reverse("privacy:consent"), {"purpose": "email_copies", "action": "give", "agree": "on"})
    assert services.active_consent(student.user, "email_copies") is not None
    assert "Withdraw consent" in client.get(reverse("privacy:my_data")).content.decode()
    client.post(reverse("privacy:consent"), {"purpose": "email_copies", "action": "withdraw"})
    assert services.active_consent(student.user, "email_copies") is None and ConsentRecord.objects.filter(purpose="email_copies").count() == 1


# --- under 18 ------------------------------------------------------------------------------------------------------------------------

def test_a_student_under_18_cannot_tick_alone(student, notice):
    student.date_of_birth = born(17)
    student.save()
    assert minors.is_minor(student.user)
    with pytest.raises(services.PrivacyProblem, match="under 18"):
        services.give_consent(student.user, "email_copies")
    assert [r["needs_guardian"] for r in services.consent_rows(student.user)] == [True, True]


def test_the_flag_follows_the_date_of_birth_and_ends_on_the_18th_birthday(student, notice):
    for dob, young in ((born(17, 1), True), (born(18), False), (born(18, -1), False), (born(17, 365), True), (None, False)):
        student.date_of_birth = dob
        student.save()
        student.refresh_from_db()
        assert student.is_minor is young, dob
        assert minors.is_minor(student.user) is young


def test_office_staff_record_a_guardians_consent_with_the_name_and_the_student_is_told(student, office, notice):
    student.date_of_birth = born(16)
    student.save()
    made = services.record_guardian_consent(student, ["email_copies", "alumni_messages", "email_copies"], "  Sunil   Rao ", office)
    assert len(made) == 2
    row = services.active_consent(student.user, "email_copies")
    assert row.how == "guardian" and row.guardian_name == "Sunil Rao" and row.recorded_by == office and row.notice_version == "1.0"
    assert student.user.notifications.filter(title="Your guardian's consent was recorded").exists()
    assert services.record_guardian_consent(student, ["email_copies"], "Sunil Rao", office) == []  # already in force
    assert [r["needs_guardian"] for r in services.consent_rows(student.user)] == [False, False]
    assert AuditEvent.objects.filter(action="create", summary__startswith="Guardian consent recorded").count() == 2


def test_a_guardians_consent_is_refused_for_an_adult_without_a_name_or_purpose_and_to_anyone_but_office_staff(student, office, officer, notice, make_user):
    student.date_of_birth = born(21)
    student.save()
    with pytest.raises(services.PrivacyProblem, match="18 or over"):
        services.record_guardian_consent(student, ["email_copies"], "Sunil Rao", office)
    student.date_of_birth = born(15)
    student.save()
    with pytest.raises(services.PrivacyProblem, match="name"):
        services.record_guardian_consent(student, ["email_copies"], " ", office)
    with pytest.raises(services.PrivacyProblem, match="at least one"):
        services.record_guardian_consent(student, [], "Sunil Rao", office)
    with pytest.raises(services.PrivacyProblem, match="not offered"):
        services.record_guardian_consent(student, ["public_profile_photo"], "Sunil Rao", office)
    for person in (student.user, officer, make_user("d@test.example", "dean"), make_user("a@test.example", "super_admin")):
        with pytest.raises(PermissionDenied):
            services.record_guardian_consent(student, ["email_copies"], "Sunil Rao", person)
    assert not ConsentRecord.objects.filter(how="guardian").exists()


def test_the_student_can_withdraw_a_guardians_consent_and_so_can_the_office_but_nobody_else(student, office, notice, faculty):
    student.date_of_birth = born(16)
    student.save()
    services.record_guardian_consent(student, ["email_copies", "alumni_messages"], "Sunil Rao", office)
    with pytest.raises(PermissionDenied):
        services.withdraw_consent(student.user, "email_copies", by=faculty.user)
    assert services.withdraw_consent(student.user, "email_copies").withdrawn_at is not None
    assert services.withdraw_consent(student.user, "alumni_messages", by=office).withdrawn_at is not None
    assert ConsentRecord.objects.filter(how="guardian").count() == 2 and not minors.guardian_consents(student.user).exists()


def test_the_guardian_page_is_for_office_staff_only_and_does_the_job(client, student, office, officer, notice, make_user):
    student.date_of_birth = born(16)
    student.save()
    url = reverse("privacy:guardian", args=[student.pk])
    for person in (student.user, officer, make_user("d@test.example", "dean"), make_user("a@test.example", "super_admin"), make_user("f@test.example", "faculty")):
        sign_in(client, person)
        assert client.get(url).status_code == 403, person.email
    sign_in(client, office)
    page = client.get(url).content.decode()
    assert "Record a guardian" in page and "under 18" in page
    assert client.post(url, {"guardian_name": "", "purpose": ["email_copies"]}).status_code == 200  # a name is needed: the page stays
    client.post(url, {"guardian_name": "Sunil Rao", "purpose": ["email_copies"]})
    assert services.active_consent(student.user, "email_copies").guardian_name == "Sunil Rao"
    client.post(url, {"action": "withdraw", "purpose": "email_copies"})
    assert services.active_consent(student.user, "email_copies") is None


def test_the_acknowledgement_is_not_a_consent_and_does_not_count_as_one(student, notice):
    services.acknowledge(student.user)
    assert services.consent_rows(student.user)[0]["record"] is None
    assert ConsentRecord.objects.filter(purpose=ACKNOWLEDGED).count() == 1
