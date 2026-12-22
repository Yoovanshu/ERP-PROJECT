"""Card sheets and a person's right to be anonymised.

A card sheet is one PDF holding the cards (names, photos, QR codes) of many students. When one of them is anonymised, the file cannot be
edited, so it is SEALED instead: moved to the sealed folder and never served again (core/personal_files.py). Nothing is deleted. The row, the
number of cards and the date stay as the record; the other students on the sheet are printed again from the cards page if they need a card.
"""
from core import personal_files
from modules.people.models import Student

from .models import CardSheet, ServiceRequest


def seal_sheets_of(user):
    """Seal every finished card sheet that holds a card of this person (as a student, or through a replacement request). Returns how many changed.

    Safe to run twice: a sheet that is sealed already is not counted again."""
    student = Student.objects.filter(user=user).first()
    if student is None:
        return 0
    student_id = str(student.pk)
    request_ids = {str(pk) for pk in ServiceRequest.objects.filter(student=student).values_list("pk", flat=True)}
    sealed = 0
    for sheet in CardSheet.objects.filter(file__isnull=False).select_related("file"):
        held = student_id in sheet.selection.get("student_ids", []) or request_ids & set(sheet.selection.get("request_ids", []))
        if held and personal_files.seal_stored_file(sheet.file):
            sealed += 1
    return sealed
