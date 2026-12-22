"""Query budgets for the pages the query report (scripts/dev/query_report.py) found asking the database too much, measured on the demo data.

Each page below was once a hundred or more times worse than its budget (the office home page made 1,800 queries, the attendance page 1,400,
the marks list 700, a student's subjects 130). The budgets sit a little above what the page costs now, so a new loop that asks the database
about every row, which is how it started, fails here before anyone feels it. Also: the sidebar is built once per page, not once per form field.
"""
import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from core import context_processors
from modules.privacy import services as privacy_services

# (who, page, budget, why it is here)
BUDGETS = [
    ("office@fcb.example", "/portal/office/", 190, "every card of the office home, once each"),
    ("dean@fcb.example", "/portal/office/", 190, "the same page for the Dean"),
    ("office@fcb.example", "/portal/attendance/office/", 50, "the shortage list: the policy was asked for every student"),
    ("office@fcb.example", "/portal/marks/courses/", 45, "every course of the term at once, not each in turn"),
    ("coordinator@fcb.example", "/portal/marks/courses/", 55, "the same for a coordinator"),
    ("faculty@fcb.example", "/portal/marks/teaching/", 45, "a teacher's courses"),
    ("faculty@fcb.example", "/portal/faculty/", 80, "the teacher's home"),
    ("office@fcb.example", "/portal/fees/office/exams/", 45, "the class label asked for a batch and a programme per row"),
    ("office@fcb.example", "/portal/bookings/bodies/", 45, "the sidebar was built for every form field"),
    ("dean@fcb.example", "/portal/academics/classes/", 45, "the teacher names asked for every class"),
    ("student@fcb.example", "/portal/student/", 70, "the student home: the page most people open"),
    ("student@fcb.example", "/portal/academics/subjects/", 45, "the facts of every subject at once"),
    ("student@fcb.example", "/portal/marks/", 30, "the marks of every course at once"),
    ("mcom@fcb.example", "/portal/academics/subjects/", 45, "the same for another programme"),
]


def open_page(client, user, url, portal):
    session = client.session
    session["portal"], session["two_step_ok"] = portal, True
    session.save()
    client.get(url)  # the first load warms the caches; the second is what a person pays every time
    with CaptureQueriesContext(connection) as captured:
        response = client.get(url)
    return response, len(captured)


def portal_of(email):
    return "office" if email.split("@")[0] in ("office", "dean") else "faculty" if email.split("@")[0] in ("faculty", "coordinator") else "student"


def test_the_pages_that_were_slow_stay_within_their_budget(demo_people):
    over = []
    for email, url, budget, why in BUDGETS:
        user = demo_people[email]
        privacy_services.acknowledge(user)
        client = Client(HTTP_HOST="127.0.0.1")
        client.force_login(user)
        response, queries = open_page(client, user, url, portal_of(email))
        assert response.status_code == 200, (email, url, response.status_code)
        if queries > budget:
            over.append(f"{email} {url}: {queries} queries, budget {budget} ({why})")
    assert not over, "These pages ask the database for more than they should (find the loop with scripts/dev/query_report.py): " + "; ".join(over)


# --- the sidebar is built once per page ---------------------------------------------------------------------------

def test_a_page_builds_its_sidebar_and_counters_once_however_many_form_fields_it_has(demo_people, monkeypatch):
    built = []
    real = context_processors._nav
    monkeypatch.setattr(context_processors, "_nav", lambda request, portal: built.append(portal) or real(request, portal))
    user = demo_people["office@fcb.example"]
    privacy_services.acknowledge(user)
    client = Client(HTTP_HOST="127.0.0.1")
    client.force_login(user)
    session = client.session
    session["portal"], session["two_step_ok"] = "office", True
    session.save()
    response = client.get("/portal/settings/people/invite/")  # a form with several fields
    assert response.status_code == 200 and response.content.decode().count('<div class="field') >= 3
    assert built == ["office"]


def test_the_field_tag_runs_no_context_processor(db, monkeypatch, rf):
    from django import forms
    from django.template import Context, Template

    class Sample(forms.Form):
        name = forms.CharField()
        email = forms.EmailField()

    calls = []
    monkeypatch.setattr(context_processors, "platform", lambda request: calls.append(1) or {})
    request = rf.get("/")
    html = Template("{% for f in form %}{% field f %}{% endfor %}").render(Context({"form": Sample(), "request": request}))
    assert html.count('<div class="field"') == 2 and calls == []  # given a request, Django would have run every processor for every field


def test_the_signed_in_part_of_the_frame_is_worked_out_once_per_request_and_not_reused_for_another(demo_people, rf):
    user = demo_people["office@fcb.example"]
    request = rf.get("/portal/office/")
    request.user, request.portal = user, "office"
    first = context_processors.platform(request)
    with CaptureQueriesContext(connection) as again:
        second = context_processors.platform(request)
    assert len(again) == 0 and second["portal_nav"] == first["portal_nav"] and second["unread_count"] == first["unread_count"]
    other = rf.get("/portal/office/")  # a different request is worked out afresh
    other.user, other.portal = user, "office"
    with CaptureQueriesContext(connection) as fresh:
        context_processors.platform(other)
    assert len(fresh) > 0
