"""Grievance and ethics rules from the permission matrix: who reads and who acts, conduct complaints, ended committee members, anonymous
submitters, access codes, and "the committee reviews, the Dean decides" for ethics."""
import datetime

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from core.models import AuditEvent, Notification, RoleAssignment
from modules.grievance import services
from modules.grievance.models import EthicsApplication, Grievance

TEXT = "The water cooler on the second floor has not worked for four days now."
STUDY = "Interviews with thirty shopkeepers about why they use or avoid UPI payments."


@pytest.fixture
def committee(make_user):
    return make_user("committee@test.example", "faculty", "grievance_committee", first_name="Committee")


@pytest.fixture
def dean(make_user):
    return make_user("dean@test.example", "dean", first_name="Dara")


@pytest.fixture
def admin(make_user):
    return make_user("admin@test.example", "super_admin", first_name="Asha")


@pytest.fixture
def ended(make_user):
    """A former committee member whose role ended yesterday."""
    person = make_user("former@test.example", "faculty", "grievance_committee", first_name="Former")
    RoleAssignment.objects.filter(user=person, role_id="grievance_committee").update(valid_until=datetime.date.today() - datetime.timedelta(days=1))
    person.clear_role_cache()
    return person


def ticket_url(item):
    return reverse("grievance:ticket", args=[item.pk])


# --- conduct complaints ------------------------------------------------------------------------------------

def test_conduct_complaints_are_for_the_committee_and_the_dean_alone(db, committee, dean, office, admin, faculty, student, client):
    item = services.submit("conduct", "Pressure to pay for a party", TEXT, user=student.user)
    for person in (committee, dean):
        client.force_login(person)
        assert client.get(ticket_url(item)).status_code == 200, person
        assert client.get(reverse("grievance:queue")).status_code == 200
    for person in (office, admin, faculty.user):
        client.force_login(person)
        assert client.get(ticket_url(item)).status_code == 403, person
    client.force_login(student.user)  # the person who raised it still sees it
    assert client.get(ticket_url(item)).status_code == 200


def test_the_office_queue_never_lists_a_conduct_complaint(db, office, committee, student, client):
    services.submit("conduct", "Pressure to pay for a party", TEXT, user=student.user)
    general = services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    client.force_login(office)
    page = client.get(reverse("grievance:queue")).content.decode()
    assert general.ticket_no in page and "Pressure to pay" not in page
    assert services.queue_stats(services.visible_to(office))["open"] == 1


def test_office_staff_are_not_told_about_a_conduct_complaint(db, office, committee, dean, student):
    services.submit("conduct", "Pressure", TEXT, user=student.user)
    assert not Notification.objects.filter(user=office, kind="grievance").exists()
    assert Notification.objects.filter(user=committee, kind="grievance").exists() and Notification.objects.filter(user=dean, kind="grievance").exists()
    services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    assert Notification.objects.filter(user=office, kind="grievance").count() == 1  # a general one reaches office staff to route
    assert not Notification.objects.filter(user=dean, title__contains="Water").exists()


# --- who acts: the committee; office staff route; the Dean on escalation ----------------------------------------------

def test_office_staff_read_and_route_a_general_grievance_but_cannot_answer_or_resolve_it(db, office, committee, student, client):
    item = services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    client.force_login(office)
    assert client.get(ticket_url(item)).status_code == 200
    for action, data in (("take", {}), ("reply", {"body": "On it"}), ("resolve", {"resolution": "Fixed"}), ("close", {})):
        assert client.post(ticket_url(item), {"action": action, **data}).status_code == 403, action
    item.refresh_from_db()
    assert item.status == "open" and not item.messages.exists()
    client.post(ticket_url(item), {"action": "route", "member": str(committee.pk)})
    item.refresh_from_db()
    assert item.assigned_to == committee
    assert Notification.objects.filter(user=committee, title__startswith="Grievance GR-").filter(title__endswith="routed to you").exists()
    event = AuditEvent.objects.get(object_id=str(item.pk), summary__contains="routed")
    assert event.actor == office and event.changes["after"]["assigned_to"] == committee.full_name


