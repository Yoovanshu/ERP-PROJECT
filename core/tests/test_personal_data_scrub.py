"""Free text and file names can carry identifying words, so anonymising reaches them (the rule "scrub" and the rule "filename").

The person's own notifications, the messages they wrote, the comments approvers wrote on their requests, the reasons on their status history and
their leaving, the answers in a service request and the names of their files lose their words. Text that STAFF wrote about a case is not
rewritten (a name cannot be found reliably): it is listed in the exemptions and the data protection officer reviews it.
"""
import json

import pytest

from core import personal_data
from core.models import ApprovalAction, Notification, Offboarding, StoredFile, User
from core.personal_engine import SCRUBBED, _scrub_json, _scrub_text, scrub_text
from core.tests.samples import upload

STUDENT, OTHER = "student@fcb.example", "mcom@fcb.example"
WORDS = "Aarav Mehta, student@fcb.example"


@pytest.fixture
def student(demo_people):
    return demo_people[STUDENT]


def put_words_in_every_place(student, office):
    """Write the student's name and email into each free-text place that belongs to them, and return what was written."""
    from modules.attendance.models import LeaveRequest
    from modules.grievance.models import Grievance, GrievanceMessage
    from modules.people.models import StudentStatusHistory
    from modules.services.models import ServiceRequest

    Notification.objects.create(user=student, title=f"Hello {WORDS}", body=f"Write to {WORDS}")
    case = Grievance.objects.filter(submitted_by=student).first()
    mine = GrievanceMessage.objects.create(grievance=case, author=student, body=f"I am {WORDS}")
    committee = GrievanceMessage.objects.create(grievance=case, author=office, body=f"Replying to {WORDS}")
    leave = LeaveRequest.objects.filter(student=student.student).first()
    comment = ApprovalAction.objects.create(object_type="attendance.LeaveRequest", object_id=str(leave.pk), step_order=1, step_label="Coordinator",
                                            actor=office, decision="approve", comment=f"The certificate of {WORDS} is fine")
    history = StudentStatusHistory.objects.create(student=student.student, from_status="active", to_status="on_leave", reason=f"{WORDS} was ill")
    leaving = Offboarding.objects.create(user=student, reason=f"{WORDS} left", leaving_on=history.created_at.date(), cancelled_at=history.created_at)
    request = ServiceRequest.objects.filter(student=student.student).first()
    request.details = {"organisation": WORDS, "people": [WORDS, "Someone else"], "amount": 5, "empty": ""}
    request.save(update_fields=["details"])
    named = StoredFile.from_upload(upload("Aarav_Mehta_receipt.PDF", b"%PDF-1.4\n%%EOF\n"), owner=student)
    return {"notification": Notification.objects.get(user=student, title__startswith="Hello"), "mine": mine, "committee": committee,
            "comment": comment, "history": history, "leaving": leaving, "request": request, "file": named}


def test_the_scrubbed_places_hold_the_sentence_with_a_full_date_and_none_of_the_persons_words(student, demo_people, officer):
    made = put_words_in_every_place(student, demo_people["office@fcb.example"])
    assert "Aarav" in made["file"].original_name  # the upload keeps its cleaned name until the person is anonymised
    personal_data.anonymise_person(student, "Request of the person", officer)
    for row in made.values():
        row.refresh_from_db()
    sentence = scrub_text()
    assert sentence.startswith(SCRUBBED + " ") and sentence.split(" on ")[1].count(",") == 1  # a full date such as "Sunday, 18 October 2026"
    assert made["notification"].title == made["notification"].body == sentence
    assert made["mine"].body == sentence and made["comment"].comment == sentence
    assert made["history"].reason == sentence and made["leaving"].reason == sentence
    assert made["request"].details == {"organisation": sentence, "people": [sentence, sentence], "amount": sentence, "empty": ""}
    assert made["file"].original_name == "file.pdf" and made["file"].is_sealed
    written = " ".join([made["notification"].title, made["notification"].body, made["mine"].body, made["comment"].comment, made["history"].reason,
                        made["leaving"].reason, json.dumps(made["request"].details), made["file"].original_name])
    for needle in ("Aarav", "Mehta", STUDENT):
        assert needle not in written


