"""Notice rules: audiences, delivery, reading and confirming, and public visibility."""
import datetime

import pytest
from django.utils import timezone

from modules.notices import services
from modules.notices.models import Notice, NoticeReceipt


def _notice(**kw):
    defaults = {"title": "Exam forms", "category": "examination", "is_public": False, "audience": {}}
    defaults.update(kw)
    return Notice.objects.create(**defaults)


def test_audience_by_batch_reaches_only_that_batch(structure, student, faculty):
    notice = _notice(audience={"batches": [str(structure["batch"].pk)]})
    assert services.deliver(notice) == 1
    assert NoticeReceipt.objects.filter(notice=notice, user=student.user).exists()
    assert not NoticeReceipt.objects.filter(notice=notice, user=faculty.user).exists()
    assert services.deliver(notice) == 0  # delivered once only


def test_role_audience_and_scheduled_delivery(structure, student, faculty):
    later = _notice(audience={"roles": ["faculty"]}, publish_at=timezone.now() + datetime.timedelta(hours=2))
    assert services.deliver(later) == 0 and later.delivered_at is None
    Notice.objects.filter(pk=later.pk).update(publish_at=timezone.now() - datetime.timedelta(minutes=1))
    assert services.deliver_due() == 1
    assert NoticeReceipt.objects.filter(notice=later, user=faculty.user).exists()


def test_confirmations(structure, student):
    notice = _notice(audience={"programmes": [str(structure["programme"].pk)]}, requires_ack=True)
    services.deliver(notice)
    receipt = services.acknowledge(notice, student.user)
    assert receipt.read_at and receipt.acknowledged_at
    plain = _notice(title="FYI")
    with pytest.raises(services.NoticeProblem):
        services.acknowledge(plain, student.user)


def test_public_pages_hide_portal_notices(client, db):
    public = _notice(title="Admission list", is_public=True)
    private = _notice(title="Staff meeting", is_public=False)
    assert client.get(public.get_absolute_url()).status_code == 200
    assert client.get(private.get_absolute_url()).status_code == 404
    listing = client.get("/notices/").content.decode()
    assert "Admission list" in listing and "Staff meeting" not in listing


def test_plain_text_becomes_safe_paragraphs():
    assert services.plain_to_html("One <b>\n\nTwo") == "<p>One &lt;b&gt;</p><p>Two</p>"