def test_office_staff_cannot_route_a_conduct_complaint_and_only_to_a_current_member(db, office, committee, ended, student, client):
    conduct = services.submit("conduct", "Pressure", TEXT, user=student.user)
    with pytest.raises(PermissionDenied):
        services.route(conduct, committee, office)
    item = services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    with pytest.raises(services.GrievanceProblem):
        services.route(item, ended, office)  # the role ended
    with pytest.raises(services.GrievanceProblem):
        services.route(item, office, office)  # not on the committee
    with pytest.raises(PermissionDenied):
        services.route(item, committee, student.user)


def test_the_committee_answers_and_resolves(db, committee, student):
    item = services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    services.assign(item, committee)
    services.reply(item, "We are on it.", committee)
    services.resolve(item, committee, "The cooler was repaired.")
    services.close(item, committee)
    assert Grievance.objects.get(pk=item.pk).status == "closed"


def test_the_dean_reads_but_acts_only_after_the_ticket_was_escalated(db, dean, committee, student, client):
    item = services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    assert not services.can_act(dean, item)
    with pytest.raises(PermissionDenied):
        services.assign(item, dean)
    client.force_login(dean)
    assert client.get(ticket_url(item)).status_code == 200
    Grievance.objects.filter(pk=item.pk).update(due_on=datetime.date.today() - datetime.timedelta(days=1))
    assert services.escalate_overdue() == 1
    item.refresh_from_db()
    assert services.can_act(dean, item)
    services.assign(item, dean)
    services.resolve(item, dean, "The Dean had it repaired.")


def test_a_person_never_acts_on_their_own_grievance(db, committee):
    item = services.submit("other", "My own ticket", TEXT, user=committee)
    assert not services.can_act(committee, item)
    with pytest.raises(PermissionDenied):
        services.resolve(item, committee, "Done")


def test_the_super_admin_opens_no_grievance_page(db, admin, student, client):
    item = services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    client.force_login(admin)
    for url in (reverse("grievance:queue"), ticket_url(item), reverse("grievance:ethics_queue")):
        assert client.get(url).status_code == 403, url


# --- ended committee members ----------------------------------------------------------------------------------

def test_an_ended_committee_member_gets_no_notification_and_no_access(db, ended, committee, student, client):
    item = services.submit("conduct", "Pressure", TEXT, user=student.user)
    assert not Notification.objects.filter(user=ended).exists() and Notification.objects.filter(user=committee).exists()
    services.reply(item, "More details", student.user)
    assert not Notification.objects.filter(user=ended).exists()  # not for a new message either
    client.force_login(ended)
    assert client.get(ticket_url(item)).status_code == 403
    assert client.get(reverse("grievance:queue")).status_code == 403
    assert not services.can_see(ended, item) and services.visible_to(ended).count() == 0
    assert ended not in services.handlers_for("conduct") and ended not in services.committee_members()


def test_a_switched_off_account_is_not_a_handler(db, committee, student):
    committee.is_active = False
    committee.save()
    services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    assert not Notification.objects.filter(user=committee).exists()


def test_a_committee_role_that_has_not_started_yet_counts_for_nothing(db, make_user, student):
    future = make_user("future@test.example", "faculty", "grievance_committee")
    RoleAssignment.objects.filter(user=future).filter(role_id="grievance_committee").update(valid_from=datetime.date.today() + datetime.timedelta(days=5))
    services.submit("infrastructure", "Water cooler", TEXT, user=student.user)
    assert not Notification.objects.filter(user=future).exists()


def test_the_overdue_alert_reaches_only_a_current_dean(db, dean, make_user):
    past = make_user("olddean@test.example", "dean")
    RoleAssignment.objects.filter(user=past).update(valid_until=datetime.date.today() - datetime.timedelta(days=2))
    item = services.submit("infrastructure", "Broken chairs", TEXT, name="A visitor")
    Grievance.objects.filter(pk=item.pk).update(due_on=datetime.date.today() - datetime.timedelta(days=1))
    services.escalate_overdue()
    assert Notification.objects.filter(user=dean, title__startswith="Overdue").exists() and not Notification.objects.filter(user=past).exists()


