"""The privacy notice: versions are never edited, the officer publishes a new one, /privacy/ shows the current one, and a person acknowledges it once."""
import importlib

import pytest
from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import AuditEvent
from modules.privacy import markup, services
from modules.privacy.models import ACKNOWLEDGED, ConsentRecord, PrivacyNotice

from .conftest import raw_sign_in as sign_in

BODY = "# Heading\n\nSome words that say what we do with your data.\n\n- one\n- two\n"


def test_the_officer_publishes_a_new_version_and_the_old_one_is_left_as_it_was(officer, notice):
    new = services.publish_notice(officer, "2.0", "Privacy notice 2", BODY)
    notice.refresh_from_db()
    assert new.is_current and not notice.is_current and notice.body.startswith("## Hello") and notice.version == "1.0"
    assert services.current_notice() == new and PrivacyNotice.objects.count() == 2
    entry = AuditEvent.objects.filter(action="publish").latest("id")
    assert entry.actor == officer and "2.0" in entry.summary and BODY not in str(entry.changes)


def test_nobody_but_the_officer_publishes_and_a_version_name_is_used_once(make_user, officer, notice, student, office):
    for person in (student.user, office, make_user("d@test.example", "dean"), make_user("a@test.example", "super_admin")):
        with pytest.raises(PermissionDenied):
            services.publish_notice(person, "9.0", "T", BODY)
    with pytest.raises(services.PrivacyProblem, match="already a version"):
        services.publish_notice(officer, "1.0", "T", BODY)
    with pytest.raises(services.PrivacyProblem, match="empty"):
        services.publish_notice(officer, "3.0", "T", "short")
    assert PrivacyNotice.objects.count() == 1


def test_a_published_version_can_not_be_edited_only_its_current_flag_moves(notice):
    notice.body = "Changed quietly"
    with pytest.raises(ValueError, match="never edited"):
        notice.save()
    notice.refresh_from_db()
    notice.is_current = False
    notice.save()  # moving the flag is allowed
    assert not PrivacyNotice.objects.get(pk=notice.pk).is_current


def test_only_one_version_is_current_at_a_time(notice):
    with pytest.raises(IntegrityError), transaction.atomic():
        PrivacyNotice.objects.create(version="1.1", title="T", body="x" * 60, is_current=True)


def test_the_public_page_shows_the_current_notice_the_draft_banner_and_the_contact(client, notice, settings):
    page = client.get("/privacy/").content.decode()
    assert "Hello" in page and "Version 1.0" in page and "The department will name its data protection contact before launch." in page and "Draft." not in page
    PrivacyNotice.objects.filter(pk=notice.pk).update(is_draft=True)
    settings.DATA_PROTECTION_CONTACT = "Data Protection Officer, FCB, dpo@commerce.example"
    page = client.get("/privacy/").content.decode()
    assert "Draft." in page and "dpo@commerce.example" in page and "will name its data protection contact" not in page


def test_the_public_page_says_so_when_no_notice_is_published(client, db):
    assert "No notice published yet" in client.get("/privacy/").content.decode()


def test_the_footer_of_a_public_page_and_the_sign_in_page_link_to_the_notice(client, notice):
    for address in ("/privacy/", "/accounts/login/"):
        assert 'href="/privacy/"' in client.get(address).content.decode(), address


def test_the_markup_renders_headings_lists_and_tables_and_escapes_everything_else():
    html = markup.render("# A\n\n- **bold** item\n\n1. step\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n[site](https://example.org) <script>alert(1)</script> [bad](javascript:alert(1))")
    assert "<h2>A</h2>" in html and "<li><strong>bold</strong> item</li>" in html and "<ol><li>step</li></ol>" in html
    assert "<th scope=\"col\">a</th>" in html and "<td>2</td>" in html and '<a href="https://example.org">site</a>' in html
    assert "<script>" not in html and "&lt;script&gt;" in html and 'href="javascript' not in html


