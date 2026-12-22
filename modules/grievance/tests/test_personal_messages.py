"""A person's download and erasure cover what they wrote in their own cases, and nothing a committee member wrote in somebody else's.

The messages are found through the case (`grievance__submitted_by`), not through the author. A committee member's download used to hold the
internal notes they wrote in other people's cases, and erasing them scrubbed their replies in those cases.
"""
import json

import pytest

from core import personal_data
from modules.grievance import services
from modules.grievance.models import GrievanceMessage

NOTE = "INTERNAL: the accused is Prof X, earlier complaint GR-7"
REPLY = "We have spoken to the people involved and will act on it."
OWN = "He follows me after class and sends me messages at night."


@pytest.fixture
def committee(make_user):
    return make_user("committee@test.example", "faculty", "grievance_committee", first_name="Committee")


@pytest.fixture
def officer(make_user):
    return make_user("dpo@test.example", "faculty", "data_protection_officer", first_name="Dilip")


@pytest.fixture
def case(student, committee):
    """A named conduct case: the student's own message, a reply to them and an internal note, both written by the committee member."""
    item = services.submit("conduct", "Harassment by a senior", "A senior keeps following me after class and sends messages.", user=student.user)
    own = services.reply(item, OWN, user=student.user)
    reply = services.reply(item, REPLY, user=committee)
    note = services.reply(item, NOTE, user=committee, internal=True)
    return item, own, reply, note


def download(person):
    return json.dumps(personal_data.export_person(person, by=person))


def test_the_committee_members_download_holds_no_internal_note_and_no_reply_from_other_peoples_cases(case, committee):
    text = download(committee)
    assert NOTE not in text and REPLY not in text and "GrievanceMessage" not in text


def test_erasing_a_committee_member_leaves_the_replies_and_notes_in_other_peoples_cases_as_they_were(case, committee, officer):
    _, own, reply, note = case
    personal_data.anonymise_person(committee, "Rights request RR-1", officer)
    for message, words in ((own, OWN), (reply, REPLY), (note, NOTE)):
        message.refresh_from_db()
        assert message.body == words


def test_the_person_who_raised_the_case_downloads_what_they_wrote_and_the_replies_to_them_but_never_an_internal_note(case, student):
    text = download(student.user)
    assert OWN in text and REPLY in text and NOTE not in text


def test_the_person_who_wrote_without_signing_in_still_gets_their_own_message_back(case, student):
    item, *_ = case
    item.refresh_from_db()
    code_message = services.reply(item, "Sent with the ticket number and code.", user=None)
    assert code_message.author_id is None
    assert "Sent with the ticket number and code." in download(student.user)


def test_erasing_the_person_scrubs_their_own_messages_and_keeps_the_committees_text(case, student, officer):
    _, own, reply, note = case
    personal_data.anonymise_person(student.user, "Rights request RR-2", officer)
    for message in (own, reply, note):
        message.refresh_from_db()
    assert OWN not in own.body and own.body.startswith("Text removed")
    assert reply.body == REPLY and note.body == NOTE and GrievanceMessage.objects.count() == 3


def test_an_anonymous_case_is_reached_from_nobody(student, committee, officer):
    item = services.submit("conduct", "Harassment by a senior", "A senior keeps following me after class and sends messages.", user=student.user, anonymous=True)
    services.reply(item, OWN, user=None)  # an anonymous case is followed with the ticket number and code, not an account
    assert OWN not in download(student.user)
    personal_data.anonymise_person(student.user, "Rights request RR-3", officer)
    assert GrievanceMessage.objects.get().body == OWN
