"""The value a form gives back to the page inside its Alpine state is escaped for JavaScript.

A bound form shows the raw value that was posted, even when it is not a valid choice. Inside `x-data="formState({ category: '...' })"` a quote in that value ended
the JavaScript string, so a posted value could add code to the page's own state. `|escapejs` turns every quote, angle bracket and ampersand into a \\uXXXX escape.
"""
import re

import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db

HOSTILE = "x'}); alert(document.domain); ({a:'"


def state_of(page):
    """The text of the first x-data attribute that starts with formState, as the browser reads it (HTML entities decoded)."""
    import html

    found = re.search(r'x-data="(formState\(.*?\))"', page)
    assert found, "no formState on the page"
    return html.unescape(found.group(1))


def test_the_public_grievance_form_does_not_let_a_posted_category_leave_its_string(client):
    page = client.post(reverse("grievance:public"), {"category": HOSTILE, "subject": "", "description": ""}).content.decode()
    state = state_of(page)
    assert "alert(document.domain)" in state  # the words are still there, as text
    assert "'}); alert" not in state and "\\u0027" in state  # but the quote that would end the string is escaped
    assert "anonymous: false" in state  # the rest of the state is untouched


def test_the_signed_in_grievance_form_escapes_it_too(student, client):
    client.force_login(student.user)
    page = client.post(reverse("grievance:new"), {"category": HOSTILE, "subject": "", "description": ""}).content.decode()
    state = state_of(page)
    assert "'}); alert" not in state and "\\u0027" in state


def test_a_real_category_still_selects_its_option_and_keeps_the_forms_state(client):
    page = client.post(reverse("grievance:public"), {"category": "infrastructure", "subject": "", "description": ""}).content.decode()
    assert "category: 'infrastructure'" in state_of(page)
    assert 'value="infrastructure"' in page and "checked" in page


def test_an_empty_form_starts_with_an_empty_category_and_the_anonymous_switch_off(client):
    state = state_of(client.get(reverse("grievance:public")).content.decode())
    assert "category: ''" in state and "anonymous: false" in state


def test_the_ethics_form_does_not_let_a_posted_answer_leave_its_string(student, client):
    client.force_login(student.user)
    page = client.post(reverse("grievance:ethics_new"), {"human": HOSTILE, "title": "", "summary": "", "data_collection": ""}).content.decode()
    state = state_of(page)
    assert "'}); alert" not in state and "\\u0027" in state


def test_the_ethics_form_starts_on_yes(student, client):
    client.force_login(student.user)
    assert "human: 'yes'" in state_of(client.get(reverse("grievance:ethics_new")).content.decode())