def test_the_highest_heading_level_in_the_text_is_shown_as_h2_so_the_page_never_skips_a_level():
    html = markup.render("## Your rights\n\ntext\n\n### Access\n\nmore")
    assert "<h2>Your rights</h2>" in html and "<h3>Access</h3>" in html and "<h4>" not in html


def test_the_first_notice_is_installed_as_a_draft_awaiting_approval_and_never_replaces_a_published_one(db):
    migration = importlib.import_module("modules.privacy.migrations.0002_first_notice")
    migration.install(apps, None)
    migration.install(apps, None)  # safe to run twice
    first = PrivacyNotice.objects.get(version="draft-1")
    assert PrivacyNotice.objects.count() == 1 and first.is_current and first.is_draft
    assert "draft awaiting the university's approval" in first.title and first.body.startswith("**This is a draft.**") and chr(0x2014) not in first.body
    assert "## 9. Your rights" in first.body and "Appendix" not in first.body
    PrivacyNotice.objects.all().delete()
    PrivacyNotice.objects.create(version="1.0", title="T", body="x" * 60, is_current=True)
    migration.install(apps, None)
    assert PrivacyNotice.objects.get(version="draft-1").is_current is False and PrivacyNotice.objects.get(version="1.0").is_current


def test_a_signed_in_person_who_has_not_acknowledged_is_sent_to_the_notice_once(client, student, notice):
    sign_in(client, student.user)
    response = client.get("/portal/student/")
    assert response.status_code == 302 and response["Location"].startswith(reverse("privacy:acknowledge"))
    page = client.get(response["Location"])
    assert page.status_code == 200 and "I have read this" in page.content.decode() and "not a consent" in page.content.decode()
    done = client.post(reverse("privacy:acknowledge"), {"next": "/portal/student/"})
    assert done.status_code == 302 and done["Location"] == "/portal/student/"
    row = ConsentRecord.objects.get(user=student.user, purpose=ACKNOWLEDGED)
    assert row.notice_version == "1.0" and row.how == "page" and row.withdrawn_at is None
    assert client.get("/portal/student/").status_code == 200
    client.post(reverse("privacy:acknowledge"), {})
    assert ConsentRecord.objects.filter(user=student.user, purpose=ACKNOWLEDGED).count() == 1


def test_a_new_version_is_shown_again_to_everyone(client, student, officer, notice):
    services.acknowledge(student.user)
    sign_in(client, student.user)
    assert client.get("/portal/student/").status_code == 200
    services.publish_notice(officer, "2.0", "Notice 2", BODY)
    assert client.get("/portal/student/").status_code == 302
    client.post(reverse("privacy:acknowledge"), {})
    assert client.get("/portal/student/").status_code == 200
    assert set(ConsentRecord.objects.filter(user=student.user, purpose=ACKNOWLEDGED).values_list("notice_version", flat=True)) == {"1.0", "2.0"}


def test_the_notice_is_not_forced_on_a_form_sent_a_partial_page_a_public_page_or_when_there_is_no_notice(client, student, notice):
    sign_in(client, student.user)
    assert client.get("/portal/find/", {"q": "ab"}, HTTP_HX_REQUEST="true").status_code == 200
    assert client.get("/grievance/").status_code == 200 and client.get("/privacy/").status_code == 200
    assert client.post(reverse("privacy:consent"), {}).status_code == 302 and client.session.get("privacy_notice_seen") is None  # went on to My data
    PrivacyNotice.objects.all().update(is_current=False)
    assert client.get("/portal/student/").status_code == 200


def test_a_visitor_is_sent_to_sign_in_not_to_the_acknowledgement(client, notice):
    assert client.get(reverse("privacy:acknowledge")).status_code == 302 and "/accounts/login/" in client.get(reverse("privacy:acknowledge"))["Location"]
    assert client.get("/portal/my-data/")["Location"].startswith("/accounts/login/")
