"""Fixtures for the fee rule tests: a schedule, people with each role, and the fee-waiver chain."""
import datetime
import io
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from core.models import StoredFile
from modules.fees import services
from modules.fees.models import FeeHead, FeeRecord, FeeSchedule
from modules.fees.seed import seed_policy


@pytest.fixture
def schedule(structure, student):
    head = FeeHead.objects.create(name="Programme fee", kind="programme")
    return FeeSchedule.objects.create(fee_head=head, label="Semester III fee", programme=structure["programme"], batch=structure["batch"],
                                      term=structure["term"], amount=Decimal("50000"), due_on=timezone.localdate() + datetime.timedelta(days=10))


@pytest.fixture
def record(schedule, student):
    """The student's open fee record (pending, no payment details)."""
    services.publish(schedule, notify_students=False)
    return FeeRecord.objects.get(student=student, schedule=schedule)


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def second_clerk(make_user):
    return make_user("clerk2@test.example", "office_staff", first_name="Divya")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def waiver_chain(roles):
    """The fee-waiver chain (one step, the Dean), as the data migration makes it."""
    seed_policy()


def make_receipt(student):
    """A stored receipt image, owned by the student."""
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (12, 12), (200, 200, 200)).save(buffer, "PNG")
    return StoredFile.from_upload(SimpleUploadedFile("receipt.png", buffer.getvalue(), content_type="image/png"), owner=student.user)


@pytest.fixture
def paid_with_receipt(record, student):
    """A record the student has paid, with a receipt, waiting for the office."""
    services.record_payment(record, Decimal("50000"), timezone.localdate(), "DU1234567890", user=student.user)
    record.receipt = make_receipt(student)
    record.save(update_fields=["receipt"])
    return record
