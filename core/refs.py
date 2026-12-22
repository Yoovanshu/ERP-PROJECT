"""Human-friendly reference numbers: BK-2026-0042, SR-2026-0137.

    from core.refs import next_ref
    booking.ref_no = next_ref("BK")

Numbers restart every calendar year and never repeat (the counter row is locked
while it is incremented, so two people submitting at once get different numbers).
"""
from django.db import transaction
from django.utils import timezone

from .models import Sequence


def next_number(key):
    with transaction.atomic():
        row, _ = Sequence.objects.select_for_update().get_or_create(key=key)
        row.last += 1
        row.save(update_fields=["last"])
        return row.last


def next_ref(prefix, year=None, width=4):
    year = year or timezone.localdate().year
    number = next_number(f"{prefix}-{year}")
    return f"{prefix}-{year}-{number:0{width}d}"