def test_text_written_by_staff_in_the_persons_case_is_left_alone_and_is_listed_for_the_officer_to_review(student, demo_people, officer):
    made = put_words_in_every_place(student, demo_people["office@fcb.example"])
    personal_data.anonymise_person(student, "Request of the person", officer)
    made["committee"].refresh_from_db()
    assert "Aarav Mehta" in made["committee"].body  # staff text: not rewritten, the officer reviews it
    reason = personal_data.exemptions()["grievance.GrievanceMessage.grievance"][1]
    assert "written by staff about a case; reviewed by the data protection officer during an erasure request" in reason
    assert any("written by staff about a case; reviewed by the data protection officer during an erasure request" in why
               for _, why in personal_data.exemptions().values())


def test_a_person_who_decided_requests_loses_their_own_comments_but_not_the_decisions(student, demo_people, officer):
    office = demo_people["office@fcb.example"]
    made = put_words_in_every_place(student, office)
    personal_data.anonymise_person(office, "Request of the person", officer)
    made["comment"].refresh_from_db()
    assert made["comment"].comment == scrub_text() and made["comment"].decision == "approve" and made["comment"].actor_id == office.pk
    assert User.objects.get(pk=student.pk).is_active  # the student is untouched


def test_comments_on_other_peoples_requests_are_not_touched(student, demo_people, officer):
    from modules.attendance.models import LeaveRequest

    other = LeaveRequest.objects.exclude(student__user=student).first() or LeaveRequest.objects.create(
        ref_no="LV-OTHER-1", student=demo_people[OTHER].student, kind="medical", from_date="2026-10-01", to_date="2026-10-02", reason="Fever")
    kept = ApprovalAction.objects.create(object_type="attendance.LeaveRequest", object_id=str(other.pk), step_order=1, step_label="Coordinator",
                                         actor=demo_people["coordinator@fcb.example"], decision="approve", comment="Fine for this student")
    personal_data.anonymise_person(student, "Request of the person", officer)
    kept.refresh_from_db()
    assert kept.comment == "Fine for this student"


def test_the_persons_download_shows_decisions_on_their_requests_and_replies_to_them_but_never_internal_notes(student, demo_people):
    from modules.grievance.models import Grievance, GrievanceMessage

    office = demo_people["office@fcb.example"]
    made = put_words_in_every_place(student, office)
    case = Grievance.objects.filter(submitted_by=student).first()
    GrievanceMessage.objects.create(grievance=case, author=office, body="Internal only", internal=True)
    export = personal_data.export_person(student)["modules"]
    approvals = [row for held in export.values() for row in held.get("core.ApprovalAction", [])]
    assert any(row["id"] == str(made["comment"].pk) and row["request"] == "attendance.LeaveRequest" and row["decision"] == "Approved" for row in approvals)
    bodies = [row["body"] for row in export["grievance"]["grievance.GrievanceMessage"]]
    assert any("Replying to" in body for body in bodies) and "Internal only" not in bodies


def test_scrubbing_is_safe_to_repeat_on_another_day_and_leaves_empty_text_empty():
    old = "Text removed when personal data was anonymised on Monday, 1 January 2001"
    assert _scrub_text(old) == old and _scrub_text("") == "" and _scrub_text("Aarav") == scrub_text()
    assert _scrub_json({"a": old, "b": ["x", {"c": 1}], "d": None, "e": {}}) == {"a": old, "b": [scrub_text(), {"c": scrub_text()}], "d": None, "e": {}}


def test_a_file_name_keeps_only_its_extension():
    from core.personal_files import neutral_name

    assert neutral_name("Asha_Rao_Receipt.PDF") == "file.pdf" and neutral_name("noextension") == "file" and neutral_name("", ".png") == "file.png"