# --- anonymous submitters and access codes -----------------------------------------------------------------------

def test_a_new_anonymous_grievance_stores_no_submitter_and_leaves_no_trace_in_the_audit(db, student, client):
    client.force_login(student.user)
    response = client.post(reverse("grievance:new"), {"category": "academic", "subject": "Marks not shown", "description": TEXT, "anonymous": "on"})
    item = Grievance.objects.get()
    assert item.submitted_by is None and item.is_anonymous and item.name == "" and item.contact_email == ""
    assert response.status_code == 200  # the receipt is in the reply to the post: nothing is kept in the session
    page = response.content.decode()
    assert item.ticket_no in page and 'class="stub__code">' in page  # the person is given the code, once, since no account is stored
    event = AuditEvent.objects.get(object_type="grievance.Grievance", object_id=str(item.pk), action="create")
    assert event.actor is None and event.ip is None
    assert student.user.grievances.count() == 0
    assert client.get(reverse("grievance:mine")).context["rows"].count() == 0
    assert client.get(ticket_url(item)).status_code == 403  # nothing ties the account to it any more


def test_a_named_grievance_still_stores_the_submitter(db, student):
    item = services.submit("academic", "Marks not shown", TEXT, user=student.user)
    assert item.submitted_by == student.user and not item.is_anonymous


def test_the_person_follows_an_anonymous_grievance_with_the_code_alone(db, student, committee, client):
    item = services.submit("academic", "Marks not shown", TEXT, user=student.user, anonymous=True)
    stranger = client.__class__()
    stranger.post(reverse("grievance:track"), {"action": "find", "ticket": item.ticket_no, "code": item.plain_access_code})
    stranger.post(reverse("grievance:track"), {"action": "reply", "body": "Any news?"})
    assert item.messages.get().author is None
    services.reply(item, "Marks come out on Friday.", committee)
    assert "Marks come out on Friday" in stranger.get(reverse("grievance:track")).content.decode()


def test_new_access_codes_have_at_least_fifty_bits_of_chance(db):
    import math

    assert len(services.CODE_ALPHABET) == 32 and len(set(services.CODE_ALPHABET)) == 32
    assert services.CODE_LENGTH * math.log2(len(services.CODE_ALPHABET)) >= 50
    codes = {services.new_access_code() for _ in range(200)}
    assert len(codes) == 200 and all(len(c) == 10 and set(c) <= set(services.CODE_ALPHABET) for c in codes)
    item = services.submit("other", "Something", TEXT, name="A visitor")
    assert len(item.plain_access_code) == 10 and set(item.plain_access_code) <= set(services.CODE_ALPHABET)


def test_older_six_character_codes_and_hand_typed_codes_still_work(db):
    old = Grievance.objects.create(ticket_no="GR-2025-0001", access_code=services.hash_code("A1B2C3"), category="other", subject="Old", description=TEXT)  # as the migration left it
    assert services.find("GR-2025-0001", "a1b2c3") == old
    item = services.submit("other", "New", TEXT, name="A visitor")
    typed = f"{item.plain_access_code[:5].lower()} - {item.plain_access_code[5:].lower()}"
    assert services.find(item.ticket_no.lower(), typed) == item
    assert services.find(item.ticket_no, "WRONGCODE1") is None and services.find(item.ticket_no, "") is None


# --- research ethics: the committee reviews, the Dean decides ----------------------------------------------------------

@pytest.fixture
def app(db, student, faculty):
    return services.apply_for_ethics(student.user, "Trust in UPI payments", STUDY, True, "Recorded and typed up.", supervisor=faculty)


@pytest.fixture
def reviewer(make_user):
    return make_user("ethics@test.example", "faculty", "ethics_committee", first_name="Esha")


