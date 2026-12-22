"""The markup of one Profile Builder field (`partials/field_input.html`), for screen readers:
its label points at something that exists, a group of boxes or buttons is a named group, the hint and the save message are tied to the control, and an email or
phone box says what it is for."""
import re
from types import SimpleNamespace

import pytest
from django.template.loader import render_to_string

from modules.profiles import services


def field(kind, **extra):
    return SimpleNamespace(key="thing", label="The thing", field_type=kind, options=["One", "Two"], required=True, restricted=False, visible_if={}, help_text="", placeholder="", **extra)


def render(kind, help_text=""):
    f = field(kind)
    f.help_text = help_text
    return render_to_string("profiles/partials/field_input.html", {"f": f, "answers": {}, "address_parts": services.ADDRESS_PARTS, "disabled": False, "preview": True})


@pytest.mark.parametrize("kind", ["text", "number", "date", "email", "phone", "textarea", "choice", "file", "photo", "signature"])
def test_a_single_control_is_pointed_at_by_its_label(kind):
    html = render(kind)
    assert 'for="in-thing"' in html and 'id="in-thing"' in html


@pytest.mark.parametrize("kind", ["multichoice", "boolean", "address", "table"])
def test_a_group_is_a_named_group_and_its_label_points_at_nothing_that_is_missing(kind):
    html = render(kind)
    assert 'for="in-thing"' not in html and 'id="lbl-thing"' in html and 'aria-labelledby="lbl-thing"' in html


def test_the_hint_and_the_save_message_are_tied_to_the_control():
    html = render("text", help_text="As on your marksheet")
    assert 'aria-describedby="pf-status-thing pf-hint-thing"' in html and 'id="pf-hint-thing"' in html and 'id="pf-status-thing"' in html and 'aria-live="polite"' in html


def test_every_id_a_field_points_at_exists():
    for kind in ["text", "textarea", "choice", "multichoice", "boolean", "file"]:
        html = render(kind, help_text="A hint")
        for ids in re.findall(r'aria-(?:describedby|labelledby)="([^"]+)"', html):
            for one in ids.split():
                assert f'id="{one}"' in html, (kind, one)


def test_email_and_phone_boxes_say_what_they_are_for():
    assert 'autocomplete="email"' in render("email") and 'autocomplete="tel"' in render("phone")
    assert "autocomplete" not in render("text")


def test_a_table_field_is_named_and_its_headings_say_which_way_they_point():
    html = render("table")
    assert '<table class="table table--compact pf-table" aria-labelledby="lbl-thing">' in html and 'scope="col"' in html