def test_the_committee_reviews_but_cannot_clear_or_refuse(app, reviewer):
    services.decide_ethics(app, reviewer, "in_review")
    for decision in ("approved", "rejected"):
        with pytest.raises(PermissionDenied):
            services.decide_ethics(app, reviewer, decision, "Because")
    services.decide_ethics(app, reviewer, "returned", "Add a consent form in Hindi.")
    assert EthicsApplication.objects.get(pk=app.pk).status == "returned"


def test_the_dean_decides_only_after_the_committee_has_taken_it_up(app, reviewer, dean):
    with pytest.raises(services.GrievanceProblem):
        services.decide_ethics(app, dean, "approved")  # nobody has reviewed it yet
    with pytest.raises(PermissionDenied):
        services.decide_ethics(app, dean, "in_review")  # taking it up is the committee's work
    services.decide_ethics(app, reviewer, "in_review")
    assert Notification.objects.filter(user=dean, title__contains="under review").exists()
    services.decide_ethics(app, dean, "approved", "Cleared.")
    app.refresh_from_db()
    assert app.status == "approved" and app.decided_by == dean


def test_office_staff_and_the_super_admin_cannot_see_or_decide_an_application(app, reviewer, office, admin, client):
    services.decide_ethics(app, reviewer, "in_review")
    for person in (office, admin):
        with pytest.raises(PermissionDenied):
            services.decide_ethics(app, person, "approved")
        client.force_login(person)
        assert client.get(reverse("grievance:ethics_detail", args=[app.pk])).status_code == 403, person
    app.refresh_from_db()
    assert app.status == "in_review"


def test_nobody_decides_their_own_application_or_their_scholars(db, student, faculty, make_user, reviewer):
    both = make_user("both@test.example", "faculty", "dean", first_name="Both")
    mine = services.apply_for_ethics(both, "My own study", STUDY, True, "Notes")
    services.decide_ethics(mine, reviewer, "in_review")
    with pytest.raises(PermissionDenied):
        services.decide_ethics(mine, both, "approved")
    supervisor_dean = faculty.user
    supervisor_dean.role_assignments.create(role_id="dean")
    supervisor_dean.clear_role_cache()
    theirs = services.apply_for_ethics(student.user, "Their scholar's study", STUDY, True, "Notes", supervisor=faculty)
    services.decide_ethics(theirs, reviewer, "in_review")
    with pytest.raises(PermissionDenied):
        services.decide_ethics(theirs, supervisor_dean, "approved")
    assert not services.can_review(faculty.user, theirs)


def test_the_dean_decides_on_the_page_and_the_committee_form_offers_only_send_back(app, reviewer, dean, client):
    url = reverse("grievance:ethics_detail", args=[app.pk])
    client.force_login(reviewer)
    client.post(url, {"action": "take"})
    page = client.get(url).content.decode()
    assert "Send back for changes" in page and "Clear it" not in page
    assert client.post(url, {"action": "decide", "decision": "approved"}).status_code == 200  # refused: the form has no such choice
    app.refresh_from_db()
    assert app.status == "in_review"
    client.force_login(dean)
    assert "Clear it" in client.get(url).content.decode()
    assert client.post(url, {"action": "decide", "decision": "approved", "note": "Cleared."}).status_code == 302
    app.refresh_from_db()
    assert app.status == "approved"


def test_an_ended_ethics_member_cannot_take_an_application_up(app, make_user):
    former = make_user("formereth@test.example", "faculty", "ethics_committee")
    RoleAssignment.objects.filter(user=former, role_id="ethics_committee").update(valid_until=datetime.date.today() - datetime.timedelta(days=1))
    former.clear_role_cache()
    assert not services.can_review(former, app) and former not in services.reviewers()
    with pytest.raises(PermissionDenied):
        services.decide_ethics(app, former, "in_review")


def test_menus_match_the_pages_for_ethics(app, dean, student, reviewer):
    from core.modules import registry

    def urls(user, portal):
        return [item.url() for _, items in registry.nav_for(user, portal) for item in items]

    assert reverse("grievance:ethics_queue") in urls(dean, "office") and reverse("grievance:ethics_queue") in urls(reviewer, "faculty")
    assert reverse("grievance:ethics") in urls(student.user, "student")  # any student may apply, so any student sees the entry
